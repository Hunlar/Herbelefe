"""Archive-native film catalogue using the titles written in Telegram captions."""

import re

from anony import config, film_archive


def _caption_title(value):
    """Use the first meaningful caption line as the human-readable film title."""
    value = (value or "").strip()
    if not value:
        return ""
    lines = [line.strip() for line in value.splitlines() if line.strip()]
    title = lines[0] if lines else value
    title = re.sub(r"https?://\\S+", " ", title)
    title = re.sub(r"@[A-Za-z0-9_]+", " ", title)
    return re.sub(r"\\s+", " ", title).strip(" -|")[:300]


def display_title(record):
    """Prefer the film name in the Telegram caption over auto-generated filenames."""
    caption = _caption_title(record.get("caption"))
    if caption:
        return caption
    title = (record.get("title") or "").strip()
    if title and title.lower() not in {"video", "file", "document", "başlıksız video"}:
        return title[:300]
    filename = (record.get("file_name") or "").strip()
    if filename:
        from pathlib import Path
        stem = Path(filename).stem.strip()
        if stem and stem.lower() not in {"video", "file", "document"}:
            return stem[:300]
    return "İsimsiz video"


class FilmCatalog:
    async def page(self, page=0, page_size=8):
        """Return a stable page of every indexed archive video, newest first."""
        if not config.FILM_CHANNEL_ID:
            return [], False, 0
        page = max(0, int(page))
        offset = page * page_size
        query = {"channel_id": config.FILM_CHANNEL_ID}
        total = await film_archive.collection.count_documents(query)
        cursor = film_archive.collection.find(query).sort("message_id", -1).skip(offset).limit(page_size)
        records = [record async for record in cursor]
        for record in records:
            record["_display_title"] = display_title(record)
        return records, (offset + len(records)) < total, total


film_catalog = FilmCatalog()
