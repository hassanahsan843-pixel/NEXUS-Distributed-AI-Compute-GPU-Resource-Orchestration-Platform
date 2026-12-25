import asyncio

from nexus.platform.loops import Loop


async def test_an_error_does_not_end_the_loop() -> None:
    rounds = 0

    async def work() -> None:
        nonlocal rounds
        rounds += 1
        if rounds == 3:
            loop.stop()
        raise RuntimeError

    loop = Loop("l", 0.001, work)
    await asyncio.wait_for(loop.run(), 2)
    assert rounds == 3


async def test_stop_waits_for_the_round_and_a_stuck_round_is_noticed() -> None:
    release, begun, finished = asyncio.Event(), asyncio.Event(), False

    async def work() -> None:
        nonlocal finished
        begun.set()
        await release.wait()
        finished = True

    loop = Loop("l", 0.001, work)
    task = asyncio.create_task(loop.run())
    await begun.wait()
    await asyncio.sleep(0.05)
    assert not loop.is_fresh(0.02)
    loop.stop()
    release.set()
    await asyncio.wait_for(task, 2)
    assert finished
    assert loop.is_fresh(1)
