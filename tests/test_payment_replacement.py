"""
Purchasing and payment-intent routes are disabled. Payment cancellation helpers
continue to handle events for orders that already exist.
"""

from unittest.mock import MagicMock, patch

import pytest
import pytest_asyncio

from db import Address, Order, OrderItem, User
from routers.payments import handle_payment_canceled


@pytest_asyncio.fixture
async def order(db_session, test_user):
    user = await db_session.get(User, test_user["id"])
    user.stripe_customer_id = "cus_test"
    address = Address(user_id=user.id, name="A", line1="1 St", city="Austin", state="TX",
                      postal_code="78701", country="US")
    db_session.add(address)
    await db_session.flush()
    order = Order(user_id=user.id, status="draft", payment_status="pending", fulfillment_status="draft",
                  total_amount=2500, shipping_cost=500, tax_amount=0, shipping_method_id="STANDARD",
                  shipping_address_id=address.id, stripe_payment_intent_id="pi_old")
    order.items = [OrderItem(product_id="1", variant_id="2", quantity=1, unit_price=2000, product_data={})]
    db_session.add(order)
    await db_session.commit()
    return order


class TestPurchasingRoutesDisabled:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("method,path,expected_status", [
        ("POST", "/orders/", 405),
        ("PUT", "/orders/1", 405),
        ("PUT", "/orders/admin/1", 405),
        ("POST", "/orders/shipping-rates", 405),
        ("POST", "/orders/1/cancel", 404),
        ("POST", "/payments/webhook", 404),
    ])
    async def test_order_processing_routes_are_unregistered(
            self, async_client, method, path, expected_status):
        with patch("routers.orders.stripe_client.create_payment_intent_async") as create, \
                patch("routers.orders.printful_client.cancel_printful_order_async") as cancel:
            response = await async_client.request(method, path)

        assert response.status_code == expected_status
        create.assert_not_called()
        cancel.assert_not_called()

    @pytest.mark.asyncio
    async def test_admin_cancellation_remains_registered(self, async_client):
        response = await async_client.post("/orders/admin/1/cancel")
        assert response.status_code == 401


class TestCanceledWebhook:
    @staticmethod
    def event(order, intent_id):
        return {"id": intent_id, "metadata": {"order_id": str(order.id)}}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("current", ["pi_new", None])
    async def test_replaced_intent_leaves_order_alone(self, db_session, order, current):
        order.stripe_payment_intent_id = current
        await db_session.commit()
        await handle_payment_canceled(self.event(order, "pi_old"), db_session)
        await db_session.refresh(order)
        assert (order.status, order.payment_status) == ("draft", "pending")

    @pytest.mark.asyncio
    async def test_current_intent_still_cancels_order(self, db_session, order):
        await handle_payment_canceled(self.event(order, "pi_old"), db_session)
        await db_session.refresh(order)
        assert (order.status, order.payment_status) == ("canceled", "canceled")


class TestStripeClient:
    @pytest.mark.asyncio
    async def test_cancel_calls_stripe(self, db_session):
        from services import stripe_client
        with patch("services.stripe_client.STRIPE_SECRET_KEY", "sk_test_x"), \
                patch("services.stripe_client.stripe.PaymentIntent.cancel") as cancel:
            cancel.return_value = MagicMock(id="pi_old", status="canceled")
            await stripe_client.cancel_payment_intent_async("pi_old", db=db_session)
        cancel.assert_called_once_with("pi_old")
