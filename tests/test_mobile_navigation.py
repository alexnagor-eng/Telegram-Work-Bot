from uuid import uuid4

from telegram_work_bot.core.config import get_settings
from telegram_work_bot.security.access import Principal
from telegram_work_bot.web.assets import ASSETS
from telegram_work_bot.web.shell import render_page


def test_shell_disclosure_and_assets():
    principal = Principal(uuid4(), "Пользователь <тест>", None, None, ())
    html = render_page(principal=principal, active="dashboard", heading="Обзор", body="")
    assert 'id="nav-toggle"' in html
    assert 'aria-controls="app-sidebar"' in html
    assert 'id="nav-close"' in html
    assert 'id="nav-backdrop"' in html
    assert 'id="app-sidebar"' in html
    assert 'href="/access-requests"' not in html
    assert 'href="/users"' not in html
    assert "Пользователь &lt;тест&gt;" in html
    assert "<script type=\"module\" src=\"/assets/app.js\">" in html
    css, _ = ASSETS["app.css"]
    js, _ = ASSETS["app.js"]
    assert "@media (max-width: 760px)" in css
    assert "nav-mobile-open" in css
    assert "setupNavigation();" in js
    assert "twb_sidebar_collapsed" in js


def test_feature_disabled_still_renders_navigation(monkeypatch):
    monkeypatch.setenv("ACCESS_REQUESTS_ENABLED", "false")
    get_settings.cache_clear()
    try:
        principal = Principal(uuid4(), "Test", None, None, ())
        html = render_page(principal=principal, active="dashboard", heading="Обзор", body="")
        assert 'href="/"' in html
        assert 'id="nav-toggle"' in html
    finally:
        get_settings.cache_clear()
