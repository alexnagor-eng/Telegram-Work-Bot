"""Server-rendered Web Admin shell: layout, navigation, breadcrumbs and states.

The shell is intentionally small and dependency-free. It renders trusted static
markup and escapes every dynamic value. Authorization decisions shown here are a
usability convenience only; the backend remains authoritative for every action.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

from telegram_work_bot import __version__
from telegram_work_bot.core.config import get_settings
from telegram_work_bot.security.access import Principal

APP_TITLE = "Telegram Work Bot — веб-панель"


@dataclass(frozen=True)
class NavItem:
    key: str
    label: str
    href: str
    #: permission codes that make this item usable; empty means always visible.
    any_permission: tuple[str, ...] = ()
    #: every listed permission is required in addition to ``any_permission``.
    all_permissions: tuple[str, ...] = ()
    #: render the link disabled (feature placeholder) regardless of permission.
    placeholder: bool = False
    #: backend read contract is reserved to the non-contractor SYSTEM_ADMIN role.
    system_admin_only: bool = False


# Navigation order and labels are fixed by the milestone owner (CP2 review).
NAV: tuple[NavItem, ...] = (
    NavItem("dashboard", "Обзор", "/"),
    NavItem("projects", "Проекты", "/projects", ("data.view",)),
    NavItem("objects", "Объекты", "/objects", ("data.view",)),
    NavItem("locations", "Локации", "/locations", ("data.view",)),
    NavItem(
        "work-items",
        "Производственные позиции",
        "/work-items",
        ("workitem.view",),
    ),
    NavItem("materials", "Материалы", "/materials", ("data.view",)),
    NavItem("reports", "Отчёты и аналитика", "/reports", ("report.view",)),
    NavItem("notifications", "Уведомления", "/notifications", ("notification.view",)),
    NavItem(
        "imports",
        "ВОР-сметы",
        "/imports",
        ("vor.import",),
        ("finance.view",),
    ),
    NavItem("catalogs", "Справочники", "/catalogs", ("data.view",)),
    NavItem("access-requests", "Заявки на доступ", "/access-requests", system_admin_only=True),
    NavItem("users", "Пользователи", "/users", system_admin_only=True),
    NavItem("organizations", "Организации", "/organizations", ("data.view",)),
    NavItem(
        "access",
        "Доступ — роли и права",
        "/access",
        ("access.manage",),
        placeholder=True,
    ),
    NavItem("audit", "Аудит", "/audit", ("audit.view",), placeholder=True),
)


def _can_see(item: NavItem, permissions: frozenset[str], is_admin: bool) -> bool:
    if item.system_admin_only:
        return is_admin
    if is_admin:
        return True
    if item.any_permission and not any(code in permissions for code in item.any_permission):
        return False
    return all(code in permissions for code in item.all_permissions)


@dataclass(frozen=True)
class Crumb:
    label: str
    href: str | None = None


def render_nav(principal: Principal, active: str) -> str:
    permissions = principal.permission_codes
    is_admin = principal.is_system_admin
    links: list[str] = []
    for item in NAV:
        if item.key == 'access-requests' and not get_settings().access_requests_enabled:
            continue
        if not _can_see(item, permissions, is_admin):
            continue
        classes = ["nav-link"]
        if item.key == active:
            classes.append("is-active")
        if item.placeholder:
            classes.append("is-placeholder")
            links.append(
                f'<span class="{" ".join(classes)}" aria-disabled="true" '
                f'title="Появится позже">{escape(item.label)}</span>'
            )
        else:
            links.append(
                f'<a class="{" ".join(classes)}" href="{escape(item.href)}">'
                f"{escape(item.label)}</a>"
            )
    return '<nav class="nav" aria-label="Разделы">' + "".join(links) + "</nav>"


def render_breadcrumbs(crumbs: tuple[Crumb, ...]) -> str:
    if not crumbs:
        return ""
    parts: list[str] = []
    for index, crumb in enumerate(crumbs):
        last = index == len(crumbs) - 1
        if crumb.href and not last:
            parts.append(f'<a href="{escape(crumb.href)}">{escape(crumb.label)}</a>')
        else:
            parts.append(f'<span aria-current="page">{escape(crumb.label)}</span>')
    return (
        '<nav class="breadcrumbs" aria-label="Хлебные крошки">'
        + (' <span class="sep">/</span> '.join(parts))
        + "</nav>"
    )


def render_page(
    *,
    principal: Principal,
    active: str,
    heading: str,
    body: str,
    crumbs: tuple[Crumb, ...] = (),
) -> str:
    user_name = escape(principal.full_name)
    nav = render_nav(principal, active)
    breadcrumbs = render_breadcrumbs(crumbs)
    return f"""<!doctype html>
<html lang="ru">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{escape(heading)} — {escape(APP_TITLE)}</title>
    <link rel="stylesheet" href="/assets/app.css">
  </head>
  <body>
    <header class="topbar">
      <button id="nav-toggle" class="btn btn-ghost nav-toggle" type="button"
              aria-controls="app-sidebar" aria-expanded="true" aria-label="Скрыть меню" hidden>
        <span aria-hidden="true">☰</span>
      </button>
      <span class="brand"><span class="brand-full">Веб-панель управления</span><span class="brand-short">Веб-панель</span></span>
      <span class="spacer"></span>
      <span class="whoami" data-user="{user_name}">{user_name}</span>
      <button id="logout" type="button" class="btn btn-ghost">Выйти</button>
    </header>
    <div class="layout">
      <aside class="sidebar" id="app-sidebar">
        <div class="nav-drawer-head">
          <div class="nav-drawer-title"><strong>Меню</strong><span class="nav-drawer-user">{user_name}</span></div>
          <button type="button" id="nav-close" class="btn btn-ghost nav-close" aria-label="Закрыть меню">×</button>
        </div>
        {nav}
      </aside>
      <div id="nav-backdrop" class="nav-backdrop" hidden aria-hidden="true"></div>
      <main class="content" id="content">
        {breadcrumbs}
        <h1>{escape(heading)}</h1>
        <div id="flash" class="flash" role="alert" hidden></div>
        <section id="view" data-active="{escape(active)}">{body}</section>
      </main>
    </div>
    <footer class="footer">Веб-панель · версия {escape(__version__)}</footer>
    <script type="module" src="/assets/app.js"></script>
  </body>
</html>"""


LOGIN_HTML = f"""<!doctype html>
<html lang="ru">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Вход — {escape(APP_TITLE)}</title>
    <link rel="stylesheet" href="/assets/app.css">
  </head>
  <body class="login-body">
    <main class="login-card">
      <h1>Вход в веб-панель</h1>
      <form id="login-form" method="post">
        <label>Электронная почта
          <input id="email" name="email" type="email" autocomplete="username" required>
        </label>
        <label>Пароль
          <input id="password" name="password" type="password"
                 autocomplete="current-password" required>
        </label>
        <button type="submit" class="btn btn-primary">Войти</button>
      </form>
      <p id="message" class="flash" role="alert" hidden></p>
    </main>
    <script type="module" src="/assets/login.js"></script>
  </body>
</html>"""


def render_error_page(status_code: int, message: str) -> str:
    return f"""<!doctype html>
<html lang="ru">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{status_code} — {escape(APP_TITLE)}</title>
    <link rel="stylesheet" href="/assets/app.css">
  </head>
  <body class="login-body">
    <main class="login-card">
      <h1>{status_code}</h1>
      <p>{escape(message)}</p>
      <p><a href="/">На главную</a></p>
    </main>
  </body>
</html>"""
