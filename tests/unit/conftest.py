import pytest

from tests.fakes import World


@pytest.fixture(autouse=True)
async def stop_worlds():
    """Stop every service a test started, so no task outlives the test's event loop."""
    yield
    while World.started:
        await World.started.pop().service.stop()
