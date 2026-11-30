from datetime import timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession

from .models import MealEvent, MealPickupNumberCounter, Order, OrderFulfillment, SalesChannel


async def assign_pickup_number(session: AsyncSession, order: Order) -> None:
    """Give a meal order the next pickup number of its Taiwan pickup date; numbers never repeat or change."""
    if order.sales_channel != SalesChannel.MEAL_PREORDER or order.pickup_number is not None:
        return
    await session.flush()
    pickup_at = await session.scalar(
        select(func.coalesce(OrderFulfillment.pickup_at, OrderFulfillment.pickup_starts_at, MealEvent.pickup_starts_at))
        .select_from(Order)
        .outerjoin(OrderFulfillment, OrderFulfillment.order_id == Order.id)
        .outerjoin(MealEvent, MealEvent.id == Order.meal_event_id)
        .where(Order.id == order.id)
    )
    if pickup_at is None:
        return
    if pickup_at.tzinfo is None:
        pickup_at = pickup_at.replace(tzinfo=timezone.utc)
    service_date = pickup_at.astimezone(ZoneInfo("Asia/Taipei")).date()
    table = MealPickupNumberCounter.__table__
    insert = postgresql.insert if session.get_bind().dialect.name == "postgresql" else sqlite.insert
    statement = insert(table).values(service_date=service_date, last_number=1).on_conflict_do_update(
        index_elements=[table.c.service_date], set_={"last_number": table.c.last_number + 1},
    ).returning(table.c.last_number)
    order.pickup_number = await session.scalar(statement)
    order.pickup_number_date = service_date


async def backfill_pickup_numbers(session: AsyncSession, today, *, apply: bool) -> list[tuple[str, str]]:
    """Number still-valid meal orders picked up from `today` on that were paid or booked before numbering existed."""
    from sqlalchemy import and_, case, or_

    from .models import PaymentStatus

    pickup = func.coalesce(OrderFulfillment.pickup_at, OrderFulfillment.pickup_starts_at, MealEvent.pickup_starts_at)
    business = and_(Order.meal_booking_type == "business", Order.invoice_handling != "on_payment")
    rows = (await session.execute(
        select(Order, pickup).outerjoin(OrderFulfillment, OrderFulfillment.order_id == Order.id)
        .outerjoin(MealEvent, MealEvent.id == Order.meal_event_id)
        .where(Order.sales_channel == SalesChannel.MEAL_PREORDER, Order.pickup_number.is_(None), Order.cancelled_at.is_(None),
               or_(Order.payment_status == PaymentStatus.PAID,
                   and_(business, Order.payment_status == PaymentStatus.PENDING)))
        .order_by(case((business, Order.created_at), else_=func.coalesce(Order.paid_at, Order.created_at)), Order.id)
    )).all()
    planned = []
    for order, pickup_at in rows:
        if pickup_at is None:
            continue
        if pickup_at.tzinfo is None:
            pickup_at = pickup_at.replace(tzinfo=timezone.utc)
        if pickup_at.astimezone(ZoneInfo("Asia/Taipei")).date() < today:
            continue
        if apply:
            await assign_pickup_number(session, order)
        planned.append((order.order_number, f"{order.pickup_number_date} #{order.pickup_number}" if apply else "待補號"))
    return planned


async def _main(apply: bool) -> None:
    from datetime import datetime

    from .database import SessionLocal

    async with SessionLocal() as session:
        async with session.begin():
            today = datetime.now(ZoneInfo("Asia/Taipei")).date()
            planned = await backfill_pickup_numbers(session, today, apply=apply)
            for number, result in planned:
                print(f"{number}  {result}")
            print(f"共 {len(planned)} 筆" + ("，已補號" if apply else "；目前只列清單，確認後加 --apply"))


if __name__ == "__main__":
    import argparse
    import asyncio

    parser = argparse.ArgumentParser(description="替取餐日在今天以後、尚未編號的便當訂單補取餐號碼")
    parser.add_argument("--apply", action="store_true")
    asyncio.run(_main(parser.parse_args().apply))
