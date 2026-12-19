import re
from html import escape


def format_start_caption(body: str, bot_name: str, *, clone: bool = False) -> str:
    """Give main and clone /start captions the same Telegram rich-text layout."""
    if clone:
        # Clone greetings must be independent of the main project's branding.
        body = re.sub(
            r"(?i)\\bKızıl\\s+Sancak\\b(?:\\s+menşeli(?:\\s+bir\\s+botum)?|\\s+menşeliyim)?[.!]?",
            "",
            body,
        )
        body = re.sub(r"(?i)\\bKızıl\\s+Sancak\\b", "", body)

    sections = [part.strip() for part in re.split(r"\\n\\s*\\n", body.strip()) if part.strip()]
    quoted = "\\n\\n".join(f"<blockquote>{section}</blockquote>" for section in sections)
    title = escape(bot_name.strip() or "Müzik Bot")
    return f"<b>━━━━「 {title} 🍁 」━━━━</b>\\n\\n{quoted}"
