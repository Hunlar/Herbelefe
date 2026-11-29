"""Browsable film catalogue backed only by the private Telegram archive.

Each archive entry is classified lazily through TMDB and cached in MongoDB.
The actual video always comes from FILM_CHANNEL_ID, never from TMDB.
"""
import asyncio
import difflib

from anony import config, film_archive


def _date_year(item):
    value = item.get("release_date") or ""
    return int(value[:4]) if value[:4].isdigit() else None


def _record_year(record):
    return record.get("year")


class FilmCatalog:
    def __init__(self):
        self._semaphore = asyncio.Semaphore(4)

    async def _classify(self, record):
        if record.get("catalog_category"):
            return record
        async with self._semaphore:
            title = record.get("title") or record.get("file_name") or ""
            data = await film_archive.tmdb("/search/movie", {
                "query": title, "page": 1, "include_adult": "false"
            })
            results = (data or {}).get("results", [])
            if not results:
                await film_archive.collection.update_one(
                    {"_id": record["_id"]},
                    {"$set": {"catalog_category": "unclassified"}}
                )
                return None
            from anony.core.film_archive import normalize_title
            source_norm = normalize_title(title)
            best = max(
                results[:5],
                key=lambda item: difflib.SequenceMatcher(
                    None, source_norm, normalize_title(item.get("title", ""))
                ).ratio(),
            )
            score = difflib.SequenceMatcher(
                None, source_norm, normalize_title(best.get("title", ""))
            ).ratio()
            source_year = _record_year(record)
            tmdb_year = _date_year(best)
            if score < 0.48 or (source_year and tmdb_year and abs(source_year - tmdb_year) > 1):
                await film_archive.collection.update_one(
                    {"_id": record["_id"]},
                    {"$set": {"catalog_category": "unclassified"}}
                )
                return None
            details = await film_archive.tmdb(f"/movie/{best['id']}")
            if not details:
                return None
            countries = {
                country.get("iso_3166_1")
                for country in details.get("production_countries", [])
            }
            category = "tr" if "TR" in countries or details.get("original_language") == "tr" else "foreign"
            update = {
                "catalog_category": category,
                "tmdb_id": int(best["id"]),
                "tmdb_title": best.get("title") or title,
                "tmdb_year": tmdb_year,
                "tmdb_poster": details.get("poster_path"),
                "tmdb_overview": details.get("overview") or "",
                "tmdb_original_language": details.get("original_language"),
                "tmdb_countries": list(countries),
            }
            await film_archive.collection.update_one(
                {"_id": record["_id"]}, {"$set": update}
            )
            record.update(update)
            return record

    async def page(self, category, page=0, page_size=8):
        """Classify one archive slice and return matching entries plus next cursor."""
        if category not in ("tr", "foreign"):
            raise ValueError("Unknown film category")
        if not config.FILM_CHANNEL_ID:
            return [], False
        chunk_size = page_size
        offset = max(0, int(page)) * chunk_size
        cursor = film_archive.collection.find(
            {"channel_id": config.FILM_CHANNEL_ID}
        ).sort("message_id", -1).skip(offset).limit(chunk_size)
        records = [record async for record in cursor]
        if not records:
            return [], False
        classified = await asyncio.gather(*(self._classify(record) for record in records))
        matches = [record for record in classified if record and record.get("catalog_category") == category]
        has_more = len(records) == chunk_size
        return matches[:page_size], has_more


film_catalog = FilmCatalog()
