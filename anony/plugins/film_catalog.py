"""Button-driven /film catalogue for the main bot and clone bots."""
import html
import time

from pyrogram import filters, types, enums, errors
from pyrogram.handlers import MessageHandler, CallbackQueryHandler

from anony import (
    anon, app, config, db, film_archive, logger, queue, userbot, clones
)
from anony.core.film_catalog import film_catalog
from anony.helpers import Media, Track

POSTER_BASE = "https://image.tmdb.org/t/p/w500"


def _menu():
    return types.InlineKeyboardMarkup([
        [types.InlineKeyboardButton("🇹🇷 Yerli Filmler", callback_data="fc:cat:tr:0")],
        [types.InlineKeyboardButton("🌍 Yabancı Filmler", callback_data="fc:cat:foreign:0")],
    ])


def _category_keyboard(category, page, records, has_more):
    rows = []
    for record in records:
        title = record.get("tmdb_title") or record.get("title") or "İsimsiz film"
        year = record.get("tmdb_year") or record.get("year")
        label = f"🎬 {title[:42]}" + (f" ({year})" if year else "")
        rows.append([types.InlineKeyboardButton(
            label[:60], callback_data=f"fc:item:{record['message_id']}:{category}:{page}"
        )])
    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️ Önceki", callback_data=f"fc:cat:{category}:{page-1}"))
    if has_more:
        nav.append(types.InlineKeyboardButton("Sonraki ➡️", callback_data=f"fc:cat:{category}:{page+1}"))
    if nav:
        rows.append(nav)
    rows.append([types.InlineKeyboardButton("↩️ Kategoriler", callback_data="fc:menu")])
    return types.InlineKeyboardMarkup(rows)


async def _show_category(message, category, page, edit=True):
    records, has_more = await film_catalog.page(category, page)
    label = "Yerli Filmler" if category == "tr" else "Yabancı Filmler"
    if not records:
        text = (
            f"🎞 <b>{label}</b>\n\n"
            "Bu sayfada eşleşen arşiv filmi bulunamadı. Sonraki sayfayı deneyebilirsin."
            if has_more else
            f"🎞 <b>{label}</b>\n\nBu kategoride arşivlenmiş film bulunamadı."
        )
    else:
        text = f"🎞 <b>{label}</b>\n\nArşivde bulunan filmlerden birini seç:"
    keyboard = _category_keyboard(category, page, records, has_more)
    if edit:
        try:
            return await message.edit_text(text, reply_markup=keyboard)
        except Exception:
            try:
                return await message.edit_caption(text, reply_markup=keyboard)
            except Exception:
                pass
    return await message.reply_text(text, reply_markup=keyboard)


async def _show_item(message, message_id, category="tr", page=0):
    record = await film_archive.collection.find_one({
        "channel_id": config.FILM_CHANNEL_ID, "message_id": int(message_id)
    })
    if not record:
        return await message.edit_text("Bu film arşivde bulunamadı. Yönetici /filmscan çalıştırmalı.")
    title = record.get("tmdb_title") or record.get("title") or "İsimsiz film"
    year = record.get("tmdb_year") or record.get("year")
    overview = (record.get("tmdb_overview") or "Film açıklaması bulunmuyor.")[:650]
    caption = (
        f"🎬 <b>{html.escape(title)}</b>" + (f" ({year})" if year else "") +
        f"\n\n{html.escape(overview)}\n\nOynatmak için aşağıdaki butona dokun:"
    )
    keyboard = types.InlineKeyboardMarkup([
        [types.InlineKeyboardButton("▶️ OYNAT", callback_data=f"fc:play:{message_id}")],
        [types.InlineKeyboardButton("⬅️ Film listesine dön", callback_data=f"fc:back:{category}:{page}")],
    ])
    poster = record.get("tmdb_poster")
    if poster:
        try:
            await message.reply_photo(
                f"{POSTER_BASE}{poster}", caption=caption, reply_markup=keyboard
            )
            return await message.delete()
        except Exception:
            pass
    try:
        return await message.edit_text(caption, reply_markup=keyboard)
    except Exception:
        return await message.reply_text(caption, reply_markup=keyboard)


async def _play_main(query, message_id):
    chat_id = query.message.chat.id
    if query.message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        return await query.answer("Film yalnızca grup görüntülü sohbetinde oynatılabilir.", show_alert=True)
    record = await film_archive.collection.find_one({
        "channel_id": config.FILM_CHANNEL_ID, "message_id": int(message_id)
    })
    if not record:
        return await query.answer("Arşiv videosu bulunamadı.", show_alert=True)
    if not userbot.one or not config.SESSION1:
        return await query.answer("SESSION1 hazır değil.", show_alert=True)
    await query.answer("Film hazırlanıyor...")
    status = await app.send_message(chat_id, "⏬ Film arşivden hazırlanıyor...")
    try:
        chat = await app.get_chat(chat_id)
        invite = chat.username or chat.invite_link
        if not invite:
            invite = await app.export_chat_invite_link(chat_id)
        try:
            await userbot.one.join_chat(invite)
        except errors.UserAlreadyParticipant:
            pass
        path, record = await film_archive.download(message_id, "one")
        duration = int(record.get("duration") or 0)
        if duration > config.DURATION_LIMIT:
            return await status.edit_text(
                f"Video süre sınırını aşıyor ({config.DURATION_LIMIT // 60} dakika)."
            )
        title = record.get("tmdb_title") or record.get("title") or "Film"
        media = Media(
            id=f"film_{message_id}",
            duration=time.strftime("%H:%M:%S" if duration >= 3600 else "%M:%S", time.gmtime(duration)),
            duration_sec=duration,
            file_path=path,
            message_id=status.id,
            title=title[:100],
            url="Özel Telegram Film Arşivi",
            user=query.from_user.mention if query.from_user else "Kullanıcı",
            video=True,
        )
        position = queue.add(chat_id, media)
        if position != 0 or await db.get_call(chat_id):
            return await status.edit_text(f"➕ <b>{html.escape(title)}</b> kuyruğa eklendi. Sıra: {position}")
        await anon.play_media(chat_id, status, media)
    except Exception as exc:
        logger.exception("Main film catalogue playback failed.")
        await status.edit_text(f"Yayın başlatılamadı: {html.escape(str(exc)[:250])}")


async def _play_clone(client, query, message_id):
    chat_id = query.message.chat.id
    if query.message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        return await query.answer("Film yalnızca grup görüntülü sohbetinde oynatılabilir.", show_alert=True)
    if not config.SESSION2 or not clones.calls:
        return await query.answer("SESSION2 hazır değil.", show_alert=True)
    if clones.active_chat is not None and clones.active_chat != chat_id:
        return await query.answer("SESSION2 şu anda başka bir grupta yayın yapıyor.", show_alert=True)
    await query.answer("Film hazırlanıyor...")
    status = await client.send_message(chat_id, "⏬ Film arşivden hazırlanıyor...")
    async with clones.lock:
        try:
            path, record = await film_archive.download(message_id, "two")
            duration = int(record.get("duration") or 0)
            if duration > config.DURATION_LIMIT:
                return await status.edit_text(
                    f"Video süre sınırını aşıyor ({config.DURATION_LIMIT // 60} dakika)."
                )
            title = record.get("tmdb_title") or record.get("title") or "Film"
            track = Track(
                id=f"film_{message_id}",
                title=title[:100],
                duration=time.strftime("%H:%M:%S" if duration >= 3600 else "%M:%S", time.gmtime(duration)),
                duration_sec=duration,
                file_path=path,
                url="Özel Telegram Film Arşivi",
                thumbnail=(f"{POSTER_BASE}{record['tmdb_poster']}" if record.get("tmdb_poster") else config.DEFAULT_THUMB),
                user=query.from_user.mention if query.from_user else "Kullanıcı",
                video=True,
            )
            item = {
                "client": client, "chat_id": chat_id, "track": track,
                "file_path": path, "video": True, "status": status,
                "requester": track.user,
            }
            if clones.active_chat == chat_id:
                clones.pending.append(item)
                return await status.edit_text(f"➕ <b>{html.escape(title)}</b> kuyruğa eklendi.")
            await clones._play_item(item)
        except Exception as exc:
            logger.exception("Clone film catalogue playback failed.")
            await status.edit_text(f"Yayın başlatılamadı: {html.escape(str(exc)[:250])}")


async def _callback(client, query, clone=False):
    data = query.data.split(":")
    action = data[1]
    if action == "menu":
        await query.answer()
        return await query.message.edit_text("🎬 <b>Film Kataloğu</b>\nBir kategori seç:", reply_markup=_menu())
    if action == "cat" and len(data) == 4:
        await query.answer("Arşiv kataloğu hazırlanıyor...")
        return await _show_category(query.message, data[2], int(data[3]))
    if action == "item" and len(data) == 5:
        await query.answer()
        return await _show_item(query.message, int(data[2]), data[3], int(data[4]))
    if action == "back" and len(data) == 4:
        await query.answer()
        return await _show_category(query.message, data[2], int(data[3]))
    if action == "play" and len(data) == 3:
        if clone:
            return await _play_clone(client, query, int(data[2]))
        return await _play_main(query, int(data[2]))


@app.on_message(filters.command("film") & filters.group & ~app.bl_users)
async def film_catalog_command(_, message):
    if not config.FILM_CHANNEL_ID:
        return await message.reply_text("Gizli film arşivi ayarlanmamış. FILM_CHANNEL_ID değerini kontrol et.")
    if not config.TMDB_API_KEY:
        return await message.reply_text("TMDB_API_KEY ayarlanmamış.")
    await message.reply_text("🎬 <b>Film Kataloğu</b>\nBir kategori seç:", reply_markup=_menu())


@app.on_callback_query(filters.regex(r"^fc:") & ~app.bl_users)
async def film_catalog_callback(client, query):
    await _callback(client, query, clone=False)


def register_clone(client):
    client.add_handler(
        MessageHandler(
            film_catalog_command_clone,
            filters.command("film") & filters.group
        )
    )
    client.add_handler(
        CallbackQueryHandler(
            lambda c, q: _callback(c, q, clone=True),
            filters.regex(r"^fc:")
        )
    )


async def film_catalog_command_clone(client, message):
    if not config.FILM_CHANNEL_ID or not config.TMDB_API_KEY:
        return await message.reply_text("Film kataloğu için TMDB_API_KEY ve FILM_CHANNEL_ID ayarları gerekli.")
    await message.reply_text("🎬 <b>Film Kataloğu</b>\nBir kategori seç:", reply_markup=_menu())


for _clone in list(clones.clients.values()):
    register_clone(_clone)
