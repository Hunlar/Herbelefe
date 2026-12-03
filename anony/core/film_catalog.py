"""Archive-native catalogue grouping for films, franchises and TV seasons."""
import difflib
import re
from pathlib import Path
from collections import defaultdict

from anony import config, film_archive


_EPISODE_PATTERNS = (
    # International naming: Series S01E02 / Series Season 1 Episode 2.
    re.compile(r"(?i)^(?P<name>.+?)\s*(?:s|season\s*)(?P<season>\d{1,2})\s*[-_. ]*e(?:p(?:isode)?)?\s*(?P<episode>\d{1,3})\b"),
    # Turkish naming: Series 1. Sezon 2. Bölüm.
    re.compile(r"(?i)^(?P<name>.+?)\s*(?P<season>\d{1,2})\s*\.?\s*sezon\s*(?P<episode>\d{1,3})\s*\.?\s*b[oö]l[uü]m"),
    # Compact naming: Series 1x02.
    re.compile(r"(?i)^(?P<name>.+?)\s*(?P<season>\d{1,2})\s*x\s*(?P<episode>\d{1,3})\b"),
    # Turkish shorthand: Series 1. Bölüm (season defaults to 1).
    re.compile(r"(?i)^(?P<name>.+?)\s*[-_. ]+(?P<episode>\d{1,3})\s*\.?\s*b[oö]l[uü]m\b"),
    # Episode/ep shorthand: Series Episode 2 / Series Bölüm 2.
    re.compile(r"(?i)^(?P<name>.+?)\s+(?:episode|ep|b[oö]l[uü]m)\s*[-_. ]*(?P<episode>\d{1,3})\b"),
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


def _remove_channel_refs(value):
    """Remove public channel handles/URLs from every title source."""
    value = re.sub(r"https?://\S+", " ", value or "")
    value = re.sub(r"(?<![\w])@[A-Za-z0-9_]{3,}", " ", value)
    return re.sub(r"\s+", " ", value).strip(" -|")


def _caption_title(value):
    value = (value or "").strip()
    if not value:
        return ""
    lines = [line.strip() for line in value.splitlines() if line.strip()]
    title = lines[0] if lines else value
    return _remove_channel_refs(title)[:300]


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
        candidate = _remove_channel_refs(candidate)
        candidate = re.sub(r"\s+", " ", candidate).strip(" .-_")
        if candidate.lower().endswith((".mp4", ".mkv", ".m4v", ".mov", ".webm", ".avi")):
            candidate = Path(candidate).stem
        if not candidate or candidate.lower() in generic:
            continue
        # Numeric and auto-generated Telegram names are not human titles.
        if re.fullmatch(r"(?:\d+|_?mp4_?[\d\s()]+)", candidate, re.I):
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

    async def enrich_all(self, concurrency=3):
        """Attach TMDB catalogue metadata to archive records without copying media."""
        if not config.TMDB_API_KEY:
            return 0, 0
        records = [doc async for doc in film_archive.collection.find(
            {"channel_id": config.FILM_CHANNEL_ID, "tmdb_checked": {"$ne": True}}
        ).sort("message_id", 1)]
        semaphore = __import__("asyncio").Semaphore(max(1, int(concurrency)))
        matched = 0

        async def enrich(record):
            nonlocal matched
            title = display_title(record)
            parsed = classify_title(title)
            if parsed["media_type"] != "series":
                filename_title = re.sub(r"[_]+", " ", Path(record.get("file_name") or "").stem)
                filename_parsed = classify_title(filename_title)
                if filename_parsed["media_type"] == "series":
                    parsed = filename_parsed
            if parsed["media_type"] == "series":
                query_title = parsed["series_title"]
                media_type = "tv"
            else:
                query_title = title
                media_type = "movie"
            if not query_title or query_title == "İsimsiz video":
                return
            async with semaphore:
                data = await film_archive.tmdb(
                    f"/search/{media_type}",
                    {"query": query_title, **({"year": record["year"]} if media_type == "movie" and record.get("year") else {})}
                )
                candidates = (data or {}).get("results", [])
                norm = normalize(query_title)
                ranked = []
                for item in candidates:
                    candidate_title = item.get("title") if media_type == "movie" else item.get("name")
                    score = difflib.SequenceMatcher(None, norm, normalize(candidate_title)).ratio()
                    ranked.append((score, item))
                ranked.sort(key=lambda pair: pair[0], reverse=True)
                best = ranked[0][1] if ranked and ranked[0][0] >= 0.72 else None
                update = {"tmdb_checked": True}
                if best:
                    matched += 1
                    update.update({
                        "tmdb_id": int(best["id"]),
                        "tmdb_media_type": media_type,
                        "catalog_title": best.get("title") if media_type == "movie" else best.get("name"),
                        "genre_ids": best.get("genre_ids") or [],
                        "overview": (best.get("overview") or "")[:1200],
                        "poster_path": best.get("poster_path"),
                        "tmdb_match_score": round(ranked[0][0], 3),
                    })
                    if media_type == "tv":
                        update.update({
                            "media_type": "series",
                            "series_title": query_title,
                            "series_key": normalize(query_title),
                            "season": parsed.get("season") or 1,
                            "episode": parsed.get("episode"),
                        })
                await film_archive.collection.update_one(
                    {"_id": record["_id"]}, {"$set": update}
                )
                await __import__("asyncio").sleep(0.15)

        await __import__("asyncio").gather(*(enrich(record) for record in records))
        return len(records), matched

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
            elif record.get("media_type") == "series":
                # Existing series metadata may contain a channel handle from an
                # older index. Clean its public grouping title without touching
                # episode/season numbers or the original archive caption.
                clean_series_title = _remove_channel_refs(record.get("series_title") or "")
                if not clean_series_title:
                    parsed = classify_title(title)
                    if parsed["media_type"] == "series":
                        clean_series_title = parsed["series_title"]
                updates = {}
                if clean_series_title and clean_series_title != record.get("series_title"):
                    updates["series_title"] = clean_series_title
                    record["series_title"] = clean_series_title
                clean_key = normalize(clean_series_title) if clean_series_title else ""
                if clean_key and clean_key != record.get("series_key"):
                    updates["series_key"] = clean_key
                    record["series_key"] = clean_key
                if updates:
                    changed.append((record["_id"], updates))
            record["_display_title"] = title
        for record_id, updates in changed:
            await film_archive.collection.update_one({"_id": record_id}, {"$set": updates})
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
        if category.startswith("movie_genre_"):
            genre_id = int(category.rsplit("_", 1)[1])
            filtered = [record for record in records if record.get("tmdb_media_type") == "movie" and genre_id in (record.get("genre_ids") or [])]
            selected = self._movie_groups(filtered)
            selected.sort(key=lambda item: item["latest_id"], reverse=True)
        elif category.startswith("series_genre_"):
            genre_id = int(category.rsplit("_", 1)[1])
            filtered = [record for record in records if record.get("tmdb_media_type") == "tv" and genre_id in (record.get("genre_ids") or [])]
            selected = self._series_groups(filtered)
        elif category == "movie":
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
