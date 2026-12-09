"""ELTİLER AI: replies to ordinary text messages in group chats."""
from pyrogram import filters

from anony import app, config, logger
from anony.core.ai_assistant import eltiler_ai


@app.on_message(filters.group & filters.text)
async def eltiler_ai_group_handler(_, message):
    # Ignore service messages, anonymous admins, bot accounts and commands.
    if not message.from_user or message.from_user.is_bot:
        return
    if message.text and message.text.startswith("/"):
        return
    # Do not let the assistant answer its own outgoing messages.
    if message.outgoing:
        return
    await eltiler_ai.reply(message)


logger.info(
    "ELTİLER AI group listener %s",
    "enabled" if config.GEMINI_API_KEY else "waiting for GEMINI_API_KEY",
)
