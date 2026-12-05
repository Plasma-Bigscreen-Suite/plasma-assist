"""Small helpers shared by the tests."""

import asyncio


async def fast(_seconds: float) -> None:
    """A stand-in for asyncio.sleep that does not make the tests wait out back-offs."""
    await asyncio.sleep(0.01)


async def until(condition, limit: float = 5.0) -> None:
    """Wait until `condition()` is true; fail after `limit` seconds."""
    async with asyncio.timeout(limit):
        while not condition():
            await asyncio.sleep(0.005)
