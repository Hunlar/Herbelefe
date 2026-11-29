"""Telegram archive + TMDB matching service.

SESSION1 is exclusively the original bot's assistant. SESSION2 is exclusively
the clone assistants' shared account. The private archive channel ID and message
IDs are internal and are never rendered as public links.
"""
import asyncio
import difflib
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
from pyrogram import filters
from pyrogram.handlers import MessageHandler
from gridfs.asynchronous import AsyncGridFSBucket

from anony import config, db, logger, userbot

TMDB_API = "https://api.themoviedb.org/3"
TMDB_IMAGE = "https://image.tmdb.org/t/p/w500"
VIDEO_EXTENSIONS = {".mp4", ".m4v", ".mkv", ".mov", ".webm", ".avi"}


def normalize_title(value):
    value = (value or "").lower().replace("ı", "i").replace("ş", "s").replace("ğ", "g")
    value = value.replace("ü", "u").replace("ö", "o").replace("ç", "c")
    value = re.sub(r"\b(19|20)\d{2}\b", " ", value)
    value = re.sub(r"\b(720p|750p|1080p|2160p|4k|bluray|web[- ]?dl|hdrip|x264|x265)\b", " ", value)
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def extract_year(value):
    match = re.search(r"\b((?:19|20)\d{2})\b", value or "")
    return int(match.group(1)) if match else None


def _media_details(message):
    media = message.video or message.document
    if not media:
        return None
    mime_type = getattr(media, "mime_type", None) or ""
    name = getattr(media, "file_name", None) or ""
    if message.document and not (mime_type.startswith("video/") or Path(name).suffix.lower() in VIDEO_EXTENSIONS):
        return None
    return {
        "file_unique_id": getattr(media, "file_unique_id", None),
        "file_size": getattr(media, "file_size", 0) or 0,
        "mime_type": mime_type or "video/mp4",
        "file_name": name,
        "duration": getattr(media, "duration", None),
        "width": getattr(media, "width", None),
        "height": getattr(media, "height", None),
    }


def _clean_title(message, media):
    raw = (message.caption or "").strip() or (media.get("file_name") or "").strip()
    raw = re.sub(r"https?://\S+", " ", raw)
    raw = re.sub(r"@[A-Za-z0-9_]+", " ", raw)
    raw = re.sub(r"\s+", " ", raw).strip()
    return raw[:300] or "Başlıksız video"


class FilmArchive:
    def __init__(self):
        self.collection = db.db.film_archive
        self.cache_bucket = AsyncGridFSBucket(db.db, bucket_name="film_media_cache")
        # Query GridFS metadata directly; an empty cache is a normal cache miss.
        self.cache_files = db.db["film_media_cache.files"]
        self.mappings = db.db.film_mappings
        self._scan_lock = asyncio.Lock()
        # Pyrogram writes to <target>.temp before renaming. A shared lock prevents
        # SESSION1 and SESSION2 (or two clone callbacks) colliding on that path.
        self._download_locks = {}
        self._download_locks_guard = asyncio.Lock()
        self._started = False

    async def _download_lock(self, message_id):
        async with self._download_locks_guard:
            lock = self._download_locks.get(int(message_id))
            if lock is None:
                lock = asyncio.Lock()
                self._download_locks[int(message_id)] = lock
            return lock

    async def tmdb(self, path, params=None):
        if not config.TMDB_API_KEY:
            return None
        query = dict(params or {})
        query.update({"api_key": config.TMDB_API_KEY, "language": "tr-TR"})
        timeout = aiohttp.ClientTimeout(total=20)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(f"{TMDB_API}{path}", params=query) as response:
                if response.status != 200:
                    logger.warning("TMDB request failed with HTTP %s.", response.status)
                    return None
                return await response.json()

    async def start(self):
        if self._started or not config.FILM_CHANNEL_ID:
            if not config.FILM_CHANNEL_ID:
                logger.warning("Film archive is disabled: FILM_CHANNEL_ID is empty.")
            return
        if not config.SESSION1 or not userbot.one:
            logger.warning("Film archive disabled: SESSION1 is not configured.")
            return
        await self.collection.create_index([("channel_id", 1), ("message_id", 1)], unique=True)
        await self.collection.create_index("title_norm")
        await self.collection.create_index("file_unique_id")
        await self.mappings.create_index([("media_type", 1), ("tmdb_id", 1)], unique=True)
        userbot.one.add_handler(
            MessageHandler(self.on_new_message, filters.chat(config.FILM_CHANNEL_ID)),
            group=41,
        )
        try:
            await userbot.one.get_chat(config.FILM_CHANNEL_ID)
            logger.info("Private film archive access verified for SESSION1.")
        except Exception as exc:
            logger.error("SESSION1 cannot access configured film archive (%s).", type(exc).__name__)
            return
        if config.SESSION2 and userbot.two:
            try:
                await userbot.two.get_chat(config.FILM_CHANNEL_ID)
                logger.info("Private film archive access verified for SESSION2.")
            except Exception as exc:
                logger.error("SESSION2 cannot access configured film archive (%s).", type(exc).__name__)
        self._started = True
        if await self.stats() == 0:
            asyncio.create_task(self._initial_scan())

    async def _initial_scan(self):
        try:
            scanned, indexed = await self.scan_history()
            logger.info("Initial film archive scan complete: %s messages, %s videos indexed.", scanned, indexed)
        except Exception:
            logger.exception("Initial film archive scan failed.")

    async def index_message(self, message):
        if not message or not message.chat or message.chat.id != config.FILM_CHANNEL_ID:
            return False
        media = _media_details(message)
        if not media:
            return False
        title = _clean_title(message, media)
        record = {
            "channel_id": message.chat.id,
            "message_id": message.id,
            "file_unique_id": media["file_unique_id"],
            "file_size": media["file_size"],
            "mime_type": media["mime_type"],
            "file_name": media["file_name"],
            "duration": media["duration"],
            "width": media["width"],
            "height": media["height"],
            "title": title,
            "title_norm": normalize_title(title),
            "year": extract_year(title),
            "caption": (message.caption or "")[:1000],
            "date": message.date,
            "indexed_at": datetime.now(timezone.utc),
        }
        await self.collection.update_one(
            {"channel_id": message.chat.id, "message_id": message.id},
            {"$set": record},
            upsert=True,
        )
        return True

    async def on_new_message(self, client, message):
        try:
            await self.index_message(message)
        except Exception:
            logger.exception("Could not index new film archive message %s.", message.id)

    async def scan_history(self):
        if not self._started:
            raise RuntimeError("Arşiv erişimi hazır değil. FILM_CHANNEL_ID ve SESSION1 ayarlarını kontrol et.")
        async with self._scan_lock:
            scanned = indexed = 0
            async for message in userbot.one.get_chat_history(config.FILM_CHANNEL_ID):
                scanned += 1
                if await self.index_message(message):
                    indexed += 1
                if scanned % 100 == 0:
                    logger.info("Film archive scan progress: %s messages checked.", scanned)
            return scanned, indexed

    async def stats(self):
        return await self.collection.count_documents({"channel_id": config.FILM_CHANNEL_ID})

    async def find_matches(self, title, year=None, limit=5):
        norm = normalize_title(title)
        if not norm:
            return []
        exact = [doc async for doc in self.collection.find({"title_norm": norm}).limit(30)]
        if year:
            exact_year = [doc for doc in exact if doc.get("year") == year]
            unknown_year = [doc for doc in exact if not doc.get("year")]
            exact = exact_year or unknown_year
        if exact:
            return exact[:limit]
        # Small private catalogue: fuzzy suggestions are manual only, never auto-played.
        candidates = []
        async for doc in self.collection.find({"channel_id": config.FILM_CHANNEL_ID}).limit(3000):
            candidate = doc.get("title_norm") or ""
            score = difflib.SequenceMatcher(None, norm, candidate).ratio()
            if score >= 0.68 and (not year or not doc.get("year") or doc.get("year") == year):
                doc["_match_score"] = score
                candidates.append(doc)
        candidates.sort(key=lambda row: row.get("_match_score", 0), reverse=True)
        return candidates[:limit]

    async def save_mapping(self, media_type, tmdb_id, record, title, year):
        await self.mappings.update_one(
            {"media_type": media_type, "tmdb_id": int(tmdb_id)},
            {"$set": {
                "media_type": media_type, "tmdb_id": int(tmdb_id),
                "channel_id": record["channel_id"], "message_id": record["message_id"],
                "title": title, "year": year, "updated_at": datetime.now(timezone.utc),
            }},
            upsert=True,
        )

    async def get_mapping(self, media_type, tmdb_id):
        return await self.mappings.find_one({"media_type": media_type, "tmdb_id": int(tmdb_id)})

    async def download(self, message_id, session_role="one"):
        client = userbot.one if session_role == "one" else userbot.two
        if not client:
            raise RuntimeError("İlgili asistan oturumu yapılandırılmamış.")
        record = await self.collection.find_one({
            "channel_id": config.FILM_CHANNEL_ID, "message_id": int(message_id)
        })
        if not record:
            raise RuntimeError("Video arşiv kaydı bulunamadı. Önce /filmscan çalıştır.")
        size = int(record.get("file_size") or 0)
        ext = Path(record.get("file_name") or "").suffix.lower()
        if ext not in VIDEO_EXTENSIONS:
            ext = ".mp4"
        folder = Path("downloads")
        folder.mkdir(parents=True, exist_ok=True)
        target = (folder / f"film_{record['message_id']}_{record.get('file_unique_id') or 'media'}{ext}").resolve()
        lock = await self._download_lock(message_id)
        cache_key = f"telegram:{config.FILM_CHANNEL_ID}:{int(message_id)}"
        async with lock:
            if target.exists() and target.stat().st_size > 0:
                return str(target), record
            # MongoDB GridFS is the durable shared cache; local Heroku files are disposable.
            # Query the files collection directly: an empty cache is a normal miss.
            cached = await self.cache_files.find_one({"filename": cache_key})
            if cached:
                try:
                    expected_size = int(cached.get("length") or size or 0)
                    free_bytes = shutil.disk_usage(folder).free
                    if expected_size and free_bytes < expected_size + 128 * 1024 * 1024:
                        raise RuntimeError(
                            f"Önbellekteki video için disk alanı yetersiz. "
                            f"Gerekli yaklaşık {expected_size // (1024 * 1024)} MB."
                        )
                    grid_out = await self.cache_bucket.open_download_stream(cached["_id"])
                    written = 0
                    try:
                        with target.open("wb") as output:
                            while True:
                                chunk = await grid_out.readchunk()
                                if not chunk:
                                    break
                                output.write(chunk)
                                written += len(chunk)
                    finally:
                        await grid_out.close()
                    if target.exists() and target.stat().st_size > 0 and (
                        not expected_size or written == expected_size
                    ):
                        await self.collection.update_one(
                            {"channel_id": config.FILM_CHANNEL_ID, "message_id": int(message_id)},
                            {"$set": {"cache_backend": "mongodb_gridfs", "cache_file_id": cached["_id"]}},
                        )
                        return str(target), record
                    logger.warning("GridFS cache entry for film %s was incomplete; falling back to Telegram.", message_id)
                except RuntimeError:
                    raise
                except Exception:
                    logger.exception("GridFS cache read failed for film %s; falling back to Telegram.", message_id)
                finally:
                    expected_size = int(cached.get("length") or size or 0)
                    if target.exists() and (
                        not target.stat().st_size or
                        (expected_size and target.stat().st_size != expected_size)
                    ):
                        target.unlink(missing_ok=True)
            # Cache miss: apply the configured cap only to a fresh Telegram download.
            if size and size > config.DOWNLOAD_LIMIT_BYTES:
                raise RuntimeError(
                    f"Video {size / (1024 * 1024):.0f} MB; indirme sınırı "
                    f"{config.DOWNLOAD_LIMIT_MB} MB. Heroku disk sınırları nedeniyle "
                    "DOWNLOAD_LIMIT_MB değerini gelişigüzel yükseltmeyin."
                )
            free_bytes = shutil.disk_usage(folder).free
            if size and free_bytes < size + 128 * 1024 * 1024:
                raise RuntimeError(
                    f"Heroku geçici diskinde yeterli alan yok. Video yaklaşık "
                    f"{size // (1024 * 1024)} MB; kullanılabilir alan "
                    f"{free_bytes // (1024 * 1024)} MB."
                )
            # Remove only a stale partial file while holding the per-message lock.
            temp = Path(str(target) + ".temp")
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not remove stale film download temp file: %s", temp)
            source = await client.get_messages(config.FILM_CHANNEL_ID, int(message_id))
            if not source or not (source.video or source.document):
                raise RuntimeError("Asistan arşiv videosuna erişemedi.")
            try:
                result = await source.download(file_name=str(target))
                path = Path(result or target)
                if not path.exists() or path.stat().st_size == 0:
                    raise RuntimeError("Video indirildi görünmesine rağmen dosya bulunamadı.")
                # Persist the first successful download so SESSION1/SESSION2 and
                # future Heroku restarts reuse the same GridFS object.
                try:
                    # Keep one canonical GridFS entry per Telegram message.
                    old_entries = [
                        entry async for entry in self.cache_files.find({"filename": cache_key}).limit(100)
                    ]
                    for old_entry in old_entries:
                        await self.cache_bucket.delete(old_entry["_id"])
                    upload = self.cache_bucket.open_upload_stream(
                        cache_key,
                        metadata={
                            "channel_id": int(config.FILM_CHANNEL_ID),
                            "message_id": int(message_id),
                            "file_size": path.stat().st_size,
                        },
                    )
                    with path.open("rb") as source_file:
                        while True:
                            chunk = source_file.read(1024 * 1024)
                            if not chunk:
                                break
                            await upload.write(chunk)
                    await upload.close()
                    await self.collection.update_one(
                        {"channel_id": config.FILM_CHANNEL_ID, "message_id": int(message_id)},
                        {"$set": {"cache_backend": "mongodb_gridfs", "cache_file_id": upload._id}},
                    )
                except Exception:
                    logger.exception("Could not persist film %s in MongoDB GridFS; local playback can continue.", message_id)
                return str(path), record
            except Exception:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass
                raise


film_archive = FilmArchive()
