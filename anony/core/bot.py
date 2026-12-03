# Copyright (c) 2025 AnonymousX1025
# Licensed under the MIT License.
# This file is part of AnonXMusic


import pyrogram

from anony import config, logger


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
            raise SystemExit(f"Bot has failed to access the log group: {self.logger}\nReason: {ex}")

        if get.status != pyrogram.enums.ChatMemberStatus.ADMINISTRATOR:
            raise SystemExit("Please promote the bot as an admin in logger group.")
        logger.info(f"Bot started as @{self.username}")

    async def exit(self):
        """
        Asynchronously stops the bot.
        """
        await super().stop()
        logger.info("Bot stopped.")
