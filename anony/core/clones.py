import asyncio
import logging
import time
from pathlib import Path

import aiohttp
from pyrogram import Client, filters, types, enums, errors
from anony.core.start_text import format_bot_message
from pyrogram.handlers import MessageHandler, CallbackQueryHandler
from pytgcalls import PyTgCalls, types as call_types, exceptions

from anony import app, config, db, film_archive, film_stream, lang, logger, userbot, yt
from anony.helpers import Track
from anony.core.youtube_stream import youtube_stream
from anony.core.message_cleanup import delete_after
from anony.core.ai_assistant import eltiler_ai, is_ai_triggered
from anony.core.start_text import format_start_caption

class StyledCloneClient(Client):
    """Clone client that applies the shared visual style to outgoing messages."""

    def _styled(self, value):
        return format_bot_message(value, getattr(self, "clone_name", "Müzik Bot"))

    async def send_message(self, chat_id, text, *args, **kwargs):
        if kwargs.get("entities") is None:
            text = self._styled(text)
        return await super().send_message(chat_id, text, *args, **kwargs)

    async def send_photo(self, *args, **kwargs):
        if kwargs.get("caption") is not None and kwargs.get("caption_entities") is None:
            kwargs["caption"] = self._styled(kwargs["caption"])
        return await super().send_photo(*args, **kwargs)

    async def send_video(self, *args, **kwargs):
        if kwargs.get("caption") is not None and kwargs.get("caption_entities") is None:
            kwargs["caption"] = self._styled(kwargs["caption"])
        return await super().send_video(*args, **kwargs)

    async def send_audio(self, *args, **kwargs):
        if kwargs.get("caption") is not None and kwargs.get("caption_entities") is None:
            kwargs["caption"] = self._styled(kwargs["caption"])
        return await super().send_audio(*args, **kwargs)

    async def send_document(self, *args, **kwargs):
        if kwargs.get("caption") is not None and kwargs.get("caption_entities") is None:
            kwargs["caption"] = self._styled(kwargs["caption"])
        return await super().send_document(*args, **kwargs)

    async def send_animation(self, *args, **kwargs):
        if kwargs.get("caption") is not None and kwargs.get("caption_entities") is None:
            kwargs["caption"] = self._styled(kwargs["caption"])
        return await super().send_animation(*args, **kwargs)

    async def edit_message_text(self, chat_id, message_id, text, *args, **kwargs):
        if kwargs.get("entities") is None:
            text = self._styled(text)
        return await super().edit_message_text(chat_id, message_id, text, *args, **kwargs)

    async def edit_message_caption(self, chat_id, message_id, *args, **kwargs):
        if kwargs.get("caption") is not None and kwargs.get("caption_entities") is None:
            kwargs["caption"] = self._styled(kwargs["caption"])
        return await super().edit_message_caption(chat_id, message_id, *args, **kwargs)


class CloneManager:
    """Runs BotFather-created clone bots on the same Heroku worker."""

    def __init__(self):
        self.clients = {}
        self.calls = None
        self.active_chat = None
        self.pending = []
        self.current_client = None
        self.current_item = None
        self.lock = asyncio.Lock()
        self.collection = db.db.clones

    async def broadcast_announcement(self, source_message, copy=True):
        """Republish one announcement to every registered clone group."""
        sent = failed = 0
        media_path = None
        has_media = any((
            source_message.photo, source_message.video, source_message.animation,
            source_message.document, source_message.audio, source_message.voice,
            source_message.video_note,
        ))
        if has_media:
            media_path = await source_message.download()
            if not media_path:
                return 0, len(self.clients)

        try:
            async for entry in self.collection.database.clone_chats.find({}):
                bot_id = int(entry.get("bot_id", 0))
                chat_id = int(entry.get("chat_id", 0))
                client = self.clients.get(bot_id)
                if not client or not chat_id:
                    continue
                try:
                    markup = source_message.reply_markup
                    if source_message.text:
                        await client.send_message(
                            chat_id, source_message.text,
                            entities=source_message.entities,
                            reply_markup=markup,
                            disable_web_page_preview=not bool(source_message.web_page),
                        )
                    else:
                        caption = source_message.caption or ""
                        common = {
                            "chat_id": chat_id,
                            "caption": caption,
                            "caption_entities": source_message.caption_entities,
                            "reply_markup": markup,
                        }
                        if source_message.photo:
                            await client.send_photo(photo=media_path, **common)
                        elif source_message.video:
                            await client.send_video(video=media_path, **common)
                        elif source_message.animation:
                            await client.send_animation(animation=media_path, **common)
                        elif source_message.document:
                            await client.send_document(document=media_path, **common)
                        elif source_message.audio:
                            await client.send_audio(audio=media_path, **common)
                        elif source_message.voice:
                            await client.send_voice(voice=media_path, **common)
                        elif source_message.video_note:
                            await client.send_video_note(chat_id, media_path)
                        else:
                            raise ValueError("Bu duyuru türü klon bot tarafından yeniden yayınlanamıyor.")
                    sent += 1
                    await asyncio.sleep(0.25)
                except errors.FloodWait as wait:
                    await asyncio.sleep(wait.value + 1)
                    try:
                        if source_message.text:
                            await client.send_message(
                                chat_id, source_message.text,
                                entities=source_message.entities,
                                reply_markup=source_message.reply_markup,
                                disable_web_page_preview=not bool(source_message.web_page),
                            )
                        elif source_message.photo:
                            await client.send_photo(chat_id, media_path, caption=source_message.caption or "",
                                                    caption_entities=source_message.caption_entities,
                                                    reply_markup=source_message.reply_markup)
                        elif source_message.video:
                            await client.send_video(chat_id, media_path, caption=source_message.caption or "",
                                                    caption_entities=source_message.caption_entities,
                                                    reply_markup=source_message.reply_markup)
                        else:
                            raise RuntimeError("FloodWait sonrası bu medya türü yeniden denenemedi.")
                        sent += 1
                    except Exception:
                        failed += 1
                        logger.exception("Clone announcement retry failed for bot=%s chat=%s", bot_id, chat_id)
                except Exception as exc:
                    failed += 1
                    logger.exception("Clone announcement delivery failed for bot=%s chat=%s", bot_id, chat_id)
                    if exc.__class__.__name__ in ("ChatWriteForbidden", "PeerIdInvalid", "UserBannedInChannel"):
                        await self.collection.database.clone_chats.delete_one(
                            {"bot_id": bot_id, "chat_id": chat_id}
                        )
            return sent, failed
        finally:
            if media_path:
                try:
                    Path(media_path).unlink(missing_ok=True)
                except OSError:
                    logger.warning("Could not remove temporary broadcast media: %s", media_path)

    async def ai_chat_handler(self, client, message):
        """Run the Sancak AI on messages received by this clone client."""
        if not message.from_user or message.from_user.is_bot:
            return
        text = (message.text or "").strip()
        if not text or text.startswith("/"):
            return
        if message.outgoing:
            return
        if not is_ai_triggered(message, client.me, names=("Sancak", "Seyhan")):
            return
        await eltiler_ai.reply(message, persona="sancak")

    async def validate_token(self, token):
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(f"https://api.telegram.org/bot{token}/getMe") as response:
                data = await response.json(content_type=None)
        if not data.get("ok") or not data.get("result", {}).get("is_bot"):
            raise ValueError("BotFather token geçersiz.")
        return data["result"]

    async def add(self, token, owner_id):
        me = await self.validate_token(token)
        await self.collection.update_one(
            {"_id": int(me["id"])},
            {"$set": {"token": token, "username": me.get("username"),
                      "first_name": me.get("first_name"), "owner_id": owner_id,
                      "enabled": True}},
            upsert=True,
        )
        await self.start_one(token, me)
        return me

    async def start_one(self, token, me=None):
        info = me or await self.validate_token(token)
        bot_id = int(info["id"])
        if bot_id in self.clients:
            return self.clients[bot_id]
        client = StyledCloneClient(
            name=f"clone_{bot_id}",
            api_id=config.API_ID,
            api_hash=config.API_HASH,
            bot_token=token,
            in_memory=True,
            workers=2,
            max_concurrent_transmissions=2,
            parse_mode=enums.ParseMode.HTML,
        )
        client.add_handler(MessageHandler(self.start_handler, filters.command("start")))
        client.add_handler(MessageHandler(self.new_member_handler, filters.new_chat_members))
        client.add_handler(
            MessageHandler(self.voice_chat_notice_handler, filters.service & filters.group),
            group=-1,
        )
        client.add_handler(MessageHandler(self.track_group_handler, filters.group), group=10)
        client.add_handler(
            MessageHandler(self.ai_chat_handler, filters.group & filters.text),
            group=20,
        )
        client.add_handler(MessageHandler(self.play_handler, filters.command(["play", "vplay", "video"])))
        client.add_handler(MessageHandler(self.film_search_handler, filters.command(["dizi", "hplay"])))
        client.add_handler(MessageHandler(self.stop_handler, filters.command(["stop", "end"])))
        client.add_handler(MessageHandler(self.pause_handler, filters.command("pause")))
        client.add_handler(MessageHandler(self.resume_handler, filters.command("resume")))
        client.add_handler(MessageHandler(self.skip_handler, filters.command(["skip", "next"])))
        client.add_handler(MessageHandler(self.queue_handler, filters.command(["queue", "playing"])))
        client.add_handler(CallbackQueryHandler(self.control_handler, filters.regex(r"^clone:")))
        client.add_handler(CallbackQueryHandler(self.film_callback_handler, filters.regex(r"^clonefilm:")))
        client.clone_id = bot_id
        client.add_handler(
            MessageHandler(
                self.delete_group_command_handler,
                filters.regex(r"^/[A-Za-z0-9_]+(?:@[A-Za-z0-9_]+)?(?:\s|$)") & filters.group,
            ),
            group=-1,
        )
        await client.start()
        try:
            await client.set_bot_commands([
                types.BotCommand("start", "Ana menüyü aç"),
                types.BotCommand("help", "Yardım ve komutlar"),
                types.BotCommand("play", "Şarkı veya bağlantı oynat"),
                types.BotCommand("vplay", "Video oynat"),
                types.BotCommand("film", "Film ve dizi kataloğu"),
                types.BotCommand("hplay", "Film veya dizi ara"),
                types.BotCommand("dizi", "Dizi ara"),
                types.BotCommand("pause", "Yayını duraklat"),
                types.BotCommand("resume", "Yayına devam et"),
                types.BotCommand("skip", "Sonraki içeriğe geç"),
                types.BotCommand("stop", "Yayını durdur"),
                types.BotCommand("queue", "Yayın sırasını göster"),
                types.BotCommand("settings", "Grup ayarları"),
            ])
        except Exception:
            logger.exception("Could not register command menu for clone bot %s", bot_id)
        client.clone_username = info.get("username")
        client.clone_name = info.get("first_name") or "Müzik Bot"
        self.clients[bot_id] = client
        try:
            from anony.plugins.film_catalog import register_clone
            register_clone(client)
        except ImportError:
            # Plugin modules are loaded after the initial clone boot.
            pass
        logger.info("Clone bot started: @%s", info.get("username"))
        return client

    async def boot(self):
        if config.SESSION2:
            self.calls = PyTgCalls(userbot.two, cache_duration=100)
            await self.calls.start()
            self.calls.on_update()(self.call_update)
        async for doc in self.collection.find({"enabled": True}):
            try:
                await self.start_one(doc["token"], {
                    "id": doc["_id"], "username": doc.get("username"),
                    "first_name": doc.get("first_name")
                })
            except Exception:
                logger.exception("Could not start clone bot %s", doc.get("username"))


    async def film_search_handler(self, client, message):
        if not self.calls or not config.SESSION2:
            return await message.reply_text("Klon asistanı henüz yapılandırılmadı.")
        if message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
            return await message.reply_text("Bu komutu grupta kullan.")
        if len(message.command) < 2:
            return await message.reply_text("Kullanım: /film film adı veya /dizi dizi adı")
        if not config.TMDB_API_KEY or not config.FILM_CHANNEL_ID:
            return await message.reply_text("TMDB_API_KEY veya FILM_CHANNEL_ID ayarı eksik.")
        command = message.command[0].lower()
        media_type = "multi" if command == "hplay" else ("movie" if command == "film" else "tv")
        query = " ".join(message.command[1:])
        status = await message.reply_text("🔎 Film ve dizi kataloğunda aranıyor..." if media_type == "multi" else "🔎 TMDB kataloğunda aranıyor...")
        endpoint = "/search/multi" if media_type == "multi" else ("/search/movie" if media_type == "movie" else "/search/tv")
        data = await film_archive.tmdb(endpoint, {"query": query, "page": 1, "include_adult": "false"})
        results = (data or {}).get("results", [])
        if media_type == "multi":
            results = [item for item in results if item.get("media_type") in ("movie", "tv")]
        results = results[:8]
        if not results:
            return await status.edit_text("Film veya dizi bulunamadı.")
        rows = []
        for result in results:
            item_type = result.get("media_type") if media_type == "multi" else media_type
            title = result.get("title") if item_type == "movie" else result.get("name")
            date = result.get("release_date") if item_type == "movie" else result.get("first_air_date")
            year = date[:4] if date else "Yıl yok"
            icon = "🎬" if item_type == "movie" else "📺"
            rows.append([types.InlineKeyboardButton(
                f"{icon} {(title or 'İsimsiz')[:34]} · {year}",
                callback_data=f"clonefilm:catalog:{item_type}:{result['id']}"
            )])
        await status.edit_text("Bir film veya dizi seç:", reply_markup=types.InlineKeyboardMarkup(rows))

    async def film_callback_handler(self, client, query):
        parts = query.data.split(":")
        if len(parts) == 4 and parts[1] == "catalog":
            _, _, media_type, tmdb_id = parts
            await query.answer("Arşivde aranıyor...")
            endpoint = f"/{'movie' if media_type == 'movie' else 'tv'}/{tmdb_id}"
            data = await film_archive.tmdb(endpoint)
            if not data:
                return await query.message.edit_text("TMDB bilgisi alınamadı.")
            title = (data.get("title") if media_type == "movie" else data.get("name")) or "İsimsiz"
            date = data.get("release_date") if media_type == "movie" else data.get("first_air_date")
            year = int(date[:4]) if date and date[:4].isdigit() else None
            matches = await film_archive.find_matches(title, year)
            if not matches:
                return await query.message.edit_text(f"<b>{title}</b> arşivde bulunamadı. Yönetici /filmscan çalıştırmalı.")
            rows = []
            for record in matches:
                label = record.get("title", "Video")[:48]
                if record.get("year"):
                    label += f" ({record['year']})"
                rows.append([types.InlineKeyboardButton(
                    f"▶ {label}"[:60],
                    callback_data=f"clonefilm:play:{media_type}:{tmdb_id}:{record['message_id']}"
                )])
            caption = f"🎬 <b>{title}</b> ({year or 'Yıl bilinmiyor'})\nArşivdeki video sürümünü seç:"
            poster = data.get("poster_path")
            if poster:
                try:
                    await query.message.reply_photo(
                        f"https://image.tmdb.org/t/p/w500{poster}",
                        caption=caption,
                        reply_markup=types.InlineKeyboardMarkup(rows)
                    )
                    return await query.message.delete()
                except Exception:
                    pass
            return await query.message.edit_text(caption, reply_markup=types.InlineKeyboardMarkup(rows))

        if len(parts) == 5 and parts[1] == "play":
            _, _, media_type, tmdb_id, archive_message_id = parts
            if not config.SESSION2 or not self.calls:
                return await query.answer("SESSION2 hazır değil.", show_alert=True)
            chat_id = query.message.chat.id
            if self.active_chat is not None and self.active_chat != chat_id:
                return await query.answer("SESSION2 başka bir grupta yayında.", show_alert=True)
            await query.answer("Video hazırlanıyor...")
            status = await client.send_message(chat_id, "⏩ Film akışı hazırlanıyor...")
            async with self.lock:
                try:
                    details = await film_archive.tmdb(
                        f"/{'movie' if media_type == 'movie' else 'tv'}/{tmdb_id}"
                    )
                    if not details:
                        return await status.edit_text("TMDB bilgisi alınamadı.")
                    title = (details.get("title") if media_type == "movie" else details.get("name")) or "İsimsiz"
                    date = details.get("release_date") if media_type == "movie" else details.get("first_air_date")
                    year = int(date[:4]) if date and date[:4].isdigit() else None
                    record = await film_archive.collection.find_one({
                        "channel_id": config.FILM_CHANNEL_ID,
                        "message_id": int(archive_message_id),
                    })
                    if not record:
                        return await status.edit_text("Arşiv videosu bulunamadı. /filmscan çalıştırılmalı.")
                    duration = int(record.get("duration") or 0)
                    if duration > config.DURATION_LIMIT:
                        return await status.edit_text(f"Video süre sınırını aşıyor ({config.DURATION_LIMIT // 60} dakika).")
                    path = await film_stream.open_stream(userbot.two, archive_message_id, record)
                    track = Track(
                        id=f"film_{archive_message_id}",
                        title=title[:100],
                        duration=time.strftime("%H:%M:%S" if duration >= 3600 else "%M:%S", time.gmtime(duration)),
                        duration_sec=duration,
                        file_path=path,
                        url=f"TMDB:{tmdb_id}",
                        thumbnail=(f"https://image.tmdb.org/t/p/w500{details['poster_path']}" if details.get("poster_path") else config.DEFAULT_THUMB),
                        user=query.from_user.mention if query.from_user else "Kullanıcı",
                        video=True,
                    )
                    item = {"client": client, "chat_id": chat_id, "track": track,
                            "file_path": path, "video": True, "status": status,
                            "requester": track.user}
                    if self.active_chat == chat_id:
                        self.pending.append(item)
                        return await status.edit_text(f"➕ <b>{title}</b> klon yayın kuyruğuna eklendi.")
                    await self._play_item(item)
                    await film_archive.save_mapping(media_type, tmdb_id, record, title, year)
                except Exception as exc:
                    logger.exception("Clone film playback failed.")
                    await status.edit_text(f"Film başlatılamadı: {str(exc)[:250]}")


    async def voice_chat_notice_handler(self, client, message):
        try:
            if getattr(message, "video_chat_started", None):
                notice = await client.send_message(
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
                await client.send_message(
                    message.chat.id,
                    f"🔴 <b>Sesli sohbet sona erdi.</b>{elapsed}\nKatılan herkese teşekkürler!"
                )
        except Exception:
            logger.exception("Clone voice chat lifecycle notice failed.")

    async def delete_group_command_handler(self, client, message):
        try:
            await message.delete()
        except Exception:
            pass

    async def track_group_handler(self, client, message):
        """Keep the clone-to-group registry current whenever the bot sees a group message."""
        if message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
            return
        await self.collection.database.clone_chats.update_one(
            {"bot_id": client.clone_id, "chat_id": message.chat.id},
            {"$set": {
                "bot_id": client.clone_id,
                "chat_id": message.chat.id,
                "chat_title": message.chat.title,
                "last_seen": int(time.time()),
            }},
            upsert=True,
        )

    async def new_member_handler(self, client, message):
        if any(member.id == client.me.id for member in (message.new_chat_members or [])):
            await self.track_group_handler(client, message)

    async def call_update(self, _, update):
        if isinstance(update, call_types.StreamEnded):
            if update.chat_id == self.active_chat:
                asyncio.create_task(self.finish_track(update.chat_id))
        elif isinstance(update, call_types.ChatUpdate):
            if update.chat_id == self.active_chat and update.status in (
                call_types.ChatUpdate.Status.KICKED,
                call_types.ChatUpdate.Status.LEFT_GROUP,
                call_types.ChatUpdate.Status.CLOSED_VOICE_CHAT,
            ):
                if self.current_item:
                    await film_stream.close_stream(self.current_item.get("file_path"))
                    await youtube_stream.close(self.current_item.get("file_path"))
                self.active_chat = None
                self.current_item = None

    async def finish_track(self, chat_id):
        if chat_id != self.active_chat:
            return
        item = self.current_item
        if item:
            await film_stream.close_stream(item.get("file_path"))
            await youtube_stream.close(item.get("file_path"))
        try:
            await self.calls.leave_call(chat_id)
        except Exception:
            logger.exception("Could not leave clone voice chat %s after stream end", chat_id)
        self.active_chat = None
        self.current_item = None
        if any(entry["chat_id"] == chat_id for entry in self.pending):
            await self.play_next()
        elif item:
            try:
                try:
                    await item["status"].edit_caption(
                        "⏹ <b>Yayın sona erdi</b>\nDestek için inceleyin: @SancakMain"
                    )
                except Exception:
                    await item["status"].edit_text(
                        "⏹ <b>Yayın sona erdi</b>\nDestek için inceleyin: @SancakMain"
                    )
            except Exception:
                pass

    async def start_handler(self, client, message):
        if not message.from_user:
            return

        main = f"https://t.me/{app.username}"
        clone_link = f"https://t.me/{client.me.username}"
        private = message.chat.type == enums.ChatType.PRIVATE

        if not private:
            await self.collection.database.clone_chats.update_one(
                {"bot_id": client.clone_id, "chat_id": message.chat.id},
                {"$set": {"bot_id": client.clone_id, "chat_id": message.chat.id}},
                upsert=True,
            )

        text = await lang.get_lang(message.chat.id)
        if len(message.command) > 1 and message.command[1] == "help":
            return await message.reply_text(
                "<b>Yardım / Komutlar</b>\n\n"
                "/play şarkı adı veya bağlantı - Müzik oynat\n"
                "/vplay şarkı adı veya bağlantı - Video oynat\n"
                "/Hplay içerik adı - Film ve dizi ara\n"
                "/film - Arşivdeki tüm videoları listele ve oynat\n"
                "/dizi dizi adı - Dizi arşivinde ara ve oynat\n"
                "/pause - Duraklat\n"
                "/resume - Devam ettir\n"
                "/skip - Sonraki parça\n"
                "/queue - Sırayı göster\n"
                "/stop - Yayını durdur",
                reply_markup=types.InlineKeyboardMarkup([
                    [types.InlineKeyboardButton("🎬 Sancak Box", callback_data="fc:info")]
                ]),
            )

        if len(message.command) > 1 and message.command[1] == "donate":
            return await app.send_message(
                message.chat.id,
                f"Bağış yapmak için Eltiler Müzik ana botunu aç: {main}?start=donate"
            )

        caption = (
            text["start_pm"].format(message.from_user.first_name, client.me.first_name)
            if private
            else text["start_gp"].format(client.me.first_name)
        )
        caption = format_start_caption(caption, client.me.first_name, clone=True)
        rows = [
            [types.InlineKeyboardButton(text=text["add_me"], url=f"{clone_link}?startgroup=true")],
            [types.InlineKeyboardButton(text="🔴 🆘 " + text["help"], url=f"{clone_link}?start=help")],
            [types.InlineKeyboardButton(text="🎬 Film Arşivi", callback_data="fc:info")],
            [types.InlineKeyboardButton(text="⭐ 50 Stars ile Bağış Yap", url=f"{main}?start=donate")],
            [
                types.InlineKeyboardButton(text=text["channel"], url="https://t.me/sancakmain"),
                types.InlineKeyboardButton(text=text["source"], url="https://t.me/byatillaozturk"),
            ],
        ]
        keyboard = types.InlineKeyboardMarkup(rows)
        await message.reply_photo(
            photo=config.START_IMG,
            caption=caption,
            reply_markup=keyboard,
            quote=not private,
        )

    async def play_handler(self, client, message):
        if not config.SESSION2 or not self.calls:
            return await message.reply_text("Klon asistanı henüz yapılandırılmadı.")
        if message.chat.type not in (enums.ChatType.GROUP, enums.ChatType.SUPERGROUP):
            return await message.reply_text("Bu komutu grupta kullan.")
        if len(message.command) < 2:
            return await message.reply_text("Kullanım: /play şarkı adı veya bağlantı")
        chat_id = message.chat.id
        if self.active_chat is not None and self.active_chat != chat_id:
            return await message.reply_text("Klon asistanı başka bir grupta yayında. Yayın bitince tekrar dene.")
        async with self.lock:
            if self.active_chat is not None and self.active_chat != chat_id:
                return await message.reply_text("Klon asistanı şu anda meşgul.")
            status = await message.reply_text("⏬ İçerik aranıyor ve indiriliyor...")
            video = message.command[0].lower() in ("vplay", "video")
            query = " ".join(message.command[1:])
            track = await yt.search(query, status.id, video=video)
            if not track:
                return await status.edit_text("İçerik bulunamadı.")
            join_task = asyncio.create_task(self._join_assistant(client, chat_id))
            file_path = None
            if not video:
                try:
                    file_path = await yt.start_progressive_audio(track.id)
                except Exception:
                    logger.exception("Clone progressive YouTube startup failed; using full download.")
            if not file_path:
                file_path = await yt.download(track.id, video=video)
            if not file_path or (
                not str(file_path).startswith("http://127.0.0.1:")
                and not Path(file_path).is_file()
            ):
                try:
                    await join_task
                except Exception:
                    pass
                return await status.edit_text("İndirme başarısız. COOKIES_URL ayarını kontrol et.")
            item = {"client": client, "chat_id": chat_id, "track": track,
                    "file_path": file_path, "video": video, "status": status,
                    "requester": message.from_user.mention}
            if self.active_chat == chat_id:
                self.pending.append(item)
                return await status.edit_text(
                    f"➕ Kuyruğa eklendi ({len(self.pending)}). <b>{track.title}</b>"
                )
            await self._play_item(item, join_task=join_task)

    async def _join_assistant(self, client, chat_id):
        assistant = userbot.two
        if not assistant or not config.SESSION2:
            raise RuntimeError("SESSION2 klon asistanı başlatılmamış.")
        # Resolve and join while yt-dlp is filling the initial playback buffer.
        chat = await client.get_chat(chat_id)
        invite = chat.username or chat.invite_link
        if not invite:
            try:
                invite = await client.export_chat_invite_link(chat_id)
            except Exception as exc:
                raise RuntimeError(
                    "Klon botu grupta yönetici yap ve davet bağlantısı oluşturma izni ver."
                ) from exc
        try:
            await assistant.join_chat(invite)
        except errors.UserAlreadyParticipant:
            pass
        except errors.InviteHashExpired:
            raise RuntimeError("Grup davet bağlantısının süresi dolmuş. Yeni bağlantı oluştur.")
        except errors.InviteHashInvalid:
            raise RuntimeError("Grup davet bağlantısı geçersiz. Klon botun davet bağlantısını yenile.")

    async def _play_item(self, item, join_task=None):
        client = item["client"]
        chat_id = item["chat_id"]
        try:
            if not self.calls:
                raise RuntimeError("Klon yayın motoru başlatılmamış.")
            if join_task is not None:
                await join_task
            else:
                await self._join_assistant(client, chat_id)

            # Archive videos need Telegram prebuffering; progressive YouTube
            # streams (/yt/) must not pass through the film prebuffer path.
            if "/film/" in str(item["file_path"]):
                await film_stream.prebuffer(item["file_path"], seconds=30)

            stream = call_types.MediaStream(
                media_path=item["file_path"],
                audio_parameters=call_types.AudioQuality.HIGH,
                video_parameters=call_types.VideoQuality.FHD_1080p,
                audio_flags=call_types.MediaStream.Flags.REQUIRED,
                video_flags=(call_types.MediaStream.Flags.AUTO_DETECT if item["video"] else call_types.MediaStream.Flags.IGNORE),
            )
            await self.calls.play(
                chat_id=chat_id,
                stream=stream,
                config=call_types.GroupCallConfig(auto_start=False),
            )
            self.active_chat = chat_id
            self.current_client = client
            self.current_item = item
            try:
                if item["video"]:
                    notice = f"🎬 <b>Film zamanı!</b>\n🍿 {item['track'].title}\nİyi seyirler!"
                else:
                    notice = f"🔊 <b>Sesli sohbet yayında!</b>\n🎶 {item['track'].title}\nİyi dinlemeler!"
                notice_message = await client.send_message(chat_id, notice)
                await delete_after(notice_message)
            except Exception:
                logger.exception("Clone playback start notice could not be sent.")
            keyboard = types.InlineKeyboardMarkup([
                [
                    types.InlineKeyboardButton("🟢 ▶️", callback_data="clone:resume"),
                    types.InlineKeyboardButton("🟡 ⏸", callback_data="clone:pause"),
                    types.InlineKeyboardButton("🔵 ⏭", callback_data="clone:skip"),
                    types.InlineKeyboardButton("🔴 ⏹", callback_data="clone:stop"),
                ]
            ])
            panel_text = (
                f"🎵 <b>Yayın başladı</b>\n"
                f"<b>Başlık:</b> {item['track'].title}\n"
                f"<b>Süre:</b> {item['track'].duration}\n"
                f"<b>İsteyen:</b> {item.get('requester', 'Kullanıcı')}\n\n"
                "Destek için inceleyin: @SancakMain"
            )
            try:
                await item["status"].delete()
            except Exception:
                pass
            try:
                item["status"] = await client.send_photo(
                    chat_id=chat_id,
                    photo=item["track"].thumbnail or config.DEFAULT_THUMB,
                    caption=panel_text,
                    reply_markup=keyboard,
                )
            except Exception:
                item["status"] = await client.send_message(
                    chat_id=chat_id, text=panel_text, reply_markup=keyboard
                )
        except Exception as exc:
            if (
                exc.__class__.__name__ == "NoAudioSourceFound"
                and "/yt/" in str(item.get("file_path"))
                and not item.get("progressive_fallback")
            ):
                await youtube_stream.close(item.get("file_path"))
                fallback = await yt.download(item["track"].id, video=item["video"])
                if fallback:
                    item["file_path"] = fallback
                    item["progressive_fallback"] = True
                    return await self._play_item(item)
            await film_stream.close_stream(item.get("file_path"))
            await youtube_stream.close(item.get("file_path"))
            self.active_chat = None
            logger.exception("Clone playback failed in chat %s", chat_id)
            await item["status"].edit_text(f"Yayın başlatılamadı: {str(exc)[:300]}")
            if self.pending:
                asyncio.create_task(self.play_next())

    async def play_next(self):
        if self.active_chat is not None or not self.pending:
            return
        item = self.pending.pop(0)
        async with self.lock:
            if self.active_chat is None:
                await self._play_item(item)
            else:
                self.pending.insert(0, item)

    async def control_handler(self, client, query):
        action = query.data.split(":", 1)[1]
        chat_id = query.message.chat.id
        if self.active_chat != chat_id or not self.calls:
            bot_name = getattr(client, "clone_name", None) or client.me.first_name
            return await query.answer(f"{bot_name} şu anda bu grupta yayın yapmıyor.", show_alert=True)
        try:
            if action == "pause":
                await self.calls.pause(chat_id)
                return await query.answer("Yayın duraklatıldı.")
            if action == "resume":
                await self.calls.resume(chat_id)
                return await query.answer("Yayın devam ediyor.")
            if action in ("skip", "stop"):
                try:
                    await self.calls.leave_call(chat_id)
                except Exception:
                    pass
                if self.current_item:
                    await film_stream.close_stream(self.current_item.get("file_path"))
                    await youtube_stream.close(self.current_item.get("file_path"))
                self.active_chat = None
                self.current_item = None
                if action == "stop":
                    for pending_item in self.pending:
                        if pending_item["chat_id"] == chat_id:
                            await film_stream.close_stream(pending_item.get("file_path"))
                            await youtube_stream.close(pending_item.get("file_path"))
                    self.pending = [entry for entry in self.pending if entry["chat_id"] != chat_id]
                    try:
                        await query.message.edit_caption("⏹ <b>Yayın durduruldu.</b>\nDestek için inceleyin: @SancakMain")
                    except Exception:
                        await query.message.edit_text("⏹ <b>Yayın durduruldu.</b>\nDestek için inceleyin: @SancakMain")
                    return await query.answer("Yayın durduruldu.")
                try:
                    await query.message.edit_caption("⏭ <b>Sıradaki parça başlatılıyor...</b>")
                except Exception:
                    await query.message.edit_text("⏭ <b>Sıradaki parça başlatılıyor...</b>")
                await query.answer("Sonraki parçaya geçiliyor.")
                await self.play_next()
        except Exception as exc:
            logger.exception("Clone playback control failed: %s", exc)
            try:
                await query.answer(f"İşlem başarısız: {str(exc)[:150]}", show_alert=True)
            except Exception:
                pass

    async def skip_handler(self, client, message):
        if self.active_chat != message.chat.id:
            bot_name = getattr(client, "clone_name", None) or client.me.first_name
            return await message.reply_text(f"{bot_name} şu anda bu grupta yayın yapmıyor.")
        try:
            await self.calls.leave_call(message.chat.id)
        except Exception:
            pass
        if self.current_item:
            await film_stream.close_stream(self.current_item.get("file_path"))
            await youtube_stream.close(self.current_item.get("file_path"))
        self.active_chat = None
        self.current_item = None
        await message.reply_text("⏭ Sıradaki parçaya geçiliyor.")
        await self.play_next()

    async def queue_handler(self, client, message):
        items = [item for item in self.pending if item["chat_id"] == message.chat.id]
        if self.active_chat != message.chat.id and not items:
            bot_name = getattr(client, "clone_name", None) or client.me.first_name
            return await message.reply_text(f"{bot_name} şu anda bu grupta yayın yapmıyor; bekleyen bir kuyruk da yok.")
        lines = [f"{i}. {item['track'].title}" for i, item in enumerate(items, 1)]
        text = "<b>Klon bot kuyruğu</b>\n" + ("\n".join(lines) if lines else "Kuyruk boş.")
        await message.reply_text(text)

    async def stop_handler(self, client, message):
        if not self.calls or self.active_chat != message.chat.id:
            bot_name = getattr(client, "clone_name", None) or client.me.first_name
            return await message.reply_text(f"{bot_name} şu anda bu grupta yayın yapmıyor.")
        try:
            await self.calls.leave_call(message.chat.id)
        finally:
            if self.current_item:
                await film_stream.close_stream(self.current_item.get("file_path"))
                await youtube_stream.close(self.current_item.get("file_path"))
            self.active_chat = None
            self.current_item = None
            for pending_item in self.pending:
                if pending_item["chat_id"] == message.chat.id:
                    await film_stream.close_stream(pending_item.get("file_path"))
                    await youtube_stream.close(pending_item.get("file_path"))
            self.pending = [item for item in self.pending if item["chat_id"] != message.chat.id]
        await message.reply_text("⏹ Yayın durduruldu.")

    async def pause_handler(self, client, message):
        if not self.calls or self.active_chat != message.chat.id:
            bot_name = getattr(client, "clone_name", None) or client.me.first_name
            return await message.reply_text(f"{bot_name} şu anda bu grupta yayın yapmıyor.")
        await self.calls.pause(message.chat.id)
        await message.reply_text("⏸ Yayın duraklatıldı.")

    async def resume_handler(self, client, message):
        if not self.calls or self.active_chat != message.chat.id:
            bot_name = getattr(client, "clone_name", None) or client.me.first_name
            return await message.reply_text(f"{bot_name} şu anda bu grupta yayın yapmıyor.")
        await self.calls.resume(message.chat.id)
        await message.reply_text("▶️ Yayın devam ediyor.")

    async def shutdown(self):
        if self.calls:
            try:
                if self.active_chat is not None:
                    await self.calls.leave_call(self.active_chat)
            except Exception:
                pass
            await self.calls.stop()
        for client in list(self.clients.values()):
            try:
                await client.stop()
            except Exception:
                pass
        self.clients.clear()
