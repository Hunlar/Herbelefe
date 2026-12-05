# Copyright (c) 2025 AnonymousX1025
# Licensed under the MIT License.
# This file is part of AnonXMusic


import asyncio
import html
from pathlib import Path

from pyrogram.handlers import RawUpdateHandler
from pyrogram.utils import get_peer_id

from ntgcalls import (ConnectionNotFound, TelegramServerError,
                      RTMPStreamingUnsupported, ConnectionError,
                      TransportParseException)
from pyrogram import enums
from pyrogram.errors import (ChatSendMediaForbidden, ChatSendPhotosForbidden,
                             MessageIdInvalid)
from pyrogram.types import InputMediaPhoto, Message
from pytgcalls import PyTgCalls, exceptions, types
from pytgcalls.pytgcalls_session import PyTgCallsSession

from anony import (app, config, db, lang, logger,
                   queue, thumb, userbot, yt)
from anony.helpers import Media, Track, buttons
from anony.core.playback_state import deserialize_item, serialize_item
from anony.core.message_cleanup import delete_after
from anony.helpers._custom_emoji import random_pack_emoji


class TgCall(PyTgCalls):
    def __init__(self):
        self.clients = []
        self._checkpoint_tasks = {}
        self._suspended_chats = set()
        self._paused_chats = set()
        self._recovery_locks = {}

    async def _save_playback_state(self, chat_id: int, suspended: bool = None):
        items = [serialize_item(item) for item in queue.get_queue(chat_id)]
        if not items:
            await db.clear_playback_state(chat_id)
            return
        current = queue.get_current(chat_id)
        if suspended is None:
            suspended = chat_id in self._suspended_chats
        if suspended:
            paused = chat_id in self._paused_chats
        else:
            try:
                paused = not await db.playing(chat_id)
            except Exception:
                paused = False
        await db.save_playback_state(chat_id, {
            "items": items,
            "position": int(getattr(current, "time", 0) or 0),
            "paused": paused,
            "suspended": bool(suspended),
            "updated_at": int(__import__("time").time()),
        })

    async def _checkpoint_loop(self, chat_id: int):
        try:
            while queue.get_current(chat_id):
                await asyncio.sleep(8)
                current = queue.get_current(chat_id)
                if not current:
                    break
                if await db.get_call(chat_id) and chat_id not in self._suspended_chats:
                    try:
                        client = await db.get_assistant(chat_id)
                        position = await client.time(chat_id)
                        if position is not None:
                            current.time = max(0, int(position))
                    except Exception:
                        # The next checkpoint or call-close event can still save
                        # the last known position.
                        pass
                await self._save_playback_state(chat_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Playback checkpoint failed for chat %s.", chat_id)
        finally:
            if self._checkpoint_tasks.get(chat_id) is asyncio.current_task():
                self._checkpoint_tasks.pop(chat_id, None)

    def _start_checkpoint(self, chat_id: int):
        task = self._checkpoint_tasks.get(chat_id)
        if task and not task.done():
            return
        self._checkpoint_tasks[chat_id] = asyncio.create_task(
            self._checkpoint_loop(chat_id)
        )

    async def _stop_checkpoint(self, chat_id: int):
        task = self._checkpoint_tasks.pop(chat_id, None)
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def _handle_voice_chat_closed(self, chat_id: int):
        current = queue.get_current(chat_id)
        if not current:
            await db.remove_call(chat_id)
            await self._stop_checkpoint(chat_id)
            await db.clear_playback_state(chat_id)
            return

        # Mark suspended before yielding so StreamEnded cannot advance the queue
        # while Telegram is tearing down the group call.
        self._suspended_chats.add(chat_id)
        if not await db.playing(chat_id):
            self._paused_chats.add(chat_id)
        try:
            client = await db.get_assistant(chat_id)
            position = await client.time(chat_id)
            if position is not None:
                current.time = max(0, int(position))
        except Exception:
            pass

        await self._save_playback_state(chat_id, suspended=True)
        await self._stop_checkpoint(chat_id)
        await db.remove_call(chat_id)
        logger.info(
            "Voice chat closed in %s; saved %s at %ss for automatic recovery.",
            chat_id, getattr(current, "title", "media"), current.time,
        )

    @staticmethod
    def _update_chat_id(update):
        # MTProto UpdateGroupCall.chat_id is the raw channel ID, while the
        # rest of this application uses Pyrogram's marked -100... chat ID.
        peer = getattr(update, "peer", None)
        if peer is not None:
            try:
                return int(get_peer_id(peer))
            except Exception:
                pass

        chat_id = getattr(update, "chat_id", None)
        if chat_id is None:
            return None
        try:
            chat_id = int(chat_id)
        except (TypeError, ValueError):
            return None

        if chat_id > 0:
            return int(f"-100{chat_id}")
        return chat_id

    async def _on_raw_update(self, _, update, users=None, chats=None):
        # PyTgCalls consumes UpdateGroupCall to refresh its call cache. A new
        # GroupCall update means the group voice chat has been opened again.
        if update.__class__.__name__ != "UpdateGroupCall":
            return
        call = getattr(update, "call", None)
        if call is None or "Discarded" in call.__class__.__name__:
            return
        if getattr(call, "schedule_date", None):
            return
        chat_id = self._update_chat_id(update)
        logger.info(
            "Group-call update received: raw_chat_id=%s normalized_chat_id=%s suspended=%s",
            getattr(update, "chat_id", None),
            chat_id,
            chat_id in self._suspended_chats if chat_id is not None else False,
        )
        if chat_id is not None and chat_id in self._suspended_chats:
            asyncio.create_task(self._resume_after_reopen(chat_id))

    async def _prepare_media_source(self, chat_id: int, media):
        """Recreate ephemeral local sources when restoring a saved queue."""
        path = getattr(media, "file_path", None)
        if path:
            if str(path).startswith(("http://", "https://")) or Path(path).is_file():
                return True
            media.file_path = None

        if isinstance(media, Track):
            try:
                media.file_path = await yt.start_progressive_media(
                    media.id, video=media.video
                )
            except Exception:
                logger.exception("Progressive source restore failed for %s.", media.id)
            if not media.file_path:
                media.file_path = await yt.download(media.id, video=media.video)
            return bool(media.file_path)

        if str(getattr(media, "url", "")) == "Sancak Box":
            try:
                archive_message_id = int(str(media.id).split("_", 1)[1])
                from anony import film_archive, film_stream
                record = await film_archive.collection.find_one({
                    "channel_id": config.FILM_CHANNEL_ID,
                    "message_id": archive_message_id,
                })
                if not record:
                    return False
                media.file_path = await film_stream.open_stream(
                    userbot.one, archive_message_id, record
                )
                return bool(media.file_path)
            except Exception:
                logger.exception("Could not restore Sancak Box source in chat %s.", chat_id)
                return False

        source_chat_id = getattr(media, "source_chat_id", None)
        source_message_id = getattr(media, "source_message_id", None)
        if source_chat_id and source_message_id:
            try:
                source = await userbot.one.get_messages(
                    int(source_chat_id), int(source_message_id)
                )
                if not source or not any((
                    source.audio, source.voice, source.video, source.document
                )):
                    return False
                media_obj = source.audio or source.voice or source.video or source.document
                suffix = Path(getattr(media_obj, "file_name", None) or "").suffix or ".bin"
                Path("downloads").mkdir(parents=True, exist_ok=True)
                target = Path("downloads") / (
                    f"resume_{chat_id}_{source_message_id}_{media.id}{suffix}"
                )
                downloaded = await source.download(file_name=str(target))
                media.file_path = str(downloaded or target)
                return Path(media.file_path).is_file()
            except Exception:
                logger.exception("Could not re-download Telegram media for chat %s.", chat_id)
                return False

        if str(getattr(media, "url", "")).startswith(("http://", "https://")):
            media.file_path = media.url
            return True
        return False

    async def restore_suspended(self):
        """Restore persisted queues after a process restart; resume on next call open."""
        documents = await db.get_playback_states()
        restored = 0
        for document in documents:
            try:
                chat_id = int(document["_id"])
                if queue.get_queue(chat_id):
                    continue
                for payload in document.get("items", []):
                    item = deserialize_item(payload, Media, Track)
                    queue.add(chat_id, item)
                if queue.get_current(chat_id):
                    self._suspended_chats.add(chat_id)
                    if document.get("paused"):
                        self._paused_chats.add(chat_id)
                    await self._save_playback_state(chat_id, suspended=True)
                    restored += 1
            except Exception:
                logger.exception(
                    "Could not restore saved playback queue for chat %s.",
                    document.get("_id"),
                )
        if restored:
            logger.info("Restored %s suspended playback queue(s).", restored)

    async def _resume_after_reopen(self, chat_id: int):
        lock = self._recovery_locks.setdefault(chat_id, asyncio.Lock())
        async with lock:
            # Let PyTgCalls process the same raw UpdateGroupCall first.
            await asyncio.sleep(1.2)
            if chat_id not in self._suspended_chats or await db.get_call(chat_id):
                return
            media = queue.get_current(chat_id)
            if not media:
                self._suspended_chats.discard(chat_id)
                await db.clear_playback_state(chat_id)
                return
            status = await app.send_message(
                chat_id,
                "🔄 <b>Sesli sohbet yeniden açıldı.</b> Yayın kaldığı yerden hazırlanıyor...",
            )
            try:
                if not await self._prepare_media_source(chat_id, media):
                    await status.edit_text(
                        "⚠️ Kayıtlı yayın kaynağına yeniden erişilemedi. "
                        "Kuyruk silinmedi; kaynak tekrar erişilebilir olduğunda deneyebilirsin."
                    )
                    return
                position = max(0, int(getattr(media, "time", 0) or 0))
                success = await self.play_media(
                    chat_id, status, media, seek_time=position, reconnect=True
                )
                if not success:
                    await status.edit_text(
                        "⚠️ Yayın otomatik başlatılamadı. Kayıtlı içerik ve kuyruk korundu."
                    )
                    return
                await db.add_call(chat_id)
                if chat_id in self._paused_chats:
                    await db.playing(chat_id, paused=True)
                    try:
                        await (await db.get_assistant(chat_id)).pause(chat_id)
                    except Exception:
                        logger.exception("Could not restore paused playback in chat %s.", chat_id)
                else:
                    await db.playing(chat_id, paused=False)
                self._suspended_chats.discard(chat_id)
                await self._save_playback_state(chat_id, suspended=False)
                self._start_checkpoint(chat_id)
                if chat_id in self._paused_chats:
                    await status.edit_text(
                        f"⏸ <b>{media.title or 'Yayın'}</b> "
                        f"{position // 60:02d}:{position % 60:02d} konumunda yeniden bağlandı; yayın duraklatıldı."
                    )
                else:
                    await status.edit_text(
                        f"▶️ <b>{media.title or 'Yayın'}</b> "
                        f"{position // 60:02d}:{position % 60:02d} konumundan devam ediyor."
                    )
            except Exception:
                logger.exception("Automatic playback recovery failed for chat %s.", chat_id)
                try:
                    await status.edit_text(
                        "⚠️ Yayın yeniden başlatılamadı. Kayıtlı kuyruk korundu."
                    )
                except Exception:
                    pass

    async def pause(self, chat_id: int) -> bool:
        client = await db.get_assistant(chat_id)
        self._paused_chats.add(chat_id)
        await db.playing(chat_id, paused=True)
        try:
            return await client.pause(chat_id)
        except (ConnectionNotFound, exceptions.NotInCallError):
            await self.stop(chat_id)

    async def resume(self, chat_id: int) -> bool:
        client = await db.get_assistant(chat_id)
        self._paused_chats.discard(chat_id)
        await db.playing(chat_id, paused=False)
        try:
            return await client.resume(chat_id)
        except (ConnectionNotFound, exceptions.NotInCallError):
            await self.stop(chat_id)

    async def stop(self, chat_id: int) -> None:
        client = await db.get_assistant(chat_id)
        await self._stop_checkpoint(chat_id)
        self._suspended_chats.discard(chat_id)
        self._paused_chats.discard(chat_id)
        await db.clear_playback_state(chat_id)
        from anony import film_stream
        from anony.core.youtube_stream import youtube_stream
        for item in queue.get_queue(chat_id):
            media_path = getattr(item, 'file_path', None)
            await film_stream.close_stream(media_path)
            await youtube_stream.close(media_path)
        queue.clear(chat_id)
        await db.remove_call(chat_id)
        await db.set_loop(chat_id, 0)

        try:
            await client.leave_call(chat_id, close=False)
        except Exception:
            pass


    async def play_media(
        self,
        chat_id: int,
        message: Message,
        media: Media | Track,
        seek_time: int = 0,
        reconnect: bool = False,
    ) -> bool:
        client = await db.get_assistant(chat_id)
        _lang = await lang.get_lang(chat_id)
        _thumb = "https://yourimageshare.com/ib/ZLfLYuqYEx.jpg"

        if not media.file_path:
            await message.edit_text(_lang["error_no_file"].format(config.SUPPORT_CHAT))
            if seek_time or reconnect:
                return False
            await self.play_next(chat_id)
            return False

        from anony import film_stream
        # Only archive-film URLs need Telegram byte prebuffering.
        # For a seek, create a fresh URL so FFmpeg/PyTgCalls cannot reuse the
        # still-open input from the previous film position.
        previous_film_path = None
        replacement_film_path = None
        play_path = media.file_path
        if "/film/" in str(media.file_path):
            if seek_time > 0 or reconnect:
                previous_film_path = media.file_path
                try:
                    replacement_film_path = await film_stream.renew_stream(previous_film_path)
                    play_path = replacement_film_path
                except Exception as exc:
                    logger.exception("Could not renew Sancak Box stream for seek.")
                    await message.edit_text(f"Film yayını yenilenemedi: {str(exc)[:180]}")
                    return False
            try:
                # Initial playback needs a startup buffer; a seek opens directly
                # at its requested byte range and must not redownload the prefix.
                if not seek_time:
                    await film_stream.prebuffer(play_path, seconds=30)
            except Exception as exc:
                logger.exception("Film prebuffer failed before playback.")
                if replacement_film_path:
                    await film_stream.close_stream(replacement_film_path)
                await message.edit_text(f"Film ön yüklemesi tamamlanamadı: {str(exc)[:180]}")
                if seek_time or reconnect:
                    return False
                await self.play_next(chat_id)
                return False

        stream = types.MediaStream(
            media_path=play_path,
            audio_parameters=types.AudioQuality.HIGH,
            video_parameters=types.VideoQuality.FHD_1080p,
            audio_flags=types.MediaStream.Flags.REQUIRED,
            video_flags=(
                types.MediaStream.Flags.AUTO_DETECT
                if media.video
                else types.MediaStream.Flags.IGNORE
            ),
            ffmpeg_parameters=f"-ss {seek_time}" if seek_time > 0 else None,
        )
        try:
            await client.play(
                chat_id=chat_id,
                stream=stream,
                config=types.GroupCallConfig(auto_start=False),
            )
            if replacement_film_path:
                # Commit the replacement only after PyTgCalls accepted it.
                media.file_path = replacement_film_path
                await film_stream.close_stream(previous_film_path)
            if not seek_time and not reconnect:
                media.time = 1
                if media.video and str(media.url) == "Sancak Box":
                    notice = (
                        f"🎬 <b>Film zamanı!</b>\n"
                        f"🍿 <b>{html.escape(media.title)}</b>\n"
                        f"⏱ Süre: {html.escape(str(media.duration))}\n"
                        "Işığı kapat, keyfine bak. İyi seyirler! 🍿"
                    )
                else:
                    notice = (
                        f"🔊 <b>Sesli sohbet yayında!</b>\n"
                        f"🎶 {html.escape(media.title)}\n"
                        "İyi dinlemeler!"
                    )
                try:
                    notice_message = await app.send_message(chat_id, notice)
                    await delete_after(notice_message)
                except Exception:
                    logger.exception("Playback start notice could not be sent.")
                await db.add_call(chat_id)
                self._paused_chats.discard(chat_id)
                await self._save_playback_state(chat_id, suspended=False)
                self._start_checkpoint(chat_id)
                text = _lang["play_media"].format(
                    ("https://t.me/sancakmain" if media.url == "Sancak Box" else media.url),
                    media.title,
                    media.duration,
                    media.user,
                )
                play_emoji, _ = await random_pack_emoji()
                text = f"{play_emoji} {text}\n\n<b>Destek için inceleyin:</b> @SancakMain"
                keyboard = buttons.controls(chat_id)
                try:
                    if _thumb:
                        await message.edit_media(
                            media=InputMediaPhoto(
                                media=_thumb,
                                caption=text,
                                parse_mode=enums.ParseMode.HTML,
                            ),
                            reply_markup=keyboard,
                        )
                    else:
                        await message.edit_text(text, reply_markup=keyboard)
                except (ChatSendMediaForbidden, ChatSendPhotosForbidden, MessageIdInvalid):
                    if _thumb:
                        sent = await app.send_photo(
                            chat_id=chat_id,
                            photo=_thumb,
                            caption=text,
                            parse_mode=enums.ParseMode.HTML,
                            reply_markup=keyboard,
                        )
                    else:
                        sent = await app.send_message(
                            chat_id=chat_id,
                            text=text,
                            reply_markup=keyboard,
                        )
                    media.message_id = sent.id
            return True
        except FileNotFoundError:
            if replacement_film_path:
                await film_stream.close_stream(replacement_film_path)
            await message.edit_text(_lang["error_no_file"].format(config.SUPPORT_CHAT))
            if seek_time or reconnect:
                return False
            await self.play_next(chat_id)
            return False
        except exceptions.NoActiveGroupCall:
            if replacement_film_path:
                await film_stream.close_stream(replacement_film_path)
            await message.edit_text(_lang["error_no_call"])
            if seek_time or reconnect:
                logger.warning("Playback replacement failed: no active group call for %s; preserving queue.", chat_id)
                return False
            await self.stop(chat_id)
            return False
        except exceptions.NoAudioSourceFound:
            if replacement_film_path:
                await film_stream.close_stream(replacement_film_path)
            # Some FFmpeg builds cannot probe a chunked WebM stream. Retry this
            # track through the established full-download path instead of
            # dropping it from the queue.
            if "/yt/" in str(media.file_path):
                from anony.core.youtube_stream import youtube_stream
                await youtube_stream.close(media.file_path)
                media.file_path = await yt.download(media.id, video=media.video)
                if media.file_path:
                    return await self.play_media(
                        chat_id, message, media, seek_time, reconnect=reconnect
                    )
            await message.edit_text(_lang["error_no_audio"])
            if seek_time or reconnect:
                logger.exception("Seek could not open media source for chat %s; preserving call and queue.", chat_id)
                return False
            await self.play_next(chat_id)
            return False
        except (ConnectionError, ConnectionNotFound, TelegramServerError,
                TransportParseException, TimeoutError):
            if replacement_film_path:
                await film_stream.close_stream(replacement_film_path)
            if seek_time or reconnect:
                logger.exception("Playback transport failure in chat %s; preserving the active queue.", chat_id)
                await message.edit_text("Konum değiştirilemedi. Bot sesli sohbetten ayrılma işlemi yapmadı; mevcut yayını kontrol edin.")
                return False
            await self.stop(chat_id)
            await message.edit_text(_lang["error_tg_server"])
            return False
        except RTMPStreamingUnsupported:
            if replacement_film_path:
                await film_stream.close_stream(replacement_film_path)
            if seek_time or reconnect:
                logger.exception("Playback RTMP failure in chat %s; preserving the active queue.", chat_id)
                await message.edit_text("Bu yayın biçiminde konum değiştirilemedi. Bot sesli sohbetten ayrılma işlemi yapmadı.")
                return False
            await self.stop(chat_id)
            await message.edit_text(_lang["error_rtmp"])
            return False


    async def replay(self, chat_id: int) -> None:
        if not await db.get_call(chat_id):
            return

        media = queue.get_current(chat_id)
        _lang = await lang.get_lang(chat_id)
        msg = await app.send_message(chat_id=chat_id, text=_lang["play_again"])
        media.message_id = msg.id
        await self.play_media(chat_id, msg, media)


    async def play_next(self, chat_id: int) -> None:
        if chat_id in self._suspended_chats:
            return
        if loop := await db.get_loop(chat_id):
            await db.set_loop(chat_id, loop - 1)
            return await self.replay(chat_id)

        from anony import film_stream
        from anony.core.youtube_stream import youtube_stream
        previous = queue.get_current(chat_id)
        if previous:
            previous_path = getattr(previous, 'file_path', None)
            await film_stream.close_stream(previous_path)
            await youtube_stream.close(previous_path)
        media = queue.get_next(chat_id)
        try:
            if media.message_id:
                await app.delete_messages(
                    chat_id=chat_id,
                    message_ids=media.message_id,
                    revoke=True,
                )
                media.message_id = 0
        except Exception:
            pass

        if not media:
            return await self.stop(chat_id)

        _lang = await lang.get_lang(chat_id)
        msg = await app.send_message(chat_id=chat_id, text=_lang["play_next"])
        if not await self._prepare_media_source(chat_id, media):
            await self.play_next(chat_id)
            return await msg.edit_text(
                _lang["error_no_file"].format(config.SUPPORT_CHAT)
            )

        media.message_id = msg.id
        await self.play_media(chat_id, msg, media)


    async def ping(self) -> float:
        pings = [client.ping for client in self.clients]
        return round(sum(pings) / len(pings), 2)


    async def decorators(self, client: PyTgCalls) -> None:
        @client.on_update()
        async def update_handler(_, update: types.Update) -> None:
            if isinstance(update, types.StreamEnded):
                if update.stream_type in (types.StreamEnded.Type.AUDIO, types.StreamEnded.Type.VIDEO):
                    # Give Telegram's CLOSED_VOICE_CHAT update a moment to arrive
                    # before advancing the queue after a call is terminated.
                    await asyncio.sleep(0.5)
                    if update.chat_id not in self._suspended_chats:
                        await self.play_next(update.chat_id)
            elif isinstance(update, types.ChatUpdate):
                if update.status == types.ChatUpdate.Status.CLOSED_VOICE_CHAT:
                    await self._handle_voice_chat_closed(update.chat_id)
                elif update.status in [
                    types.ChatUpdate.Status.KICKED,
                    types.ChatUpdate.Status.LEFT_GROUP,
                ]:
                    await self.stop(update.chat_id)


    async def boot(self) -> None:
        PyTgCallsSession.notice_displayed = True
        async def start_call_client(ub):
            client = PyTgCalls(ub, cache_duration=100)
            await client.start()
            await self.decorators(client)
            return client

        # Initialize voice-call engines concurrently so both assistant accounts
        # are ready as early as possible after process startup.
        # The original bot owns SESSION1 only. SESSION2 is exclusively
        # initialized by CloneManager for all cloned bots.
        if config.SESSION1 and userbot.one:
            self.clients.append(await start_call_client(userbot.one))
            userbot.one.add_handler(
                RawUpdateHandler(self._on_raw_update),
                group=99,
            )
        logger.info("PyTgCalls client(s) started.")
