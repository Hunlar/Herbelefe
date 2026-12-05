import importlib.util
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

_module_path = Path(__file__).resolve().parents[1] / "anony" / "core" / "film_stream.py"
_spec = importlib.util.spec_from_file_location("film_stream_module", _module_path)
_film_stream = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_film_stream)
CHUNK_SIZE = _film_stream.CHUNK_SIZE
FilmStreamManager = _film_stream.FilmStreamManager


class FakeMedia:
    file_size = CHUNK_SIZE * 2 + 37


class FakeMessage:
    video = FakeMedia()
    document = None


class FakeTelegramClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    async def get_messages(self, chat_id, message_id):
        return FakeMessage()

    async def stream_media(self, message, offset=0, limit=0):
        self.calls.append((offset, limit))
        start = offset * CHUNK_SIZE
        chunks = 0
        while start < len(self.payload) and (not limit or chunks < limit):
            chunk = self.payload[start:start + CHUNK_SIZE]
            if not chunk:
                break
            yield chunk
            start += len(chunk)
            chunks += 1


class FilmStreamTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.manager = FilmStreamManager()
        self.payload = bytes((index % 251 for index in range(CHUNK_SIZE * 2 + 37)))
        self.telegram = FakeTelegramClient(self.payload)
        app = web.Application()
        app.router.add_route("*", "/film/{token}", self.manager._handle)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.manager._entries["test-token"] = {
            "client": self.telegram,
            "channel_id": -100123,
            "message_id": 42,
            "size": len(self.payload),
            "duration": 60,
            "mime_type": "video/mp4",
            "buffer": bytearray(),
            "buffer_ready": False,
            "prefetch_lock": __import__("asyncio").Lock(),
            "semaphore": __import__("asyncio").Semaphore(3),
        }

    async def asyncTearDown(self):
        await self.client.close()

    async def test_range_request_reads_only_requested_bytes(self):
        start = CHUNK_SIZE - 3
        end = CHUNK_SIZE + 5
        response = await self.client.get(
            "/film/test-token",
            headers={"Range": f"bytes={start}-{end}"},
        )
        self.assertEqual(response.status, 206)
        self.assertEqual(
            response.headers["Content-Range"],
            f"bytes {start}-{end}/{len(self.payload)}",
        )
        self.assertEqual(await response.read(), self.payload[start:end + 1])
        self.assertEqual(self.telegram.calls, [(0, 2)])

    async def test_full_stream_returns_entire_payload(self):
        response = await self.client.get("/film/test-token")
        self.assertEqual(response.status, 200)
        self.assertEqual(await response.read(), self.payload)
        self.assertEqual(self.telegram.calls, [(0, 0)])

    async def test_suffix_range(self):
        start = len(self.payload) - 11
        response = await self.client.get(
            "/film/test-token", headers={"Range": "bytes=-11"}
        )
        self.assertEqual(response.status, 206)
        self.assertEqual(await response.read(), self.payload[start:])

    async def test_prebuffer_serves_initial_bytes_without_refetching(self):
        self.manager._base_url = "http://127.0.0.1:12345"
        buffered = await self.manager.prebuffer(
            "http://127.0.0.1:12345/film/test-token", seconds=30
        )
        self.assertGreaterEqual(buffered, CHUNK_SIZE)
        response = await self.client.get(
            "/film/test-token", headers={"Range": "bytes=0-99"}
        )
        self.assertEqual(response.status, 206)
        self.assertEqual(await response.read(), self.payload[:100])
        self.assertEqual(self.telegram.calls, [(0, 2)])

    async def test_renew_stream_creates_fresh_token_and_empty_buffer(self):
        self.manager._base_url = "http://127.0.0.1:12345"
        self.manager._entries["test-token"]["buffer"] = bytearray(b"old-prefix")
        self.manager._entries["test-token"]["buffer_ready"] = True

        renewed = await self.manager.renew_stream(
            "http://127.0.0.1:12345/film/test-token"
        )
        new_token = renewed.rsplit("/", 1)[-1]
        self.assertNotEqual(new_token, "test-token")
        self.assertIn(new_token, self.manager._entries)
        new_entry = self.manager._entries[new_token]
        self.assertIs(new_entry["client"], self.telegram)
        self.assertEqual(new_entry["channel_id"], -100123)
        self.assertEqual(new_entry["message_id"], 42)
        self.assertEqual(new_entry["buffer"], bytearray())
        self.assertFalse(new_entry["buffer_ready"])
        self.assertIn("test-token", self.manager._entries)

    async def test_invalid_range_returns_416(self):
        response = await self.client.get(
            "/film/test-token", headers={"Range": "bytes=999999999-"}
        )
        self.assertEqual(response.status, 416)


if __name__ == "__main__":
    unittest.main()
