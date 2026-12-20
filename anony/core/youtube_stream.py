"""Progressive local HTTP streams for growing YouTube audio/video files.

The downloader writes to disk (never RAM). The HTTP endpoint waits for new
bytes and only closes after yt-dlp has completed.
"""
import asyncio
import logging
import secrets
import threading
from pathlib import Path

from aiohttp import web
logger = logging.getLogger(__name__)

CHUNK_SIZE = 256 * 1024
START_BUFFER = 2 * 1024 * 1024
MAX_WAIT_SECONDS = 45
POLL_INTERVAL = 0.05


class _QuietLogger:
    def debug(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


class YouTubeStreamManager:
    def __init__(self):
        self.entries = {}
        self.runner = None
        self.base_url = None
        self.lock = asyncio.Lock()

    async def _ensure_server(self):
        if self.runner:
            return
        async with self.lock:
            if self.runner:
                return
            app = web.Application(client_max_size=1024)
            app.router.add_get("/yt/{token}", self._handle)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            sockets = getattr(site._server, "sockets", None) or []
            if not sockets:
                await runner.cleanup()
                raise RuntimeError("YouTube yerel akış sunucusu başlatılamadı.")
            self.runner = runner
            self.base_url = f"http://127.0.0.1:{sockets[0].getsockname()[1]}"

    async def start(
        self,
        downloader,
        video_id,
        output_path,
        content_type="application/octet-stream",
        start_buffer=None,
    ):
        """Start downloader and return URL once a safe initial buffer exists."""
        required_buffer = max(1, int(start_buffer or START_BUFFER))
        await self._ensure_server()
        token = secrets.token_urlsafe(24)
        cancel = threading.Event()
        entry = {
            "path": Path(output_path), "task": None, "cancel": cancel,
            "error": None, "done": False, "closed": False,
            "content_type": content_type,
        }
        self.entries[token] = entry

        def worker():
            try:
                path = downloader(cancel, on_progress)
                if not path:
                    raise RuntimeError("yt-dlp indirme dosyası oluşturmadı.")
                entry["path"] = Path(path)
            except Exception as exc:
                entry["error"] = exc
                logger.warning("Progressive YouTube download failed (%s): %s", video_id, exc)
            finally:
                if cancel.is_set():
                    try:
                        Path(output_path).unlink(missing_ok=True)
                        current_path = entry.get("path")
                        if current_path:
                            Path(current_path).unlink(missing_ok=True)
                    except OSError:
                        pass
                entry["done"] = True

        def on_progress(data):
            # yt-dlp reports the real output filename while the file is still
            # being written. Publish it immediately so HTTP playback can read
            # the growing file instead of waiting for extract_info() to finish.
            filename = data.get("filename") or data.get("tmpfilename")
            if filename:
                candidate = Path(filename)
                if candidate.suffix == ".part" and data.get("filename"):
                    candidate = Path(data["filename"])
                entry["path"] = candidate

        entry["task"] = asyncio.create_task(asyncio.to_thread(worker))
        deadline = asyncio.get_running_loop().time() + MAX_WAIT_SECONDS
        while asyncio.get_running_loop().time() < deadline:
            if entry["error"]:
                await self.close(f"{self.base_url}/yt/{token}")
                return None
            path = entry["path"]
            if path and path.exists() and path.stat().st_size >= required_buffer:
                return f"{self.base_url}/yt/{token}"
            if entry["done"]:
                if path and path.exists() and path.stat().st_size > 0:
                    return f"{self.base_url}/yt/{token}"
                await self.close(f"{self.base_url}/yt/{token}")
                return None
            await asyncio.sleep(POLL_INTERVAL)
        logger.warning("Progressive YouTube buffer timed out (%s)", video_id)
        await self.close(f"{self.base_url}/yt/{token}")
        return None

    async def _handle(self, request):
        entry = self.entries.get(request.match_info["token"])
        if not entry or entry["closed"]:
            raise web.HTTPNotFound(text="YouTube akışı bulunamadı veya kapatıldı.")
        if request.method == "HEAD":
            return web.Response(status=200, headers={"Content-Type": entry.get("content_type", "application/octet-stream")})
        response = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": entry.get("content_type", "application/octet-stream"),
                "Cache-Control": "no-store",
                "Accept-Ranges": "none",
                "Connection": "close",
            },
        )
        await response.prepare(request)
        cursor = 0
        try:
            while True:
                path = entry["path"]
                available = path.stat().st_size if path and path.exists() else 0
                if available > cursor:
                    with path.open("rb") as source:
                        source.seek(cursor)
                        while cursor < available:
                            chunk = source.read(min(CHUNK_SIZE, available - cursor))
                            if not chunk:
                                break
                            await response.write(chunk)
                            cursor += len(chunk)
                    continue
                if entry["done"]:
                    if entry["error"]:
                        raise RuntimeError("YouTube indirmesi akış sırasında başarısız oldu.")
                    break
                if entry["closed"]:
                    break
                await asyncio.sleep(POLL_INTERVAL)
            await response.write_eof()
        except (ConnectionResetError, asyncio.CancelledError):
            raise
        except Exception:
            logger.exception("Progressive YouTube HTTP stream failed.")
            try:
                await response.write_eof()
            except Exception:
                pass
        return response

    async def close(self, url):
        if not url or "/yt/" not in str(url):
            return
        token = str(url).rsplit("/", 1)[-1]
        entry = self.entries.pop(token, None)
        if not entry:
            return
        entry["closed"] = True
        entry["cancel"].set()
        task = entry.get("task")
        if task and not task.done():
            # The worker checks its thread-safe cancellation event via yt-dlp hooks.
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=3)
            except (asyncio.TimeoutError, Exception):
                pass
        path = entry.get("path")
        if path:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    async def close_all(self):
        for token in list(self.entries):
            await self.close(f"http://127.0.0.1/yt/{token}")
        if self.runner:
            await self.runner.cleanup()
            self.runner = None
            self.base_url = None


youtube_stream = YouTubeStreamManager()
