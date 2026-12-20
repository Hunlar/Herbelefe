import re
from html import escape


def format_start_caption(body: str, bot_name: str, *, clone: bool = False) -> str:
    """Give main and clone /start captions the same Telegram rich-text layout."""
    if clone:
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


def format_bot_message(body, bot_name: str) -> str:
    """Apply the shared visual style to ordinary outgoing text and captions."""
    if not isinstance(body, str) or not body.strip():
        return body
    # /start already has this exact header; do not wrap it twice.
    if "━━━━「" in body[:160]:
        return body
    sections = [part.strip() for part in re.split(r"\\n\\s*\\n", body.strip()) if part.strip()]
    quoted = "\\n\\n".join(f"<blockquote>{section}</blockquote>" for section in sections)
    title = escape((bot_name or "Müzik Bot").strip())
    return f"<b>━━━━「 {title} 🍁 」━━━━</b>\\n\\n{quoted}"
