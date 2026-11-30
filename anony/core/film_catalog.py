"""Archive-native catalogue grouping for films, franchises and TV seasons."""
import re
from collections import defaultdict

from anony import config, film_archive


_EPISODE_PATTERNS = (
    # International naming: Series S01E02 / Series Season 1 Episode 2.
    re.compile(r"(?i)^(?P<name>.+?)\\s*(?:s|season\\s*)(?P<season>\\d{1,2})\\s*[-_. ]*e(?:p(?:isode)?)?\\s*(?P<episode>\\d{1,3})\\b"),
    # Turkish naming: Series 1. Sezon 2. Bölüm.
    re.compile(r"(?i)^(?P<name>.+?)\\s*(?P<season>\\d{1,2})\\s*\\.?\\s*sezon\\s*(?P<episode>\\d{1,3})\\s*\\.?\\s*b[oö]l[uü]m"),
    # Compact naming: Series 1x02.
    re.compile(r"(?i)^(?P<name>.+?)\\s*(?P<season>\\d{1,2})\\s*x\\s*(?P<episode>\\d{1,3})\\b"),
    # Turkish shorthand: Series 1. Bölüm (season defaults to 1).
    re.compile(r"(?i)^(?P<name>.+?)\\s*[-_. ]+(?P<episode>\\d{1,3})\\s*\\.?\\s*b[oö]l[uü]m\\b"),
    # Episode/ep shorthand: Series Episode 2 / Series Bölüm 2.
    re.compile(r"(?i)^(?P<name>.+?)\\s+(?:episode|ep|b[oö]l[uü]m)\\s*[-_. ]*(?P<episode>\\d{1,3})\\b"),
)
_QUALITY = re.compile(r"(?i)\b(480p|720p|750p|1080p|1440p|2160p|4k|bluray|web[- ]?dl|hdrip|x264|x265)\b")
_SEQUEL_SUFFIXES = (
    re.compile(r"(?i)^(?P<base>.+?)\s*[:：-]?\s*(?:part|chapter|volume|vol\.?|film)\s*[0-9ivxlcdm]+$"),
    re.compile(r"(?i)^(?P<base>.+?)\s+(?P<number>[1-9]|[1-9][0-9]|ii|iii|iv|v|vi|vii|viii|ix|x)$"),
)


def normalize(value):
    value = (value or "").lower().replace("ı", "i").replace("ş", "s").replace("ğ", "g")
    value = value.replace("ü", "u").replace("ö", "o").replace("ç", "c")
    value = re.sub(r"\b(19|20)\d{2}\b", " ", value)
    value = _QUALITY.sub(" ", value)
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def classify_title(value):
    title = re.sub(r"\s+", " ", (value or "").strip())
    for pattern in _EPISODE_PATTERNS:
        match = pattern.search(title)
        if match:
            name = match.group("name").strip(" .-_")
            return {
                "media_type": "series",
                "series_title": name or title,
                "series_key": normalize(name or title),
                "season": int(match.groupdict().get("season") or 1),
                "episode": int(match.group("episode")),
            }
    return {"media_type": "movie", "series_title": None, "series_key": None,
            "season": None, "episode": None}


def _caption_title(value):
    value = (value or "").strip()
    if not value:
        return ""
    lines = [line.strip() for line in value.splitlines() if line.strip()]
    title = lines[0] if lines else value
    title = re.sub(r"https?://\S+", " ", title)
    title = re.sub(r"@[A-Za-z0-9_]+", " ", title)
    return re.sub(r"\s+", " ", title).strip(" -|")[:300]


def display_title(record):
    """Return a human title; never expose opaque numeric Telegram filenames."""
    from pathlib import Path

    candidates = [
        _caption_title(record.get("caption")),
        (record.get("title") or "").strip(),
        Path(record.get("file_name") or "").stem.strip(),
    ]
    generic = {"", "video", "file", "document", "başlıksız video"}
    for candidate in candidates:
        candidate = re.sub(r"\\s+", " ", candidate).strip(" .-_")
        if not candidate or candidate.lower() in generic:
            continue
        # A numeric/generated filename is an archive identifier, not a title.
        if re.fullmatch(r"(?:\\d+|_?mp4_?\\d+(?:_\\(\\d+\\))?)", candidate, re.I):
            continue
        return candidate[:300]
    return "İsimsiz video"


def _franchise_base(title):
    clean = re.sub(r"\(.*?\)", " ", title or "")
    clean = re.sub(r"\b(19|20)\d{2}\b", " ", clean)
    clean = _QUALITY.sub(" ", clean).strip(" -_:")
    for pattern in _SEQUEL_SUFFIXES:
        match = pattern.match(clean)
        if match:
            base = match.group("base").strip(" -_:")
            if len(normalize(base).split()) >= 2:
                return base
    return None


def _key(value):
    return normalize(value).replace(" ", "-")[:42]


class FilmCatalog:
    async def _records(self):
        if not config.FILM_CHANNEL_ID:
            return []
        records = [doc async for doc in film_archive.collection.find(
            {"channel_id": config.FILM_CHANNEL_ID}
        ).sort("message_id", -1).limit(5000)]
        changed = []
        for record in records:
            title = display_title(record)
            if record.get("media_type") not in ("movie", "series"):
                parsed = classify_title(title)
                if parsed["media_type"] != "series":
                    filename_title = re.sub(r"[_]+", " ", Path(record.get("file_name") or "").stem)
                    filename_parsed = classify_title(filename_title)
                    if filename_parsed["media_type"] == "series":
                        parsed = filename_parsed
                record.update(parsed)
                changed.append((record["_id"], parsed))
            elif record.get("media_type") == "series" and not record.get("series_key"):
                parsed = classify_title(title)
                record.update(parsed)
                changed.append((record["_id"], parsed))
            record["_display_title"] = title
        for record_id, parsed in changed:
            await film_archive.collection.update_one({"_id": record_id}, {"$set": parsed})
        return records

    def _movie_groups(self, records):
        groups = {}
        for record in records:
            if record.get("media_type") == "series":
                continue
            title = record["_display_title"]
            base = _franchise_base(title)
            year = record.get("year")
            # Group only alternate files of the exact same title/year.
            identity = (normalize(title), year)
            group = groups.setdefault(identity, {
                "kind": "movie", "key": _key(title + (f"-{year}" if year else "")),
                "title": title, "records": [], "franchise_base": base,
                "latest_id": 0,
            })
            group["records"].append(record)
            group["latest_id"] = max(group["latest_id"], int(record.get("message_id") or 0))
        return list(groups.values())

    def _franchise_groups(self, movie_groups):
        franchises = defaultdict(list)
        for group in movie_groups:
            base = group.get("franchise_base")
            if base:
                franchises[normalize(base)].append(group)
        # Include the first instalment when its title is exactly the franchise base.
        for base_key in list(franchises):
            for group in movie_groups:
                if normalize(group["title"]) == base_key and group not in franchises[base_key]:
                    franchises[base_key].append(group)
        result = []
        for base_key, films in franchises.items():
            if len(films) < 2:
                continue
            key = _key(base_key)
            title = next((group.get("franchise_base") for group in films if group.get("franchise_base")), films[0]["title"])
            records = [record for film in films for record in film["records"]]
            result.append({
                "kind": "franchise", "key": key, "title": title,
                "films": sorted(films, key=lambda item: (item["latest_id"], item["title"])),
                "count": len(films), "records": records,
                "latest_id": max((film["latest_id"] for film in films), default=0),
            })
        return sorted(result, key=lambda item: item["latest_id"], reverse=True)

    def _series_groups(self, records):
        groups = {}
        for record in records:
            if record.get("media_type") != "series":
                continue
            title = record.get("series_title") or record["_display_title"]
            key = record.get("series_key") or normalize(title)
            group = groups.setdefault(key, {
                "kind": "series", "key": _key(key), "title": title,
                "records": [], "latest_id": 0,
            })
            group["records"].append(record)
            group["latest_id"] = max(group["latest_id"], int(record.get("message_id") or 0))
        return sorted(groups.values(), key=lambda item: item["latest_id"], reverse=True)

    async def page(self, category="movie", page=0, page_size=8):
        page = max(0, int(page))
        records = await self._records()
        movies = self._movie_groups(records)
        franchises = self._franchise_groups(movies)
        series = self._series_groups(records)
        if category == "movie":
            franchise_movie_keys = {
                film["key"] for franchise in franchises for film in franchise["films"]
            }
            selected = [item for item in movies if item["key"] not in franchise_movie_keys]
            selected.sort(key=lambda item: item["latest_id"], reverse=True)
        elif category == "series":
            selected = series
        elif category == "franchise":
            selected = franchises
        elif category == "latest":
            franchise_movie_keys = {
                film["key"] for franchise in franchises for film in franchise["films"]
            }
            selected = [item for item in movies if item["key"] not in franchise_movie_keys]
            selected.extend(franchises)
            selected.extend(series)
            selected.sort(key=lambda item: item["latest_id"], reverse=True)
        else:
            selected = []
        total = len(selected)
        offset = page * page_size
        return selected[offset:offset + page_size], offset + page_size < total, total

    async def group(self, category, key):
        records = await self._records()
        if category == "series":
            groups = self._series_groups(records)
            return next((item for item in groups if item["key"] == key), None)
        movies = self._movie_groups(records)
        if category == "franchise":
            groups = self._franchise_groups(movies)
            return next((item for item in groups if item["key"] == key), None)
        if category == "movie":
            return next((item for item in movies if item["key"] == key), None)
        return None

    async def seasons(self, key):
        group = await self.group("series", key)
        if not group:
            return None, []
        seasons = defaultdict(list)
        for record in group["records"]:
            seasons[int(record.get("season") or 0)].append(record)
        return group, sorted(seasons.items(), key=lambda item: item[0])

    async def episodes(self, key, season, page=0, page_size=8):
        group = await self.group("series", key)
        if not group:
            return None, [], False, 0
        selected = sorted(
            [record for record in group["records"] if int(record.get("season") or 0) == int(season)],
            key=lambda record: (int(record.get("episode") or 0), int(record.get("message_id") or 0)),
        )
        total = len(selected)
        offset = max(0, int(page)) * page_size
        return group, selected[offset:offset + page_size], offset + page_size < total, total

    async def versions(self, key):
        group = await self.group("movie", key)
        return sorted((group or {}).get("records", []),
                      key=lambda record: (int(record.get("height") or 0), int(record.get("message_id") or 0)),
                      reverse=True)


film_catalog = FilmCatalog()
