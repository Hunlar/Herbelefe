# Copyright (c) 2025 AnonymousX1025
# Licensed under the MIT License.
# This file is part of AnonXMusic

import asyncio
from pyrogram import enums, filters, types

from anony import app, config, db, lang
from anony.helpers import buttons, utils
from anony.core.message_cleanup import delete_after
from anony.core.start_text import format_start_caption


@app.on_message(filters.command(["help"]) & filters.private & ~app.bl_users)
@lang.language()
async def _help(_, m: types.Message):
    await m.reply_photo(
        photo="https://yourimageshare.com/ib/pfrvWeIezK.jpg",
        caption=(
            '<tg-emoji emoji-id="5206607081334906820">✅</tg-emoji> '
            + m.lang["help_menu"]
            + '\n\n<tg-emoji emoji-id="5206607081334906820">✅</tg-emoji> '
            + '<b>Clone Özelliği</b>: Her kullanıcı /clone komutuyla kendi müzik botunu oluşturabilir. '
            + 'Ayrıntı için /start clone yaz.'
        ),
        reply_markup=buttons.help_markup(m.lang),
        quote=True,
    )


@app.on_message(filters.command(["start"]))
@lang.language()
async def start(_, message: types.Message):
    if len(message.command) > 1 and message.command[1] == "clone":
        return await message.reply_text(
            "🤖 <b>Clone Bot</b>\n\nHer kullanıcı kendi Telegram müzik botunu oluşturabilir.\n"
            "1. @BotFather üzerinden yeni bot oluştur.\n"
            "2. Bot tokenini ana bota özel mesajla şu şekilde gönder: <code>/clone TOKEN</code>.\n"
            "3. Klon botu grubuna ekleyip yönetici yap.\n\n"
            "Not: Bot tokenini içeren komut mesajı güvenlik için otomatik silinir."
        )

    if len(message.command) > 1 and message.command[1] == "donate":
        from anony.plugins.stars import send_donation
        return await send_donation(app, message.chat.id)

    if message.from_user.id in app.bl_users and message.from_user.id not in db.notified:
        return await message.reply_text(message.lang["bl_user_notify"])

    if len(message.command) > 1 and message.command[1] == "help":
        return await _help(_, message)

    private = message.chat.type == enums.ChatType.PRIVATE
    _text = (
        message.lang["start_pm"].format(message.from_user.first_name, app.name)
        if private
        else message.lang["start_gp"].format(app.name)
    )

    _text = format_start_caption(_text, app.name)
    key = buttons.start_key(message.lang, private)
    await message.reply_photo(
        photo="https://yourimageshare.com/ib/AHl2onlawz.jpg",
        caption=_text,
        reply_markup=key,
        quote=not private,
    )

    if private:
        if await db.is_user(message.from_user.id):
            return
        await utils.send_log(message)
        await db.add_user(message.from_user.id)
    else:
        if await db.is_chat(message.chat.id):
            return
        await utils.send_log(message, True)
        await db.add_chat(message.chat.id)


@app.on_message(filters.command(["playmode", "settings"]) & filters.group & ~app.bl_users)
@lang.language()
async def settings(_, message: types.Message):
    admin_only = await db.get_play_mode(message.chat.id)
    cmd_delete = await db.get_cmd_delete(message.chat.id)
    _language = await db.get_lang(message.chat.id)
    await message.reply_text(
        text=message.lang["start_settings"].format(message.chat.title),
        reply_markup=buttons.settings_markup(
            message.lang, admin_only, cmd_delete, _language, message.chat.id
        ),
        quote=True,
    )


@app.on_message(filters.new_chat_members, group=7)
@lang.language()
async def _new_member(_, message: types.Message):
    if message.chat.type != enums.ChatType.SUPERGROUP:
        return await message.chat.leave()

    await asyncio.sleep(3)
    for member in message.new_chat_members:
        if member.id == app.id:
            if await db.is_chat(message.chat.id):
                return
            await utils.send_log(message, True)
            await db.add_chat(message.chat.id)

@app.on_message(filters.group, group=90)
async def register_seen_group(_, message: types.Message):
    """Register groups even when the bot was added before this update."""
    if message.chat and message.chat.type in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        if not await db.is_chat(message.chat.id):
            await db.add_chat(message.chat.id)



@app.on_message(filters.regex(r"^/[A-Za-z0-9_]+(?:@[A-Za-z0-9_]+)?(?:\s|$)") & filters.group, group=-1)
async def delete_group_commands(_, message: types.Message):
    """Delete slash commands from group chat while allowing command handlers to run."""
    try:
        await message.delete()
    except Exception:
        pass


@app.on_message(filters.service & filters.group, group=-1)
async def voice_chat_lifecycle_notice(_, message: types.Message):
    """Announce when a group voice/video chat is opened or closed."""
    try:
        if getattr(message, "video_chat_started", None):
            notice = await app.send_message(
                message.chat.id,
                "🎙️ <b>Sesli sohbet başladı!</b>\n"
                "🎞️ Eski filmlerin, unutulmaz sahnelerin ve güzel anıların tadı bir başka…\n"
                "🍿 Sancak Box ile nostalji yeniden canlanıyor!"
            )
            await delete_after(notice)
        elif (ended := getattr(message, "video_chat_ended", None)) is not None:
            duration = getattr(ended, "duration", 0) or 0
            minutes, seconds = divmod(duration, 60)
            elapsed = f"\n⏱ Süre: {minutes} dk. {seconds} sn." if duration else ""
            notice = await app.send_message(
                message.chat.id,
                f"🔴 <b>Sesli sohbet sona erdi.</b>{elapsed}\nKatılan herkese teşekkürler!"
            )
            await delete_after(notice)
    except Exception:
        pass
