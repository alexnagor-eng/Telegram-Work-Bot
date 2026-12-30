"""End-to-end synthetic integration. Run only against a new dedicated test DB."""

import os
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import func, select

from telegram_work_bot.core.config import get_settings
from telegram_work_bot.core.database import dispose_database, session_scope
from telegram_work_bot.db.models import AccessRequest, Notification, Organization, Project, User
from telegram_work_bot.notifications.service import NotificationService
from telegram_work_bot.onboarding import service
from telegram_work_bot.security.bootstrap_admin import bootstrap_system_admin
from telegram_work_bot.web.app import app

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("TWB_ACCESS_INTEGRATION") != "1", reason="Requires a new synthetic PostgreSQL DB"
    ),
]

ORIGIN = "https://example.test"
ADMIN = "admin@example.test"
APPLICANT = "worker@example.test"
PASSWORD = "SyntheticPassword-2026!"
TG_ID = 123456789


@pytest.mark.asyncio
async def test_request_to_project_scoped_web_login():
    assert get_settings().database_url.endswith("/twb_access_test")
    assert get_settings().access_requests_enabled
    async with session_scope() as session:
        assert await session.scalar(select(func.count()).select_from(User)) == 0
        assert await session.scalar(select(func.count()).select_from(Project)) == 0
        await bootstrap_system_admin(
            session, email=ADMIN, full_name="Test Admin", password=PASSWORD
        )
        org = Organization(code="QA", name="Synthetic owner", kind="OWNER")
        session.add(org)
        await session.flush()
        a = Project(code="PILOT-A", name="Visible", owner_organization_id=org.id, status="ACTIVE")
        b = Project(code="PILOT-B", name="Hidden", owner_organization_id=org.id, status="ACTIVE")
        session.add_all((a, b))
        await session.flush()
        project_a, project_b = str(a.id), str(b.id)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as public:
        payload = {
            "full_name": "Synthetic Worker",
            "email": APPLICANT,
            "organization": "QA",
            "project_requested": "PILOT-A",
            "reason": "Test access workflow",
        }
        resp = await public.post("/access-request/submit", json=payload, headers={"Origin": ORIGIN})
        assert resp.status_code == 201, resp.text
        token = parse_qs(urlsplit(resp.json()["telegram_url"]).query)["start"][0][7:]
        assert service.TOKEN_RE.fullmatch(token)
        assert (await public.get("/api/v1/access-requests")).status_code == 401
        async with session_scope() as session:
            assert await session.scalar(select(func.count()).select_from(User)) == 1
            req = await session.scalar(select(AccessRequest))
            assert req.status == "UNVERIFIED" and req.claim_hash != token
            request_id = str(req.id)
        async with session_scope() as session:
            assert await service.bind(session, token, TG_ID)
        async with session_scope() as session:
            assert not await service.bind(session, token, TG_ID + 1)
            assert await session.scalar(select(func.count()).select_from(User)) == 1

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=ORIGIN,
        ) as adm:
            login = await adm.post("/auth/login", json={"email": ADMIN, "password": PASSWORD})
            assert login.status_code == 200, login.text
            assert "Secure" in login.headers["set-cookie"]
            assert "HttpOnly" in login.headers["set-cookie"]
            csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
            queue = await adm.get("/api/v1/access-requests")
            assert queue.status_code == 200 and len(queue.json()["requests"]) == 1
            assert queue.json()["requests"][0]["telegram_id"] == str(TG_ID)
            base = "/api/v1/access-requests/" + request_id
            decision = {"email": APPLICANT, "role": "VIEWER", "project_id": project_a}
            assert (await adm.post(base + "/approve", json=decision)).status_code == 403
            bad = dict(decision, role="SYSTEM_ADMIN")
            assert (await adm.post(base + "/approve", json=bad, headers=csrf)).status_code == 422
            approved = await adm.post(base + "/approve", json=decision, headers=csrf)
            assert approved.status_code == 200, approved.text
            assert (
                await adm.post(base + "/approve", json=decision, headers=csrf)
            ).status_code == 409
        async with session_scope() as session:
            n = await session.scalar(
                select(Notification).where(Notification.event_type == "ACCESS_REQUEST_APPROVED")
            )
            assert n is not None
            assert await NotificationService.delivery_allowed(session, n)
            state, first = await service.status_and_invite(session, TG_ID)
            assert state == "APPROVED" and first is not None
        async with session_scope() as session:
            state, second = await service.status_and_invite(session, TG_ID)
            assert state == "APPROVED" and second != first
        assert (
            await public.post(
                "/activate-account/submit",
                json={"token": first, "password": PASSWORD},
                headers={"Origin": ORIGIN},
            )
        ).status_code == 409
        assert (
            await public.post(
                "/activate-account/submit",
                json={"token": second, "password": PASSWORD},
                headers={"Origin": "https://other.test"},
            )
        ).status_code == 403
        activate = await public.post(
            "/activate-account/submit",
            json={"token": second, "password": PASSWORD},
            headers={"Origin": ORIGIN},
        )
        assert activate.status_code == 200, activate.text
        assert (
            await public.post(
                "/activate-account/submit",
                json={"token": second, "password": "OtherPassword-2026!"},
                headers={"Origin": ORIGIN},
            )
        ).status_code == 409
        worker = await public.post("/auth/login", json={"email": APPLICANT, "password": PASSWORD})
        assert worker.status_code == 200, worker.text
        identity = await public.get("/auth/me")
        assert identity.json()["roles"] == ["VIEWER"]
        projects = await public.get("/api/v1/projects")
        assert projects.status_code == 200, projects.text
        assert {p["id"] for p in projects.json()} == {project_a}
        hidden = await public.get("/api/v1/projects/" + project_b)
        assert hidden.status_code in (403, 404)
        assert (await public.get("/api/v1/access-requests")).status_code == 403
        async with session_scope() as session:
            assert (await service.status_and_invite(session, TG_ID)) == ("ACTIVATED", None)
        # A separately confirmed applicant can be rejected without creating a user.
        second_request = await public.post(
            "/access-request/submit",
            json={
                **payload,
                "full_name": "Rejected Worker",
                "email": "rejected@example.test",
            },
            headers={"Origin": ORIGIN},
        )
        assert second_request.status_code == 201
        second_claim = parse_qs(urlsplit(second_request.json()["telegram_url"]).query)["start"][0][
            7:
        ]
        async with session_scope() as session:
            assert await service.bind(session, second_claim, TG_ID + 10)
            rejected_id = str(
                await session.scalar(
                    select(AccessRequest.id).where(AccessRequest.telegram_id == TG_ID + 10)
                )
            )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=ORIGIN,
        ) as adm:
            login = await adm.post("/auth/login", json={"email": ADMIN, "password": PASSWORD})
            csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
            assert (
                await adm.post("/api/v1/access-requests/" + rejected_id + "/reject", headers=csrf)
            ).status_code == 200
        async with session_scope() as session:
            assert (await service.status_and_invite(session, TG_ID + 10)) == ("REJECTED", None)
            assert await session.scalar(select(func.count()).select_from(User)) == 2
    await dispose_database()
