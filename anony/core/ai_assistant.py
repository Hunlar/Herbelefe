"""Groq-powered ELTİLER AI assistant and intent router."""
import asyncio
import difflib
import html
import re
from pathlib import Path
from collections import defaultdict

import aiohttp
from pyrogram.enums import ParseMode

from anony import anon, app, config, db, logger, queue, yt
from anony.helpers._custom_emoji import apply_custom_emojis

SYSTEM_INSTRUCTION = """Sen ELTİLER MUZİK BOT içindeki Eltilerden Eylül adlı yapay zekâ sohbet asistanısın.
Daima Türkçe, samimi, sıcak ve saygılı konuş; kısa ve doğal cevaplar ver.
Yanıtlarında yalnızca botun özel emoji paketinde bulunan emojileri doğal ve ölçülü kullan. Paket dışı emoji uydurma; her cümleye emoji koyma.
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

        # Opening a specific film/series from the AI is an admin-only action.
        # Browsing the general catalog and genres remains available to everyone.
        asks_to_open_media = any(
            word.startswith(("izle", "oynat", "ac", "getir"))
            for word in words
        )
        if asks_to_open_media and not await self._is_group_admin(message):
            await self._deny_media_action(message)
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

        # Current-track and queue questions are answered from live player state.
        if any(word.startswith(("calan", "caliyor")) for word in words) and any(
            word in {"ne", "hangisi", "hangi"} for word in words
        ):
            if await db.get_call(message.chat.id):
                current = queue.get_current(message.chat.id)
                if current:
                    await message.reply_text(
                        f"Şu anda çalan parça: **{current.title}**"
                    )
                else:
                    await message.reply_text("Şu anda çalan parçanın bilgisine ulaşamadım.")
            else:
                await message.reply_text("Şu anda aktif bir müzik yayını yok.")
            return True

        if any(word.startswith(("tekrar", "dongu", "loop")) for word in words):
            if not await db.get_call(message.chat.id):
                await message.reply_text("Tekrar ayarı için önce sesli sohbette bir parça çalıyor olmalı.")
            elif any(word in {"kapat", "kapat", "off", "iptal"} for word in words):
                await db.set_loop(message.chat.id, 0)
                await message.reply_text("🔁 Tekrarı kapattım.")
            else:
                await db.set_loop(message.chat.id, 1)
                await message.reply_text("🔂 Şu anki parçayı bir kez tekrar edeceğim.")
            return True

        # Information-only questions remain open to all members.
        asks_status_only = (
            any(word.startswith(("calan", "caliyor")) for word in words)
            and any(word in {"ne", "hangisi", "hangi"} for word in words)
        )
        # Every action that changes playback or starts a new song is admin-only.
        if not asks_status_only and not await self._is_group_admin(message):
            await self._deny_media_action(message)
            return True

        # Natural-language transport controls use the existing player API.
        if any(word.startswith(("duraklat", "beklet", "pause")) for word in words):
            if not await db.get_call(message.chat.id):
                await message.reply_text("Şu anda sesli sohbette çalan bir yayın yok.")
            elif await db.playing(message.chat.id):
                await anon.pause(message.chat.id)
                await message.reply_text("⏸ Yayını duraklattım.")
            else:
                await message.reply_text("Yayın zaten duraklatılmış.")
            return True

        if any(word.startswith(("devam", "sur", "resume")) for word in words):
            if not await db.get_call(message.chat.id):
                await message.reply_text("Devam ettirebileceğim aktif bir yayın yok.")
            elif not await db.playing(message.chat.id):
                await anon.resume(message.chat.id)
                await message.reply_text("▶️ Yayına devam ediyorum.")
            else:
                await message.reply_text("Yayın zaten devam ediyor.")
            return True

        if any(word.startswith(("atla", "gec", "sonraki", "degistir")) for word in words):
            if await db.get_call(message.chat.id):
                await anon.play_next(message.chat.id)
                await message.reply_text("⏭ Sıradaki parçaya geçtim.")
            else:
                await message.reply_text("Şu anda sesli sohbette çalan bir parça yok.")
            return True

        if any(word.startswith(("durdur", "kapat", "bitir")) for word in words) and any(
            word.startswith(("muzik", "sarki", "yayini", "cal")) for word in words
        ):
            if await db.get_call(message.chat.id):
                await anon.stop(message.chat.id)
                await message.reply_text("⏹ Müziği durdurdum.")
            else:
                await message.reply_text("Şu anda aktif bir müzik yayını yok.")
            return True

        music_intent = any(
            word.startswith(("sarki", "muzik", "parca", "dinle", "cal", "oynat"))
            or word in {"ac", "acarmisin"}
            for word in words
        )
        if not music_intent:
            return False

        query = value
        remove_words = (
            "sarki", "sarkiyi", "sarkisini", "muzik", "parca", "parcayi",
            "dinle", "dinleyelim", "dinlemek", "istiyorum", "isterim",
            "cal", "calarmisin", "calalim", "calin", "oynat", "ac",
            "acarmisin", "lutfen", "bana", "ben", "bir", "tane", "seslendir",
            "soyle", "yolla", "gonder", "sohbete", "gruba"
        )
        for word in remove_words:
            query = re.sub(rf"\b{word}\w*\b", " ", query)
        query = re.sub(r"\s+", " ", query).strip()

        if not query:
            await message.reply_text("Hangi şarkıyı veya sanatçıyı arayayım? Örneğin: Müslüm Gürses dinlemek istiyorum.")
            return True

        # Artist-only requests are expanded to a popular-track search.
        artist_request = any(word.startswith(("dinle", "dinlemek", "dinley")) for word in words)
        search_query = f"{query} en sevilen şarkıları" if artist_request else query
        status = await message.reply_text("🔎 Şarkıyı arıyorum...")
        try:
            track = await yt.search(search_query, status.id, video=False)
            if not track:
                await status.edit_text("Bu isteğe uygun bir şarkı bulamadım. Sanatçı veya şarkı adını biraz daha açık yazar mısın?")
                return True
            if track.duration_sec > config.DURATION_LIMIT:
                await status.edit_text(f"Bu parça süre sınırını aşıyor ({config.DURATION_LIMIT // 60} dakika).")
                return True

            # Send the actual audio into the group chat, not just a text claim.
            file_path = await yt.download(track.id, video=False, audio_format="mp3")
            if not file_path or not Path(file_path).is_file():
                await status.edit_text("Şarkı bulundu ama ses dosyası hazırlanamadı.")
                return True
            size_mb = Path(file_path).stat().st_size / (1024 * 1024)
            if size_mb > config.DOWNLOAD_LIMIT_MB:
                await status.edit_text(f"Şarkı dosyası Telegram gönderim sınırını aşıyor ({size_mb:.1f} MB).")
                return True

            client = await db.get_client(message.chat.id)
            await client.send_audio(
                chat_id=message.chat.id,
                audio=file_path,
                title=track.title[:64],
                performer=track.channel_name or query[:64],
                caption=f"🎵 <b>{html.escape(track.title)}</b>\\nELTİLER AI ile istendi.",
                parse_mode=ParseMode.HTML,
                reply_to_message_id=message.id,
            )
            await status.delete()
            return True
        except Exception:
            logger.exception("ELTİLER AI music search/send failed.")
            try:
                await status.edit_text("Şarkıyı gruba gönderirken bir sorun oluştu. Biraz sonra tekrar deneyebiliriz.")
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
