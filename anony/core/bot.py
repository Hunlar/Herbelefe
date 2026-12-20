# Copyright (c) 2025 AnonymousX1025
# Licensed under the MIT License.
# This file is part of AnonXMusic


import pyrogram

from anony import config, logger
from anony.core.start_text import format_bot_message


class Bot(pyrogram.Client):
    def __init__(self):
        super().__init__(
            name="anony",
            api_id=config.API_ID,
            api_hash=config.API_HASH,
            bot_token=config.BOT_TOKEN,
            parse_mode=pyrogram.enums.ParseMode.HTML,
            max_concurrent_transmissions=7,
            link_preview_options=pyrogram.types.LinkPreviewOptions(is_disabled=True),
        )
        self.owner = config.OWNER_ID
        self.logger = config.LOGGER_ID
        self.bl_users = pyrogram.filters.user()
        self.sudoers = pyrogram.filters.user(self.owner)

    def _styled(self, value):
        return format_bot_message(value, getattr(self, "name", "Müzik Bot"))

    async def send_message(self, chat_id, text, *args, **kwargs):
        if kwargs.get("entities") is None:
            text = self._styled(text)
        return await super().send_message(chat_id, text, *args, **kwargs)

    async def send_photo(self, chat_id, photo, *args, **kwargs):
        if kwargs.get("caption") is not None and kwargs.get("caption_entities") is None:
            kwargs["caption"] = self._styled(kwargs["caption"])
        return await super().send_photo(chat_id, photo, *args, **kwargs)

    async def send_video(self, chat_id, video, *args, **kwargs):
        if kwargs.get("caption") is not None and kwargs.get("caption_entities") is None:
            kwargs["caption"] = self._styled(kwargs["caption"])
        return await super().send_video(chat_id, video, *args, **kwargs)

    async def send_audio(self, chat_id, audio, *args, **kwargs):
        if kwargs.get("caption") is not None and kwargs.get("caption_entities") is None:
            kwargs["caption"] = self._styled(kwargs["caption"])
        return await super().send_audio(chat_id, audio, *args, **kwargs)

    async def send_document(self, chat_id, document, *args, **kwargs):
        if kwargs.get("caption") is not None and kwargs.get("caption_entities") is None:
            kwargs["caption"] = self._styled(kwargs["caption"])
        return await super().send_document(chat_id, document, *args, **kwargs)

    async def send_animation(self, chat_id, animation, *args, **kwargs):
        if kwargs.get("caption") is not None and kwargs.get("caption_entities") is None:
            kwargs["caption"] = self._styled(kwargs["caption"])
        return await super().send_animation(chat_id, animation, *args, **kwargs)

    async def edit_message_text(self, chat_id, message_id, text, *args, **kwargs):
        if kwargs.get("entities") is None:
            text = self._styled(text)
        return await super().edit_message_text(chat_id, message_id, text, *args, **kwargs)

    async def edit_message_caption(self, chat_id, message_id, *args, **kwargs):
        if kwargs.get("caption") is not None and kwargs.get("caption_entities") is None:
            kwargs["caption"] = self._styled(kwargs["caption"])
        return await super().edit_message_caption(chat_id, message_id, *args, **kwargs)

    async def boot(self):
        """
        Starts the bot and performs initial setup.

        Raises:
            SystemExit: If the bot fails to access the log group or is not an administrator in the logger group.
        """
        await super().start()
        self.id = self.me.id
        commands = [
            pyrogram.types.BotCommand("start", "Ana menüyü aç"),
            pyrogram.types.BotCommand("help", "Yardım ve komutlar"),
            pyrogram.types.BotCommand("play", "Şarkı veya bağlantı oynat"),
            pyrogram.types.BotCommand("vplay", "Video oynat"),
            pyrogram.types.BotCommand("film", "Film ve dizi kataloğu"),
            pyrogram.types.BotCommand("hplay", "Film veya dizi ara"),
            pyrogram.types.BotCommand("dizi", "Dizi ara"),
            pyrogram.types.BotCommand("pause", "Yayını duraklat"),
            pyrogram.types.BotCommand("resume", "Yayına devam et"),
            pyrogram.types.BotCommand("skip", "Sonraki içeriğe geç"),
            pyrogram.types.BotCommand("stop", "Yayını durdur"),
            pyrogram.types.BotCommand("queue", "Yayın sırasını göster"),
            pyrogram.types.BotCommand("settings", "Grup ayarları"),
            pyrogram.types.BotCommand("clone", "Kendi müzik botunu oluştur"),
            pyrogram.types.BotCommand("img", "Yapay zekâ ile görsel oluştur"),
        ]
        try:
            await self.set_bot_commands(commands)
        except Exception:
            logger.exception("Could not register Telegram bot command menu.")
        self.name = self.me.first_name
        self.username = self.me.username
        self.mention = self.me.mention

        try:
            await self.send_message(self.logger, "Bot Started")
            get = await self.get_chat_member(self.logger, self.id)
        except Exception as ex:
            raise SystemExit(f"Bot has failed to access the log group: {self.logger}\\nReason: {ex}")

        if get.status != pyrogram.enums.ChatMemberStatus.ADMINISTRATOR:
            raise SystemExit("Please promote the bot as an admin in logger group.")
        logger.info(f"Bot started as @{self.username}")

    async def exit(self):
        """Asynchronously stops the bot."""
        await super().stop()
        logger.info("Bot stopped.")
