"""Button-driven film, franchise and TV-series catalogue for main and clone bots."""
import html
import time

from pyrogram import filters, types, enums, errors
from pyrogram.handlers import MessageHandler, CallbackQueryHandler

from anony import anon, app, config, db, film_archive, film_stream, logger, queue, userbot, clones
from anony.core.film_catalog import film_catalog, display_title
from anony.helpers import Media, Track

PAGE_SIZE = 8
TMDB_IMAGE = "https://image.tmdb.org/t/p/w500"
FILM_MENU_IMAGE = "https://yourimageshare.com/ib/646Zo4UEoO.jpg"
MOVIE_GENRES = {28:"Aksiyon",12:"Macera",16:"Animasyon",35:"Komedi",80:"Suç",99:"Belgesel",18:"Dram",10751:"Aile",14:"Fantastik",36:"Tarih",27:"Korku",10402:"Müzik",9648:"Gizem",10749:"Romantik",878:"Bilim Kurgu",53:"Gerilim",10752:"Savaş",37:"Vahşi Batı"}
SERIES_GENRES = {10759:"Aksiyon ve Macera",16:"Animasyon",35:"Komedi",80:"Suç",99:"Belgesel",18:"Dram",10751:"Aile",10762:"Çocuk",9648:"Gizem",10763:"Haber",10764:"Reality",10765:"Bilim Kurgu ve Fantastik",10766:"Pembe Dizi",10767:"Talk Show",10768:"Savaş ve Politika",37:"Vahşi Batı"}


def _menu_keyboard():
    return types.InlineKeyboardMarkup([
        [types.InlineKeyboardButton("🎬 Filmler", callback_data="fc:list:movie:0"),
         types.InlineKeyboardButton("📺 Diziler", callback_data="fc:list:series:0")],
        [types.InlineKeyboardButton("🎭 Film Türleri", callback_data="fc:genres:movie"),
         types.InlineKeyboardButton("📚 Dizi Türleri", callback_data="fc:genres:series")],
        [types.InlineKeyboardButton("🎞️ Film Serileri", callback_data="fc:list:franchise:0"),
         types.InlineKeyboardButton("🆕 Son Eklenenler", callback_data="fc:list:latest:0")],
        [types.InlineKeyboardButton("ℹ️ Nasıl kullanılır?", callback_data="fc:info")],
    ])


def _list_keyboard(category, page, groups, has_more):
    rows = []
    for item in groups:
        title = item["title"]
        if item["kind"] == "franchise":
            label = f"🎞️ {title[:34]} · {item['count']} Film"
            action = f"fc:group:franchise:{item['key']}"
        elif item["kind"] == "series":
            label = f"📺 {title[:42]}"
            action = f"fc:group:series:{item['key']}"
        else:
            count = len(item["records"])
            label = f"🎬 {title[:38]}" + (f" · {count} sürüm" if count > 1 else "")
            action = f"fc:group:movie:{item['key']}"
        rows.append([types.InlineKeyboardButton(label[:60], callback_data=action)])
    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️ Önceki", callback_data=f"fc:list:{category}:{page-1}"))
    if has_more:
        nav.append(types.InlineKeyboardButton("Sonraki ➡️", callback_data=f"fc:list:{category}:{page+1}"))
    if nav:
        rows.append(nav)
    rows.append([types.InlineKeyboardButton("🏠 Ana Menü", callback_data="fc:menu")])
    return types.InlineKeyboardMarkup(rows)


async def _show_genres(message, media_type):
    genres = MOVIE_GENRES if media_type == "movie" else SERIES_GENRES
    buttons = [
        types.InlineKeyboardButton(
            "🎭 " + title,
            callback_data="fc:list:" + media_type + "_genre_" + str(genre_id) + ":0"
        )
        for genre_id, title in genres.items()
    ]
    rows = [buttons[index:index + 2] for index in range(0, len(buttons), 2)]
    rows.append([types.InlineKeyboardButton("🏠 Ana Menü", callback_data="fc:menu")])
    heading = "🎭 FİLM TÜRLERİ" if media_type == "movie" else "📚 DİZİ TÜRLERİ"
    text = "<b>" + heading + "</b>\n\nGörüntülemek istediğin türü seç:"
    markup = types.InlineKeyboardMarkup(rows)
    try:
        return await message.edit_text(text, reply_markup=markup)
    except Exception:
        return await message.edit_caption(text, reply_markup=markup)


async def _show_menu(message, edit=False):
    text = (
        "🎬 <b>ELTİLER SİNEMA</b>\n\n"
        "Sancak Box film ve dizi kataloğuna hoş geldin.\n"
        "İzlemek istediğin kataloğu seç:"
    )
    if edit:
        try:
            return await message.edit_text(text, reply_markup=_menu_keyboard())
        except Exception:
            try:
                return await message.edit_caption(text, reply_markup=_menu_keyboard())
            except Exception:
                pass
    try:
        return await message.reply_photo(FILM_MENU_IMAGE, caption=text, reply_markup=_menu_keyboard())
    except Exception:
        logger.exception("Film menu image could not be sent; falling back to text menu.")
        return await message.reply_text(text, reply_markup=_menu_keyboard())


async def _show_page(message, category="movie", page=0, edit=True):
    groups, has_more, total = await film_catalog.page(category, page, PAGE_SIZE)
    labels = {
        "movie": "🎬 FİLMLER", "series": "📺 DİZİLER",
        "franchise": "🎞️ SERİ KATALOĞU", "latest": "🆕 SON EKLENENLER",
    }
    if category.startswith("movie_genre_"):
        heading = "🎬 " + MOVIE_GENRES.get(int(category.rsplit("_", 1)[1]), "Filmler")
    elif category.startswith("series_genre_"):
        heading = "📺 " + SERIES_GENRES.get(int(category.rsplit("_", 1)[1]), "Diziler")
    else:
        heading = labels.get(category, "KATALOG")
    if not groups:
        text = f"<b>{heading}</b>\n\nBu bölümde henüz eşleşmiş içerik bulunamadı. Yönetici /filmscan ile taramayı yenileyebilir."
    else:
        first = page * PAGE_SIZE + 1
        last = first + len(groups) - 1
        text = (
            f"<b>{heading}</b>\n"
            f"<i>{total} kayıt · {first}-{last} arası gösteriliyor</i>\n\n"
            "Görüntülemek için bir başlığa dokun:"
        )
    keyboard = _list_keyboard(category, page, groups, has_more)
    if edit:
        try:
            return await message.edit_text(text, reply_markup=keyboard)
        except Exception:
            try:
                return await message.edit_caption(text, reply_markup=keyboard)
            except Exception:
                pass
    return await message.reply_text(text, reply_markup=keyboard)


async def _show_group(message, category, key, edit=True):
    group = await film_catalog.group(category, key)
    if not group:
        text = "Bu katalog kaydı bulunamadı. Yönetici /filmscan çalıştırmalı."
        if edit:
            try:
                return await message.edit_text(text)
            except Exception:
                return await message.edit_caption(text)
        return await message.reply_text(text)

    if category == "series":
        seasons = sorted({int(record.get("season") or 0) for record in group["records"]})
        rows = []
        for season in seasons:
            count = sum(1 for record in group["records"] if int(record.get("season") or 0) == season)
            rows.append([types.InlineKeyboardButton(
                f"📺 {season}. Sezon · {count} Bölüm",
                callback_data=f"fc:season:{key}:{season}:0"
            )])
        title = f"📺 <b>{html.escape(group['title'])}</b>\n\nSezon seç:"
    else:
        films = group["films"] if category == "franchise" else [group]
        rows = []
        for film in films:
            year = next((record.get("year") for record in film["records"] if record.get("year")), None)
            count = len(film["records"])
            label = film["title"] + (f" ({year})" if year else "")
            if count > 1:
                label += f" · {count} sürüm"
            rows.append([types.InlineKeyboardButton(
                f"🎬 {label[:45]}",
                callback_data=f"fc:versions:{film['key']}"
            )])
        title = f"🎞️ <b>{html.escape(group['title'])}</b>\n\nSerideki filmler:" if category == "franchise" else (
            f"🎬 <b>{html.escape(group['title'])}</b>\n\nYayın sürümünü seç:"
        )
        if category == "movie" and len(group["records"]) == 1:
            rows[0][0] = types.InlineKeyboardButton(
                "▶️ İzle", callback_data=f"fc:play:{group['records'][0]['message_id']}"
            )
    first_record = (group.get("records") or [{}])[0]
    poster = first_record.get("poster_path")
    overview = first_record.get("overview")
    if poster and edit:
        try:
            await message.reply_photo(
                TMDB_IMAGE + poster,
                caption="<b>" + html.escape(group["title"]) + "</b>\n\n" + html.escape((overview or "Açıklama bulunmuyor.")[:850]),
            )
        except Exception:
            logger.exception("Catalogue poster could not be sent.")
    rows.append([types.InlineKeyboardButton("⬅️ Kataloğa dön", callback_data="fc:menu")])
    markup = types.InlineKeyboardMarkup(rows)
    if edit:
        return await message.edit_text(title, reply_markup=markup)
    return await message.reply_text(title, reply_markup=markup)


async def _show_versions(message, key):
    records = await film_catalog.versions(key)
    if not records:
        return await message.edit_text("Bu filmin yayın sürümü bulunamadı.")
    rows = []
    for record in records:
        height = record.get("height")
        quality = f"{height}p" if height else "Kalite bilgisi yok"
        size = int(record.get("file_size") or 0)
        size_label = f"{size / (1024*1024):.0f} MB" if size else ""
        label = " · ".join(part for part in (quality, size_label) if part)
        rows.append([types.InlineKeyboardButton(
            f"▶️ {label or 'Yayın sürümü'}",
            callback_data=f"fc:play:{record['message_id']}"
        )])
    rows.append([types.InlineKeyboardButton("⬅️ Geri", callback_data="fc:menu")])
    text = "🎬 <b>Yayın seçenekleri</b>\n\nİzlemek istediğin sürümü seç:"
    markup = types.InlineKeyboardMarkup(rows)
    try:
        await message.edit_text(text, reply_markup=markup)
    except Exception:
        await message.edit_caption(text, reply_markup=markup)


async def _show_season(message, key, season, page=0):
    group, records, has_more, total = await film_catalog.episodes(key, season, page, PAGE_SIZE)
    if not group:
        return await message.edit_text("Dizi veya sezon bulunamadı.")
    rows = []
    for record in records:
        episode = int(record.get("episode") or 0)
        rows.append([types.InlineKeyboardButton(
            f"▶️ {episode}. Bölüm",
            callback_data=f"fc:play:{record['message_id']}"
        )])
    nav = []
    if page:
        nav.append(types.InlineKeyboardButton("⬅️ Önceki", callback_data=f"fc:season:{key}:{season}:{page-1}"))
    if has_more:
        nav.append(types.InlineKeyboardButton("Sonraki ➡️", callback_data=f"fc:season:{key}:{season}:{page+1}"))
    if nav:
        rows.append(nav)
    rows.append([types.InlineKeyboardButton("⬅️ Sezonlara dön", callback_data=f"fc:group:series:{key}")])
    text = (
        f"📺 <b>{html.escape(group['title'])}</b> · {season}. Sezon\n"
        f"<i>{total} bölüm · Sayfa {page+1}</i>\n\nBölüm seç:"
    )
    markup = types.InlineKeyboardMarkup(rows)
    try:
        await message.edit_text(text, reply_markup=markup)
    except Exception:
        await message.edit_caption(text, reply_markup=markup)


async def _play_main(query, message_id):
    chat_id = query.message.chat.id
    if query.message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
        return await query.answer("Film yalnızca grup görüntülü sohbetinde oynatılabilir.", show_alert=True)
    record = await film_archive.collection.find_one({"channel_id": config.FILM_CHANNEL_ID, "message_id": int(message_id)})
    if not record:
        return await query.answer("İçerik Sancak Box'ta bulunamadı. Lütfen yöneticiden destek iste.", show_alert=True)
    if not userbot.one or not config.SESSION1:
        return await query.answer("SESSION1 hazır değil.", show_alert=True)
    await query.answer("Film hazırlanıyor...")
    status = await app.send_message(chat_id, "⏬ Film Sancak Box üzerinden getiriliyor...")
    try:
        chat = await app.get_chat(chat_id)
        invite = chat.username or chat.invite_link
        if not invite:
            invite = await app.export_chat_invite_link(chat_id)
        try:
            await userbot.one.join_chat(invite)
        except errors.UserAlreadyParticipant:
            pass
        duration = int(record.get("duration") or 0)
        if duration > config.DURATION_LIMIT:
            return await status.edit_text(f"Video süre sınırını aşıyor ({config.DURATION_LIMIT // 60} dakika).")
        path = await film_stream.open_stream(userbot.one, message_id, record)
        title = display_title(record)
        media = Media(
            id=f"film_{message_id}",
            duration=time.strftime("%H:%M:%S" if duration >= 3600 else "%M:%S", time.gmtime(duration)),
            duration_sec=duration, file_path=path, message_id=status.id,
            title=title[:100], url="Sancak Box",
            user=query.from_user.mention if query.from_user else "Kullanıcı", video=True,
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
    record = await film_archive.collection.find_one({"channel_id": config.FILM_CHANNEL_ID, "message_id": int(message_id)})
    if not record:
        return await query.answer("İçerik Sancak Box'ta bulunamadı. Lütfen yöneticiden destek iste.", show_alert=True)
    try:
        await userbot.two.get_chat(config.FILM_CHANNEL_ID)
    except Exception:
        logger.exception("SESSION2 cannot access the private film archive.")
        return await query.answer("Sancak Box içerik kaynağına erişilemiyor. Lütfen daha sonra tekrar dene.", show_alert=True)
    await query.answer("Klon için film hazırlanıyor...")
    status = await client.send_message(chat_id, "⏬ Film Sancak Box üzerinden getiriliyor...")
    async with clones.lock:
        try:
            if clones.active_chat is not None and clones.active_chat != chat_id:
                return await status.edit_text("SESSION2 başka bir grupta yayın yapıyor. Daha sonra tekrar dene.")
            duration = int(record.get("duration") or 0)
            if duration > config.DURATION_LIMIT:
                return await status.edit_text(f"Video süre sınırını aşıyor ({config.DURATION_LIMIT // 60} dakika).")
            path = await film_stream.open_stream(userbot.two, message_id, record)
            title = display_title(record)
            track = Track(
                id=f"film_{message_id}", title=title[:100],
                duration=time.strftime("%H:%M:%S" if duration >= 3600 else "%M:%S", time.gmtime(duration)),
                duration_sec=duration, file_path=path, url="Sancak Box",
                thumbnail=config.DEFAULT_THUMB,
                user=query.from_user.mention if query.from_user else "Kullanıcı", video=True,
            )
            item = {"client": client, "chat_id": chat_id, "track": track, "file_path": path,
                    "video": True, "status": status, "requester": track.user}
            if clones.active_chat == chat_id:
                clones.pending.append(item)
                return await status.edit_text(f"➕ <b>{html.escape(title)}</b> klon yayın kuyruğuna eklendi.")
            await clones._play_item(item)
        except Exception as exc:
            logger.exception("Clone film catalogue playback failed.")
            await status.edit_text(f"Klon yayını başlatılamadı: {html.escape(str(exc)[:250])}")


async def _callback(client, query, clone=False):
    parts = query.data.split(":")
    action = parts[1]
    if action == "info":
        await query.answer()
        return await query.message.reply_text(
            "🎬 <b>ELTİLER SİNEMA</b>\nFilmler, diziler, sezonlar ve film serileri tek katalogda."
        )
    if action == "menu":
        await query.answer()
        return await _show_menu(query.message, edit=True)
    if action == "genres" and len(parts) == 3:
        await query.answer()
        return await _show_genres(query.message, parts[2])
    if action == "list" and len(parts) == 4:
        await query.answer("Katalog yükleniyor...")
        return await _show_page(query.message, parts[2], int(parts[3]))
    if action == "group" and len(parts) == 4:
        await query.answer()
        return await _show_group(query.message, parts[2], parts[3])
    if action == "versions" and len(parts) == 3:
        await query.answer()
        return await _show_versions(query.message, parts[2])
    if action == "season" and len(parts) == 5:
        await query.answer()
        return await _show_season(query.message, parts[2], int(parts[3]), int(parts[4]))
    if action == "play" and len(parts) == 3:
        if clone:
            return await _play_clone(client, query, int(parts[2]))
        return await _play_main(query, int(parts[2]))


@app.on_message(filters.command("film") & filters.group & ~app.bl_users)
async def film_catalog_command(_, message):
    if not config.FILM_CHANNEL_ID:
        return await message.reply_text("Sancak Box içerik kaynağı henüz yapılandırılmamış.")
    await _show_menu(message, edit=False)


@app.on_callback_query(filters.regex(r"^fc:") & ~app.bl_users)
async def film_catalog_callback(client, query):
    await _callback(client, query, clone=False)


async def film_catalog_callback_clone(client, query):
    await _callback(client, query, clone=True)


def register_clone(client):
    if getattr(client, "_film_catalog_registered", False):
        return
    client.add_handler(MessageHandler(film_catalog_command_clone, filters.command("film") & filters.group))
    client.add_handler(CallbackQueryHandler(film_catalog_callback_clone, filters.regex(r"^fc:")))
    client._film_catalog_registered = True


async def film_catalog_command_clone(client, message):
    if not config.FILM_CHANNEL_ID:
        return await message.reply_text("Sancak Box içerik kaynağı henüz yapılandırılmamış.")
    await _show_menu(message, edit=False)
