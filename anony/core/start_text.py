import re
from html import escape


# Telegram Premium custom emoji IDs supplied for the GameEmoji, NewsEmoji and
# Topics packs. Keep ordinary emoji as fallbacks for clients without Premium.
PREMIUM_EMOJI_IDS = {
    "🎬": "5368653135101310687",
    "🎵": "5463107823946717464",
    "🎶": "5377317729109811382",
    "🎤": "5382003830487523366",
    "🎙": "5377544228505134960",
    "📺": "5350513667144163474",
    "▶️": "5264919878082509254",
    "⏸": "5359543311897998264",
    "⏱": "5373236586760651455",
    "🔄": "5375338737028841420",
    "🔍": "5231012545799666522",
    "🔎": "5309965701241379366",
    "📣": "5424818078833715060",
    "💬": "5417915203100613993",
    "ℹ️": "5334544901428229844",
    "❓": "5436113877181941026",
    "❗️": "5274099962655816924",
    "⚠️": "5447644880824181073",
    "✅": "5237699328843200968",
    "❌": "5210952531676504517",
    "🔗": "5271604874419647061",
    "🔒": "5296369303661067030",
    "🔔": "5458603043203327669",
    "⭐️": "5438496463044752972",
    "👑": "5217822164362739968",
    "💎": "5427168083074628963",
    "💰": "5350452584119279096",
    "💸": "5309929258443874898",
    "🪙": "5377690785674175481",
    "🔥": "5424972470023104089",
    "🎮": "5361741454685256344",
    "🏆": "5312315739842026755",
    "🎉": "5461151367559141950",
    "📁": "5357315181649076022",
    "📆": "5433614043006903194",
    "📈": "5244837092042750681",
    "📉": "5246762912428603768",
    "👀": "5210956306952758910",
    "👍": "5337080053119336309",
    "👎": "5449875686837726134",
    "🤝": "5463256910851546817",
    "😂": "5463121572137022242",
    "🥰": "5465262274031659421",
    "😭": "5463137996091962323",
    "😎": "5372965329511139384",
    "💪": "5463413771647069835",
    "🛡": "5251203410396458957",
    "🛠": "5462921117423384478",
    "📦": "5463172695132745432",
    "🗑": "5445267414562389170",
    "🚨": "5395695537687123235",
    "➡️": "5416117059207572332",
    "⬇️": "5406745015365943482",
    "🔝": "5415655814079723871",
    "🆕": "5382357040008021292",
    "🔜": "5440621591387980068",
    "🎖": "5238027455754680851",
    "🧠": "5237889595894414384",
    "💊": "5310094636159607472",
    "🍽": "5350344462612570293",
    "🎨": "5310039132297242441",
    "🎭": "5350658016700013471",
}


def _premiumize_emoji(text: str) -> str:
    """Replace supported Unicode emoji with their Telegram Premium equivalents."""
    if not isinstance(text, str) or not text:
        return text
    # Do not nest custom emoji tags when a message is formatted more than once.
    parts = re.split(r"(<tg-emoji\b[^>]*>.*?</tg-emoji>)", text, flags=re.DOTALL)
    pattern = re.compile("|".join(re.escape(item) for item in sorted(PREMIUM_EMOJI_IDS, key=len, reverse=True)))
    for index in range(0, len(parts), 2):
        parts[index] = pattern.sub(
            lambda match: f'<tg-emoji emoji-id="{PREMIUM_EMOJI_IDS[match.group(0)]}">{match.group(0)}</tg-emoji>',
            parts[index],
        )
    return "".join(parts)


def format_start_caption(body: str, bot_name: str, *, clone: bool = False) -> str:
    """Give main and clone /start captions the same Telegram rich-text layout."""
    body = body.replace("\\n", "\n")
    if clone:
        body = re.sub(
            r"(?i)\bKızıl\s+Sancak\b(?:\s+menşeli(?:\s+bir\s+botum)?|\s+menşeliyim)?[.!]?",
            "",
            body,
        )
        body = re.sub(r"(?i)\bKızıl\s+Sancak\b", "", body)

    sections = [part.strip() for part in re.split(r"\n\s*\n", body.strip()) if part.strip()]
    quoted = "\n\n".join(f"<blockquote>{_premiumize_emoji(section)}</blockquote>" for section in sections)
    title = escape(bot_name.strip() or "Müzik Bot")
    return f"<b>━━━━「 {title} 🍁 」━━━━</b>\n\n{quoted}"


def format_bot_message(body, bot_name: str) -> str:
    """Apply the shared visual style and Premium emoji to ordinary text/captions."""
    if not isinstance(body, str) or not body.strip():
        return body
    body = body.replace("\\n", "\n")
    if "━━━━「" in body[:160]:
        return body
    sections = [part.strip() for part in re.split(r"\n\s*\n", body.strip()) if part.strip()]
    quoted = "\n\n".join(f"<blockquote>{_premiumize_emoji(section)}</blockquote>" for section in sections)
    title = escape((bot_name or "Müzik Bot").strip())
    return f"<b>━━━━「 {title} 🍁 」━━━━</b>\n\n{quoted}"
