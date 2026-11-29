"""Owner-only commands for indexing the private film archive."""
from pyrogram import filters

from anony import app, config, film_archive


@app.on_message(filters.command("filmscan") & filters.user(config.OWNER_ID))
async def filmscan_command(_, message):
    status = await message.reply_text("🔎 Özel film arşivi taranıyor. Bu işlem biraz sürebilir...")
    try:
        scanned, indexed = await film_archive.scan_history()
        total = await film_archive.stats()
        await status.edit_text(
            "✅ <b>Arşiv taraması tamamlandı.</b>\n"
            f"Kontrol edilen mesaj: <code>{scanned}</code>\n"
            f"Video kaydı bulunan mesaj: <code>{indexed}</code>\n"
            f"MongoDB toplam video kaydı: <code>{total}</code>"
        )
    except Exception as exc:
        await status.edit_text(
            "❌ Arşiv taraması başlatılamadı. "
            f"<code>{type(exc).__name__}</code> hatası oluştu. "
            "Heroku loglarını kontrol et."
        )


@app.on_message(filters.command("filmstats") & filters.user(config.OWNER_ID))
async def filmstats_command(_, message):
    total = await film_archive.stats()
    await message.reply_text(f"🎞 Arşivde kayıtlı video: <code>{total}</code>")
