"""Now-playing details, transport control and artwork for the on-device Music Assistant player.

SlimProto carries audio but no track names. Music Assistant's squeezelite provider also answers
LMS-style JSON-RPC on its stream server (the port the audio already comes from), without a login, so
this asks there. The kiosk only ever talks to this daemon, artwork included.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from typing import Any, Optional, Tuple
import urllib.request

logger = logging.getLogger("tonal-daemon.music-assistant")

DEFAULT_STREAM_PORT = 8097
REQUEST_TIMEOUT_S = 2.0
STATUS_TTL_S = 1.0
# After a failed request, leave the server alone this long: the kiosk polls every couple of seconds.
FAILURE_BACKOFF_S = 10.0
MAX_ARTWORK_BYTES = 4 * 1024 * 1024

COMMANDS = {
    "next": ["button", "jump_fwd"],
    "previous": ["button", "jump_rew"],
}


def wlan_mac(path: str = "/sys/class/net/wlan0/address") -> Optional[str]:
    """The id squeezelite registers with unless given another."""
    try:
        with open(path, encoding="ascii") as f:
            return f.read().strip().lower() or None
    except OSError:
        return None


def _millis(value: Any) -> int:
    try:
        return max(0, int(float(value) * 1000))
    except (TypeError, ValueError):
        return 0


class MusicAssistantRemote:
    """Blocking client: call it from a worker thread, never from the event loop."""

    def __init__(
        self,
        server: str,
        player_id: str,
        port: int = DEFAULT_STREAM_PORT,
        only_source: bool = False,
    ) -> None:
        self.url = f"http://{server}:{port}/jsonrpc.js"
        self.player_id = player_id
        self.only_source = only_source
        self._lock = threading.Lock()
        self._status: dict = self._idle(available=False)
        self._next_fetch = 0.0
        self._artwork_url: Optional[str] = None
        self._artwork: Optional[Tuple[str, bytes, str]] = None  # url, body, content type

    def _idle(self, available: bool) -> dict:
        self._artwork_url = None
        return {**self._base(available), "active": False}

    def _base(self, available: bool) -> dict:
        # only_source: the kiosk hides its other media entry points.
        return {"configured": True, "available": available, "only_source": self.only_source}

    def _request(self, command: list) -> dict:
        body = json.dumps(
            {"id": 1, "method": "slim.request", "params": [self.player_id, command]}
        ).encode()
        req = urllib.request.Request(self.url, body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_S) as resp:
            return json.loads(resp.read().decode("utf-8")).get("result") or {}

    def _parse(self, st: dict) -> dict:
        items = st.get("playlist_loop") or []
        mode = st.get("mode")
        if not st.get("power") or mode not in ("play", "pause") or not items:
            return self._idle(available=bool(st.get("player_connected")))
        item = items[0]
        art = str(item.get("artwork_url") or "")
        self._artwork_url = art if art.startswith(("http://", "https://")) else None
        art_id = hashlib.sha256(art.encode()).hexdigest()[:16] if self._artwork_url else None
        return {
            **self._base(available=True),
            "active": True,
            "is_playing": mode == "play",
            "title": str(item.get("title") or ""),
            "artist": str(item.get("artist") or ""),
            "album": str(item.get("album") or ""),
            "position_ms": _millis(st.get("time")),
            "duration_ms": _millis(st.get("duration")),
            # The id changes with the picture, so the kiosk can cache by URL.
            "artwork": f"/api/music/artwork?id={art_id}" if art_id else None,
        }

    def now_playing(self) -> dict:
        with self._lock:
            now = time.monotonic()
            if now < self._next_fetch:
                return self._status
            try:
                self._status = self._parse(self._request(["status", "-", 1]))
                self._next_fetch = time.monotonic() + STATUS_TTL_S
            except Exception as exc:
                logger.debug("Music Assistant status unavailable: %s", exc)
                self._status = self._idle(available=False)
                self._next_fetch = time.monotonic() + FAILURE_BACKOFF_S
            return self._status

    def control(self, action: str) -> None:
        """Send play, pause, next or previous. Raises ValueError for anything else."""
        if action == "pause":
            # The server's "pause" is a toggle, so check first: a stale tap must not start music.
            with self._lock:
                self._next_fetch = 0.0
            if not self.now_playing().get("is_playing"):
                return
            command = ["pause"]
        elif action == "play":
            # "play" only unpauses. With playback stopped, seeking to 0 starts the queue's current track.
            command = ["play"] if self.now_playing()["active"] else ["time", 0]
        elif action in COMMANDS:
            command = COMMANDS[action]
        else:
            raise ValueError(f"Unknown music action: {action}")
        self._request(command)
        with self._lock:
            self._next_fetch = 0.0

    def artwork(self) -> Optional[Tuple[bytes, str]]:
        """The current track's picture, or None. Only ever fetches the URL the server reported."""
        with self._lock:
            url, cached = self._artwork_url, self._artwork
        if url is None:
            return None
        if cached is not None and cached[0] == url:
            return cached[1], cached[2]
        try:
            with urllib.request.urlopen(url, timeout=5.0) as resp:
                kind = resp.headers.get_content_type()
                body = resp.read(MAX_ARTWORK_BYTES + 1)
        except Exception as exc:
            logger.debug("Artwork unavailable: %s", exc)
            return None
        if not kind.startswith("image/") or len(body) > MAX_ARTWORK_BYTES:
            return None
        with self._lock:
            self._artwork = (url, body, kind)
        return body, kind
