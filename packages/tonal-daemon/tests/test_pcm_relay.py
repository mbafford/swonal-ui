"""Audio sources share one kiosk AudioTrack through the librespot bridge's PCM relay."""

from types import SimpleNamespace

from src.librespot_bridge import LibrespotBridge, SOURCE_HANDOVER_SILENCE_S


class FakeWriter:
    """Minimal stand-in for an asyncio StreamWriter (a kiosk AudioTrack client)."""

    def __init__(self):
        self.data = bytearray()
        self.closed = False
        self.transport = SimpleNamespace(get_write_buffer_size=lambda: 0)

    def write(self, b):
        self.data += b

    def close(self):
        self.closed = True


async def test_write_pcm_source_arbitration():
    """One source owns the AudioTrack at a time; another takes over only after a silence gap."""
    bridge = LibrespotBridge(mock_mode=True)
    w = FakeWriter()
    bridge.clients.add(w)

    await bridge.write_pcm(b"AAAA", source="librespot")
    assert bytes(w.data) == b"AAAA"
    assert bridge.active_source == "librespot"

    # squeezelite is blocked while librespot is the active source within the handover window
    await bridge.write_pcm(b"BBBB", source="squeezelite")
    assert bytes(w.data) == b"AAAA"
    assert bridge.active_source == "librespot"

    # once the active source has been silent past the handover window, the other takes over
    bridge.active_source_ts -= SOURCE_HANDOVER_SILENCE_S + 0.5
    await bridge.write_pcm(b"CCCC", source="squeezelite")
    assert bytes(w.data) == b"AAAACCCC"
    assert bridge.active_source == "squeezelite"


async def test_write_pcm_with_no_clients_is_noop():
    bridge = LibrespotBridge(mock_mode=True)
    # No clients attached: must not raise and must not mark a source active.
    await bridge.write_pcm(b"AAAA", source="squeezelite")
    assert bridge.active_source is None
