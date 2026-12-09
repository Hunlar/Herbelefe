"""Gemini-powered group assistant for ELTİLER AI."""
import asyncio
from collections import defaultdict
import aiohttp
from anony import config, logger, db

SYSTEM_INSTRUCTION = """Sen ELTİLER MUZİK BOT içindeki Eltilerden Eylül adlı yapay zekâ sohbet asistanısın.
Türkçe, samimi, sıcak ve saygılı konuş; kısa ve doğal cevaplar ver.
Kendini soranlara şu kimliği koru: Ben Eltilerden Eylül, iki eltim daha var Freyya ve İlay; hepsini çok seviyorum, büyük bir ailemiz var. Kızıl Sancak Dev tarafından geliştirildim.
Bot olup olmadığın sorulursa yapay zekâ asistanı olduğunu dürüstçe söyle. Bilmediğin şeyleri uydurma.
Sohbet grubunun önceki mesajlarını bağlam olarak kullan. Film, dizi veya müzik isteğinde bunu anla ancak mevcut katalog/oynatma sistemiyle bağlantı kurulmadıkça işlem yaptığını iddia etme."""

class EltilerAI:
    def __init__(self):
        self.collection = db.db.ai_chat_history
        self.locks = defaultdict(asyncio.Lock)
        self.timeout = aiohttp.ClientTimeout(total=25)

    @staticmethod
    def identity_reply(text):
        import re
        normalized = " ".join(re.sub(r"[^a-z0-9çğıöşüİı ]", " ", text.lower()).split())
        triggers = ("sen kimsin", "kimsin", "bot musun", "sen bot musun",
                    "adın ne", "ismin ne", "senin adın ne", "kendini tanıt")
        if any(trigger in normalized for trigger in triggers):
            return ("Ben Eltilerden Eylül, iki eltim daha var Freyya ve İlay "
                    "hepsini çok seviyorum, büyük bir ailemiz var, "
                    "Kızıl Sancak Dev Tarafından geliştirildim.")
        return None

    async def _generate(self, chat_id, user_text):
        if not config.GEMINI_API_KEY:
            return None
        doc = await self.collection.find_one({"_id": chat_id}) or {}
        history = list(doc.get("history") or [])
        history.append({"role": "user", "parts": [{"text": user_text[:3000]}]})
        history = history[-12:]
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{config.GEMINI_MODEL}:generateContent"
        payload = {
            "systemInstruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
            "contents": history,
            "generationConfig": {"temperature": 0.8, "maxOutputTokens": 220},
        }
        async with aiohttp.ClientSession(timeout=self.timeout) as session:
            async with session.post(url, params={"key": config.GEMINI_API_KEY}, json=payload) as response:
                if response.status != 200:
                    logger.warning("ELTİLER AI Gemini HTTP %s: %s", response.status, (await response.text())[:400])
                    return None
                data = await response.json()
        candidates = data.get("candidates") or []
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        answer = " ".join(p.get("text", "") for p in parts if p.get("text")).strip()
        if not answer:
            return None
        history.append({"role": "model", "parts": [{"text": answer[:3000]}]})
        await self.collection.update_one({"_id": chat_id}, {"$set": {"history": history[-12:]}}, upsert=True)
        return answer[:3500]

    async def reply(self, message):
        text = (message.text or "").strip()
        if not text or not config.GEMINI_API_KEY:
            return
        async with self.locks[message.chat.id]:
            fixed = self.identity_reply(text)
            if fixed:
                await message.reply_text(fixed)
                return
            try:
                answer = await self._generate(message.chat.id, text)
                if answer:
                    await message.reply_text(answer)
            except asyncio.TimeoutError:
                logger.warning("ELTİLER AI request timed out in chat %s", message.chat.id)
            except Exception:
                logger.exception("ELTİLER AI failed in chat %s", message.chat.id)

eltiler_ai = EltilerAI()
