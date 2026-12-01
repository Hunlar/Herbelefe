"""TMDB film/series search with private Telegram archive playback."""
import html
import time

from pyrogram import filters, types, enums, errors

from anony import anon, app, config, db, film_archive, film_stream, queue, userbot
from anony.helpers import Media

TMDB_IMAGE = "https://image.tmdb.org/t/p/w500"


def _year(item, media_type):
    value = item.get("release_date") if media_type == "movie" else item.get("first_air_date")
    return int(value[:4]) if value and value[:4].isdigit() else None


def _title(item, media_type):
    return (item.get("title") if media_type == "movie" else item.get("name")) or "İsimsiz içerik"


def _media_label(media_type):
    return "film" if media_type == "movie" else "dizi"


async def _search(message, media_type):
    if len(message.command) < 2:
        return await message.reply_text(f"Kullanım: /{_media_label(media_type)} içerik adı")
    if not config.TMDB_API_KEY:
        return await message.reply_text("TMDB_API_KEY Heroku Config Vars bölümünde eksik.")
    if not config.FILM_CHANNEL_ID:
        return await message.reply_text("Sancak Box içerik kaynağı henüz yapılandırılmamış.")
    query = " ".join(message.command[1:]).strip()
    status = await message.reply_text("🔎 TMDB kataloğunda aranıyor...")
    endpoint = "/search/movie" if media_type == "movie" else "/search/tv"
    data = await film_archive.tmdb(endpoint, {"query": query, "page": 1, "include_adult": "false"})
    results = (data or {}).get("results", [])[:8]
    if not results:
        return await status.edit_text("Sonuç bulunamadı. Başka bir isim dene.")
    rows = []
    for item in results:
        title = _title(item, media_type)
        year = _year(item, media_type)
        rows.append([types.InlineKeyboardButton(
            f"{title[:38]} · {year or 'Yıl yok'}",
            callback_data=f"catalog:{media_type}:{item['id']}"
        )])
    await status.edit_text("Bir film veya dizi seç:", reply_markup=types.InlineKeyboardMarkup(rows))


@app.on_message(filters.command("film_old") & filters.group & ~app.bl_users)
async def film_search(_, message):
    await _search(message, "movie")


async def _search_all(message):
    if len(message.command) < 2:
        return await message.reply_text("Kullanım: /Hplay içerik adı")
    if not config.TMDB_API_KEY or not config.FILM_CHANNEL_ID:
        return await message.reply_text("TMDB_API_KEY veya Sancak Box içerik kaynağı ayarı eksik.")
    query = " ".join(message.command[1:]).strip()
    status = await message.reply_text("🔎 Film ve dizi kataloğunda aranıyor...")
    data = await film_archive.tmdb("/search/multi", {"query": query, "page": 1, "include_adult": "false"})
    results = [item for item in (data or {}).get("results", []) if item.get("media_type") in ("movie", "tv")][:8]
    if not results:
        return await status.edit_text("Film veya dizi bulunamadı. Başka bir isim dene.")
    rows = []
    for item in results:
        media_type = item["media_type"]
        title = _title(item, media_type)
        year = _year(item, media_type)
        icon = "🎬" if media_type == "movie" else "📺"
        rows.append([types.InlineKeyboardButton(
            f"{icon} {title[:34]} · {year or 'Yıl yok'}",
            callback_data=f"catalog:{media_type}:{item['id']}"
        )])
    await status.edit_text("Bir film veya dizi seç:", reply_markup=types.InlineKeyboardMarkup(rows))


@app.on_message(filters.command(["hplay"]) & filters.group & ~app.bl_users)
async def hplay_search(_, message):
    await _search_all(message)


@app.on_message(filters.command("dizi") & filters.group & ~app.bl_users)
async def series_search(_, message):
    await _search(message, "tv")


async def _show_archive_choices(message, media_type, data):
    title = _title(data, media_type)
    year = _year(data, media_type)
    matches = await film_archive.find_matches(title, year)
    if not matches:
        return await message.edit_text(
            f"🎞 <b>{html.escape(title)}</b> ({year or 'Yıl bilinmiyor'})\n\n"
            "Bu içerik şu anda Sancak Box kataloğunda bulunamadı."
        )
    rows = []
    for record in matches:
        archive_title = record.get("title", "Video")
        score = record.get("_match_score")
        exact = record.get("title_norm") == __import__("anony.core.film_archive", fromlist=["normalize_title"]).normalize_title(title)
        label = f"▶ {archive_title[:38]}"
        if record.get("year"):
            label += f" ({record['year']})"
        rows.append([types.InlineKeyboardButton(
            label[:60],
            callback_data=f"filmplay:{media_type}:{data['id']}:{record['message_id']}"
        )])
        if exact and len(matches) == 1:
            await film_archive.save_mapping(media_type, data["id"], record, title, year)
    poster = data.get("poster_path")
    caption = (
        f"🎬 <b>{html.escape(title)}</b> ({year or 'Yıl bilinmiyor'})\n\n"
        f"{html.escape((data.get('overview') or 'Açıklama bulunmuyor.')[:700])}\n\n"
        "Sancak Box üzerinden sunulan yayın sürümünü seç:"
    )
    keyboard = types.InlineKeyboardMarkup(rows)
    if poster:
        try:
            await message.reply_photo(f"{TMDB_IMAGE}{poster}", caption=caption, reply_markup=keyboard)
            return await message.delete()
        except Exception:
            pass
    await message.edit_text(caption, reply_markup=keyboard)


@app.on_callback_query(filters.regex(r"^catalog:(movie|tv):\d+$") & ~app.bl_users)
async def catalog_select(_, query):
    _, media_type, item_id = query.data.split(":", 2)
    await query.answer("Sancak Box kataloğundaki içerik eşleştiriliyor...")
    endpoint = f"/{'movie' if media_type == 'movie' else 'tv'}/{item_id}"
    data = await film_archive.tmdb(endpoint)
    if not data:
        return await query.message.edit_text("TMDB bilgisi alınamadı.")
    await _show_archive_choices(query.message, media_type, data)


@app.on_callback_query(filters.regex(r"^filmplay:(movie|tv):\d+:\d+$") & ~app.bl_users)
async def film_play_callback(_, query):
    if query.message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        return await query.answer("Bu işlem grup sohbetinde kullanılabilir.", show_alert=True)
    _, media_type, tmdb_id, archive_message_id = query.data.split(":")
    await query.answer("Video hazırlanıyor...")
    status = await app.send_message(query.message.chat.id, "⏬ Film Sancak Box üzerinden getiriliyor...")
    try:
        details = await film_archive.tmdb(
            f"/{'movie' if media_type == 'movie' else 'tv'}/{tmdb_id}"
        )
        if not details:
            return await status.edit_text("TMDB bilgisi alınamadı.")
        title = _title(details, media_type)
        year = _year(details, media_type)
        mapping_record = await film_archive.collection.find_one({
            "channel_id": config.FILM_CHANNEL_ID, "message_id": int(archive_message_id)
        })
        if not mapping_record:
            return await status.edit_text("İçerik Sancak Box'ta bulunamadı. Lütfen yöneticiden destek iste.")
        assistant = userbot.one
        if not assistant:
            return await status.edit_text("SESSION1 yapılandırılmamış.")
        chat = await app.get_chat(query.message.chat.id)
        invite = chat.username or chat.invite_link
        if not invite:
            invite = await app.export_chat_invite_link(chat.id)
        try:
            await assistant.join_chat(invite)
        except errors.UserAlreadyParticipant:
            pass
        duration = int(mapping_record.get("duration") or 0)
        if duration > config.DURATION_LIMIT:
            return await status.edit_text(
                f"Video süre sınırını aşıyor ({config.DURATION_LIMIT // 60} dakika)."
            )
        path = await film_stream.open_stream(assistant, archive_message_id, mapping_record)
        media = Media(
            id=f"film_{archive_message_id}",
            duration=time.strftime("%H:%M:%S" if duration >= 3600 else "%M:%S", time.gmtime(duration)),
            duration_sec=duration,
            file_path=path,
            message_id=status.id,
            title=title[:100],
            url="Sancak Box",
            user=query.from_user.mention if query.from_user else "Kullanıcı",
            video=True,
        )
        position = queue.add(chat.id, media)
        if position != 0 or await db.get_call(chat.id):
            return await status.edit_text(
                f"➕ <b>{html.escape(title)}</b> kuyruğa eklendi. Sıra: {position}"
            )
        await anon.play_media(chat.id, status, media)
        try:
            await film_archive.save_mapping(media_type, tmdb_id, mapping_record, title, year)
        except Exception:
            pass
    except Exception as exc:
        from anony import logger
        logger.exception("Film playback failed.")
        await status.edit_text(f"Yayın başlatılamadı: {html.escape(str(exc)[:250])}")


@app.on_message(filters.command("filmscan") & filters.user(config.OWNER_ID))
async def filmscan_command(_, message):
    status = await message.reply_text("🔎 Özel film arşivi taranıyor...")
    try:
        scanned, indexed = await film_archive.scan_history()
        total = await film_archive.stats()
        from anony.core.film_catalog import film_catalog
        checked, matched = await film_catalog.enrich_all()
        await status.edit_text(
            "✅ <b>Arşiv ve TMDB taraması tamamlandı.</b>\n"
            f"Kontrol edilen mesaj: <code>{scanned}</code>\n"
            f"Video kaydı bulunan mesaj: <code>{indexed}</code>\n"
            f"MongoDB toplam video kaydı: <code>{total}</code>\n"
            f"TMDB eşleştirmesi: <code>{matched}/{checked}</code>"
        )
    except Exception as exc:
        await status.edit_text(f"❌ Tarama başarısız: <code>{type(exc).__name__}</code>")


@app.on_message(filters.command("filmstats") & filters.user(config.OWNER_ID))
async def filmstats_command(_, message):
    total = await film_archive.stats()
    await message.reply_text(f"🎞 Arşivde kayıtlı video: <code>{total}</code>")
