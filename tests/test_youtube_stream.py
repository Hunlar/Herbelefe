import asyncio
import importlib.util
import tempfile
import unittest
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

_module_path = Path(__file__).resolve().parents[1] / "anony" / "core" / "youtube_stream.py"
_spec = importlib.util.spec_from_file_location("youtube_stream_module", _module_path)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
YouTubeStreamManager = _module.YouTubeStreamManager


class ProgressiveYouTubeStreamTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.manager = YouTubeStreamManager()
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "growing.webm"
        app = web.Application()
        app.router.add_get("/yt/{token}", self.manager._handle)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.entry = {
            "path": self.path, "task": None, "cancel": __import__("threading").Event(),
            "error": None, "done": False, "closed": False,
        }
        self.manager.entries["test-token"] = self.entry

    async def asyncTearDown(self):
        await self.client.close()
        self.temp.cleanup()

    async def test_start_returns_when_custom_audio_buffer_is_ready(self):
        import threading

        release = threading.Event()

        def downloader(cancel_event):
            self.path.write_bytes(b"x" * (512 * 1024))
            release.wait(2)
            return str(self.path)

        try:
            url = await asyncio.wait_for(
                self.manager.start(
                    downloader,
                    "audio-test",
                    self.path,
                    content_type="audio/webm",
                    start_buffer=512 * 1024,
                ),
                2,
            )
            self.assertTrue(url)
            self.assertIn("/yt/", url)
        finally:
            release.set()
            if self.manager.base_url:
                await self.manager.close(url if "url" in locals() else None)

    async def test_http_stream_delivers_bytes_while_file_is_still_growing(self):
        first = b"first-buffer"
        second = b"remaining-audio"
        self.path.write_bytes(first)
        response = await self.client.get("/yt/test-token")
        first_read = asyncio.create_task(response.content.readexactly(len(first)))
        self.assertEqual(await asyncio.wait_for(first_read, 2), first)

        self.path.write_bytes(first + second)
        self.entry["done"] = True
        remaining = await asyncio.wait_for(response.read(), 2)
        self.assertEqual(remaining, second)

    async def test_head_request_does_not_consume_file(self):
        response = await self.client.head("/yt/test-token")
        self.assertEqual(response.status, 200)
        self.assertFalse(self.path.exists())

    async def test_closed_or_missing_token_returns_404(self):
        response = await self.client.get("/yt/missing")
        self.assertEqual(response.status, 404)


if __name__ == "__main__":
    unittest.main()
