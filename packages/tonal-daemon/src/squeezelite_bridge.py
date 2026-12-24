"""Supervises an on-device squeezelite (stdout backend) so the Tonal appears as a player in
Music Assistant / Logitech Media Server, relaying its PCM into the shared kiosk AudioTrack sink.

squeezelite speaks SlimProto to the server and is built for the Tonal with the stdout output
backend (``-o -``), emitting 44.1kHz S16LE interleaved stereo PCM — the exact format the kiosk
AudioTrack expects. Rather than open its own port, this bridge reuses LibrespotBridge's PCM relay
(:41478) via ``write_pcm``, so Spotify Connect and Music Assistant share one AudioTrack with the
source arbitration defined there. The on-device binary is built PCM/WAV-only (no FLAC/codec libs),
so it advertises only pcm to the server and the server transcodes everything to WAV; ``-r 44100``
makes it advertise a single sample rate so the server resamples to the rate the AudioTrack needs.
"""
from __future__ import annotations

import asyncio
from collections import deque
import logging
import os
import time
from typing import Optional

from src.librespot_bridge import _reset_oom_score_adj, _to_thread

logger = logging.getLogger("tonal-daemon.squeezelite")

FRAME_BYTES = 4  # S16LE stereo

# squeezelite's stdout backend has no clock: it writes as fast as it is read, and it never stops,
# emitting silence while idle (-C is ignored for stdout). So this bridge is the clock. It reads at
# realtime, running this far ahead to absorb scheduling jitter in the kiosk's AudioTrack.
PCM_LEAD_S = 0.4
# Forward short silences (they are part of the music), then stop, so an idle player releases the
# shared output to Spotify Connect and the kiosk can pause its AudioTrack.
SILENCE_HOLD_S = 1.0


class SqueezeliteBridge:
    """Manages the squeezelite process lifecycle and relays its PCM into the shared AudioTrack sink."""

    def __init__(
        self,
        pcm_sink,
        binary_path: str = "/data/local/bin/squeezelite",
        server: Optional[str] = None,
        player_name: str = "Tonal",
        mac: Optional[str] = None,
        output_rate: int = 44100,
        log_path: str = "/data/local/swonal-squeezelite.log",
        mock_mode: bool = False,
    ) -> None:
        # pcm_sink exposes write_pcm(chunk, source) and a `clients` set — LibrespotBridge today.
        self.pcm_sink = pcm_sink
        self.binary_path = binary_path
        self.server = (server or "").strip() or None
        self.player_name = player_name
        self.mac = (mac or "").strip() or None
        self.output_rate = output_rate
        self.log_path = log_path
        self.mock_mode = mock_mode

        self.process: Optional[asyncio.subprocess.Process] = None
        self.last_error: Optional[str] = None
        self.bytes_streamed: int = 0
        self.last_audio_ts: float = 0.0
        self.connected: bool = False
        self.recent_logs: deque[str] = deque(maxlen=80)

        self._stdout_task: Optional[asyncio.Task] = None
        self._stderr_task: Optional[asyncio.Task] = None
        self._watchdog_task: Optional[asyncio.Task] = None
        self._restart_lock = asyncio.Lock()
        self._stopping = False

    async def start(self) -> None:
        """Spawn squeezelite if its binary is present; otherwise stay in standby."""
        self._stopping = False
        if self.mock_mode or not os.path.exists(self.binary_path):
            logger.info(
                "squeezelite binary not at %s (mock_mode=%s); Music Assistant player in standby.",
                self.binary_path,
                self.mock_mode,
            )
            return
        await self.restart_process()
        self._watchdog_task = asyncio.create_task(self._watchdog_loop())

    async def stop(self) -> None:
        self._stopping = True
        if self._watchdog_task:
            self._watchdog_task.cancel()
            self._watchdog_task = None
        await self._kill_process()

    def _build_cmd(self) -> list[str]:
        cmd = [
            self.binary_path,
            "-o", "-",                       # stdout backend: raw interleaved PCM
            "-a", "16",                      # 16-bit samples (S16LE) to match the AudioTrack
            "-r", str(self.output_rate),     # advertise a single rate so the server resamples
            "-n", self.player_name,          # player name shown in Music Assistant
            "-d", "output=warn,slimproto=info,stream=warn,decode=warn",
        ]
        if self.server:
            cmd.extend(["-s", self.server])  # else SlimProto autodiscovery (UDP broadcast)
        if self.mac:
            cmd.extend(["-m", self.mac])     # stable id so the server remembers this player
        return cmd

    async def _kill_process(self) -> None:
        for task in (self._stdout_task, self._stderr_task):
            if task:
                task.cancel()
        self._stdout_task = None
        self._stderr_task = None
        self.connected = False

        if self.process is not None:
            try:
                self.process.kill()
                await asyncio.wait_for(self.process.wait(), timeout=2.0)
            except Exception:
                pass
            self.process = None

        if not self.mock_mode:
            try:
                proc = await asyncio.create_subprocess_exec(
                    "pkill", "-9", "squeezelite",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                pass

    async def restart_process(self) -> dict:
        async with self._restart_lock:
            return await self._restart_process_unlocked()

    async def _restart_process_unlocked(self) -> dict:
        await self._kill_process()
        if self.mock_mode or not os.path.exists(self.binary_path):
            return self.get_status()

        self.last_error = None
        try:
            self.process = await asyncio.create_subprocess_exec(
                *self._build_cmd(),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            self._stdout_task = asyncio.create_task(self._pump_stdout())
            self._stderr_task = asyncio.create_task(self._pump_stderr())
            logger.info(
                "Spawned squeezelite (pid=%s, name=%r, server=%s)",
                self.process.pid, self.player_name, self.server or "autodiscover",
            )
        except Exception as exc:
            self.last_error = str(exc)
            logger.error("Failed to spawn squeezelite: %s", exc)
            return self.get_status()

        # Music playback is not a safety function: let the low-memory killer reclaim it (the
        # daemon pins itself at -800; a child would inherit that). See LibrespotBridge.
        await _to_thread(_reset_oom_score_adj, self.process.pid)
        return self.get_status()

    async def _pump_stdout(self) -> None:
        """Relay raw 44.1kHz S16LE stereo PCM from squeezelite stdout to the shared AudioTrack sink."""
        proc = self.process
        if not proc or not proc.stdout:
            return
        bytes_per_s = self.output_rate * FRAME_BYTES
        clock = time.monotonic() - PCM_LEAD_S  # when the next read is due
        silent_bytes = 0
        carry = b""
        try:
            while not self._stopping:
                data = await proc.stdout.read(4096)
                if not data:
                    break
                # Keep whole frames, so dropping a silent chunk can't shift the L/R alignment.
                data = carry + data
                aligned = len(data) - len(data) % FRAME_BYTES
                chunk, carry = data[:aligned], data[aligned:]
                if not chunk:
                    continue

                now = time.monotonic()
                if any(chunk):
                    if silent_bytes > SILENCE_HOLD_S * bytes_per_s:
                        clock = now - PCM_LEAD_S  # sink went idle: refill its lead
                    silent_bytes = 0
                    self.last_audio_ts = time.time()
                else:
                    silent_bytes += len(chunk)
                self.bytes_streamed += len(chunk)
                if silent_bytes <= SILENCE_HOLD_S * bytes_per_s:
                    await self.pcm_sink.write_pcm(chunk, source="squeezelite")

                # Pace even when nothing is forwarded: otherwise the track is consumed instantly.
                # After a stall, never owe more than the lead, so there is no catch-up flood.
                clock = max(clock, now - PCM_LEAD_S) + len(chunk) / bytes_per_s
                delay = clock - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.debug("squeezelite PCM stdout pump ended: %s", exc)

    async def _pump_stderr(self) -> None:
        """Capture squeezelite logs and note when it registers with the server."""
        proc = self.process
        if not proc or not proc.stderr:
            return
        log_file = None
        try:
            log_file = open(self.log_path, "a", encoding="utf-8")
        except Exception:
            pass
        try:
            while not self._stopping:
                raw_line = await proc.stderr.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").rstrip()
                self.recent_logs.append(line)
                if log_file:
                    try:
                        log_file.write(line + "\n")
                        log_file.flush()
                    except Exception:
                        pass
                if "connected to server" in line.lower() or "sending helo" in line.lower():
                    self.connected = True
                    self.last_error = None
                elif "unable to connect" in line.lower() or "closing connection" in line.lower():
                    self.connected = False
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.debug("squeezelite stderr pump ended: %s", exc)
        finally:
            if log_file:
                try:
                    log_file.close()
                except Exception:
                    pass

    async def _watchdog_loop(self) -> None:
        """Restart squeezelite if it exits (e.g. the server was briefly unreachable)."""
        try:
            while not self._stopping:
                await asyncio.sleep(5.0)
                if self._stopping or self.mock_mode or not os.path.exists(self.binary_path):
                    continue
                if self.process is None or self.process.returncode is not None:
                    logger.info("squeezelite exited; restarting...")
                    await self.restart_process()
        except asyncio.CancelledError:
            pass

    async def get_status_async(self) -> dict:
        return await _to_thread(self.get_status)

    def get_status(self) -> dict:
        running = self.process is not None and self.process.returncode is None
        is_active = getattr(self.pcm_sink, "active_source", None) == "squeezelite"
        return {
            "running": running or self.mock_mode,
            "pid": self.process.pid if running and self.process else None,
            "player_name": self.player_name,
            "server": self.server,
            "binary_present": os.path.exists(self.binary_path),
            "connected": self.connected or self.mock_mode,
            "is_streaming_audio": (time.time() - self.last_audio_ts) < 2.0,
            "owns_output": is_active,
            "bytes_streamed": self.bytes_streamed,
            "last_error": self.last_error,
        }
