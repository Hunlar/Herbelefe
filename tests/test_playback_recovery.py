import importlib.util
import unittest
from dataclasses import dataclass
from pathlib import Path

_module_path = Path(__file__).resolve().parents[1] / "anony" / "core" / "playback_state.py"
_spec = importlib.util.spec_from_file_location("playback_state_module", _module_path)
_playback_state = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_playback_state)


@dataclass
class FakeMedia:
    id: str
    file_path: str = None
    time: int = 0
    source_chat_id: int = None
    source_message_id: int = None


@dataclass
class FakeTrack:
    id: str
    file_path: str = None
    time: int = 0


class PlaybackStateTests(unittest.TestCase):
    def test_serialization_drops_ephemeral_file_path(self):
        item = FakeMedia(
            id="telegram-file",
            file_path="/app/downloads/temporary.mp4",
            time=84,
            source_chat_id=-100123,
            source_message_id=456,
        )
        payload = _playback_state.serialize_item(item)
        self.assertEqual(payload["kind"], "media")
        self.assertIsNone(payload["file_path"])
        self.assertEqual(payload["time"], 84)
        self.assertEqual(payload["source_chat_id"], -100123)
        self.assertEqual(payload["source_message_id"], 456)

    def test_track_round_trip_preserves_youtube_identity_and_position(self):
        item = FakeTrack(id="youtube-id", file_path="http://127.0.0.1/yt/tmp", time=125)
        payload = _playback_state.serialize_item(item)
        restored = _playback_state.deserialize_item(payload, FakeMedia, FakeTrack)
        self.assertIsInstance(restored, FakeTrack)
        self.assertEqual(restored.id, "youtube-id")
        self.assertEqual(restored.time, 125)
        self.assertIsNone(restored.file_path)

    def test_media_round_trip_preserves_archive_source_reference(self):
        item = FakeMedia(
            id="film_789",
            file_path="http://127.0.0.1:1234/film/temporary",
            time=240,
        )
        payload = _playback_state.serialize_item(item)
        restored = _playback_state.deserialize_item(payload, FakeMedia, FakeTrack)
        self.assertIsInstance(restored, FakeMedia)
        self.assertEqual(restored.id, "film_789")
        self.assertEqual(restored.time, 240)
        self.assertIsNone(restored.file_path)


if __name__ == "__main__":
    unittest.main()
