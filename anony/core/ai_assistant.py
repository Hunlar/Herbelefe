"""Groq-powered ELTİLER AI assistant and intent router."""
import asyncio
import difflib
import html
import re
from collections import defaultdict

import aiohttp
from pyrogram.enums import ParseMode

from anony import anon, config, db, logger, queue, yt
from anony.helpers._custom_emoji import apply_custom_emojis

SYSTEM_INSTRUCTION = """Sen ELTİLER MUZİK BOT içindeki Eltilerden Eylül adlı yapay zekâ sohbet asistanısın.
Daima Türkçe, samimi, sıcak ve saygılı konuş; kısa ve doğal cevaplar ver.
Yanıtlarında gerektiğinde botta tanımlı premium emoji paketindeki 🎵 🎬 💡 ❤️ ⭐️ 🔥 💎 gibi emojileri doğal ve ölçülü kullan; her cümleye emoji koyma.
Kimliğin sorulduğunda şu yanıtı aynen ver: Ben Eltilerden Eylül, iki eltim daha var Freyya ve İlay hepsini çok seviyorum, büyük bir ailemiz var, Kızıl Sancak Dev Tarafından geliştirildim.
Bilmediğin şeyleri uydurma. Gerçekleştirmediğin bir işlemi yapmış gibi söyleme.
Sohbet grubunun geçmişini bağlam olarak kullan. Film, dizi ve müzik işlemlerini sistem araçları gerçekleştirir; sadece sohbet ederek işlem yaptığını iddia etme.
Güvenlik, gizlilik ve saygı sınırlarını koru."""

def _norm(value):
    value = (value or "").lower().translate(str.maketrans({"ı":"i","ş":"s","ğ":"g","ü":"u","ö":"o","ç":"c"}))
    return re.sub(r"[^a-z0-9 ]+", " ", value).strip()

class EltilerAI:
    def __init__(self):
        self.collection = db.db.ai_chat_history
        self.locks = defaultdict(asyncio.Lock)
        self.timeout = aiohttp.ClientTimeout(total=25)

    @staticmethod
    def _format_custom_emoji(text):
        # Convert simple Markdown bold to HTML, then insert only bundled
        # Telegram custom emoji tags. Escape all model-provided HTML first.
        escaped = html.escape(text or "")
        escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped, flags=re.S)
        return apply_custom_emojis(escaped)

    async def _reply_with_emojis(self, message, text):
        await message.reply_text(
            self._format_custom_emoji(text),
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )

    @staticmethod
    def identity_reply(text):
        normalized = _norm(text)
        triggers = ("sen kimsin", "kimsin", "bot musun", "sen bot musun",
                    "adin ne", "ismin ne", "senin adin ne", "kendini tanit")
        if any(trigger in normalized for trigger in triggers):
            return ("Ben Eltilerden Eylül, iki eltim daha var Freyya ve İlay "
                    "hepsini çok seviyorum, büyük bir ailemiz var, "
                    "Kızıl Sancak Dev Tarafından geliştirildim.")
        return None

    async def _generate(self, chat_id, user_text):
        api_key = config.GROQ_API_KEY
        if not api_key:
            logger.warning("ELTİLER AI is waiting for GROQ_API_KEY.")
            return None

        doc = await self.collection.find_one({"_id": chat_id}) or {}
        stored_history = list(doc.get("history") or [])
        messages = [{"role": "system", "content": SYSTEM_INSTRUCTION}]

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
            "max_tokens": 300,
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        data = None
        async with aiohttp.ClientSession(timeout=self.timeout) as session:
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
        answer = (
            choices[0].get("message", {}).get("content", "").strip()
            if choices else ""
        )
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
                return await _show_group(message, media, ranked[0][1]["key"], edit=False)
        if media == "series":
            return await _show_page(message, "series", 0, edit=False)
        return await _show_menu(message, edit=False)

    async def _route_music(self, message, text):
        value = _norm(text)
        words = value.split()
        music_terms = {"sarki", "muzik", "cal", "calarmisin", "calalim", "calin",
                       "dinleyelim", "dinlet", "arabesk", "rap", "pop", "oynat",
                       "degistir", "sonraki"}
        if not any(word in music_terms for word in words):
            return False

        query = value
        for word in ("sarki", "sarkiyi", "muzik", "cal", "calarmisin", "calalim",
                     "calin", "dinleyelim", "dinlet", "oynat", "degistir",
                     "sonraki", "lutfen", "bana"):
            query = re.sub(rf"\b{word}\b", " ", query)
        query = re.sub(r"\s+", " ", query).strip()
        if not query:
            if any(word in words for word in ("degistir", "sonraki")):
                if await db.get_call(message.chat.id):
                    await message.reply_text("⏭️ Sıradaki şarkıya geçiyorum...")
                    await anon.play_next(message.chat.id)
                else:
                    await message.reply_text("Şu anda çalan bir şarkı yok. Önce bir şarkı isteyebilirsin.")
                return True
            await message.reply_text("Hangi şarkıyı çalmamı istersin? Şarkı veya sanatçı adını yazabilirsin.")
            return True

        sent = await message.reply_text("🔎 Şarkı aranıyor...")
        try:
            track = await yt.search(query, sent.id, video=False)
            if not track:
                return await sent.edit_text("Bu şarkıyı bulamadım. Başka bir şarkı adı deneyebilirsin.")
            if track.duration_sec > config.DURATION_LIMIT:
                return await sent.edit_text(
                    f"Şarkı süre sınırını aşıyor ({config.DURATION_LIMIT // 60} dakika)."
                )
            track.user = message.from_user.mention if message.from_user else "Grup"
            position = queue.add(message.chat.id, track)
            if position != 0 or await db.get_call(message.chat.id):
                return await sent.edit_text(
                    f"➕ **{track.title}** sıraya eklendi. Sıra: {position}"
                )
            if not track.file_path:
                await sent.edit_text("🎵 Şarkı hazırlanıyor...")
                try:
                    track.file_path = await yt.start_progressive_media(track.id, video=False)
                except Exception:
                    logger.exception("ELTİLER AI progressive audio startup failed.")
                if not track.file_path:
                    track.file_path = await yt.download(track.id, video=False)
            if not track.file_path:
                return await sent.edit_text("Şarkı indirilemedi. Biraz sonra tekrar deneyebilirsin.")
            await anon.play_media(chat_id=message.chat.id, message=sent, media=track)
            return True
        except Exception:
            logger.exception("ELTİLER AI music routing failed.")
            try:
                await sent.edit_text("Şarkıyı başlatırken bir sorun oluştu. Mevcut müzik sistemi çalışmaya devam ediyor.")
            except Exception:
                pass
            return True

    async def reply(self, message):
        text = (message.text or "").strip()
        if not text:
            return
        async with self.locks[message.chat.id]:
            fixed = self.identity_reply(text)
            if fixed:
                await self._reply_with_emojis(message, fixed)
                return
            try:
                if await self._route_catalog(message, text):
                    return
                if await self._route_music(message, text):
                    return
                answer = await self._generate(message.chat.id, text)
                if answer:
                    await self._reply_with_emojis(message, answer)
            except asyncio.TimeoutError:
                logger.warning("ELTİLER AI request timed out in chat %s", message.chat.id)
            except Exception:
                logger.exception("ELTİLER AI failed in chat %s", message.chat.id)

eltiler_ai = EltilerAI()
