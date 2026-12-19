"""ELTİLER AI: replies only when explicitly addressed in group chats."""
from pyrogram import filters

from anony import app, config, logger
from anony.core.ai_assistant import eltiler_ai, is_ai_triggered


# Run after the normal command handlers (group 0). Pyrogram stops dispatching
# within a handler group after the first matching handler, even if its callback
# returns early. Keeping this listener in group 1 prevents it from swallowing
# /play, /film, /settings and other command updates.
@app.on_message(filters.group & filters.text, group=1)
async def eltiler_ai_group_handler(client, message):
    # Ignore service messages, anonymous admins, bot accounts and commands.
    if not message.from_user or message.from_user.is_bot:
        return
    if message.text and message.text.startswith("/"):
        return
    # Do not let the assistant answer its own outgoing messages.
    if message.outgoing:
        return

    bot_user = client.me or await client.get_me()
    addressed = is_ai_triggered(message, bot_user, names=("Quaresma",))
    media_request = eltiler_ai.is_media_request(message.text)
    image_request = eltiler_ai.is_image_request(message.text)
    # Ordinary conversation stays quiet; explicit media requests work without
    # mentioning the bot or replying to one of its messages.
    if not addressed and not media_request and not image_request:
        return

    if image_request:
        from anony.plugins.pollinations import generate_image
        await generate_image(message, message.text)
        return

    await eltiler_ai.reply(message)


logger.info(
    "ELTİLER AI group listener %s",
    "enabled" if config.GROQ_API_KEY else "waiting for GROQ_API_KEY",
)
