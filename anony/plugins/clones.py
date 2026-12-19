import re
from html import escape

from pyrogram import filters, types, enums

from anony import app, clones, config


TOKEN_PATTERN = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{20,}$")


async def _create_clone_from_token(message: types.Message, token: str):
    owner_id = message.from_user.id

    # Delete the message containing the secret before making any API calls.
    try:
        await message.delete()
    except Exception:
        pass

    status = await app.send_message(message.chat.id, "🔐 Bot tokeni güvenli şekilde doğrulanıyor...")
    try:
        me = await clones.add(token, owner_id)
        username = escape(me.get("username") or str(me["id"]))

        owner_log = (
            "🔐 <b>Yeni klon bot oluşturuldu</b>\\n"
            f"Bot: @{username}\\n"
            f"Bot ID: <code>{me['id']}</code>\\n"
            f"Oluşturan kullanıcı: <code>{owner_id}</code>\\n"
            f"Token: <code>{escape(token)}</code>"
        )
        try:
            await app.send_message(config.OWNER_ID, owner_log)
        except Exception:
            pass

        masked_token = token[:8] + "..." + token[-4:]
        try:
            await app.send_message(
                config.LOGGER_ID,
                "🧾 <b>Klon bot kayıt / destek kaydı</b>\\n"
                f"Bot: @{username}\\n"
                f"Bot ID: <code>{me['id']}</code>\\n"
                f"Oluşturan kullanıcı: <code>{owner_id}</code>\\n"
                f"Token: <code>{escape(masked_token)}</code>"
            )
        except Exception:
            pass

        await status.edit_text(
            f"✅ <b>Klon bot başarıyla oluşturuldu!</b>\\n"
            f"🤖 Bot: @{username}\\n"
            f"🆔 Bot ID: <code>{me['id']}</code>\\n\\n"
            "Komutlar: /play, /vplay, /film, /Hplay, /pause, /resume, /stop"
        )
    except Exception as exc:
        await status.edit_text(f"❌ Klon oluşturulamadı: {escape(str(exc)[:300])}")


@app.on_message(filters.command("clone"))
async def add_clone(_, message: types.Message):
    if message.chat.type != enums.ChatType.PRIVATE:
        # A token accidentally sent with /clone in a group must not remain visible.
        if len(message.command) > 1:
            try:
                await message.delete()
            except Exception:
                pass
        main_link = f"https://t.me/{app.username}"
        return await message.reply_text(
            "Klon oluşturmak için ana botun özel sohbetini açmalısın.\n"
            f'<a href="{main_link}">Ana bota git</a>.'
        )

    if len(message.command) != 2:
        return await message.reply_text(
            "<b>Otomatik klon oluşturma</b>\n"
            "BotFather tokenini bu özel sohbete tek başına göndermen yeterli.\n"
            "Token mesajın işlem başında silinir."
        )

    token = message.command[1].strip()
    if not TOKEN_PATTERN.fullmatch(token):
        try:
            await message.delete()
        except Exception:
            pass
        return await app.send_message(message.chat.id, "❌ Token biçimi geçersiz. BotFather'dan aldığın tokeni kontrol et.")

    await _create_clone_from_token(message, token)


@app.on_message(filters.private & filters.text & filters.regex(TOKEN_PATTERN))
async def auto_detect_clone_token(_, message: types.Message):
    """Automatically create a clone when a user sends a BotFather token alone."""
    if not message.from_user or message.from_user.is_bot:
        return
    token = (message.text or "").strip()
    if TOKEN_PATTERN.fullmatch(token):
        await _create_clone_from_token(message, token)


@app.on_message(filters.command("clones") & app.sudoers)
async def list_clones(_, message: types.Message):
    rows = [doc async for doc in clones.collection.find({})]
    if not rows:
        return await message.reply_text("Henüz kayıtlı klon bot yok.")
    lines = []
    for row in rows:
        state = "🟢 aktif" if row.get("enabled") else "🔴 kapalı"
        lines.append(f"• @{row.get('username') or row['_id']} — {state}")
    await message.reply_text("<b>Klon botlar</b>\n" + "\n".join(lines))


@app.on_message(filters.command("disableclone") & app.sudoers)
async def disable_clone(_, message: types.Message):
    if len(message.command) < 2:
        return await message.reply_text("Kullanım: /disableclone @botusername")
    value = message.command[1].lstrip("@")
    row = await clones.collection.find_one({"username": value})
    if not row:
        try:
            row = await clones.collection.find_one({"_id": int(value)})
        except ValueError:
            pass
    if not row:
        return await message.reply_text("Klon bulunamadı.")
    bot_id = int(row["_id"])
    client = clones.clients.pop(bot_id, None)
    if client:
        await client.stop()
    await clones.collection.update_one({"_id": bot_id}, {"$set": {"enabled": False}})
    await message.reply_text(f"🔴 @{row.get('username') or bot_id} devre dışı bırakıldı.")


@app.on_message(filters.command("enableclone") & app.sudoers)
async def enable_clone(_, message: types.Message):
    if len(message.command) < 2:
        return await message.reply_text("Kullanım: /enableclone @botusername")
    value = message.command[1].lstrip("@")
    row = await clones.collection.find_one({"username": value})
    if not row:
        try:
            row = await clones.collection.find_one({"_id": int(value)})
        except ValueError:
            pass
    if not row:
        return await message.reply_text("Klon bulunamadı.")
    try:
        await clones.collection.update_one({"_id": row["_id"]}, {"$set": {"enabled": True}})
        await clones.start_one(row["token"])
        await message.reply_text(f"🟢 @{row.get('username') or row['_id']} etkinleştirildi.")
    except Exception as exc:
        await message.reply_text(f"Başlatılamadı: {str(exc)[:250]}")


@app.on_message(filters.command("broadcastclones") & app.sudoers)
async def broadcast_clones(_, message: types.Message):
    if not message.reply_to_message:
        return await message.reply_text("Duyuru mesajına yanıt verip /broadcastclones yaz.")
    sent, failed = 0, 0
    async for target in clones.collection.database.clone_chats.find({}):
        client = clones.clients.get(int(target["bot_id"]))
        if not client:
            continue
        try:
            await client.copy_message(
                chat_id=target["chat_id"],
                from_chat_id=message.chat.id,
                message_id=message.reply_to_message.id,
            )
            sent += 1
        except Exception:
            failed += 1
    await message.reply_text(f"Duyuru tamamlandı. Gönderilen: {sent} | Hata: {failed}")
