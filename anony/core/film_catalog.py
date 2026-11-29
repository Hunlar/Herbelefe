"""Archive-native film/series classifier and catalogue."""
import re
from anony import config, film_archive

_EPISODE_PATTERNS = (
    re.compile(r"(?i)^(?P<name>.+?)\s*(?:s|season\s*)(?P<season>\d{1,2})\s*[-_. ]*e(?:p(?:isode)?)?\s*(?P<episode>\d{1,3})\b"),
    re.compile(r"(?i)^(?P<name>.+?)\s*(?P<season>\d{1,2})\s*\.??\s*sezon\s*(?P<episode>\d{1,3})\s*\.??\s*b[oö]l[uü]m"),
    re.compile(r"(?i)^(?P<name>.+?)\s*(?P<season>\d{1,2})\s*x\s*(?P<episode>\d{1,3})\b"),
)

def classify_title(value):
    title = re.sub(r"\s+", " ", (value or "").strip())
    for pattern in _EPISODE_PATTERNS:
        match = pattern.search(title)
        if match:
            name = match.group("name").strip(" .-_")
            return {
                "media_type": "series",
                "series_title": name or title,
                "season": int(match.group("season")),
                "episode": int(match.group("episode")),
            }
    return {"media_type": "movie", "series_title": None, "season": None, "episode": None}

def _caption_title(value):
    value = (value or "").strip()
    if not value:
        return ""
    lines = [line.strip() for line in value.splitlines() if line.strip()]
    title = lines[0] if lines else value
    title = re.sub(r"https?://\\S+", " ", title)
    title = re.sub(r"@[A-Za-z0-9_]+", " ", title)
    return re.sub(r"\\s+", " ", title).strip(" -|")[:300]

def display_title(record):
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
    async def page(self, media_type="movie", page=0, page_size=8):
        if not config.FILM_CHANNEL_ID:
            return [], False, 0
        page = max(0, int(page))
        query = {"channel_id": config.FILM_CHANNEL_ID}
        total_all = await film_archive.collection.count_documents(query)
        records = [doc async for doc in film_archive.collection.find(query).sort("message_id", -1).limit(5000)]
        selected = []
        for record in records:
            title = display_title(record)
            category = record.get("media_type")
            if category not in ("movie", "series"):
                parsed = classify_title(title)
                category = parsed["media_type"]
                record.update(parsed)
                await film_archive.collection.update_one(
                    {"_id": record["_id"]}, {"$set": parsed}
                )
            if category == media_type:
                record["_display_title"] = title
                selected.append(record)
        total = len(selected)
        offset = page * page_size
        return selected[offset:offset + page_size], offset + page_size < total, total

film_catalog = FilmCatalog()
