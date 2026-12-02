import pytest


@pytest.fixture(autouse=True)
def business_meal_payment_methods(monkeypatch):
    # These concurrency cases book business meals online; the payment settings are covered in tests/.
    async def allowed(_session, *, cash):
        return True
    monkeypatch.setattr("app.platform_settings.business_meal_payment_allowed", allowed)
