from os import getenv
from dotenv import load_dotenv

load_dotenv()

class Config:
    def __init__(self):
        self.API_ID = int(getenv("API_ID", 0))
        self.API_HASH = getenv("API_HASH")

        self.BOT_TOKEN = getenv("BOT_TOKEN")
        self.MONGO_URL = getenv("MONGO_URL")

        # Cloudflare R2 shared media cache (S3-compatible).
        self.R2_ACCOUNT_ID = getenv("R2_ACCOUNT_ID")
        self.R2_ACCESS_KEY_ID = getenv("R2_ACCESS_KEY_ID")
        self.R2_SECRET_ACCESS_KEY = getenv("R2_SECRET_ACCESS_KEY")
        self.R2_BUCKET_NAME = getenv("R2_BUCKET_NAME", "eltilerfilm-cache")
        self.R2_ENDPOINT = (
            f"https://{self.R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
            if self.R2_ACCOUNT_ID else None
        )
        self.R2_ENABLED = all((
            self.R2_ACCOUNT_ID,
            self.R2_ACCESS_KEY_ID,
            self.R2_SECRET_ACCESS_KEY,
            self.R2_BUCKET_NAME,
        ))

        self.LOGGER_ID = int(getenv("LOGGER_ID", 0))
        self.OWNER_ID = int(getenv("OWNER_ID", 0))

        self.DURATION_LIMIT = int(getenv("DURATION_LIMIT", 180)) * 60
        self.QUEUE_LIMIT = int(getenv("QUEUE_LIMIT", 20))
        self.PLAYLIST_LIMIT = int(getenv("PLAYLIST_LIMIT", 20))

        # Temporary media download limits (2 GiB maximum by default).
        self.DOWNLOAD_TTL_HOURS = int(getenv("DOWNLOAD_TTL_HOURS", 24))
        self.DOWNLOAD_LIMIT_MB = int(getenv("DOWNLOAD_LIMIT_MB", 2048))
        self.DOWNLOAD_LIMIT_BYTES = self.DOWNLOAD_LIMIT_MB * 1024 * 1024

        self.SESSION1 = getenv("SESSION1") or getenv("SESSION", None)
        self.SESSION2 = getenv("SESSION2", None)
        self.SESSION3 = getenv("SESSION3", None)

        self.SUPPORT_CHANNEL = getenv("SUPPORT_CHANNEL", "https://t.me/emeklisanalci")
        self.SUPPORT_CHAT = getenv("SUPPORT_CHAT", "https://t.me/ozturkordusu")

        self.AUTO_LEAVE: bool = getenv("AUTO_LEAVE", "False").lower() == "true"
        self.AUTO_END: bool = getenv("AUTO_END", "False").lower() == "true"
    
        self.THUMB_GEN: bool = getenv("THUMB_GEN", "True").lower() == "true"
        self.VIDEO_PLAY: bool = getenv("VIDEO_PLAY", "True").lower() == "true"
        self.TMDB_API_KEY = getenv("TMDB_API_KEY")

        # Groq API for ELTİLER AI group conversations.
        self.GROQ_API_KEY = getenv("GROQ_API_KEY")
        self.GROQ_MODEL = getenv("GROQ_MODEL", "openai/gpt-oss-120b")

        # Retained for backwards-compatible deployments; ELTİLER AI uses Groq.
        self.GEMINI_API_KEY = getenv("GEMINI_API_KEY")
        self.GEMINI_MODEL = getenv("GEMINI_MODEL", "gemini-3.8-flash")
        self.FILM_CHANNEL_ID = int(getenv("FILM_CHANNEL_ID", "0") or 0)

        self.LANG_CODE = getenv("LANG_CODE", "en")

        self.COOKIES_URL = [
            url.strip()
            for url in getenv("COOKIES_URL", "").split()
            if url.strip().startswith(("http://", "https://"))
        ]
        self.DEFAULT_THUMB = getenv("DEFAULT_THUMB", "https://te.legra.ph/file/3e40a408286d4eda24191.jpg")
        self.PING_IMG = getenv("PING_IMG", "https://files.catbox.moe/haagg2.png")
        self.START_IMG = getenv("START_IMG", "https://files.catbox.moe/zvziwk.jpg")

    def check(self):
        missing = [
            var
            for var in ["API_ID", "API_HASH", "BOT_TOKEN", "MONGO_URL", "LOGGER_ID", "OWNER_ID", "SESSION1"]
            if not getattr(self, var)
        ]
        if missing:
            raise SystemExit(f"Missing required environment variables: {', '.join(missing)}")
