"""
Printful can't sign its webhooks, so only the secret URL may change orders.
"""

from unittest.mock import patch

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from db import ErrorLog, Order, WebhookLog

W = "routers.printful_webhook."
SECRET = "s" * 43
OLD_URL = "/printful/wh-7f3a8b2c9e1d6f4a"
SHIPPED = {"type": "package_shipped", "data": {"order": {"id": 123456789}}}


@pytest_asyncio.fixture
async def order(db_session, test_user):
    order = Order(user_id=test_user["id"], status="draft", payment_status="paid", fulfillment_status="draft",
                  total_amount=2500, tax_amount=0, printful_order_id="123456789")
    db_session.add(order)
    await db_session.commit()
    return order


async def send(client, url, secret=SECRET, production=True, legacy=True):
    with patch(W + "WEBHOOK_SECRET", secret), patch(W + "IS_PRODUCTION", production), \
            patch(W + "LEGACY_WEBHOOK_ENABLED", legacy):
        return await client.post(url, json=SHIPPED)


async def log_count(db_session):
    return sum([await db_session.scalar(select(func.count()).select_from(t)) for t in (WebhookLog, ErrorLog)])


@pytest.mark.asyncio
async def test_secret_url_updates_order(async_client, db_session, order):
    response = await send(async_client, f"/printful/webhook/{SECRET}")
    assert response.status_code == 200
    await db_session.refresh(order)
    assert order.status == "shipped"


@pytest.mark.asyncio
@pytest.mark.parametrize("path, secret", [
    ("wrong", SECRET), (SECRET + "x", SECRET), (SECRET[:-1], SECRET), ("%C3%A9", SECRET),
    ("anything", ""),   # no secret configured: nothing may match
    ("%20", ""),
])
async def test_wrong_secret_rejected_and_not_stored(async_client, db_session, order, path, secret):
    response = await send(async_client, f"/printful/webhook/{path}", secret=secret)
    assert response.status_code == 404
    await db_session.refresh(order)
    assert order.status == "draft"
    assert await log_count(db_session) == 0


@pytest.mark.asyncio
async def test_secret_url_only_logs_outside_production(async_client, db_session, order):
    response = await send(async_client, f"/printful/webhook/{SECRET}", production=False)
    assert response.status_code == 200
    await db_session.refresh(order)
    assert order.status == "draft"
    assert await log_count(db_session) > 0


@pytest.mark.asyncio
async def test_old_url_works_until_disabled(async_client, db_session, order):
    assert (await send(async_client, OLD_URL)).status_code == 200
    await db_session.refresh(order)
    assert order.status == "shipped"


@pytest.mark.asyncio
async def test_old_url_can_be_disabled(async_client, db_session, order):
    assert (await send(async_client, OLD_URL, legacy=False)).status_code == 404
    await db_session.refresh(order)
    assert order.status == "draft"
    assert await log_count(db_session) == 0
