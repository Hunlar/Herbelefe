# Copyright (c) 2025 AnonymousX1025
# Licensed under the MIT License.
# This file is part of AnonXMusic


import asyncio
import html
import time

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
from anony.core.message_cleanup import delete_after
from anony.helpers._custom_emoji import random_pack_emoji


class TgCall(PyTgCalls):
    def __init__(self):
        self.clients = []
        self.call_started_at = {}

    async def pause(self, chat_id: int) -> bool:
        client = await db.get_assistant(chat_id)
        await db.playing(chat_id, paused=True)
        try:
            return await client.pause(chat_id)
        except (ConnectionNotFound, exceptions.NotInCallError):
            await self.stop(chat_id)

    async def resume(self, chat_id: int) -> bool:
        client = await db.get_assistant(chat_id)
        await db.playing(chat_id, paused=False)
        try:
            return await client.resume(chat_id)
        except (ConnectionNotFound, exceptions.NotInCallError):
            await self.stop(chat_id)

    async def stop(self, chat_id: int) -> None:
        client = await db.get_assistant(chat_id)
        started_at = self.call_started_at.pop(chat_id, None)
        elapsed = max(0, int(time.monotonic() - started_at)) if started_at else 0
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

        if started_at:
            hours, remainder = divmod(elapsed, 3600)
            minutes = remainder // 60
            if hours:
                duration_text = f"{hours} saat {minutes} dakika" if minutes else f"{hours} saat"
            else:
                duration_text = f"{minutes} dakika"
            try:
                notice = await app.send_message(
                    chat_id,
                    f"🔴 <b>Sesli sohbet sona erdi.</b>\n⏱ Toplam yayında kalma süresi: <b>{duration_text}</b>",
                )
                await delete_after(notice, delay=5)
            except Exception:
                logger.exception("Voice chat duration notice could not be sent.")


    async def play_media(
        self,
        chat_id: int,
        message: Message,
        media: Media | Track,
        seek_time: int = 0,
    ) -> bool:
        client = await db.get_assistant(chat_id)
        _lang = await lang.get_lang(chat_id)
        _thumb = "https://yourimageshare.com/ib/ZLfLYuqYEx.jpg"

        if not media.file_path:
            await message.edit_text(_lang["error_no_file"].format(config.SUPPORT_CHAT))
            if seek_time:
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
            if seek_time > 0:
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
                if seek_time:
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
            if not seek_time:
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
                self.call_started_at.setdefault(chat_id, time.monotonic())
                await db.add_call(chat_id)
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
            if seek_time:
                return False
            await self.play_next(chat_id)
            return False
        except exceptions.NoActiveGroupCall:
            if replacement_film_path:
                await film_stream.close_stream(replacement_film_path)
            await message.edit_text(_lang["error_no_call"])
            if seek_time:
                logger.warning("Seek failed: no active group call for %s; leaving call state untouched.", chat_id)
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
                    return await self.play_media(chat_id, message, media, seek_time)
            await message.edit_text(_lang["error_no_audio"])
            if seek_time:
                logger.exception("Seek could not open media source for chat %s; preserving call and queue.", chat_id)
                return False
            await self.play_next(chat_id)
            return False
        except (ConnectionError, ConnectionNotFound, TelegramServerError,
                TransportParseException, TimeoutError):
            if replacement_film_path:
                await film_stream.close_stream(replacement_film_path)
            if seek_time:
                logger.exception("Seek transport failure in chat %s; not stopping the active call.", chat_id)
                await message.edit_text("Konum değiştirilemedi. Bot sesli sohbetten ayrılma işlemi yapmadı; mevcut yayını kontrol edin.")
                return False
            await self.stop(chat_id)
            await message.edit_text(_lang["error_tg_server"])
            return False
        except RTMPStreamingUnsupported:
            if replacement_film_path:
                await film_stream.close_stream(replacement_film_path)
            if seek_time:
                logger.exception("Seek RTMP failure in chat %s; not stopping the active call.", chat_id)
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
        if not media.file_path:
            try:
                media.file_path = await yt.start_progressive_media(
                    media.id, video=media.video
                )
            except Exception:
                logger.exception("Progressive queued YouTube startup failed; using full download.")
            if not media.file_path:
                media.file_path = await yt.download(media.id, video=media.video)
            if not media.file_path:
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
                    await self.play_next(update.chat_id)
            elif isinstance(update, types.ChatUpdate):
                if update.status in [
                    types.ChatUpdate.Status.KICKED,
                    types.ChatUpdate.Status.LEFT_GROUP,
                    types.ChatUpdate.Status.CLOSED_VOICE_CHAT,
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
        logger.info("PyTgCalls client(s) started.")
