"""
Changing an order replaces its payment intent. The old one must become unpayable,
without the resulting Stripe webhook canceling the order.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from db import Address, Order, OrderItem, User
from routers.payments import handle_payment_canceled

O = "routers.orders."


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


class Mocks:
    """Stand-ins for Stripe and Printful that record the order of Stripe calls."""

    def __init__(self, intent_status="requires_payment_method"):
        self.calls = MagicMock()
        self.get = AsyncMock(return_value={"status": intent_status})
        self.cancel = AsyncMock()
        self.create = AsyncMock(return_value={"id": "pi_new", "client_secret": "secret"})
        self.printful_update = AsyncMock(return_value={"id": 1})
        self.calls.attach_mock(self.cancel, "cancel")
        self.calls.attach_mock(self.create, "create")

    async def put(self, client, path, headers, order, **extra):
        rates = [{"id": "STANDARD", "name": "Standard", "rate": "30.00"}]
        with patch(O + "printful_client.get_printful_store_async", AsyncMock()), \
                patch(O + "printful_client.fetch_shipping_rates_async", AsyncMock(return_value=rates)), \
                patch(O + "printful_client.update_printful_order_async", self.printful_update), \
                patch(O + "stripe_client.get_payment_intent_async", self.get), \
                patch(O + "stripe_client.cancel_payment_intent_async", self.cancel), \
                patch(O + "stripe_client.create_payment_intent_async", self.create):
            return await client.put(path, headers=headers, json={
                "shipping_address_id": order.shipping_address_id,
                "shipping_method_id": "STANDARD", **extra})


def unchanged(order):
    return (order.stripe_payment_intent_id, order.payment_status, order.total_amount) == ("pi_old", "pending", 2500)


class TestCustomerUpdate:
    @pytest.mark.asyncio
    async def test_old_intent_canceled_before_new_one_created(self, async_client, order, auth_headers):
        mocks = Mocks()
        response = await mocks.put(async_client, f"/orders/{order.id}", auth_headers, order)
        assert response.status_code == 200, response.text
        assert response.json()["stripe_payment_intent_id"] == "pi_new"
        assert [c[0] for c in mocks.calls.mock_calls] == ["cancel", "create"]
        assert mocks.cancel.await_args.args[0] == "pi_old"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", ["processing", "requires_capture", "succeeded"])
    async def test_refused_once_payment_started(self, async_client, db_session, order, auth_headers, status):
        mocks = Mocks(status)
        response = await mocks.put(async_client, f"/orders/{order.id}", auth_headers, order)
        assert response.status_code == 409
        assert mocks.calls.mock_calls == []
        await db_session.refresh(order)
        assert unchanged(order)

    @pytest.mark.asyncio
    async def test_refused_when_stripe_unreachable(self, async_client, db_session, order, auth_headers):
        mocks = Mocks()
        mocks.get.side_effect = RuntimeError("down")
        response = await mocks.put(async_client, f"/orders/{order.id}", auth_headers, order)
        assert response.status_code == 503
        assert mocks.calls.mock_calls == []
        await db_session.refresh(order)
        assert unchanged(order)

    @pytest.mark.asyncio
    async def test_already_canceled_intent_is_not_canceled_again(self, async_client, order, auth_headers):
        mocks = Mocks("canceled")
        response = await mocks.put(async_client, f"/orders/{order.id}", auth_headers, order)
        assert response.status_code == 200
        assert [c[0] for c in mocks.calls.mock_calls] == ["create"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("failure", [{"side_effect": RuntimeError("down")}, {"return_value": None}])
    async def test_old_intent_survives_printful_failure(
            self, async_client, db_session, order, auth_headers, failure):
        order.printful_order_id = "123"
        order.shipping_address = "A\n1 St\nAustin, TX 78701\nUS"
        await db_session.commit()
        mocks = Mocks()
        mocks.printful_update.configure_mock(**failure)
        response = await mocks.put(async_client, f"/orders/{order.id}", auth_headers, order)
        assert response.status_code == 500
        mocks.printful_update.assert_awaited_once()
        assert mocks.calls.mock_calls == []
        await db_session.refresh(order)
        assert unchanged(order)

    @pytest.mark.asyncio
    async def test_failed_cancel_does_not_block_the_change(self, async_client, order, auth_headers):
        mocks = Mocks()
        mocks.cancel.side_effect = RuntimeError("down")
        response = await mocks.put(async_client, f"/orders/{order.id}", auth_headers, order)
        assert response.status_code == 200
        assert response.json()["stripe_payment_intent_id"] == "pi_new"


class TestAdminUpdate:
    @pytest.mark.asyncio
    async def test_cancels_old_intent(self, async_client, db_session, order, superuser_headers):
        db_session.expunge_all()  # load everything fresh, like a real request
        mocks = Mocks()
        response = await mocks.put(async_client, f"/orders/admin/{order.id}", superuser_headers, order)
        assert response.status_code == 200, response.text
        assert [c[0] for c in mocks.calls.mock_calls] == ["cancel", "create"]

    @pytest.mark.asyncio
    async def test_force_update_keeps_old_intent(self, async_client, db_session, order, superuser_headers):
        db_session.expunge_all()  # load everything fresh, like a real request
        mocks = Mocks()
        response = await mocks.put(
            async_client, f"/orders/admin/{order.id}", superuser_headers, order, force_update=True)
        assert response.status_code == 200, response.text
        assert mocks.calls.mock_calls == []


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
