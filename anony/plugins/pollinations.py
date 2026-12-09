""""Generate images with the Pollinations Classic image API."""

import asyncio
from io import BytesIO
from urllib.parse import quote

import aiohttp
from pyrogram import filters, types

from anony import app

POLLINATIONS_IMAGE_URL = "https://image.pollinations.ai/prompt/"
MAX_PROMPT_LENGTH = 700
RETRYABLE_STATUS = 503
RETRY_DELAY_SECONDS = 10


async def _request_image(session, url, params):
    async with session.get(url, params=params) as response:
        if response.status != 200:
            detail = (await response.text())[:250]
            raise RuntimeError(f"Pollinations API HTTP {response.status}: {detail}")
        content_type = response.headers.get("Content-Type", "").lower()
        if not content_type.startswith("image/"):
            raise RuntimeError("API geçerli bir görsel dosyası döndürmedi.")
        image_data = await response.read()
        if not image_data:
            raise RuntimeError("API boş görsel yanıtı döndürdü.")
        return image_data


async def generate_image(message: types.Message, prompt: str):
    """Generate and send an image for /img or a natural-language AI request."""
    prompt = (prompt or "").strip()
    if not prompt:
        return await message.reply_text("Nasıl bir görsel oluşturmamı istediğini tarif et.")
    if len(prompt) > MAX_PROMPT_LENGTH:
        return await message.reply_text(
            f"Görsel açıklaması en fazla {MAX_PROMPT_LENGTH} karakter olabilir."
        )

    status = await message.reply_text("🎨 Görsel hazırlanıyor, lütfen bekle...")
    url = POLLINATIONS_IMAGE_URL + quote(prompt, safe="")
    params = {
        "model": "flux",
        "width": 1024,
        "height": 1024,
        "nologo": "true",
        "private": "true",
        "safe": "true",
    }
    timeout = aiohttp.ClientTimeout(total=180, connect=20)

    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            try:
                image_data = await _request_image(session, url, params)
            except RuntimeError as exc:
                # Classic API explicitly asks clients to retry after 10 seconds
                # when its shared capacity is exhausted (HTTP 503).
                if "HTTP 503:" not in str(exc):
                    raise
                await status.edit_text(
                    "Pollinations şu anda yoğun. 10 saniye bekleyip yeniden deniyorum..."
                )
                await asyncio.sleep(RETRY_DELAY_SECONDS)
                image_data = await _request_image(session, url, params)

        image_file = BytesIO(image_data)
        image_file.name = "pollinations.png"
        await message.reply_photo(
            photo=image_file,
            caption=f"{prompt[:900]}\\n\\nÜretildi: Pollinations.ai",
            reply_to_message_id=message.id,
        )
        try:
            await status.delete()
        except Exception:
            pass
    except asyncio.TimeoutError:
        await status.edit_text("Görsel üretimi zaman aşımına uğradı. Daha sonra tekrar deneyebilirsin.")
    except Exception as exc:
        error_text = str(exc)
        if "HTTP 503:" in error_text:
            user_error = (
                "Pollinations görsel servisi şu anda kapasite sınırında. "
                "10 saniye sonra tekrar deneyebilirsin veya API anahtarı kullanabilirsin."
            )
        else:
            user_error = f"Görsel oluşturulamadı: {error_text[:350]}"
        await status.edit_text(user_error)


@app.on_message(filters.command(["img", "image"]) & filters.group & ~app.bl_users)
async def pollinations_image_handler(_, message: types.Message):
    if not message.from_user:
        return

    prompt = " ".join(message.command[1:]).strip()
    if not prompt:
        return await message.reply_text(
            "Kullanım: /img oluşturmak istediğin görseli tarif et."
        )
    await generate_image(message, prompt)
