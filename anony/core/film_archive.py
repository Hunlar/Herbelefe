"""Private Telegram film archive indexing.

The archive is read with SESSION1 (the original assistant account). SESSION2
remains reserved for clone playback and is never substituted for SESSION1.
Only metadata and Telegram message identifiers are stored in MongoDB; private
channel links are never generated or shown to users.
"""
import asyncio
import re
from datetime import datetime, timezone

from pyrogram import filters
from pyrogram.handlers import MessageHandler
from pyrogram.enums import MessageMediaType

from anony import config, db, logger, userbot


def _media_details(message):
    media = message.video or message.document
    if not media:
        return None
    mime_type = getattr(media, "mime_type", None) or ""
    if message.document and not mime_type.startswith("video/"):
        return None
    return {
        "file_id": getattr(media, "file_id", None),
        "file_unique_id": getattr(media, "file_unique_id", None),
        "file_size": getattr(media, "file_size", 0) or 0,
        "mime_type": mime_type or ("video/mp4" if message.video else None),
        "file_name": getattr(media, "file_name", None),
        "duration": getattr(media, "duration", None),
        "width": getattr(media, "width", None),
        "height": getattr(media, "height", None),
    }


def _clean_title(message, media):
    text = (message.caption or "").strip()
    if not text:
        text = media.get("file_name") or ""
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"@[A-Za-z0-9_]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:300] or "Başlıksız video"


class FilmArchive:
    def __init__(self):
        self.collection = db.db.film_archive
        self._scan_lock = asyncio.Lock()
        self._started = False

    async def start(self):
        if self._started or not config.FILM_CHANNEL_ID:
            return
        if not config.SESSION1 or not userbot.one:
            logger.warning("Film archive disabled: SESSION1 is not configured.")
            return
        await self.collection.create_index(
            [("channel_id", 1), ("message_id", 1)], unique=True
        )
        await self.collection.create_index("file_unique_id")
        # One canonical indexer prevents duplicate updates and API traffic.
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

    async def index_message(self, message):
        if not message or message.chat.id != config.FILM_CHANNEL_ID:
            return False
        media = _media_details(message)
        if not media:
            return False
        record = {
            "channel_id": message.chat.id,
            "message_id": message.id,
            "file_unique_id": media["file_unique_id"],
            "file_id": media["file_id"],
            "file_size": media["file_size"],
            "mime_type": media["mime_type"],
            "file_name": media["file_name"],
            "duration": media["duration"],
            "width": media["width"],
            "height": media["height"],
            "title": _clean_title(message, media),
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
            raise RuntimeError("Film archive access is not ready; check FILM_CHANNEL_ID and SESSION1.")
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
        return await self.collection.count_documents({})


film_archive = FilmArchive()
