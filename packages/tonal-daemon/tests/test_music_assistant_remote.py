"""Now-playing, transport and artwork through Music Assistant's JSON-RPC endpoint."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading

from fastapi.testclient import TestClient
import pytest

import src.main as daemon_main
from src.music_assistant_remote import MusicAssistantRemote


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        def _send(self, kind, body):
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            params = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["params"]
            srv.commands.append(params)
            self._send("application/json", json.dumps({"result": srv.status}).encode())

        def do_GET(self):
            self._send(srv.art_type, b"picture")

        def log_message(self, *args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    srv.commands, srv.art_type = [], "image/jpeg"
    srv.status = {
        "player_connected": 1, "power": 1, "mode": "play", "time": 12, "duration": 200.5,
        "playlist_loop": [{
            "title": "Song", "artist": "Band", "album": "Record",
            "artwork_url": f"http://127.0.0.1:{srv.server_port}/a.jpg",
        }],
    }
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def remote(srv):
    return MusicAssistantRemote("127.0.0.1", "aa:bb", srv.server_port)


def test_now_playing(server):
    st = remote(server).now_playing()
    assert server.commands == [["aa:bb", ["status", "-", 1]]]
    assert (st["active"], st["is_playing"]) == (True, True)
    assert (st["title"], st["artist"], st["album"]) == ("Song", "Band", "Record")
    assert (st["position_ms"], st["duration_ms"]) == (12000, 200500)
    assert st["artwork"].startswith("/api/music/artwork?id=")


@pytest.mark.parametrize("change", [{"power": 0}, {"mode": "stop"}, {"playlist_loop": []}])
def test_inactive(server, change):
    server.status.update(change)
    st = remote(server).now_playing()
    assert (st["active"], st["available"]) == (False, True)


def test_unreachable_server_backs_off():
    r = MusicAssistantRemote("127.0.0.1", "aa:bb", 1)
    st = r.now_playing()
    assert (st["active"], st["available"]) == (False, False)
    r._request = lambda command: pytest.fail("asked again during the backoff")
    assert r.now_playing() == st


def test_controls(server):
    r = remote(server)
    r.control("next")
    r.control("previous")
    r.control("pause")
    sent = [c[1] for c in server.commands if c[1][0] != "status"]
    assert sent == [["button", "jump_fwd"], ["button", "jump_rew"], ["pause"]]
    with pytest.raises(ValueError):
        r.control("power")


def test_pause_when_already_paused_does_not_resume(server):
    server.status["mode"] = "pause"
    remote(server).control("pause")
    assert [c[1][0] for c in server.commands] == ["status"]


@pytest.mark.parametrize("mode,command", [("pause", ["play"]), ("stop", ["time", 0])])
def test_play_resumes_or_restarts_the_queue(server, mode, command):
    server.status["mode"] = mode
    remote(server).control("play")
    assert server.commands[-1][1] == command


def test_only_source_is_reported(server):
    r = MusicAssistantRemote("127.0.0.1", "aa:bb", server.server_port, only_source=True)
    assert r.now_playing()["only_source"] is True


def test_artwork(server):
    r = remote(server)
    assert r.artwork() is None  # nothing reported yet
    r.now_playing()
    assert r.artwork() == (b"picture", "image/jpeg")


def test_artwork_must_be_an_image(server):
    server.art_type = "text/html"
    r = remote(server)
    r.now_playing()
    assert r.artwork() is None


def test_routes(server, monkeypatch):
    monkeypatch.setenv("MOCK_TONAL", "true")
    daemon_main._cli_mock_override = True
    with TestClient(daemon_main.app) as client:
        assert client.get("/api/music/now-playing").json() == {"configured": False, "active": False}
        assert client.post("/api/music/control", json={"action": "next"}).status_code == 503
        monkeypatch.setattr(daemon_main, "music_remote", remote(server))
        assert client.get("/api/music/now-playing").json()["title"] == "Song"
        assert client.get("/api/music/artwork").content == b"picture"
        assert client.post("/api/music/control", json={"action": "bad"}).status_code == 400
