from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from telegram_work_bot.bot.service import build_dispatcher
from telegram_work_bot.core.config import Settings, get_settings
from telegram_work_bot.core.database import get_db_session
from telegram_work_bot.onboarding import service
from telegram_work_bot.security.access import AccessDeniedError, Principal
from telegram_work_bot.security.passwords import hash_secret
from telegram_work_bot.web.app import app

ORIGIN = "https://example.test"
FIELDS = {
    "full_name": "Test User",
    "email": "test@example.test",
    "organization": "Testing",
    "project_requested": "Test project",
    "reason": "Test installation",
}


@pytest.fixture
def cfg(monkeypatch):
    monkeypatch.setenv("ACCESS_REQUESTS_ENABLED", "true")
    monkeypatch.setenv("ACCESS_PUBLIC_URL", ORIGIN)
    monkeypatch.setenv("ACCESS_BOT_USERNAME", "TestAccessBot")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client(cfg):
    async def db():
        yield object()

    app.dependency_overrides[get_db_session] = db
    try:
        with TestClient(app, base_url=ORIGIN) as c:
            yield c
    finally:
        app.dependency_overrides.clear()


def test_public_page_and_link(client):
    response = client.get("/access-request")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "Запросить доступ" in response.text
    assert "Запросить доступ" in client.get("/login").text
    assert client.get("/assets/access-request.js").status_code == 200


def test_disabled_by_default(monkeypatch):
    monkeypatch.setenv("ACCESS_REQUESTS_ENABLED", "false")
    get_settings.cache_clear()
    with TestClient(app, base_url=ORIGIN) as c:
        assert c.get("/access-request").status_code == 404
        assert "Запросить доступ" not in c.get("/login").text
    get_settings.cache_clear()


def test_require_valid_origin():
    with pytest.raises(ValidationError):
        Settings(
            access_requests_enabled=True,
            access_public_url="http://example.test",
            access_bot_username="SomeBot",
        )


def test_submit_requires_origin_and_json(client, monkeypatch):
    submit = AsyncMock(return_value="A" * 43)
    monkeypatch.setattr(service, "submit", submit)
    assert client.post("/access-request/submit", json=FIELDS).status_code == 403
    assert (
        client.post(
            "/access-request/submit", json=FIELDS, headers={"Origin": "https://other.test"}
        ).status_code
        == 403
    )
    assert (
        client.post("/access-request/submit", data=FIELDS, headers={"Origin": ORIGIN}).status_code
        == 415
    )
    submit.assert_not_awaited()
    res = client.post("/access-request/submit", json=FIELDS, headers={"Origin": ORIGIN})
    assert res.status_code == 201
    assert res.json()["telegram_url"] == "https://t.me/TestAccessBot?start=access_" + "A" * 43
    assert submit.await_count == 1


def test_request_size_and_bad_email(client, monkeypatch):
    submit = AsyncMock()
    monkeypatch.setattr(service, "submit", submit)
    data = dict(FIELDS, reason="X" * 9000)
    assert (
        client.post("/access-request/submit", json=data, headers={"Origin": ORIGIN}).status_code
        == 413
    )
    data = dict(FIELDS, email="not-email")
    assert (
        client.post("/access-request/submit", json=data, headers={"Origin": ORIGIN}).status_code
        == 422
    )
    submit.assert_not_awaited()


def test_rate_limit_response(client, monkeypatch):
    monkeypatch.setattr(service, "submit", AsyncMock(side_effect=service.RequestLimit))
    assert (
        client.post("/access-request/submit", json=FIELDS, headers={"Origin": ORIGIN}).status_code
        == 429
    )


def test_activation_response_does_not_echo_secret(client, monkeypatch):
    activate = AsyncMock(return_value=False)
    monkeypatch.setattr(service, "activate", activate)
    res = client.post(
        "/activate-account/submit",
        json={"token": "B" * 43, "password": "LongSecret12345"},
        headers={"Origin": ORIGIN},
    )
    assert res.status_code == 409
    assert "LongSecret12345" not in res.text and "B" * 43 not in res.text


def test_anonymous_admin_denied(client):
    assert client.get("/api/v1/access-requests").status_code == 401
    assert client.get("/access-requests", follow_redirects=False).status_code == 303
    assert client.post(f"/api/v1/access-requests/{uuid4()}/reject").status_code == 401


def test_nonadmin_cannot_decide():
    actor = Principal(uuid4(), "Test", None, None, ())
    with pytest.raises(AccessDeniedError):
        service.require_admin(actor)


@pytest.mark.asyncio
async def test_claim_stores_only_hash():
    session = SimpleNamespace(
        execute=AsyncMock(), scalar=AsyncMock(side_effect=[0, 0]), add=Mock(), flush=AsyncMock()
    )
    token = await service.submit(session, service.RequestInput(**FIELDS), "127.0.0.1")
    row = session.add.call_args.args[0]
    assert row.claim_hash == hash_secret(token)
    assert row.status == "UNVERIFIED" and row.telegram_id is None
    assert service.TOKEN_RE.fullmatch(token)


@pytest.mark.asyncio
async def test_submit_rate_limit():
    session = SimpleNamespace(
        execute=AsyncMock(), scalar=AsyncMock(side_effect=[0, 5]), add=Mock(), flush=AsyncMock()
    )
    with pytest.raises(service.RequestLimit):
        await service.submit(session, service.RequestInput(**FIELDS), "127.0.0.1")
    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_bind_single_use():
    row = SimpleNamespace(id=uuid4(), telegram_id=None, claim_hash="hash", status="UNVERIFIED")
    session = SimpleNamespace(
        execute=AsyncMock(),
        scalar=AsyncMock(side_effect=[None, None, row]),
        add=Mock(),
        flush=AsyncMock(),
    )
    assert await service.bind(session, "A" * 43, 123)
    assert row.status == "PENDING" and row.telegram_id == 123 and row.claim_hash is None
    assert session.add.call_count == 1


@pytest.mark.asyncio
async def test_bind_never_overwrites_existing_identity():
    session = SimpleNamespace(execute=AsyncMock(), scalar=AsyncMock(return_value=uuid4()))
    assert not await service.bind(session, "A" * 43, 123)
    assert not await service.bind(session, "invalid", 123)


@pytest.mark.asyncio
async def test_activation_refuses_existing_password():
    uid = uuid4()
    row = SimpleNamespace(approved_user_id=uid, telegram_id=123)
    user = SimpleNamespace(
        id=uid, archived_at=None, status="ACTIVE", telegram_id=123, password_hash="already_exists"
    )
    session = SimpleNamespace(scalar=AsyncMock(return_value=row), get=AsyncMock(return_value=user))
    assert not await service.activate(session, "C" * 43, "DifferentPassword123")
    assert user.password_hash == "already_exists"


@pytest.mark.asyncio
async def test_activation_consumes_token_and_hashes_password():
    uid = uuid4()
    row = SimpleNamespace(
        approved_user_id=uid,
        telegram_id=123,
        activation_hash="hash",
        activation_expires_at=datetime.now(UTC) + timedelta(minutes=5),
        activated_at=None,
    )
    user = SimpleNamespace(
        id=uid, archived_at=None, status="ACTIVE", telegram_id=123, password_hash=None
    )
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=row),
        get=AsyncMock(return_value=user),
        add=Mock(),
        flush=AsyncMock(),
    )
    assert await service.activate(session, "C" * 43, "DifferentPassword123")
    assert user.password_hash.startswith("$argon2id$")
    assert row.activation_hash is None and row.activation_expires_at is None
    assert row.activated_at is not None


def test_onboarding_router_before_existing_auth(cfg):
    dispatcher = build_dispatcher()
    assert dispatcher.sub_routers[0].name == "access-requests"
