"""Archive-native film catalogue. Telegram filenames are the source of truth."""

from pathlib import Path

from anony import config, film_archive


def display_title(record):
    """Prefer the archived video filename; fall back to its caption/title."""
    filename = (record.get("file_name") or "").strip()
    if filename:
        stem = Path(filename).stem.strip()
        if stem and stem.lower() not in {"video", "file", "document"}:
            return stem[:300]
    return (record.get("title") or record.get("caption") or "İsimsiz video").strip()[:300]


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
