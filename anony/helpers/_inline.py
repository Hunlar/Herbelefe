# Copyright (c) 2025 AnonymousX1025
# Licensed under the MIT License.
# This file is part of AnonXMusic


from pyrogram import types

from anony import app, config, lang
from anony.core.lang import lang_codes
from anony.helpers._custom_emoji import TOPICS_EMOJI_BY_GLYPH


class Inline:
    def __init__(self):
        self.ikm = types.InlineKeyboardMarkup
        self.ikb = self._button

    def _button(self, text=None, **kwargs):
        # Select a pack icon matching the button label/action; preserve positional text calls.
        text = str(text if text is not None else kwargs.get('text', ''))
        emoji_id = None
        for glyph, custom_id in sorted(TOPICS_EMOJI_BY_GLYPH.items(), key=lambda item: len(item[0]), reverse=True):
            if glyph in text:
                emoji_id = custom_id
                break
        action = str(kwargs.get('callback_data', '')).lower()
        if emoji_id is None:
            semantic = [(('play', 'resume', 'start'), '🎵'), (('pause',), '🎙'), (('stop', 'close', 'cancel', 'delete'), '❌'), (('skip', 'next', 'forward'), '⚡️'), (('film', 'movie', 'catalog', 'fc:'), '🎬'), (('series', 'season', 'episode', 'tv'), '📺'), (('help', 'info'), '❓'), (('queue', 'list'), '📚'), (('settings', 'config'), '💡'), (('lang', 'language'), '🗣'), (('support', 'channel'), '📣'), (('clone',), '🤖'), (('back', 'menu'), '🔝')]
            for needles, glyph in semantic:
                if any(word in action for word in needles) or any(word in text.lower() for word in needles):
                    emoji_id = TOPICS_EMOJI_BY_GLYPH.get(glyph)
                    break
        if text and 'text' not in kwargs:
            kwargs['text'] = text
        if emoji_id:
            kwargs.setdefault('icon_custom_emoji_id', str(emoji_id))
        return types.InlineKeyboardButton(**kwargs)

    def cancel_dl(self, text) -> types.InlineKeyboardMarkup:
        return self.ikm([[self.ikb(text=text, callback_data=f"cancel_dl")]])

    def controls(
        self,
        chat_id: int,
        status: str = None,
        timer: str = None,
        remove: bool = False,
    ) -> types.InlineKeyboardMarkup:
        keyboard = []
        if status:
            keyboard.append(
                [self.ikb(text=status, callback_data=f"controls status {chat_id}")]
            )
        elif timer:
            keyboard.append(
                [self.ikb(text=timer, callback_data=f"controls status {chat_id}")]
            )

        if not remove:
            keyboard.append(
                [
                    self.ikb(text="🟢 ▶️", callback_data=f"controls resume {chat_id}"),
                    self.ikb(text="🟡 ⏸", callback_data=f"controls pause {chat_id}"),
                    self.ikb(text="🟣 🔁", callback_data=f"controls replay {chat_id}"),
                    self.ikb(text="🔵 ⏭", callback_data=f"controls skip {chat_id}"),
                    self.ikb(text="🔴 ⏹", callback_data=f"controls stop {chat_id}"),
                ]
            )
        return self.ikm(keyboard)

    def help_markup(
        self, _lang: dict, back: bool = False
    ) -> types.InlineKeyboardMarkup:
        if back:
            rows = [
                [
                    self.ikb(text=_lang["back"], callback_data="help back"),
                    self.ikb(text=_lang["close"], callback_data="help close"),
                ]
            ]
        else:
            cbs = ["admins", "auth", "blist", "lang", "ping", "play", "queue", "stats", "sudo"]
            buttons = [
                self.ikb(text=_lang[f"help_{i}"], callback_data=f"help {cb}")
                for i, cb in enumerate(cbs)
            ]
            rows = [buttons[i : i + 3] for i in range(0, len(buttons), 3)]

        rows.append([self.ikb(text="🎬 Sancak Box", callback_data="film_catalog_info")])
        rows.append([self.ikb(text="🤖 Clone Özelliği", url=f"https://t.me/{app.username}?start=clone")])
        return self.ikm(rows)

    def lang_markup(self, _lang: str) -> types.InlineKeyboardMarkup:
        langs = lang.get_languages()

        buttons = [
            self.ikb(
                text=f"{name} ({code}) {'✔️' if code == _lang else ''}",
                callback_data=f"lang_change {code}",
            )
            for code, name in langs.items()
        ]
        rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
        return self.ikm(rows)

    def ping_markup(self, text: str) -> types.InlineKeyboardMarkup:
        return self.ikm([[self.ikb(text=text, url=config.SUPPORT_CHAT)]])

    def play_queued(
        self, chat_id: int, item_id: str, _text: str
    ) -> types.InlineKeyboardMarkup:
        return self.ikm(
            [
                [
                    self.ikb(
                        text=_text, callback_data=f"controls force {chat_id} {item_id}"
                    )
                ]
            ]
        )

    def queue_markup(
        self, chat_id: int, _text: str, playing: bool
    ) -> types.InlineKeyboardMarkup:
        _action = "pause" if playing else "resume"
        return self.ikm(
            [[self.ikb(text=_text, callback_data=f"controls {_action} {chat_id} q")]]
        )

    def settings_markup(
        self, lang: dict, admin_only: bool, cmd_delete: bool, language: str, chat_id: int
    ) -> types.InlineKeyboardMarkup:
        return self.ikm(
            [
                [
                    self.ikb(
                        text=lang["play_mode"] + " ➜",
                        callback_data="settings",
                    ),
                    self.ikb(text=admin_only, callback_data="settings play"),
                ],
                [
                    self.ikb(
                        text=lang["cmd_delete"] + " ➜",
                        callback_data="settings",
                    ),
                    self.ikb(text=cmd_delete, callback_data="settings delete"),
                ],
                [
                    self.ikb(
                        text=lang["language"] + " ➜",
                        callback_data="settings",
                    ),
                    self.ikb(text=lang_codes[language], callback_data="language"),
                ],
            ]
        )

    def start_key(
        self, lang: dict, private: bool = False
    ) -> types.InlineKeyboardMarkup:
        rows = [
            [
                self.ikb(
                    text=lang["add_me"],
                    url=f"https://t.me/{app.username}?startgroup=true",
                )
            ],
            [self.ikb(text="🔴 🆘 " + lang["help"], callback_data="help")],
            [self.ikb(text="🤖 Clone Oluştur", url=f"https://t.me/{app.username}?start=clone")],
            [
                self.ikb(text=lang["support"], url=config.SUPPORT_CHAT),
                self.ikb(text=lang["channel"], url="https://t.me/sancakmain"),
            ],
        ]
        if private:
            rows += [
                [
                    self.ikb(
                        text=lang["source"],
                        url="https://t.me/byatillaozturk",
                    )
                ]
            ]
        else:
            rows += [[self.ikb(text=lang["language"], callback_data="language")]]
        return self.ikm(rows)

    def yt_key(self, link: str) -> types.InlineKeyboardMarkup:
        return self.ikm(
            [
                [
                    self.ikb(text="❐", copy_text=link),
                    self.ikb(text="Youtube", url=link),
                ],
            ]
        )
