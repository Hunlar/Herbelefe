"""On-demand HTTP byte-range bridge for Telegram archive videos.

Pyrogram fetches at most one 1 MiB chunk at a time. FFmpeg reads this local
HTTP endpoint and may request byte ranges (including MP4 metadata at EOF).
No video is written to disk or accumulated in memory.
"""
import asyncio
import secrets
from urllib.parse import urlsplit

from aiohttp import web, ClientConnectionError

CHUNK_SIZE = 1024 * 1024
PREBUFFER_SECONDS = 30
PREBUFFER_MAX_BYTES = 32 * 1024 * 1024


class FilmStreamManager:
    def __init__(self):
        self._entries = {}
        self._lock = asyncio.Lock()
        self._runner = None
        self._base_url = None

    async def _ensure_server(self):
        if self._runner and self._base_url:
            return
        async with self._lock:
            if self._runner and self._base_url:
                return
            app = web.Application(client_max_size=1024)
            app.router.add_route("*", "/film/{token}", self._handle)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            sockets = getattr(site._server, "sockets", None) or []
            if not sockets:
                await runner.cleanup()
                raise RuntimeError("Yerel film akış sunucusu başlatılamadı.")
            port = sockets[0].getsockname()[1]
            self._runner = runner
            self._base_url = f"http://127.0.0.1:{port}"

    async def open_stream(self, client, message_id, record):
        """Register a Telegram archive message and return its local HTTP URL."""
        await self._ensure_server()
        source = await client.get_messages(record["channel_id"], int(message_id))
        if not source or not (source.video or source.document):
            raise RuntimeError("Telegram arşiv videosu alınamadı.")
        size = int(record.get("file_size") or 0)
        media = source.video or source.document
        size = size or int(getattr(media, "file_size", 0) or 0)
        if size <= 0:
            raise RuntimeError("Video dosya boyutu okunamadı; arşiv kaydını /filmscan ile yenile.")
        token = secrets.token_urlsafe(24)
        async with self._lock:
            self._entries[token] = {
                "client": client,
                "channel_id": int(record["channel_id"]),
                "message_id": int(message_id),
                "size": size,
                "duration": int(record.get("duration") or 0),
                "mime_type": record.get("mime_type") or "video/mp4",
                "buffer": bytearray(),
                "buffer_ready": False,
                "prefetch_lock": asyncio.Lock(),
                "semaphore": asyncio.Semaphore(2),
            }
        return f"{self._base_url}/film/{token}"

    async def renew_stream(self, url):
        """Create a fresh URL for the same archive file, used when seeking.

        PyTgCalls can keep the existing input alive when the path is unchanged.
        A new token forces FFmpeg to open a fresh HTTP input while preserving
        the original stream until the replacement has started successfully.
        """
        if not url or not str(url).startswith("http://127.0.0.1:"):
            raise RuntimeError("Yenilenecek film akışı geçersiz.")
        token = urlsplit(str(url)).path.rsplit("/", 1)[-1]
        entry = self._entries.get(token)
        if not entry:
            raise RuntimeError("Mevcut film akış kaydı bulunamadı.")
        if not self._base_url:
            raise RuntimeError("Film akış sunucusu hazır değil.")

        new_token = secrets.token_urlsafe(24)
        async with self._lock:
            self._entries[new_token] = {
                "client": entry["client"],
                "channel_id": entry["channel_id"],
                "message_id": entry["message_id"],
                "size": entry["size"],
                "duration": entry["duration"],
                "mime_type": entry["mime_type"],
                "buffer": bytearray(),
                "buffer_ready": False,
                "prefetch_lock": asyncio.Lock(),
                "semaphore": asyncio.Semaphore(2),
            }
        return f"{self._base_url}/film/{new_token}"

    async def prebuffer(self, url, seconds=PREBUFFER_SECONDS):
        """Fetch a bounded prefix before playback so the first seconds are ready."""
        if not url or not str(url).startswith("http://127.0.0.1:"):
            return 0
        token = urlsplit(str(url)).path.rsplit("/", 1)[-1]
        entry = self._entries.get(token)
        if not entry:
            raise RuntimeError("Film akış kaydı bulunamadı.")
        async with entry["prefetch_lock"]:
            if entry["buffer_ready"]:
                return len(entry["buffer"])
            duration = entry["duration"]
            if duration <= 0:
                raise RuntimeError("30 saniyelik ön yükleme için video süresi bilinmiyor.")
            target = min(
                entry["size"],
                int(entry["size"] * min(seconds, duration) / duration),
                PREBUFFER_MAX_BYTES,
            )
            target = min(entry["size"], ((target + CHUNK_SIZE - 1) // CHUNK_SIZE) * CHUNK_SIZE)
            target = min(target, PREBUFFER_MAX_BYTES)
            chunks_needed = (target + CHUNK_SIZE - 1) // CHUNK_SIZE
            source = await entry["client"].get_messages(entry["channel_id"], entry["message_id"])
            if not source or not (source.video or source.document):
                raise RuntimeError("Arşiv videosu ön belleğe alınamadı.")
            buffer = bytearray()
            async for chunk in entry["client"].stream_media(source, offset=0, limit=chunks_needed):
                remaining = target - len(buffer)
                if remaining <= 0:
                    break
                buffer.extend(chunk[:remaining])
            if len(buffer) < target:
                raise RuntimeError("Telegram ön yüklemesi eksik tamamlandı.")
            entry["buffer"] = buffer
            entry["buffer_ready"] = True
            return len(buffer)

    @staticmethod
    def _parse_range(value, size):
        if not value:
            return None
        if not value.startswith("bytes=") or "," in value:
            raise ValueError("Unsupported byte range")
        spec = value[6:].strip()
        if "-" not in spec:
            raise ValueError("Invalid byte range")
        first, last = spec.split("-", 1)
        if not first:
            suffix = int(last)
            if suffix <= 0:
                raise ValueError("Invalid suffix range")
            start, end = max(0, size - suffix), size - 1
        else:
            start = int(first)
            end = min(int(last), size - 1) if last else size - 1
        if start < 0 or start >= size or end < start:
            raise ValueError("Unsatisfiable byte range")
        return start, end

    async def _handle(self, request):
        entry = self._entries.get(request.match_info["token"])
        if not entry:
            raise web.HTTPNotFound(text="Film akışı kapalı veya süresi dolmuş.")
        size = entry["size"]
        try:
            byte_range = self._parse_range(request.headers.get("Range"), size)
        except (ValueError, TypeError):
            return web.Response(
                status=416,
                headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"},
            )
        partial = byte_range is not None
        start, end = byte_range if partial else (0, size - 1)
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Type": entry["mime_type"],
            "Content-Length": str(end - start + 1),
            "Cache-Control": "no-store",
        }
        status = 206 if partial else 200
        if partial:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        if request.method == "HEAD":
            return web.Response(status=status, headers=headers)

        response = web.StreamResponse(status=status, headers=headers)
        await response.prepare(request)
        first_chunk = start // CHUNK_SIZE
        last_chunk = end // CHUNK_SIZE
        limit = last_chunk - first_chunk + 1 if partial else 0
        remaining = end - start + 1
        async with entry["semaphore"]:
            try:
                buffered = entry.get("buffer") or b""
                cursor = start
                if cursor < len(buffered):
                    cached_end = min(end + 1, len(buffered))
                    await response.write(buffered[cursor:cached_end])
                    cursor = cached_end
                if cursor <= end:
                    source = await entry["client"].get_messages(
                        entry["channel_id"], entry["message_id"]
                    )
                    if not source or not (source.video or source.document):
                        raise RuntimeError("Arşiv videosu artık erişilebilir değil.")
                    first_chunk = cursor // CHUNK_SIZE
                    last_chunk = end // CHUNK_SIZE
                    limit = last_chunk - first_chunk + 1 if partial else 0
                    remaining = end - cursor + 1
                    index = first_chunk
                    async for chunk in entry["client"].stream_media(
                        source, offset=first_chunk, limit=limit
                    ):
                        chunk_start = index * CHUNK_SIZE
                        left = max(cursor - chunk_start, 0)
                        right = min(end - chunk_start + 1, len(chunk))
                        if right > left:
                            payload = chunk[left:right][:remaining]
                            await response.write(payload)
                            remaining -= len(payload)
                        index += 1
                        if remaining <= 0:
                            break
                    if remaining:
                        raise RuntimeError(f"Telegram akışı {remaining} bayt eksik döndü.")
            except asyncio.CancelledError:
                raise
            except (ConnectionResetError, ClientConnectionError):
                # The player disconnected; release the request without treating
                # a closed HTTP transport as a stream failure.
                return response
            except Exception:
                # Never fabricate bytes after headers have been sent.
                try:
                    await response.write_eof()
                except Exception:
                    pass
                return response
        await response.write_eof()
        return response

    async def close_stream(self, url):
        if not url or not str(url).startswith("http://127.0.0.1:"):
            return
        token = urlsplit(str(url)).path.rsplit("/", 1)[-1]
        async with self._lock:
            self._entries.pop(token, None)

    async def close_all(self):
        async with self._lock:
            self._entries.clear()
            runner, self._runner = self._runner, None
            self._base_url = None
        if runner:
            await runner.cleanup()


film_stream = FilmStreamManager()
