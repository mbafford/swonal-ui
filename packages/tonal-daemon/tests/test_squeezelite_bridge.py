"""Tests for the Music Assistant / LMS squeezelite player bridge."""

import asyncio
import sys

from fastapi.testclient import TestClient

import src.main as daemon_main
from src.librespot_bridge import LibrespotBridge
from src.squeezelite_bridge import PCM_LEAD_S, SILENCE_HOLD_S, SqueezeliteBridge


async def test_disabled_librespot_never_starts_but_keeps_the_relay(tmp_path):
    """Music Assistant plays through librespot's relay, so turning Spotify off must leave it up."""
    binary = tmp_path / "librespot"
    binary.write_text("#!/bin/sh\nsleep 60\n")
    binary.chmod(0o755)
    bridge = LibrespotBridge(binary_path=str(binary), cache_dir=str(tmp_path / "cache"), pcm_port=0)
    bridge.enabled = False

    async def no_kill():
        pass

    bridge._kill_process = no_kill  # it runs pkill, which would reach past this test
    await bridge.start()
    try:
        assert bridge.pcm_server is not None
        await bridge.restart_process()  # what /api/spotify/wake and /auth call
        assert bridge.process is None
    finally:
        await bridge.stop()


class RecordingSink:
    def __init__(self):
        self.data = bytearray()

    async def write_pcm(self, chunk, source):
        self.data += chunk


async def _pump_for(seconds, script):
    """Run the pump against an unclocked producer, as squeezelite's stdout backend is."""
    sink = RecordingSink()
    sq = SqueezeliteBridge(pcm_sink=sink)
    sq.process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", script, stdout=asyncio.subprocess.PIPE
    )
    try:
        await asyncio.wait_for(sq._pump_stdout(), timeout=seconds)
    except asyncio.TimeoutError:
        pass
    finally:
        if sq.process.returncode is None:
            sq.process.kill()
        await sq.process.communicate()  # drains the full pipe; a bare wait() would hang on it
    return sq, sink


async def test_pump_reads_unclocked_source_at_realtime():
    """Without pacing, a whole track is swallowed in milliseconds and the kiosk plays nothing."""
    sq, sink = await _pump_for(
        1.5, "import sys\nwhile True: sys.stdout.buffer.write(b'\\1\\2\\3\\4' * 1024)"
    )
    played_s = sq.bytes_streamed / (44100 * 4)
    assert 0.5 < played_s < 1.5 + PCM_LEAD_S + 0.2
    assert len(sink.data) == sq.bytes_streamed


async def test_pump_stops_forwarding_sustained_silence():
    """squeezelite emits silence forever when idle; that must not hold the shared output."""
    sq, sink = await _pump_for(
        2.0, "import sys\nwhile True: sys.stdout.buffer.write(bytes(4096))"
    )
    assert sq.bytes_streamed > len(sink.data)
    assert len(sink.data) <= SILENCE_HOLD_S * 44100 * 4
    assert sq.get_status()["is_streaming_audio"] is False


async def test_pump_resumes_frame_aligned_after_silence():
    """Audio following a dropped silence arrives complete and with L/R alignment intact."""
    script = (
        "import sys\no = sys.stdout.buffer\n"
        "o.write(bytes(int(176400 * 1.2) // 4 * 4)); o.write(b'\\1\\2\\3\\4' * 5000)"
    )
    _, sink = await _pump_for(4.0, script)
    assert bytes(sink.data).endswith(b"\1\2\3\4" * 5000)
    assert len(sink.data) % 4 == 0


async def test_squeezelite_standby_without_binary():
    """Absent binary leaves the player in standby rather than crashing the daemon startup."""
    lib = LibrespotBridge(mock_mode=True)
    sq = SqueezeliteBridge(pcm_sink=lib, binary_path="/nonexistent/squeezelite", mock_mode=False)
    await sq.start()
    st = sq.get_status()
    assert st["running"] is False
    assert st["binary_present"] is False
    assert st["player_name"] == "Tonal"
    await sq.stop()


def test_squeezelite_build_cmd_shape():
    lib = LibrespotBridge(mock_mode=True)
    sq = SqueezeliteBridge(
        pcm_sink=lib, server="10.0.0.5", player_name="Tonal Gym", mac="02:00:54:4f:4e:01"
    )
    cmd = sq._build_cmd()
    # stdout backend, 16-bit, single advertised rate, name, server and mac all present
    assert cmd[1:5] == ["-o", "-", "-a", "16"]
    assert "-r" in cmd and "44100" in cmd
    assert cmd[cmd.index("-n") + 1] == "Tonal Gym"
    assert cmd[cmd.index("-s") + 1] == "10.0.0.5"
    assert cmd[cmd.index("-m") + 1] == "02:00:54:4f:4e:01"


def test_music_status_endpoint(monkeypatch):
    monkeypatch.setenv("MOCK_TONAL", "true")
    daemon_main._cli_mock_override = True
    with TestClient(daemon_main.app) as client:
        r = client.get("/api/music/status")
        assert r.status_code == 200
        body = r.json()
        assert body["enabled"] is True
        assert body["player_name"] == "Tonal"
        assert body["running"] is True
