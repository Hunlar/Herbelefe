"""Button-driven archive-native /film catalogue for the main bot and clone bots."""
import html
import time

from pyrogram import filters, types, enums, errors
from pyrogram.handlers import MessageHandler, CallbackQueryHandler

from anony import (
    anon, app, config, db, film_archive, logger, queue, userbot, clones
)
from anony.core.film_catalog import film_catalog, display_title
from anony.helpers import Media, Track


PAGE_SIZE = 8


def _info_text():
    return (
        "🎬 <b>Sancak Box</b>\n\n"
        "Arşivdeki videoların adları doğrudan kullanılır. "
        "Film seçip <b>▶️ OYNAT</b> düğmesine dokunarak grup sesli sohbetinde başlatabilirsin.\n\n"
        "Komut: <code>/film</code>"
    )


def _page_keyboard(category, page, records, has_more):
    rows = []
    for record in records:
        title = display_title(record)
        year = record.get("year")
        if category == "series":
            label = f"📺 {(record.get("series_title") or title)[:28]} · {record.get("season") or 0}. Sezon {record.get("episode") or 0}. Bölüm"
        else:
            label = f"🎬 {title[:48]}" + (f" ({year})" if year else "")
        rows.append([types.InlineKeyboardButton(
            label[:60], callback_data=f"fc:item:{record['message_id']}:{category}:{page}"
        )])
    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️ Önceki", callback_data=f"fc:list:{category}:{page-1}"))
    if has_more:
        nav.append(types.InlineKeyboardButton("Sonraki ➡️", callback_data=f"fc:list:{category}:{page+1}"))
    if nav:
        rows.append(nav)
    rows.append([types.InlineKeyboardButton("ℹ️ Nasıl kullanılır?", callback_data="fc:info")])
    return types.InlineKeyboardMarkup(rows)


async def _show_menu(message, edit=True):
    keyboard = types.InlineKeyboardMarkup([[
        types.InlineKeyboardButton("🎞️ Filmler", callback_data="fc:list:movie:0"),
        types.InlineKeyboardButton("📺 Diziler", callback_data="fc:list:series:0"),
    ]])
    text = "🎬 <b>Sancak Box</b>\\n\\nİzlemek istediğin kategoriyi seç:"
    if edit:
        try:
            return await message.edit_text(text, reply_markup=keyboard)
        except Exception:
            try:
                return await message.edit_caption(text, reply_markup=keyboard)
            except Exception:
                pass
    return await message.reply_text(text, reply_markup=keyboard)


async def _show_page(message, page=0, edit=True, category="movie"):
    records, has_more, total = await film_catalog.page(category, page, PAGE_SIZE)
    if not records:
        text = (
            "🎬 <b>Sancak Box</b>\n\n"
            "Arşivde henüz indekslenmiş video bulunamadı. Yönetici /filmscan komutunu çalıştırmalı."
        )
    else:
        first = page * PAGE_SIZE + 1
        last = first + len(records) - 1
        text = (
            "🎬 <b>Sancak Box</b>\n"
            f"<i>{total} video kayıtlı · {first}-{last} arası gösteriliyor</i>\n\n"
            "Oynatmak istediğin videoyu seç:"
        )
    keyboard = _page_keyboard(category, page, records, has_more)
    if edit:
        try:
            return await message.edit_text(text, reply_markup=keyboard)
        except Exception:
            try:
                return await message.edit_caption(text, reply_markup=keyboard)
            except Exception:
                pass
    return await message.reply_text(text, reply_markup=keyboard)


async def _show_item(message, message_id, page=0):
    record = await film_archive.collection.find_one({
        "channel_id": config.FILM_CHANNEL_ID, "message_id": int(message_id)
    })
    if not record:
        return await message.edit_text("Bu video arşivde bulunamadı. Yönetici /filmscan çalıştırmalı.")
    title = display_title(record)
    duration = int(record.get("duration") or 0)
    duration_text = time.strftime("%H:%M:%S" if duration >= 3600 else "%M:%S", time.gmtime(duration)) if duration else "Bilinmiyor"
    size = int(record.get("file_size") or 0)
    size_text = f"{size / (1024 * 1024):.1f} MB" if size else "Bilinmiyor"
    resolution = ""
    if record.get("width") and record.get("height"):
        resolution = f"\nÇözünürlük: {record['width']}×{record['height']}"
    caption = (
        f"🎬 <b>{html.escape(title)}</b>\n\n"
        f"Süre: {duration_text}\nBoyut: {size_text}{resolution}\n\n"
        "Videoyu başlatmak için aşağıdaki düğmeye dokun:"
    )
    keyboard = types.InlineKeyboardMarkup([
        [types.InlineKeyboardButton("▶️ OYNAT", callback_data=f"fc:play:{message_id}")],
        [types.InlineKeyboardButton("⬅️ Film listesine dön", callback_data="fc:menu")],
    ])
    try:
        return await message.edit_text(caption, reply_markup=keyboard)
    except Exception:
        try:
            return await message.edit_caption(caption, reply_markup=keyboard)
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
        return await query.answer("Arşiv videosu bulunamadı. /filmscan çalıştırılmalı.", show_alert=True)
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
        title = display_title(record)
        media = Media(
            id=f"film_{message_id}",
            duration=time.strftime("%H:%M:%S" if duration >= 3600 else "%M:%S", time.gmtime(duration)),
            duration_sec=duration,
            file_path=path,
            message_id=status.id,
            title=title[:100],
            url="Özel Sancak Box",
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
    if not config.SESSION2 or not userbot.two or not clones.calls:
        return await query.answer("Klon yayını için SESSION2 hazır değil.", show_alert=True)
    if clones.active_chat is not None and clones.active_chat != chat_id:
        return await query.answer("SESSION2 şu anda başka bir grupta yayın yapıyor.", show_alert=True)
    record = await film_archive.collection.find_one({
        "channel_id": config.FILM_CHANNEL_ID, "message_id": int(message_id)
    })
    if not record:
        return await query.answer("Arşiv videosu bulunamadı. /filmscan çalıştırılmalı.", show_alert=True)
    try:
        await userbot.two.get_chat(config.FILM_CHANNEL_ID)
    except Exception as exc:
        logger.exception("SESSION2 cannot access the private film archive.")
        return await query.answer(
            "SESSION2 gizli film arşivine erişemiyor. SESSION2 hesabını arşiv kanalına ekleyip tekrar dene.",
            show_alert=True,
        )
    await query.answer("Klon için film hazırlanıyor...")
    status = await client.send_message(chat_id, "⏬ Film SESSION2 ile arşivden hazırlanıyor...")
    async with clones.lock:
        try:
            if clones.active_chat is not None and clones.active_chat != chat_id:
                return await status.edit_text("SESSION2 başka bir grupta yayın yapıyor. Daha sonra tekrar dene.")
            path, record = await film_archive.download(message_id, "two")
            duration = int(record.get("duration") or 0)
            if duration > config.DURATION_LIMIT:
                return await status.edit_text(
                    f"Video süre sınırını aşıyor ({config.DURATION_LIMIT // 60} dakika)."
                )
            title = display_title(record)
            track = Track(
                id=f"film_{message_id}",
                title=title[:100],
                duration=time.strftime("%H:%M:%S" if duration >= 3600 else "%M:%S", time.gmtime(duration)),
                duration_sec=duration,
                file_path=path,
                url="Özel Sancak Box",
                thumbnail=config.DEFAULT_THUMB,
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
                return await status.edit_text(f"➕ <b>{html.escape(title)}</b> klon yayın kuyruğuna eklendi.")
            await clones._play_item(item)
        except Exception as exc:
            logger.exception("Clone film catalogue playback failed.")
            await status.edit_text(f"Klon yayını başlatılamadı: {html.escape(str(exc)[:250])}")


async def _callback(client, query, clone=False):
    data = query.data.split(":")
    action = data[1]
    if action == "info":
        await query.answer()
        return await query.message.reply_text(_info_text())
    if action == "menu":
        await query.answer()
        return await _show_menu(query.message)
    if action == "list" and len(data) == 4:
        await query.answer("Arşiv listesi yükleniyor...")
        return await _show_page(query.message, int(data[3]), category=data[2])
    if action == "item" and len(data) == 5:
        await query.answer()
        return await _show_item(query.message, int(data[2]), int(data[4]))
    if action == "play" and len(data) == 3:
        if clone:
            return await _play_clone(client, query, int(data[2]))
        return await _play_main(query, int(data[2]))


@app.on_message(filters.command("film") & filters.group & ~app.bl_users)
async def film_catalog_command(_, message):
    if not config.FILM_CHANNEL_ID:
        return await message.reply_text("Gizli film arşivi ayarlanmamış. FILM_CHANNEL_ID değerini kontrol et.")
    await _show_menu(message, edit=False)


@app.on_callback_query(filters.regex(r"^fc:") & ~app.bl_users)
async def film_catalog_callback(client, query):
    await _callback(client, query, clone=False)


@app.on_callback_query(filters.regex(r"^film_catalog_info$") & ~app.bl_users)
async def film_catalog_info_callback(_, query):
    await query.answer()
    await query.message.reply_text(_info_text())


async def film_catalog_callback_clone(client, query):
    """Async Pyrogram callback wrapper for clone catalogue buttons."""
    await _callback(client, query, clone=True)


def register_clone(client):
    if getattr(client, "_film_catalog_registered", False):
        return
    client.add_handler(
        MessageHandler(film_catalog_command_clone, filters.command("film") & filters.group)
    )
    client.add_handler(
        CallbackQueryHandler(film_catalog_callback_clone, filters.regex(r"^fc:"))
    )
    client._film_catalog_registered = True


async def film_catalog_command_clone(client, message):
    if not config.FILM_CHANNEL_ID:
        return await message.reply_text("Film arşivi için FILM_CHANNEL_ID ayarı gerekli.")
    await _show_page(message, 0, edit=False)


for _clone in list(clones.clients.values()):
    register_clone(_clone)
