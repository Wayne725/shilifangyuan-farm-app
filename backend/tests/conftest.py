from __future__ import annotations

from datetime import datetime, timezone

import pytest
import time_machine
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.database import Base, create_engine
from app.rate_limit import reset_all


@pytest.fixture(autouse=True)
def isolated_credential_limits():
    reset_all()
    yield
    reset_all()


@pytest.fixture(autouse=True)
def business_meal_payment_methods(request, monkeypatch):
    # Existing business-meal cases cover the online path; payment-setting cases opt out to read the real setting.
    if request.node.get_closest_marker("business_meal_payment_settings") is None:
        async def allowed(_session, *, cash):
            return True
        monkeypatch.setattr("app.platform_settings.business_meal_payment_allowed", allowed)


@pytest.fixture
async def database_session():
    engine = create_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest.fixture(scope="session", autouse=True)
def business_hours_clock():
    # Integration cases start inside ordering hours; boundary tests supply their own clock.
    today = datetime.now(timezone.utc).replace(hour=4, minute=0, second=0, microsecond=0)
    with time_machine.travel(today, tick=True):
        yield


def pytest_configure(config):
    config.addinivalue_line("markers", "business_meal_payment_settings: read the real business-meal payment settings")
