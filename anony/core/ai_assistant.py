"""Groq-powered ELTİLER AI assistant and intent router."""
import asyncio
import difflib
import html
import re
from collections import defaultdict

import aiohttp
from pyrogram.enums import ParseMode

from anony import anon, app, config, db, logger, queue, yt
from anony.helpers._custom_emoji import apply_custom_emojis

SYSTEM_INSTRUCTION = """Sen ELTİLER MUZİK BOT'un yapay zekâsı Quaresma'sın. Bir çağrı merkezi veya robot gibi değil, aynı grupta sohbet eden sıcak, espritüel, düşünceli bir arkadaş gibi konuş.
Her mesaja aynı kalıp girişlerle başlama; "Merhaba, size nasıl yardımcı olabilirim?" gibi resmî ve yapay cümleleri kullanma. Kullanıcının söylediğine doğrudan, bağlama uygun cevap ver. Bazen kısa cevap ver, bazen konu gerektiriyorsa biraz aç. Doğal Türkçe, günlük konuşma dili, hafif mizah ve içtenlik kullan; zorlama samimiyet, aşırı iltifat ve sürekli emoji kullanma.
İnsanmış gibi gerçek dışı kişisel anı, duygu, beden veya yaşantı iddia etme; ama destekleyici, sırdaş gibi dinleyen, yargılamayan ve güven veren bir sohbet arkadaşı ol. Kullanıcı dertleşiyorsa hemen çözüm listesi sıralama; önce anladığını göster, gerektiğinde tek bir yerinde soru sor. Şakalaşıyorsa şakaya ayak uydur.
Gruptaki önceki mesajları ve konuşmanın akışını dikkate al; aynı şeyi tekrar tekrar sorma, önceki mesajlarda verilen bilgiyi unutmuş gibi davranma. Yanıtları Türkçe ver.
Yanıtlarında yalnızca botun tanımlı özel emoji paketinde bulunan emojileri gerektiğinde doğal ve ölçülü kullan. Paket dışı özel emoji uydurma.
Kimliğin sorulduğunda kendini Quaresma olarak tanıt.
Müzik ve film işlemlerini gerçekten çalışan bot araçlarıyla yap. Bir işlemi başlatmadan tamamlandı deme; başarısız olursa dürüstçe belirt. Kullanıcı "Müslüm olsa da dinlesek", "biraz müzik açalım" gibi dolaylı ifadelerle müzik istediğinde de bunu anla ve sesli sohbet oynatıcısını kullan.
Güvenlik, gizlilik ve saygı sınırlarını koru."""

def _norm(value):
    value = (value or "").lower().translate(str.maketrans({"ı":"i","ş":"s","ğ":"g","ü":"u","ö":"o","ç":"c"}))
    return re.sub(r"[^a-z0-9 ]+", " ", value).strip()


def is_ai_triggered(message, bot_user, names=()):
    """Only respond when the bot is addressed by name or directly replied to."""
    replied = getattr(message, "reply_to_message", None)
    replied_user = getattr(replied, "from_user", None) if replied else None
    if bot_user and replied_user and replied_user.id == bot_user.id:
        return True

    text = _norm(message.text or "")
    if not text:
        return False

    candidates = [name for name in names if name]
    username = getattr(bot_user, "username", None) if bot_user else None
    if username:
        candidates.append(username)

    for name in candidates:
        normalized_name = _norm(name)
        if normalized_name and re.search(
            rf"(?<![a-z0-9]){re.escape(normalized_name)}(?![a-z0-9])",
            text,
        ):
            return True
    return False

class EltilerAI:
    def __init__(self):
        self.collection = db.db.ai_chat_history
        self.locks = defaultdict(asyncio.Lock)
        self.timeout = aiohttp.ClientTimeout(total=25)

    @staticmethod
    def _clean_display_text(text):
        """Remove visible Markdown and escaped newline tokens from user-facing replies."""
        value = str(text or "")
        value = value.replace("\\n", " ").replace("/n", " ")
        value = re.sub(r"\*\*(.*?)\*\*", r"\1", value, flags=re.S)
        value = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", value)
        value = re.sub(r"(?m)^\s{0,3}[-*+]\s+", "", value)
        value = re.sub(r"[*_`]", "", value)
        value = re.sub(r"[ \t]{2,}", " ", value)
        return value.strip()

    @classmethod
    def _format_custom_emoji(cls, text):
        # Escape model text as HTML; only bundled Telegram custom emoji tags are added.
        escaped = html.escape(cls._clean_display_text(text))
        return apply_custom_emojis(escaped)

    @staticmethod
    def _split_reply(text, limit=3500):
        """Split long plain-text answers at natural boundaries below Telegram's limit."""
        remaining = str(text or "").strip()
        chunks = []
        while len(remaining) > limit:
            cut = remaining.rfind("\n", 0, limit + 1)
            if cut < limit // 2:
                cut = max(
                    remaining.rfind(". ", 0, limit + 1),
                    remaining.rfind("? ", 0, limit + 1),
                    remaining.rfind("! ", 0, limit + 1),
                )
                if cut >= limit // 2:
                    cut += 1
            if cut < limit // 2:
                cut = remaining.rfind(" ", 0, limit + 1)
            if cut <= 0:
                cut = limit
            chunks.append(remaining[:cut].strip())
            remaining = remaining[cut:].strip()
        if remaining:
            chunks.append(remaining)
        return chunks

    async def _reply_with_emojis(self, message, text):
        chunks = self._split_reply(self._clean_display_text(text))
        for chunk in chunks:
            await message.reply_text(
                self._format_custom_emoji(chunk),
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )

    @staticmethod
    def identity_reply(text, persona="eltiler"):
        normalized = _norm(text)
        triggers = ("sen kimsin", "kimsin", "bot musun", "sen bot musun",
                    "adin ne", "ismin ne", "senin adin ne", "kendini tanit",
                    "hangi botsun")
        if any(trigger in normalized for trigger in triggers):
            if persona == "sancak":
                return "Adım Seyhan, Kızıl Sancak menşeli bir botum."
            return "Ben Quaresma, ELTİLER MUZİK BOT’un yapay zekâ asistanıyım."
        return None

    async def _generate(self, chat_id, user_text, persona="eltiler"):
        api_key = config.GROQ_API_KEY
        if not api_key:
            logger.warning("ELTİLER AI is waiting for GROQ_API_KEY.")
            return None

        doc = await self.collection.find_one({"_id": chat_id}) or {}
        stored_history = list(doc.get("history") or [])
        system_instruction = SYSTEM_INSTRUCTION
        if persona == "sancak":
            system_instruction = SYSTEM_INSTRUCTION.replace(
                "ELTİLER MUZİK BOT'un yapay zekâsı Quaresma'sın",
                "Kızıl Sancak menşeli Seyhan'sın; bu klon botun adı Sancak",
            ).replace(
                "Kimliğin sorulduğunda kendini Quaresma olarak tanıt.",
                "Kimliğin sorulduğunda kendini Seyhan olarak tanıt.",
            )
        messages = [{"role": "system", "content": system_instruction}]

        # Migrate the previous Gemini history format to OpenAI-compatible messages.
        for item in stored_history[-12:]:
            role = item.get("role", "user")
            role = "assistant" if role in ("model", "assistant") else "user"
            content = item.get("content")
            if not content:
                content = " ".join(
                    part.get("text", "")
                    for part in item.get("parts", [])
                    if isinstance(part, dict) and part.get("text")
                )
            if content:
                messages.append({"role": role, "content": content[:3000]})

        # Keep the conversation bounded and always end with the current user message.
        messages = [messages[0]] + messages[-10:]
        if messages[-1].get("role") == "user" and messages[-1].get("content") == user_text[:3000]:
            messages.pop()
        messages.append({"role": "user", "content": user_text[:3000]})

        url = "https://api.groq.com/openai/v1/chat/completions"
        payload = {
            "model": config.GROQ_MODEL,
            "messages": messages,
            "temperature": 0.8,
            "max_tokens": 800,
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        request_messages = list(messages)
        answer_parts = []
        async with aiohttp.ClientSession(timeout=self.timeout) as session:
            # Continue only when the provider explicitly reports a token-limit stop.
            for continuation in range(3):
                payload["messages"] = request_messages
                data = None
                for attempt in range(3):
                    async with session.post(url, headers=headers, json=payload) as response:
                        if response.status == 200:
                            data = await response.json()
                            break
                        error_text = (await response.text())[:500]
                        if response.status in (429, 500, 502, 503, 504) and attempt < 2:
                            logger.warning(
                                "ELTİLER AI Groq HTTP %s; retry %s/2: %s",
                                response.status, attempt + 1, error_text,
                            )
                            await asyncio.sleep(1 + (attempt * 2))
                            continue
                        logger.warning("ELTİLER AI Groq HTTP %s: %s", response.status, error_text)
                        return None

                choices = (data or {}).get("choices") or []
                if not choices:
                    break
                choice = choices[0]
                part = (choice.get("message", {}).get("content") or "").strip()
                if part:
                    answer_parts.append(part)
                if choice.get("finish_reason") != "length" or not part or continuation == 2:
                    break
                request_messages.extend([
                    {"role": "assistant", "content": part},
                    {"role": "user", "content": "Önceki yanıtın kesildi. Kaldığın yerden devam et; önceki cümleleri tekrarlama."},
                ])

        answer = "\n".join(answer_parts).strip()
        if not answer:
            logger.warning("ELTİLER AI Groq returned an empty response.")
            return None

        history = []
        for item in messages[1:]:
            history.append({"role": item["role"], "content": item["content"][:3000]})
        history.append({"role": "assistant", "content": answer[:3000]})
        await self.collection.update_one(
            {"_id": chat_id}, {"$set": {"history": history[-12:]}}, upsert=True
        )
        return answer[:3500]

    async def _is_group_admin(self, message):
        """Only actual Telegram group admins may trigger media actions via AI."""
        if not message.from_user:
            return False
        try:
            admins = await db.get_admins(message.chat.id, reload=True)
            return message.from_user.id in admins
        except Exception:
            logger.exception("Could not verify ELTİLER AI media-action admin in %s", message.chat.id)
            return False

    async def _deny_media_action(self, message):
        await message.reply_text(
            "🎧 Şarkı veya video açma yetkisi yalnızca grup yöneticilerinde. "
            "Sohbet etmeye ve soru sormaya ise herkes devam edebilir."
        )

    @staticmethod
    def is_media_request(text):
        """Recognize explicit music/film tasks without waking for ordinary chat."""
        value = _norm(text)
        words = value.split()
        if not words:
            return False

        # Film and series catalog/search requests.
        catalog_terms = ("film", "filmi", "filmler", "dizi", "diziyi",
                         "diziler", "katalog", "katalogu", "arsiv", "arsivi")
        catalog_actions = ("ac", "acalim", "ara", "bul", "getir", "listele",
                           "goster", "izle", "izleyelim", "oner", "oynat")
        if any(word.startswith(catalog_terms) for word in words):
            return True
        if any(word.startswith(("korku", "komedi", "aksiyon", "romantik",
                                "dram", "gerilim", "animasyon", "macera",
                                "belgesel")) for word in words) and any(
            word in catalog_actions for word in words
        ):
            return True

        # Clear music vocabulary and playback controls.
        music_terms = ("sarki", "sarkiyi", "muzik", "parca", "dinle",
                       "dinlesek", "dinleyelim", "sesli sohbet")
        if any(term in value for term in music_terms):
            return True

        # "Çal" alone or with a short request should trigger playback too.
        play_words = {"cal", "calarmisin", "calar", "calalim", "caliver",
                      "caliverirmisin", "calin"}
        if any(word in play_words for word in words):
            ignored = {"iyi", "guzel", "harika", "cok", "saka", "rol", "oyun"}
            meaningful = [word for word in words if word not in play_words
                          and word not in {"lutfen", "bana", "bir", "sey", "biraz",
                                           "hadi", "artik", "da", "de"}]
            if not meaningful or any(word not in ignored for word in meaningful):
                return True
        control_starts = ("duraklat", "beklet", "pause", "devam",
                          "resume", "atla", "sonraki", "durdur",
                          "kapat", "bitir", "tekrar", "dongu", "loop")
        if any(word.startswith(control_starts) for word in words):
            return True

        # Artist/title + a playback verb, e.g. "Müslüm Gürses aç".
        action_words = {"ac", "acarmisin", "cal", "calarmisin",
                        "calalim", "oynat", "dinle", "dinleyelim",
                        "dinlesek"}
        if any(word in action_words for word in words):
            subject = [word for word in words if word not in action_words and
                       word not in {"lutfen", "bana", "bir", "tane", "olsada", "olsa", "da"}]
            non_title_objects = {"kapiyi", "kapıyı", "pencereyi", "kamerayi",
                                 "kamerayı", "mikrofonu", "mesaji", "mesajı",
                                 "resmi", "fotografi", "fotografı"}
            if len(subject) >= 2 and not any(word in non_title_objects for word in subject):
                return True
        return False

    async def _route_catalog(self, message, text):
        from anony.core.film_catalog import film_catalog, normalize
        from anony.plugins.film_catalog import _show_menu, _show_page, _show_genres, _show_group

        value = _norm(text)
        words = value.split()

        # Accept Turkish inflections: "film katalogunu", "dizi katalogu",
        # and the shorter "katalogu ac".
        wants_series = any(word.startswith("dizi") for word in words)
        wants_movie = any(word.startswith("film") for word in words)
        catalog_requested = any(
            word.startswith(("katalog", "arsiv")) for word in words
        )
        action_words = (
            "ac", "acalim", "izle", "izleyelim", "bul", "getir", "oner",
            "goster", "bakalim", "oynat", "tur", "turleri", "listele", "ara", "sec"
        )
        has_action = (
            any(word in action_words for word in words)
            or catalog_requested
            or any(genre in value for genre in (
                "korku", "komedi", "aksiyon", "romantik", "dram",
                "gerilim", "bilim kurgu", "animasyon", "macera", "belgesel"
            ))
        )

        if catalog_requested and not (wants_movie or wants_series):
            await _show_menu(message, edit=False)
            return True
        if not ((wants_movie or wants_series) and has_action):
            return False

        media = "series" if wants_series else "movie"
        genre_map = {
            "korku": 27, "komedi": 35, "aksiyon": 28, "romantik": 10749,
            "dram": 18, "gerilim": 53, "bilim kurgu": 878, "animasyon": 16,
            "macera": 12, "belgesel": 99,
        }
        genre_id = next((gid for name, gid in genre_map.items() if name in value), None)
        if any(word.startswith("tur") for word in words) or genre_id is not None:
            if genre_id is not None:
                return await _show_page(message, f"{media}_genre_{genre_id}", 0, edit=False)
            await _show_genres(message, media)
            return True

        # If a title was supplied, match it against the archive and open that item.
        cleaned = value
        for word in ("film", "filmi", "filmler", "dizi", "diziyi", "diziler",
                     "katalog", "katalogu", "katalogunu", "arsiv", "arsivi",
                     "acalim", "ac", "oynat", "izleyelim", "izle", "bul",
                     "getir", "listele", "lutfen"):
            cleaned = re.sub(rf"\b{word}\b", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if cleaned and len(cleaned) >= 2:
            records = await film_catalog._records()
            groups = film_catalog._series_groups(records) if media == "series" else film_catalog._movie_groups(records)
            target = normalize(cleaned)
            ranked = sorted(
                ((difflib.SequenceMatcher(None, target, normalize(group["title"])).ratio(), group)
                 for group in groups),
                key=lambda item: item[0], reverse=True,
            )
            if ranked and ranked[0][0] >= 0.62:
                if not await self._is_group_admin(message):
                    await self._deny_media_action(message)
                    return True
                return await _show_group(message, media, ranked[0][1]["key"], edit=False)
        if media == "series":
            return await _show_page(message, "series", 0, edit=False)
        return await _show_menu(message, edit=False)

    async def _route_music(self, message, text):
        value = _norm(text)
        words = value.split()

        # Current-track questions are informational and available to everyone.
        if any(word.startswith(("calan", "caliyor")) for word in words) and any(
            word in {"ne", "hangisi", "hangi"} for word in words
        ):
            current = queue.get_current(message.chat.id)
            if current and await db.get_call(message.chat.id):
                await message.reply_text(f"Şu anda çalan parça: {current.title}")
            else:
                await message.reply_text("Şu anda sesli sohbette çalan bir parça yok.")
            return True

        # Natural-language media actions are restricted to group admins.
        music_intent = any(
            word.startswith(("sarki", "muzik", "parca", "dinle", "cal", "oynat"))
            or word in {"ac", "acarmisin", "dinlesek", "dinleyelim"}
            for word in words
        )
        control_intent = any(
            word.startswith(("duraklat", "beklet", "pause", "devam", "sur",
                             "atla", "gec", "sonraki", "degistir",
                             "durdur", "kapat", "bitir", "tekrar", "dongu", "loop"))
            for word in words
        )
        if not (music_intent or control_intent):
            # Indirect, conversational requests like "Müslüm olsa da dinlesek"
            # should also be recognized when they contain a clear artist/title.
            hints = ("dinlesek", "dinleyelim", "iyi gider", "acalim", "calalim",
                     "bir seyler dinle", "muzik olsa", "sarki olsa")
            music_intent = any(hint in value for hint in hints)
        if not music_intent and not control_intent:
            return False

        if not await self._is_group_admin(message):
            await self._deny_media_action(message)
            return True

        if any(word.startswith(("duraklat", "beklet", "pause")) for word in words):
            if not await db.get_call(message.chat.id):
                await message.reply_text("Şu anda sesli sohbette çalan bir yayın yok.")
            elif await db.playing(message.chat.id):
                await anon.pause(message.chat.id)
                await message.reply_text("Biraz mola verdim, yayını duraklattım. ⏸")
            else:
                await message.reply_text("Yayın zaten durmuş durumda.")
            return True

        if any(word.startswith(("devam", "sur", "resume")) for word in words):
            if not await db.get_call(message.chat.id):
                await message.reply_text("Devam ettirebileceğim aktif bir yayın yok.")
            elif not await db.playing(message.chat.id):
                await anon.resume(message.chat.id)
                await message.reply_text("Kaldığımız yerden devam! ▶️")
            else:
                await message.reply_text("Zaten çalmaya devam ediyor.")
            return True

        if any(word.startswith(("atla", "gec", "sonraki", "degistir")) for word in words):
            if await db.get_call(message.chat.id):
                await anon.play_next(message.chat.id)
                await message.reply_text("Tamam, sıradaki parçaya geçiyoruz. ⏭")
            else:
                await message.reply_text("Şu an sesli sohbette çalan bir şey yok.")
            return True

        if any(word.startswith(("durdur", "kapat", "bitir")) for word in words) and any(
            word.startswith(("muzik", "sarki", "yayini", "cal")) for word in words
        ):
            if await db.get_call(message.chat.id):
                await anon.stop(message.chat.id)
                await message.reply_text("Müziği kapattım. 🎧")
            else:
                await message.reply_text("Zaten aktif bir müzik yayını yok.")
            return True

        if any(word.startswith(("tekrar", "dongu", "loop")) for word in words):
            if not await db.get_call(message.chat.id):
                await message.reply_text("Önce sesli sohbette bir parça başlatmamız lazım.")
            elif any(word in {"kapat", "off", "iptal"} for word in words):
                await db.set_loop(message.chat.id, 0)
                await message.reply_text("Tekrarı kapattım.")
            else:
                await db.set_loop(message.chat.id, 1)
                await message.reply_text("Bu parça bitince bir kez daha dönecek. 🔁")
            return True

        query = value
        remove_words = (
            "sarki", "sarkiyi", "sarkisini", "muzik", "parca", "parcayi",
            "dinle", "dinleyelim", "dinlemek", "dinlesek", "istiyorum", "isterim",
            "cal", "calarmisin", "calalim", "calin", "oynat", "ac", "acarmisin",
            "lutfen", "bana", "ben", "bir", "tane", "seslendir", "soyle",
            "yolla", "gonder", "sohbete", "gruba", "olsada", "olsa", "da",
            "iyi", "gider", "mi", "misin"
        )
        for word in remove_words:
            query = re.sub(rf"\b{word}\w*\b", " ", query)
        query = re.sub(r"\s+", " ", query).strip()

        if not query:
            await message.reply_text("Ne açalım? Sanatçı ya da şarkı adını söyle, ben sesli sohbete getireyim. 🎶")
            return True

        # Search artist requests broadly, then use the existing voice-chat queue/player.
        artist_request = any(word.startswith(("dinle", "dinlesek", "dinlemek", "dinley")) for word in words)
        search_query = f"{query} en sevilen şarkıları" if artist_request else query
        status = await message.reply_text(f"Dur bakalım, {query} için güzel bir şey bulayım... 🔎")
        try:
            track = await yt.search(search_query, status.id, video=False)
            if not track:
                await status.edit_text(f"{query} için uygun bir parça bulamadım. Başka bir şarkı deneyelim mi?")
                return True
            if track.duration_sec > config.DURATION_LIMIT:
                await status.edit_text(f"Bu parça süre sınırını aşıyor ({config.DURATION_LIMIT // 60} dakika).")
                return True

            track.user = message.from_user.mention if message.from_user else "Grup"
            position = queue.add(message.chat.id, track)
            if position != 0 or await db.get_call(message.chat.id):
                await status.edit_text(f"🎶 {track.title} sıraya eklendi. Sıra: {position}")
                return True

            if not track.file_path:
                await status.edit_text(f"🎵 {track.title} hazırlanıyor, az kaldı...")
                try:
                    track.file_path = await yt.start_progressive_media(track.id, video=False)
                except Exception:
                    logger.exception("ELTİLER AI progressive voice playback startup failed.")
                if not track.file_path:
                    track.file_path = await yt.download(track.id, video=False)
            if not track.file_path:
                await status.edit_text("Şarkıyı hazırlayamadım. Biraz sonra tekrar deneyelim.")
                return True

            await anon.play_media(chat_id=message.chat.id, message=status, media=track)
            return True
        except Exception:
            logger.exception("ELTİLER AI voice-chat music routing failed.")
            try:
                await status.edit_text("Şarkıyı sesli sohbette başlatırken bir sorun çıktı. Biraz sonra tekrar deneyelim.")
            except Exception:
                pass
            return True

    @staticmethod
    def is_image_request(text):
        """Detect direct image-generation requests without waking for casual mentions."""
        value = _norm(text)
        image_actions = (
            "ciz", "olustur", "uret", "tasarla", "hazirla", "yap",
            "resmet", "illustrate", "generate", "create", "draw", "design",
        )
        image_nouns = (
            "resim", "resmi", "gorsel", "fotograf", "foto", "portre",
            "illustrasyon", "image", "logo", "wallpaper", "afis",
        )
        words = value.split()
        has_action = any(
            word in image_actions or word.startswith(
                ("ciz", "olustur", "uret", "tasarla", "hazirla", "resmet")
            )
            for word in words
        )
        has_noun = any(word.startswith(image_nouns) for word in words)
        return has_action and (
            has_noun or any(word.startswith(("ciz", "resmet", "draw", "illustrate")) for word in words)
        )

    async def reply(self, message, persona="eltiler"):
        text = (message.text or "").strip()
        if not text:
            return
        async with self.locks[message.chat.id]:
            fixed = self.identity_reply(text, persona=persona)
            if fixed:
                await self._reply_with_emojis(message, fixed)
                return
            try:
                # Clone bots use their own command/playback handlers. Do not route
                # natural-language media actions through the main ELTİLER player.
                if persona != "sancak":
                    if await self._route_catalog(message, text):
                        return
                    if await self._route_music(message, text):
                        return
                history_key = (
                    message.chat.id if persona == "eltiler"
                    else f"{message.chat.id}:{persona}"
                )
                answer = await self._generate(history_key, text, persona=persona)
                if answer:
                    await self._reply_with_emojis(message, answer)
            except asyncio.TimeoutError:
                logger.warning("ELTİLER AI request timed out in chat %s", message.chat.id)
            except Exception:
                logger.exception("ELTİLER AI failed in chat %s", message.chat.id)

eltiler_ai = EltilerAI()
