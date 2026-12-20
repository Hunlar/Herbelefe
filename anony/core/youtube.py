# Copyright (c) 2025 AnonymousX1025
# Licensed under the MIT License.

import asyncio
import re
import random
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import aiohttp
import yt_dlp
from py_yt import Playlist, VideosSearch

from anony import config, logger
from anony.helpers import Track, utils


class DummyLogger:
    def debug(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


class YouTube:
    def __init__(self):
        self.base = "https://www.youtube.com/watch?v="
        self.cookies = []
        self.checked = False
        self.cookie_dir = Path(__file__).resolve().parent.parent / "cookies"
        self.download_dir = Path("downloads")
        self.warned = False

    def _youtube_id(self, url: str) -> str | None:
        try:
            parsed = urlparse(url if "://" in url else "https://" + url)
            host = (parsed.hostname or "").lower()
            if host in {"youtu.be", "www.youtu.be"}:
                value = parsed.path.strip("/").split("/")[0]
                return value if re.fullmatch(r"[A-Za-z0-9_-]{11}", value) else None
            if host.endswith("youtube.com") or host.endswith("youtube-nocookie.com"):
                if parsed.path == "/watch":
                    value = parse_qs(parsed.query).get("v", [None])[0]
                elif parsed.path.startswith("/shorts/") or parsed.path.startswith("/live/"):
                    value = parsed.path.split("/")[2] if len(parsed.path.split("/")) > 2 else None
                else:
                    value = None
                return value if value and re.fullmatch(r"[A-Za-z0-9_-]{11}", value) else None
        except Exception:
            pass
        return None

    def valid(self, url: str) -> bool:
        return bool(self._youtube_id(url) or re.search(r"youtube\.com/playlist\?list=", url))

    def invalid(self, url: str) -> bool:
        return bool(re.search(r"https?://(?:www\.)?(?:youtube\.com|youtu\.be)/", url) and not self.valid(url))

    def get_cookies(self):
        if not self.checked:
            self.cookie_dir.mkdir(parents=True, exist_ok=True)
            self.cookies = [str(p.resolve()) for p in self.cookie_dir.glob("*.txt") if p.is_file()]
            self.checked = True
            if self.cookies:
                logger.info("Found %s cookie file(s).", len(self.cookies))
        if not self.cookies:
            if not self.warned:
                self.warned = True
                logger.warning("YouTube cookies are not configured in %s", self.cookie_dir)
            return None
        return random.choice(self.cookies)

    async def save_cookies(self, urls: list[str]) -> None:
        import hashlib

        self.cookie_dir.mkdir(parents=True, exist_ok=True)
        timeout = aiohttp.ClientTimeout(total=60)
        downloaded = []

        async with aiohttp.ClientSession(timeout=timeout) as session:
            for index, url in enumerate(urls, start=1):
                async with session.get(url, allow_redirects=True) as resp:
                    resp.raise_for_status()
                    content = await resp.read()
                if not content.strip():
                    raise ValueError(f"YouTube cookies file #{index} is empty")
                # Keep each configured account's cookies separately instead of
                # overwriting the same cookies.txt file on every URL.
                suffix = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
                cookie_path = self.cookie_dir / f"cookies_{suffix}.txt"
                cookie_path.write_bytes(content)
                downloaded.append(str(cookie_path.resolve()))

        self.cookies = [
            str(p.resolve())
            for p in self.cookie_dir.glob("*.txt")
            if p.is_file() and p.stat().st_size > 0
        ]
        self.checked = True
        if self.cookies:
            logger.info("YouTube cookie file(s) downloaded: %s", len(downloaded))

    @staticmethod
    def _views(value) -> int:
        text = str(value or "0").lower().replace(",", ".").replace(" ", "")
        match = re.search(r"([0-9.]+)([kmb]?)", text)
        if not match:
            return 0
        amount = float(match.group(1))
        return int(amount * {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}.get(match.group(2), 1))

    async def search(self, query: str, m_id: int, video: bool = False) -> Track | None:
        try:
            results = await VideosSearch(query, limit=10, with_live=False).next()
            candidates = (results or {}).get("result") or []
            if not candidates:
                return None

            def score(data):
                title = (data.get("title") or "").lower()
                wanted = re.findall(r"[a-z0-9çğıöşü]+", query.lower())
                title_words = re.findall(r"[a-z0-9çğıöşü]+", title)
                actual = set(title_words)
                if not wanted:
                    return 0
                overlap = sum(1 for word in wanted if word in actual)
                coverage = overlap / len(set(wanted))
                precision = overlap / max(len(actual), 1)
                normalized_query = " ".join(wanted)
                normalized_title = " ".join(title_words)
                phrase_match = 5000 if normalized_query in normalized_title else 0
                exact = 2500 if normalized_query == normalized_title else 0
                views = self._views((data.get("viewCount") or {}).get("short"))
                # Prioritize matching title words and the requested phrase;
                # views are only a small tie-breaker, not the main ranking signal.
                return phrase_match + exact + coverage * 1200 + precision * 250 + min(views, 99_000_000) / 10_000_000

            data = max(candidates, key=score)
            thumbs = data.get("thumbnails") or [{}]
            duration = data.get("duration") or "00:00"
            try:
                duration_sec = utils.to_seconds(duration)
            except Exception:
                duration_sec = 0
            return Track(
                id=data.get("id"), channel_name=data.get("channel", {}).get("name"),
                duration=duration, duration_sec=duration_sec,
                message_id=m_id, title=(data.get("title") or "Unknown")[:180],
                thumbnail=(thumbs[-1].get("url") or "").split("?")[0],
                url=data.get("link"), view_count=(data.get("viewCount") or {}).get("short"), video=video,
            )
        except Exception as ex:
            logger.warning("YouTube search failed: %s", ex)
        return None

    async def playlist(self, limit: int, user: str, url: str, video: bool) -> list[Track | None]:
        tracks = []
        try:
            plist = await Playlist.get(url)
            for data in (plist.get("videos") or [])[:limit]:
                thumbs = data.get("thumbnails") or [{}]
                tracks.append(Track(
                    id=data.get("id"), channel_name=data.get("channel", {}).get("name", ""),
                    duration=data.get("duration"), duration_sec=utils.to_seconds(data.get("duration") or "0:00"),
                    title=(data.get("title") or "Unknown")[:25],
                    thumbnail=(thumbs[-1].get("url") or "").split("?")[0],
                    url=(data.get("link") or "").split("&list=")[0], user=user,
                    view_count="", video=video,
                ))
        except Exception as ex:
            logger.warning("YouTube playlist fetch failed: %s", ex)
        return tracks

    async def start_progressive_media(self, video_id: str, video: bool = False) -> str | None:
        """Download YouTube media to disk and expose it as soon as its prefix is playable."""
        import uuid
        from anony.core.youtube_stream import youtube_stream

        self.download_dir.mkdir(parents=True, exist_ok=True)
        stem = f"{video_id}-stream-{uuid.uuid4().hex}"
        output_path = self.download_dir / f"{stem}.webm"
        cookie = self.get_cookies()
        # Progressive video must use a single-file WebM format so FFmpeg can
        # read the growing file. Separate video+audio formats need a merge and
        # cannot be played until that merge has finished.
        format_selector = (
            "best[ext=webm][height<=720]/best[ext=webm]"
            if video else "bestaudio[ext=webm]"
        )
        base_opts = {
            "outtmpl": str(self.download_dir / f"{stem}.%(ext)s"),
            "format": format_selector,
            "quiet": True, "noplaylist": True, "geo_bypass": True,
            "no_warnings": True, "overwrites": True,
            "logger": DummyLogger(), "nocheckcertificate": True,
            "remote_components": ["ejs:github"],
            "extractor_args": {"youtube": {"player_client": ["mweb", "tv", "web_safari"]}},
            "retries": 8, "fragment_retries": 8, "continuedl": True,
            "concurrent_fragment_downloads": 4, "socket_timeout": 30,
            "max_filesize": config.DOWNLOAD_LIMIT_BYTES,
            "nopart": True,
        }

        def downloader(cancel_event, on_progress):
            configurations = []
            if cookie:
                cookie_opts = dict(base_opts)
                cookie_opts["cookiefile"] = cookie
                configurations.append(cookie_opts)
            configurations.append(dict(base_opts))
            last_error = None
            for options in configurations:
                options = dict(options)
                def progress_hook(data):
                    if cancel_event.is_set():
                        raise yt_dlp.utils.DownloadError("Progressive download cancelled")
                    on_progress(data)
                options["progress_hooks"] = [progress_hook]
                try:
                    with yt_dlp.YoutubeDL(options) as ydl:
                        info = ydl.extract_info(self.base + video_id, download=True)
                    if info:
                        prepared = Path(self.download_dir / f"{stem}.{info.get('ext') or 'webm'}")
                        if prepared.is_file() and prepared.stat().st_size:
                            return str(prepared)
                    candidates = list(self.download_dir.glob(f"{stem}.*"))
                    candidates = [p for p in candidates if p.is_file() and not p.name.endswith(".part")]
                    if candidates:
                        return str(candidates[0])
                except Exception as exc:
                    last_error = exc
                    logger.warning("Progressive YouTube attempt failed (%s): %s", video_id, exc)
                    if cancel_event.is_set():
                        break
            if last_error:
                logger.warning("Progressive YouTube download failed (%s): %s", video_id, last_error)
            return None

        return await youtube_stream.start(
            downloader,
            video_id,
            output_path,
            content_type="video/webm" if video else "audio/webm",
            # Music can begin with a smaller safe prefix; keep the larger
            # buffer for video streams.
            start_buffer=128 * 1024 if not video else None,
        )

    async def start_progressive_audio(self, video_id: str) -> str | None:
        """Backward-compatible wrapper for progressive audio playback."""
        return await self.start_progressive_media(video_id, video=False)

    async def download(
        self, video_id: str, video: bool = False, audio_format: str | None = None
    ) -> str | None:
        self.download_dir.mkdir(parents=True, exist_ok=True)
        extension = "mp4" if video else (audio_format or "webm")
        expected = self.download_dir / f"{video_id}.{extension}"
        if expected.exists() and expected.stat().st_size > 0:
            return str(expected)

        url = self.base + video_id
        cookie = self.get_cookies()
        opts = {
            "outtmpl": str(self.download_dir / "%(id)s.%(ext)s"),
            "quiet": True, "noplaylist": True, "geo_bypass": True,
            "no_warnings": True, "overwrites": False,
            "logger": DummyLogger(), "nocheckcertificate": True,
            "remote_components": ["ejs:github"],
            # Use clients that can request PO tokens from the installed
            # bgutil script provider. The provider lives in /root and is
            # discovered by the plugin through its default server_home.
            "extractor_args": {
                "youtube": {"player_client": ["mweb", "tv", "web_safari"]},
            },
            "retries": 5, "fragment_retries": 5, "continuedl": True,
            "concurrent_fragment_downloads": 4, "socket_timeout": 20,
            "max_filesize": config.DOWNLOAD_LIMIT_BYTES,
        }
        if video:
            format_candidates = [
                "bv*[height<=720]+ba/b[height<=720]/b",
                "best[height<=720]/best",
                "best",
            ]
            opts.update({"merge_output_format": "mp4"})
        elif audio_format:
            format_candidates = ["bestaudio/best"]
            opts.update({
                "postprocessors": [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": audio_format,
                    "preferredquality": "192",
                }],
            })
        else:
            format_candidates = ["bestaudio/best"]
            opts.update({"postprocessors": []})

        # Prefer the configured COOKIES_URL cookie file for all music/video
        # downloads. Fall back to an anonymous request only if the cookie-based
        # extraction fails (for public videos or expired cookies).
        configurations = []
        if cookie:
            cookie_opts = dict(opts)
            cookie_opts["cookiefile"] = cookie
            # Keep yt-dlp's maintained default client selection. Restricting
            # this to embedded clients can hide ordinary music formats.
            configurations.append(("cookie-default-clients", cookie_opts))
        configurations.append(("anonymous-fallback", dict(opts)))

        def _download():
            last_error = None
            for config_name, config_opts in configurations:
                for format_selector in format_candidates:
                    attempt_opts = dict(config_opts)
                    attempt_opts["format"] = format_selector
                    try:
                        with yt_dlp.YoutubeDL(attempt_opts) as ydl:
                            info = ydl.extract_info(url, download=True)
                            if not info:
                                continue
                            prepared = Path(ydl.prepare_filename(info))
                            candidates = [prepared]
                            if video and prepared.suffix.lower() != ".mp4":
                                candidates.insert(0, prepared.with_suffix(".mp4"))
                            elif audio_format and prepared.suffix.lower() != f".{audio_format}":
                                candidates.insert(0, prepared.with_suffix(f".{audio_format}"))
                            for candidate in candidates:
                                if candidate.exists() and candidate.stat().st_size:
                                    return str(candidate)
                            matches = sorted(
                                self.download_dir.glob(f"{video_id}.*"),
                                key=lambda p: p.stat().st_mtime,
                                reverse=True,
                            )
                            if matches and matches[0].is_file() and matches[0].stat().st_size:
                                return str(matches[0])
                    except Exception as ex:
                        last_error = ex
                        message = str(ex)
                        if "Requested format is not available" in message:
                            continue
                        logger.warning(
                            "YouTube download attempt failed (%s, %s): %s",
                            video_id, config_name, ex,
                        )
                        # Try the next authentication strategy (if configured).
                        break

            if last_error:
                logger.warning("YouTube download failed (%s): %s", video_id, last_error)
            return None

        return await asyncio.to_thread(_download)
        
