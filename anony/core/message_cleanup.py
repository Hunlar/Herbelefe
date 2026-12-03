"""Helpers for automatically removing transient group messages."""
import asyncio


async def delete_after(message, delay: int = 30) -> None:
    """Delete a bot message after delay; never raises into the caller."""
    async def _delete():
        await asyncio.sleep(delay)
        try:
            await message.delete()
        except Exception:
            pass

    asyncio.create_task(_delete())
