import asyncio

import pytest
from alembic import command
from sqlalchemy import select

from app.meal_pickup_numbers import assign_pickup_number
from app.models import Order
from pgtests.test_walk_in_sales_migration import migrated_database  # noqa: F401
from tests.test_meal_cancellation_review import seed_cancellation_order
from tests.test_meal_pickup_numbers import meal_order, taipei


@pytest.mark.asyncio
async def test_concurrent_payments_on_the_same_day_never_share_a_number(migrated_database):
    await migrated_database.migrate(command.upgrade, "head")
    async with migrated_database.sessions() as session:
        c = await seed_cancellation_order(session)
        orders = [meal_order(c, f"M-PG-{index}", taipei(4, 11 + index)) for index in range(6)]
        await session.commit()
        ids = [order.id for order in orders]

    async def pay(order_id):
        async with migrated_database.sessions() as session:
            order = await session.get(Order, order_id)
            await assign_pickup_number(session, order)
            await session.commit()

    await asyncio.gather(*(pay(order_id) for order_id in ids))
    async with migrated_database.sessions() as session:
        numbers = sorted(await session.scalars(select(Order.pickup_number).where(Order.id.in_(ids))))
    assert numbers == [1, 2, 3, 4, 5, 6]
