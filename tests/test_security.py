"""
Regression tests for security fixes.
"""

import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from db import Address, ErrorLog, Order, OrderItem, User, WebhookLog
from routers.instagram import is_instagram_image_url
from schemas.orders import OrderCreate
from schemas.shipping import ShippingRateRequest
from utils import rate_limit as rate_limit_module

PASSWORD = "TestPassword123!"  # matches the test_user fixture


class TestImageProxy:
    @pytest.mark.parametrize("url", [
        "https://scontent.cdninstagram.com/v/a.jpg?x=1",
        "https://scontent-lax3-1.cdninstagram.com/v/a.jpg",
    ])
    def test_allows_instagram(self, url):
        assert is_instagram_image_url(url)

    @pytest.mark.parametrize("url", [
        "https://scontent@127.0.0.1:8443/x?cdninstagram.com",
        "https://scontent@127.0.0.1/x.cdninstagram.com",
        "https://scontent.evil.example/cdninstagram.com",
        "https://scontent.cdninstagram.com.evil.example/a.jpg",
        "https://scontentcdninstagram.com/a.jpg",
        "https://scontent.evilcdninstagram.com/a.jpg",
        "https://user@scontent.cdninstagram.com/a.jpg",
        "https://scontent.cdninstagram.com:8443/a.jpg",
        "https://scontent.cdninstagram.com:bad/a.jpg",
        "https://127.0.0.1\\@scontent.cdninstagram.com/a.jpg",
        "http://scontent.cdninstagram.com/a.jpg",
    ])
    def test_rejects_everything_else(self, url):
        assert not is_instagram_image_url(url)

    @pytest.mark.asyncio
    async def test_endpoint_never_fetches_bad_url(self, async_client):
        import base64
        encoded = base64.urlsafe_b64encode(b"https://scontent@127.0.0.1:9/x?cdninstagram.com").decode()
        with patch("routers.instagram.httpx.AsyncClient") as client:
            response = await async_client.get(f"/instagram/proxy/image/{encoded}")
        assert response.status_code == 400
        client.assert_not_called()


class TestAuthProtection:
    @pytest.mark.asyncio
    async def test_forgot_password_needs_captcha(self, async_client):
        response = await async_client.post("/auth/forgot-password", json={"email": "a@example.com"})
        assert response.status_code == 422

        with patch("routers.limited_auth.verify_hcaptcha", AsyncMock(return_value=False)):
            response = await async_client.post(
                "/auth/forgot-password", data={"email": "a@example.com", "h_captcha_token": "bad"})
        assert response.status_code == 400

    @pytest.mark.asyncio
    @pytest.mark.parametrize("body_format", ["json", "data"])
    @pytest.mark.parametrize("path, method", [
        ("/auth/forgot-password", "forgot_password"), ("/auth/request-verify", "request_verify")])
    @pytest.mark.parametrize("captcha_ok", [True, False])
    async def test_captcha_routes_accept_json_and_form(
            self, async_client, db_session, test_user, path, method, body_format, captcha_ok):
        (await db_session.get(User, test_user["id"])).is_verified = False
        await db_session.commit()
        body = {"email": test_user["email"], "h_captcha_token": "token"}
        with patch("routers.limited_auth.verify_hcaptcha", AsyncMock(return_value=captcha_ok)) as captcha, \
                patch(f"auth.UserManager.{method}", AsyncMock()) as sent:
            response = await async_client.post(path, **{body_format: body})
        captcha.assert_awaited_once_with("token")
        assert response.status_code == (200 if captcha_ok else 400)
        assert sent.await_count == (1 if captcha_ok else 0)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("body", [
        {"json": {}}, {"json": []}, {"json": None}, {"data": {"email": "a@example.com"}},
        {"json": {"email": "not-an-email", "h_captcha_token": "x"}},
        {"json": {"email": "a@example.com", "h_captcha_token": 5}},
        {"files": {"email": ("f", b"x"), "h_captcha_token": ("f", b"x")}},
    ])
    async def test_captcha_routes_reject_bad_bodies(self, async_client, body):
        response = await async_client.post("/auth/forgot-password", **body)
        assert response.status_code == 422

    @pytest.mark.asyncio
    @pytest.mark.parametrize("path, body, limit", [
        ("/auth/jwt/login", {"data": {"username": "a@example.com", "password": "x"}}, 10),
        ("/auth/cookie/login", {"data": {"username": "a@example.com", "password": "x"}}, 10),
        ("/auth/register", {"json": {"email": "bad", "password": "x"}}, 5),
        ("/auth/reset-password", {"json": {"token": "x", "password": "x"}}, 5),
        ("/auth/request-verify-token", {"json": {"email": "a@example.com"}}, 5),
    ])
    async def test_rate_limited(self, async_client, path, body, limit):
        codes = [(await async_client.post(path, **body)).status_code for _ in range(limit + 1)]
        assert 429 not in codes[:limit]
        assert codes[limit] == 429

    @pytest.mark.asyncio
    async def test_spoofed_ip_header_does_not_dodge_limit(self, async_client):
        codes = [
            (await async_client.post(
                "/auth/jwt/login", data={"username": "a@example.com", "password": "x"},
                headers={"X-Forwarded-For": f"10.0.0.{i}", "X-Real-IP": f"10.0.0.{i}"},
            )).status_code for i in range(11)
        ]
        assert codes[-1] == 429

    @pytest.mark.asyncio
    async def test_configured_proxy_header_separates_clients(self, async_client, monkeypatch):
        monkeypatch.setattr(rate_limit_module, "CLIENT_IP_HEADER", "X-Real-IP")
        for i in range(12):
            response = await async_client.post(
                "/auth/jwt/login", data={"username": "a@example.com", "password": "x"},
                headers={"X-Real-IP": f"10.0.0.{i}"})
            assert response.status_code == 400

    @pytest.mark.parametrize("secret", ["", "SECRET-CHANGE-THIS-IN-PRODUCTION"])
    def test_refuses_to_start_without_jwt_secret(self, secret):
        result = subprocess.run(
            [sys.executable, "-c", "import auth"], capture_output=True, text=True,
            env={**os.environ, "JWT_SECRET": secret})
        assert result.returncode != 0
        assert "JWT_SECRET must be set" in result.stderr


class TestPasswords:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("password, status", [("short12", 400), ("x" * 129, 400), ("longenough", 201)])
    async def test_register_length(self, async_client, password, status):
        with patch("auth.UserManager.on_after_register", AsyncMock()):
            response = await async_client.post(
                "/auth/register", json={"email": "new@example.com", "password": password})
        assert response.status_code == status

    @pytest.mark.asyncio
    @pytest.mark.parametrize("body, status", [
        ({"password": "NewPassword456!"}, 400),
        ({"password": "NewPassword456!", "current_password": "wrong"}, 400),
        ({"password": "short", "current_password": PASSWORD}, 400),
        ({"password": None, "current_password": PASSWORD}, 400),
        ({"password": "NewPassword456!", "current_password": PASSWORD}, 200),
        ({"full_name": "Just a name"}, 200),
    ])
    async def test_change_needs_current_password(
            self, async_client, db_session, test_user, auth_headers, body, status):
        response = await async_client.patch("/users/me", json=body, headers=auth_headers)
        assert response.status_code == status

        changed = status == 200 and "password" in body
        login = await async_client.post(
            "/auth/jwt/login",
            data={"username": test_user["email"], "password": "NewPassword456!" if changed else PASSWORD})
        assert login.status_code == 200


class TestQuantities:
    @pytest.mark.parametrize("quantity", [-1, 0, 101])
    def test_bad_quantity_rejected(self, quantity):
        with pytest.raises(ValidationError):
            OrderCreate(items=[{"product_id": "1", "variant_id": "2", "quantity": quantity}],
                        shipping_address_id=1, shipping_method_id="STANDARD")
        with pytest.raises(ValidationError):
            ShippingRateRequest(items=[{"variant_id": 2, "quantity": quantity}], shipping_address_id=1)

    def test_good_quantity_accepted(self):
        for quantity in (1, 100):
            OrderCreate(items=[{"product_id": "1", "variant_id": "2", "quantity": quantity}],
                        shipping_address_id=1, shipping_method_id="STANDARD")

    def test_empty_order_rejected(self):
        with pytest.raises(ValidationError):
            OrderCreate(items=[], shipping_address_id=1, shipping_method_id="STANDARD")


class TestForceUpdate:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("force", [False, True])
    async def test_customer_always_pays_new_shipping(
            self, async_client, db_session, test_user, auth_headers, force):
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
        order_id, address_id = order.id, address.id

        rates = AsyncMock(return_value=[{"id": "STANDARD", "name": "Standard", "rate": "30.00"}])
        intent = AsyncMock(return_value={"id": "pi_new", "client_secret": "secret"})
        with patch("routers.orders.printful_client.get_printful_store_async", AsyncMock()), \
                patch("routers.orders.printful_client.fetch_shipping_rates_async", rates), \
                patch("routers.orders.stripe_client.get_payment_intent_async",
                      AsyncMock(return_value={"status": "requires_payment_method"})), \
                patch("routers.orders.stripe_client.cancel_payment_intent_async", AsyncMock()), \
                patch("routers.orders.stripe_client.create_payment_intent_async", intent):
            response = await async_client.put(
                f"/orders/{order_id}", headers=auth_headers,
                json={"shipping_address_id": address_id, "shipping_method_id": "STANDARD", "force_update": force})

        assert response.status_code == 200, response.text
        assert response.json()["total_amount"] == 5000
        assert response.json()["stripe_payment_intent_id"] == "pi_new"
        assert intent.await_args.kwargs["amount"] == 5000


class TestRequestHandling:
    @pytest.mark.asyncio
    async def test_oversized_body_rejected(self, async_client, db_session):
        response = await async_client.post("/printful/webhook", content=b"x" * (1024 * 1024 + 1))
        assert response.status_code == 413
        assert await db_session.scalar(select(func.count()).select_from(WebhookLog)) == 0

    @pytest.mark.asyncio
    async def test_oversized_chunked_body_rejected(self, async_client):
        async def chunks():
            for _ in range(20):
                yield b"x" * 100_000
        response = await async_client.post("/printful/webhook", content=chunks())
        assert response.status_code == 413

    @staticmethod
    def _stripe_request(secret):
        payload = json.dumps({"id": "evt", "object": "event", "type": "customer.created",
                              "data": {"object": {"id": "cus", "object": "customer", "metadata": {}}}})
        now = int(time.time())
        signature = hmac.new(secret.encode(), f"{now}.{payload}".encode(), hashlib.sha256).hexdigest()
        return {"content": payload, "headers": {"stripe-signature": f"t={now},v1={signature}"}}

    @pytest.mark.asyncio
    async def test_forged_stripe_webhook_stores_nothing(self, async_client, db_session):
        with patch("routers.payments.stripe_client.STRIPE_WEBHOOK_SECRET", "whsec_real"):
            forged = await async_client.post("/payments/webhook", **self._stripe_request("whsec_wrong"))
            unsigned = await async_client.post("/payments/webhook", content="{}")
        assert forged.status_code == unsigned.status_code == 400
        for table in (WebhookLog, ErrorLog):
            assert await db_session.scalar(select(func.count()).select_from(table)) == 0

    @pytest.mark.asyncio
    async def test_real_stripe_webhook_accepted(self, async_client, db_session):
        with patch("routers.payments.stripe_client.STRIPE_WEBHOOK_SECRET", "whsec_real"):
            response = await async_client.post("/payments/webhook", **self._stripe_request("whsec_real"))
        assert response.status_code == 200
        assert await db_session.scalar(select(func.count()).select_from(WebhookLog)) == 1

    @pytest.mark.asyncio
    async def test_errors_do_not_leak_details(self, async_client):
        with patch("main.printful_client.get_printful_store_async", AsyncMock(side_effect=RuntimeError("db-password"))), \
                patch("main._products_list_cache", {"data": None, "timestamp": None}):
            response = await async_client.get("/products")
        assert response.status_code == 500
        assert "db-password" not in response.text
