# ruff: noqa: E501

"""Static Web Admin assets served same-origin to satisfy the strict CSP.

`script-src 'self'` and `style-src 'self'` forbid inline code, so CSS and JS are
delivered as their own responses. Keeping them here (not on disk) matches the
existing service style and keeps the Docker image build context unchanged.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import Response

from telegram_work_bot.web.materials_assets import MATERIALS_CSS, MATERIALS_JS
from telegram_work_bot.web.onboarding_assets import ACTIVATE_JS, ADMIN_JS, REQUEST_JS

APP_CSS = """
:root {
  --bg: #f4f5f7; --panel: #ffffff; --ink: #1c2530; --muted: #67707a;
  --line: #dfe3e8; --accent: #1f6feb; --accent-ink: #ffffff;
  --danger: #b3261e; --warn-bg: #fff4e5; --ok-bg: #e7f4ea; --archived: #8a929b;
}
* { box-sizing: border-box; }
body { margin: 0; font: 14px/1.5 -apple-system, "Segoe UI", Roboto, sans-serif;
  color: var(--ink); background: var(--bg); }
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
.topbar { display: flex; align-items: center; gap: 12px; padding: 10px 18px;
  background: var(--panel); border-bottom: 1px solid var(--line); }
.brand { font-weight: 700; letter-spacing: .02em; }
.spacer { flex: 1; }
.whoami { color: var(--muted); }
.layout { display: flex; min-height: calc(100vh - 90px); }
.sidebar { width: 220px; flex: none; background: var(--panel);
  border-right: 1px solid var(--line); padding: 14px 0; }
.nav { display: flex; flex-direction: column; }
.nav-link { padding: 9px 18px; color: var(--ink); border-left: 3px solid transparent; }
.nav-link:hover { background: var(--bg); text-decoration: none; }
.nav-link.is-active { border-left-color: var(--accent); font-weight: 600; }
.nav-link.is-placeholder { color: var(--archived); cursor: not-allowed; }
.content { flex: 1; padding: 20px 26px; max-width: 1100px; }
.content h1 { margin: 6px 0 16px; font-size: 20px; }
.breadcrumbs { color: var(--muted); font-size: 13px; margin-bottom: 4px; }
.breadcrumbs .sep { margin: 0 4px; }
.footer { padding: 10px 18px; color: var(--muted); font-size: 12px;
  border-top: 1px solid var(--line); background: var(--panel); }
.flash { padding: 10px 12px; border-radius: 6px; background: var(--warn-bg);
  border: 1px solid #f0c98a; margin: 10px 0; }
.flash.is-error { background: #fdecea; border-color: #f3b4ae; color: var(--danger); }
.flash.is-ok { background: var(--ok-bg); border-color: #a8d5b5; }
.state { padding: 24px; text-align: center; color: var(--muted);
  border: 1px dashed var(--line); border-radius: 8px; }
.state.is-loading::after { content: " …"; }
table.grid { width: 100%; border-collapse: collapse; background: var(--panel); }
table.grid th, table.grid td { text-align: left; padding: 8px 10px;
  border-bottom: 1px solid var(--line); }
table.grid tbody tr:hover { background: var(--bg); }
tr.is-archived td { color: var(--archived); font-style: italic; }
tr[data-clickable] { cursor: pointer; }
.btn { font: inherit; padding: 7px 13px; border-radius: 6px; border: 1px solid var(--line);
  background: var(--panel); cursor: pointer; }
.btn:hover { border-color: var(--accent); }
.btn-primary { background: var(--accent); color: var(--accent-ink); border-color: var(--accent); }
.btn-ghost { background: transparent; }
.toolbar { display: flex; gap: 10px; margin-bottom: 12px; align-items: center; }
.toolbar input[type=search], .toolbar select { padding: 6px 9px; border: 1px solid var(--line);
  border-radius: 6px; font: inherit; }
form label { display: block; margin: 10px 0; }
form input, form select, form textarea { display: block; width: 100%; margin-top: 4px;
  padding: 7px 9px; border: 1px solid var(--line); border-radius: 6px; font: inherit; }
.field-error { color: var(--danger); font-size: 13px; margin-top: 3px; }
.login-body { display: grid; place-items: center; min-height: 100vh; }
.login-card { background: var(--panel); padding: 26px 30px; border-radius: 10px;
  border: 1px solid var(--line); width: 340px; }
.tree { list-style: none; padding-left: 0; }
.tree ul { list-style: none; padding-left: 18px; border-left: 1px solid var(--line); }
.tree li { padding: 3px 0; }
.muted { color: var(--muted); }
.kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin: 12px 0 18px; }
.kpi { background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 12px; }
.kpi strong { display: block; font-size: 20px; margin-top: 4px; }
.report-tabs { display: flex; flex-wrap: wrap; gap: 6px; margin: 12px 0; }
.report-tabs .is-active { background: var(--accent); color: var(--accent-ink); }
.report-filters { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 8px; align-items: end; }
.report-filters label { margin: 0; }

/* Adaptive shell: same navigation and permissions at every viewport width. */
[hidden] { display: none !important; }
.nav-toggle, .nav-close { flex: none; width: 44px; height: 44px; padding: 0;
  font-size: 22px; line-height: 1; }
.nav-toggle:focus-visible, .nav-close:focus-visible, .nav-link:focus-visible {
  outline: 2px solid var(--accent); outline-offset: -2px; }
.brand-short, .nav-drawer-head { display: none; }
.content { min-width: 0; overflow-x: auto; overflow-wrap: anywhere; }
.toolbar { flex-wrap: wrap; }
.toolbar > *, form > * { min-width: 0; max-width: 100%; }
form input, form select, form textarea { max-width: 100%; }
.login-card { max-width: calc(100vw - 24px); }
.nav-ready.nav-collapsed .sidebar { display: none; }
.nav-ready.nav-collapsed .content { max-width: none; }
@media (max-width: 760px) {
  .topbar { position: sticky; top: 0; z-index: 20; min-height: 58px;
    gap: 8px; padding: 7px 12px; }
  .brand-full, .topbar .whoami { display: none; }
  .brand-short { display: inline; }
  .brand { min-width: 0; overflow-wrap: anywhere; }
  .topbar #logout { min-height: 44px; flex: none; }
  .layout { display: block; min-height: calc(100vh - 100px); }
  .sidebar { width: auto; border-right: 0; border-bottom: 1px solid var(--line);
    padding: 0; }
  .content { width: 100%; padding: 14px 12px; max-width: none; }
  .content h1 { font-size: 20px; }
  .nav-link { padding: 12px 16px; min-height: 44px; }
  .nav-ready .sidebar { display: none; }
  .nav-ready.nav-mobile-open { overflow: hidden; }
  .nav-ready.nav-mobile-open .sidebar { display: flex; flex-direction: column;
    position: fixed; inset: 0 auto 0 0; z-index: 50; width: min(320px, 86vw);
    max-width: 100%; overflow-y: auto; overscroll-behavior: contain;
    border: 0; box-shadow: 4px 0 24px rgba(28,37,48,.22);
    padding-bottom: env(safe-area-inset-bottom, 0px); }
  .nav-ready.nav-mobile-open .nav-drawer-head { display: flex; align-items: center;
    justify-content: space-between; gap: 8px; padding: 12px 14px;
    border-bottom: 1px solid var(--line); background: var(--panel); position: sticky; top: 0; }
  .nav-drawer-title { display: grid; gap: 2px; min-width: 0; overflow-wrap: anywhere; }
  .nav-drawer-user { font-size: 13px; color: var(--muted); }
  .nav-backdrop { position: fixed; inset: 0; z-index: 40; background: rgba(28,37,48,.42); }
  .toolbar input[type=search], .toolbar select, form input, form select, form textarea {
    font-size: 16px; min-height: 40px; }
  form input[type=checkbox], form input[type=radio] { min-height: 0; width: auto; }
  .report-filters, .kpi-grid { grid-template-columns: repeat(auto-fit, minmax(min(150px, 100%), 1fr)); }
}

"""

# --- JavaScript modules -----------------------------------------------------

HTTP_JS = """// Centralised Web Admin HTTP client: session cookie is automatic; this adds the
// CSRF header for mutations, normalises errors and never surfaces backend internals.
const CSRF_KEY = 'twb_csrf';

export function csrfToken() {
  try { return localStorage.getItem(CSRF_KEY) || ''; } catch { return ''; }
}
export function setCsrfToken(value) {
  try { localStorage.setItem(CSRF_KEY, value || ''); } catch { /* ignore */ }
}
export function clearCsrfToken() {
  try { localStorage.removeItem(CSRF_KEY); } catch { /* ignore */ }
}

const SAFE_MESSAGE = {
  400: 'Некорректный запрос.',
  401: 'Сессия завершена. Выполните вход заново.',
  403: 'Недостаточно прав для этого действия.',
  404: 'Запись не найдена или недоступна.',
  409: 'Конфликт: запись изменилась или уже существует.',
  413: 'Файл слишком большой.',
  422: 'Проверьте правильность заполнения полей.',
  429: 'Слишком много попыток. Повторите позже.',
};

export class ApiError extends Error {
  constructor(status, message, fields) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.fields = fields || null;
  }
}

export function localizeServiceText(detail, status = 422) {
  if (typeof detail !== 'string' || !detail.trim()) {
    return SAFE_MESSAGE[status] || 'Не удалось выполнить операцию.';
  }
  const known = {
    'Access denied': SAFE_MESSAGE[403],
    'Record not found': SAFE_MESSAGE[404],
    'Work item not found': 'Производственная позиция не найдена или недоступна.',
    'Threshold red value must exceed the yellow value': 'Красный порог должен быть выше жёлтого.',
    'Thresholds changed': 'Пороговые значения изменились. Обновите страницу.',
    'Photo exceeds configured size limit': 'Размер фотографии превышает допустимый лимит.',
    'XLSX upload exceeds 20 MiB': 'Размер XLSX-файла превышает 20 МБ.',
  };
  if (known[detail]) return known[detail];
  if (detail === 'Field required') return 'Обязательное поле.';
  if (/Stale lock_version|changed|state conflict/i.test(detail) && status === 409) {
    return 'Конфликт: запись изменилась или уже существует.';
  }
  if (/cycle/i.test(detail)) return 'Нельзя переместить локацию внутрь самой себя или её потомков.';
  if (/Archive active children/i.test(detail)) return 'Сначала переведите в архив все дочерние локации.';
  if (/same object/i.test(detail)) return 'Родительская локация должна принадлежать тому же объекту.';
  // Preserve already-localized domain validation without exposing English backend internals.
  if (/[А-Яа-яЁё]/.test(detail) && !/[A-Za-z]{3,}/.test(detail)) return detail;
  return SAFE_MESSAGE[status] || 'Не удалось выполнить операцию.';
}

function messageFor(status, payload) {
  if (status === 422 && payload && Array.isArray(payload.detail)) return SAFE_MESSAGE[422];
  return localizeServiceText(payload && payload.detail, status);
}

function fieldErrors(payload) {
  if (!payload || !Array.isArray(payload.detail)) return null;
  const out = {};
  for (const item of payload.detail) {
    const loc = Array.isArray(item.loc) ? item.loc : [];
    const key = loc[loc.length - 1];
    if (typeof key === 'string') out[key] = localizeServiceText(item.msg, 422);
  }
  return Object.keys(out).length ? out : null;
}

export async function api(path, options = {}) {
  const method = (options.method || 'GET').toUpperCase();
  const headers = { ...(options.headers || {}) };
  const mutating = method !== 'GET' && method !== 'HEAD';
  if (mutating) headers['X-CSRF-Token'] = csrfToken();
  let body = options.body;
  if (options.json !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(options.json);
  }

  let response;
  try {
    response = await fetch(path, { method, headers, body, credentials: 'same-origin' });
  } catch {
    throw new ApiError(0, 'Нет связи с сервером.');
  }

  if (response.status === 401) {
    clearCsrfToken();
    window.location.assign('/login');
    throw new ApiError(401, SAFE_MESSAGE[401]);
  }
  if (response.status === 204) return null;

  const isJson = (response.headers.get('content-type') || '').includes('application/json');
  const payload = isJson ? await response.json().catch(() => null) : null;

  if (!response.ok) {
    throw new ApiError(response.status, messageFor(response.status, payload), fieldErrors(payload));
  }
  if (isJson) return payload;
  return response;
}

let identityPromise = null;
export function getIdentity() {
  if (!identityPromise) {
    identityPromise = api('/auth/me').catch((error) => {
      identityPromise = null;
      throw error;
    });
  }
  return identityPromise;
}

export async function logout() {
  try {
    await fetch('/auth/logout', { method: 'POST', headers: { 'X-CSRF-Token': csrfToken() },
      credentials: 'same-origin' });
  } finally {
    clearCsrfToken();
    window.location.assign('/login');
  }
}
"""

PAGING_JS = """import { api } from './http.js';

const DEFAULT_PAGE_SIZE = 200;
const MAX_PAGES = 500;

export async function fetchAllPages(path, pageSize = DEFAULT_PAGE_SIZE, maxPages = MAX_PAGES) {
  const rows = [];
  const separator = path.includes('?') ? '&' : '?';
  for (let page = 0; page < maxPages; page += 1) {
    const offset = page * pageSize;
    const batch = await api(`${path}${separator}limit=${pageSize}&offset=${offset}`);
    if (!Array.isArray(batch)) throw new Error('Некорректный формат страницы данных.');
    rows.push(...batch);
    if (batch.length < pageSize) return rows;
  }
  throw new Error('Превышен безопасный предел постраничной загрузки.');
}
"""

LOGIN_JS = """import { setCsrfToken, ApiError } from './http.js';

const form = document.getElementById('login-form');
const message = document.getElementById('message');

function showError(text) {
  message.textContent = text;
  message.hidden = false;
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  message.hidden = true;
  const button = form.querySelector('button');
  button.disabled = true;
  try {
    const response = await fetch('/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({
        email: document.getElementById('email').value,
        password: document.getElementById('password').value,
      }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      showError(response.status === 429
        ? 'Слишком много попыток входа. Повторите позже.'
        : 'Неверный email или пароль либо учётная запись недоступна.');
      return;
    }
    setCsrfToken(payload.csrf_token);
    window.location.assign('/');
  } catch (error) {
    showError(error instanceof ApiError ? error.message : 'Не удалось выполнить вход.');
  } finally {
    button.disabled = false;
  }
});
"""

APP_JS = """import { logout } from './http.js';

// Keep the original links and server-side authorization intact. The drawer is
// only a responsive navigation disclosure; no network or permission changes.
function setupNavigation() {
  const toggle = document.getElementById('nav-toggle');
  const sidebar = document.getElementById('app-sidebar');
  const close = document.getElementById('nav-close');
  const backdrop = document.getElementById('nav-backdrop');
  if (!toggle || !sidebar || !close || !backdrop) return;
  const mobile = window.matchMedia('(max-width: 760px)');
  const storageKey = 'twb_sidebar_collapsed';
  const background = [document.querySelector('.topbar'), document.getElementById('content'),
    document.querySelector('.footer')].filter(Boolean);
  let desktopCollapsed = false;
  let mobileOpen = false;
  try { desktopCollapsed = localStorage.getItem(storageKey) === '1'; } catch { /* optional */ }

  function sync() {
    const drawer = mobile.matches && mobileOpen;
    const expanded = mobile.matches ? drawer : !desktopCollapsed;
    document.body.classList.toggle('nav-collapsed', !mobile.matches && desktopCollapsed);
    document.body.classList.toggle('nav-mobile-open', drawer);
    backdrop.hidden = !drawer;
    toggle.setAttribute('aria-expanded', String(expanded));
    const label = expanded ? 'Скрыть меню' : 'Открыть меню';
    toggle.setAttribute('aria-label', label);
    toggle.title = label;
    if (drawer) {
      sidebar.setAttribute('role', 'dialog');
      sidebar.setAttribute('aria-modal', 'true');
      sidebar.setAttribute('aria-label', 'Меню навигации');
    } else {
      sidebar.removeAttribute('role');
      sidebar.removeAttribute('aria-modal');
      sidebar.removeAttribute('aria-label');
    }
    background.forEach((node) => { node.inert = drawer; });
  }
  function closeDrawer(restoreFocus = true) {
    if (!mobileOpen) return;
    mobileOpen = false;
    sync();
    if (restoreFocus) toggle.focus();
  }
  toggle.addEventListener('click', () => {
    if (mobile.matches) {
      if (mobileOpen) closeDrawer();
      else { mobileOpen = true; sync(); close.focus(); }
      return;
    }
    desktopCollapsed = !desktopCollapsed;
    try { localStorage.setItem(storageKey, desktopCollapsed ? '1' : '0'); } catch { /* optional */ }
    sync();
  });
  close.addEventListener('click', () => closeDrawer());
  backdrop.addEventListener('click', () => closeDrawer());
  sidebar.addEventListener('click', (event) => {
    if (mobileOpen && event.target.closest('a.nav-link')) closeDrawer();
  });
  document.addEventListener('keydown', (event) => {
    if (!mobile.matches || !mobileOpen) return;
    if (event.key === 'Escape') { event.preventDefault(); closeDrawer(); }
    if (event.key !== 'Tab') return;
    const focusable = [close, ...sidebar.querySelectorAll('a.nav-link')];
    const first = focusable[0], last = focusable[focusable.length - 1];
    if (event.shiftKey && (document.activeElement === first || !sidebar.contains(document.activeElement))) {
      event.preventDefault(); last.focus();
    } else if (!event.shiftKey && (document.activeElement === last || !sidebar.contains(document.activeElement))) {
      event.preventDefault(); first.focus();
    }
  });
  function resetDrawer() {
    const focusInSidebar = sidebar.contains(document.activeElement);
    mobileOpen = false;
    sync();
    if (focusInSidebar && (mobile.matches || desktopCollapsed || document.activeElement === close)) toggle.focus();
  }
  if (mobile.addEventListener) mobile.addEventListener('change', resetDrawer);
  else mobile.addListener(resetDrawer);
  window.addEventListener('pageshow', (event) => { if (event.persisted) resetDrawer(); });
  toggle.hidden = false;
  document.body.classList.add('nav-ready');
  sync();
}
setupNavigation();

const logoutButton = document.getElementById('logout');
if (logoutButton) logoutButton.addEventListener('click', () => { logout(); });

export function flash(text, kind = 'warn') {
  const el = document.getElementById('flash');
  if (!el) return;
  el.textContent = text;
  el.className = 'flash' + (kind === 'error' ? ' is-error' : kind === 'ok' ? ' is-ok' : '');
  el.hidden = false;
}

// CP3: each admin section owns its own module, dynamically imported so the
// shell (this file) stays small and section code is loaded only when needed.
// The mount point is the single #view element the shell already renders.
const SIMPLE_ENTITY_SECTIONS = new Set(['organizations', 'projects', 'objects']);

async function mountSection() {
  const view = document.getElementById('view');
  if (!view) return;
  const active = view.dataset.active;
  try {
    if (active === 'users') {
      const mod = await import('./users.js');
      await mod.mount(view);
    } else if (active === 'dashboard') {
      const mod = await import('./dashboard.js');
      await mod.mount(view);
    } else if (active === 'locations') {
      const mod = await import('./locations.js');
      await mod.mount(view);
    } else if (active === 'catalogs') {
      const mod = await import('./catalogs.js');
      await mod.mount(view);
    } else if (active === 'imports') {
      const mod = await import('./imports.js');
      await mod.mount(view);
    } else if (active === 'work-items') {
      const mod = await import('./work-items.js');
      await mod.mount(view);
    } else if (active === 'materials') {
      const mod = await import('./materials.js');
      await mod.mount(view);
    } else if (active === 'reports') {
      const mod = await import('./reports.js');
      await mod.mount(view);
    } else if (active === 'notifications') {
      const mod = await import('./notifications.js');
      await mod.mount(view);
    } else if (SIMPLE_ENTITY_SECTIONS.has(active)) {
      const mod = await import('./catalog_ui.js');
      await mod.mountCatalogEntity(view, active);
    }
  } catch (error) {
    flash(error && error.message ? error.message : 'Не удалось загрузить раздел.', 'error');
  }
}

mountSection();
"""

DASHBOARD_JS = """import { api } from './http.js';

const SUMMARY_FIELDS = [
  ['plan', 'План'], ['confirmed_fact', 'Подтверждённый факт'],
  ['completion_pct', 'Выполнение, %'], ['remaining_quantity', 'Остаток'],
  ['submitted_pending_quantity', 'Ожидает подтверждения'],
  ['completed_positions', 'Завершено'], ['active_positions', 'Активно'],
  ['without_movement_positions', 'Без движения'], ['overplan_positions', 'Переплан'],
  ['pending_approvals', 'Ожидает согласования'], ['overdue_approvals', 'Просрочено'],
  ['corrections', 'Корректировки'],
];

function value(value) {
  return value === null || value === undefined ? '—' : String(value);
}

export function renderDashboardSummary(container, payload) {
  const summary = payload && payload.summary;
  container.className = 'state';
  if (!summary || typeof summary !== 'object') {
    container.textContent = 'Нет данных для сводки';
    return 'empty';
  }
  container.textContent = SUMMARY_FIELDS
    .map(([key, label]) => `${label}: ${value(summary[key])}`)
    .join(' · ');
  return 'summary';
}

export async function loadDashboard() {
  return api('/api/v1/reports/dashboard');
}

export async function mount(view) {
  const container = view.querySelector('#dashboard-summary');
  if (!container) return false;
  try {
    renderDashboardSummary(container, await loadDashboard());
  } catch (error) {
    container.className = 'state is-error';
    container.textContent = error && error.message
      ? error.message
      : 'Не удалось загрузить сводку.';
  }
  return true;
}
"""

CATALOG_UI_JS = """import { api, getIdentity } from './http.js';
import { fetchAllPages } from './paging.js';
import { flash } from './app.js';

export function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || (key === 'disabled' && value === false)) continue;
    if (key === 'class') node.className = value;
    else if (key === 'text') node.textContent = value;
    else if (key.startsWith('on') && typeof value === 'function') {
      node.addEventListener(key.slice(2), value);
    } else {
      node.setAttribute(key, value);
    }
  }
  for (const child of [].concat(children)) {
    if (child === null || child === undefined) continue;
    node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
  }
  return node;
}

export function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

export function ghostButton(text, onclick) {
  return el('button', { type: 'button', class: 'btn btn-ghost', text, onclick });
}

export function primaryButton(text, onclick) {
  return el('button', { type: 'button', class: 'btn btn-primary', text, onclick });
}

const STATUS_LABEL = {
  DRAFT: 'Черновик', ACTIVE: 'Активен', PAUSED: 'Пауза', COMPLETED: 'Завершён',
};
const ORG_KIND_LABEL = {
  OWNER: 'Заказчик', GENERAL_CONTRACTOR: 'Генподрядчик', CONTRACTOR: 'Подрядчик',
  SUBCONTRACTOR: 'Субподрядчик', DESIGNER: 'Проектировщик',
  SUPPLIER: 'Поставщик', OTHER: 'Другое',
};
export const LOCATION_TYPE_LABEL = {
  BUILDING: 'Корпус', STRUCTURE: 'Строение', SECTION: 'Секция', FLOOR: 'Этаж', LEVEL: 'Уровень',
  ROOM: 'Помещение', ZONE: 'Зона', AXES: 'Оси', TECHNICAL_ZONE: 'Техническая зона',
  OUTDOOR: 'Наружная территория', CUSTOM: 'Пользовательский тип',
};

export const ENTITY_CONFIGS = {
  organizations: {
    label: 'Организации', apiPath: '/api/v1/organizations', permission: 'dictionary.manage',
    columns: [
      { key: 'code', label: 'Код' },
      { key: 'name', label: 'Название' },
      { key: 'kind', label: 'Тип', render: (row) => ORG_KIND_LABEL[row.kind] || 'Неизвестный тип' },
      { key: 'email', label: 'Электронная почта' },
    ],
    fields: [
      { name: 'code', label: 'Код', required: true },
      { name: 'name', label: 'Название', required: true },
      {
        name: 'parent_id', label: 'Родительская организация', type: 'ref', ref: 'organizations',
        nullable: true,
      },
      {
        name: 'kind', label: 'Тип', type: 'select', options: ORG_KIND_LABEL, defaultValue: 'OTHER',
      },
      { name: 'legal_name', label: 'Юридическое название', nullable: true },
      { name: 'tax_id', label: 'ИНН / налоговый номер', nullable: true },
      { name: 'phone', label: 'Телефон', nullable: true },
      { name: 'email', label: 'Электронная почта', inputType: 'email', nullable: true },
    ],
    editFields: ['code', 'name', 'legal_name', 'tax_id', 'phone', 'email'],
  },
  projects: {
    label: 'Проекты', apiPath: '/api/v1/projects', permission: 'dictionary.manage',
    columns: [
      { key: 'code', label: 'Код' },
      { key: 'name', label: 'Название' },
      {
        key: 'status', label: 'Статус', render: (row) => STATUS_LABEL[row.status] || 'Неизвестный статус',
      },
      { key: 'start_date', label: 'Начало' },
    ],
    fields: [
      { name: 'code', label: 'Код', required: true },
      { name: 'name', label: 'Название', required: true },
      {
        name: 'owner_organization_id', label: 'Организация-владелец',
        type: 'ref', ref: 'organizations', required: true,
      },
      { name: 'timezone', label: 'Часовой пояс (IANA)', defaultValue: 'UTC' },
      { name: 'start_date', label: 'Дата начала', inputType: 'date', nullable: true },
      { name: 'end_date', label: 'Дата окончания', inputType: 'date', nullable: true },
      {
        name: 'status', label: 'Статус', type: 'select',
        options: STATUS_LABEL, defaultValue: 'DRAFT',
      },
    ],
    editFields: ['code', 'name', 'timezone', 'start_date', 'end_date', 'status'],
  },
  objects: {
    label: 'Объекты', apiPath: '/api/v1/objects', permission: 'dictionary.manage',
    parentField: 'project_id', parentRef: 'projects', parentLabel: 'Проект',
    columns: [
      { key: 'code', label: 'Код' },
      { key: 'name', label: 'Название' },
      { key: 'address', label: 'Адрес' },
    ],
    fields: [
      { name: 'code', label: 'Код', required: true },
      { name: 'name', label: 'Название', required: true },
      { name: 'project_id', label: 'Проект', type: 'ref', ref: 'projects', required: true },
      { name: 'address', label: 'Адрес', nullable: true },
    ],
    editFields: ['code', 'name', 'address'],
  },
  sections: {
    label: 'Разделы', apiPath: '/api/v1/sections', permission: 'dictionary.manage',
    parentField: 'project_id', parentRef: 'projects', parentLabel: 'Проект',
    columns: [{ key: 'code', label: 'Код' }, { key: 'name', label: 'Название' }],
    fields: [
      { name: 'code', label: 'Код', required: true },
      { name: 'name', label: 'Название', required: true },
      { name: 'project_id', label: 'Проект', type: 'ref', ref: 'projects', required: true },
    ],
    editFields: ['code', 'name'],
  },
  systems: {
    label: 'Системы', apiPath: '/api/v1/systems', permission: 'dictionary.manage',
    parentField: 'section_id', parentRef: 'sections', parentLabel: 'Раздел',
    columns: [{ key: 'code', label: 'Код' }, { key: 'name', label: 'Название' }],
    fields: [
      { name: 'code', label: 'Код', required: true },
      { name: 'name', label: 'Название', required: true },
      { name: 'section_id', label: 'Раздел', type: 'ref', ref: 'sections', required: true },
    ],
    editFields: ['code', 'name'],
  },
  units: {
    label: 'Единицы измерения', apiPath: '/api/v1/units', permission: 'dictionary.manage',
    columns: [
      { key: 'code', label: 'Код' },
      { key: 'name', label: 'Название' },
      { key: 'symbol', label: 'Обозначение' },
    ],
    fields: [
      { name: 'code', label: 'Код', required: true },
      { name: 'name', label: 'Название', required: true },
      { name: 'symbol', label: 'Обозначение', required: true },
      {
        name: 'quantity_scale', label: 'Точность, знаков после запятой',
        inputType: 'number', defaultValue: 3,
      },
    ],
    editFields: ['code', 'name', 'symbol', 'quantity_scale'],
  },
};

export async function fetchEntityRows(kind, includeArchived = false, parentId = '') {
  const config = ENTITY_CONFIGS[kind];
  if (!config) return [];
  let query = `include_archived=${includeArchived ? 'true' : 'false'}`;
  if (config.parentField && parentId) query += `&parent_id=${encodeURIComponent(parentId)}`;
  return await fetchAllPages(`${config.apiPath}?${query}`);
}

export function entityDetailRows(kind, row) {
  const config = ENTITY_CONFIGS[kind];
  if (!config) return [];
  return config.fields.map((field) => [
    field.label,
    row[field.name] === null || row[field.name] === undefined ? '—' : String(row[field.name]),
  ]);
}

export async function fetchRefOptions(kind) {
  const config = ENTITY_CONFIGS[kind];
  if (!config) return [];
  try {
    const rows = await fetchEntityRows(kind);
    return rows.map((row) => ({ id: row.id, label: `${row.code} — ${row.name}` }));
  } catch {
    return [];
  }
}

function buildField(field, value) {
  const wrap = el('label', { text: field.label + (field.required ? ' *' : '') });
  let input;
  if (field.type === 'select' || field.type === 'ref') {
    input = el('select', { name: field.name, id: `f-${field.name}` });
    if (!field.required) input.appendChild(el('option', { value: '', text: '—' }));
  } else {
    input = el('input', {
      name: field.name, id: `f-${field.name}`, type: field.inputType || 'text',
    });
    if (value !== undefined && value !== null) input.value = value;
    else if (field.defaultValue !== undefined) input.value = field.defaultValue;
  }
  if (field.required) input.required = true;
  wrap.appendChild(input);
  wrap.appendChild(
    el('div', { class: 'field-error', id: `err-${field.name}`, hidden: 'hidden' })
  );
  return { wrap, input };
}

async function populateSelectOptions(select, kind, selected) {
  const options = await fetchRefOptions(kind);
  for (const option of options) {
    const opt = el('option', { value: option.id, text: option.label });
    if (selected !== undefined && selected !== null && String(selected) === String(option.id)) {
      opt.selected = true;
    }
    select.appendChild(opt);
  }
}

function populateStaticSelect(select, labels, selected) {
  for (const [value, label] of Object.entries(labels)) {
    const opt = el('option', { value, text: label });
    if (selected === value) opt.selected = true;
    select.appendChild(opt);
  }
}

function showFieldErrors(form, fields, errors) {
  for (const field of fields) {
    const err = form.querySelector(`#err-${field.name}`);
    if (!err) continue;
    const message = errors ? errors[field.name] : null;
    err.textContent = message || '';
    err.hidden = !message;
  }
}

export async function buildForm(fields, existing, onSubmit) {
  const form = el('form', { class: 'entity-form' });
  const inputs = {};
  for (const field of fields) {
    const value = existing ? existing[field.name] : undefined;
    const { wrap, input } = buildField(field, value);
    inputs[field.name] = input;
    form.appendChild(wrap);
    if (field.type === 'ref') {
      await populateSelectOptions(input, field.ref, value);
    } else if (field.type === 'select') {
      const staticSelected = value !== undefined ? value : field.defaultValue;
      populateStaticSelect(input, field.options, staticSelected);
    }
  }
  let initialValues = fields.map((field) => [
    field.name, String(inputs[field.name].value ?? ''),
  ]);
  form.isDirty = () => fields.some((field, index) => (
    String(inputs[field.name].value ?? '') !== initialValues[index][1]
  ));
  form.markClean = () => {
    initialValues = fields.map((field) => [
      field.name, String(inputs[field.name].value ?? ''),
    ]);
  };
  const actions = el('div', { class: 'toolbar' });
  const submit = el('button', {
    type: 'submit', class: 'btn btn-primary', text: existing ? 'Сохранить' : 'Создать',
  });
  actions.appendChild(submit);
  form.appendChild(actions);

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    showFieldErrors(form, fields, null);
    submit.disabled = true;
    const payload = {};
    for (const field of fields) {
      const raw = inputs[field.name].value;
      const initialRaw = existing && existing[field.name] !== null
        && existing[field.name] !== undefined
        ? String(existing[field.name])
        : '';
      if (existing && field.nullable && String(raw ?? '') === initialRaw) continue;
      if (raw === '') {
        if (!field.required) {
          if (existing && field.nullable && existing[field.name] !== null
            && existing[field.name] !== undefined) {
            payload[field.name] = null;
          }
          continue;
        }
      }
      payload[field.name] = field.inputType === 'number'
        ? (raw === '' ? undefined : Number(raw))
        : (raw === '' ? null : raw);
    }
    if (existing) payload.lock_version = existing.lock_version;
    try {
      await onSubmit(payload);
      form.markClean();
    } catch (error) {
      if (error && error.fields) showFieldErrors(form, fields, error.fields);
      flash(error && error.message ? error.message : 'Не удалось выполнить операцию.', 'error');
    } finally {
      submit.disabled = false;
    }
  });
  return form;
}

function renderTable(config, rows, canManage, onDetail, onEdit, onArchive, onRestore) {
  const table = el('table', { class: 'grid' });
  const headRow = el('tr');
  for (const column of config.columns) headRow.appendChild(el('th', { text: column.label }));
  headRow.appendChild(el('th', { text: 'Статус' }));
  headRow.appendChild(el('th', { text: 'Действия' }));
  table.appendChild(el('thead', {}, headRow));
  const tbody = el('tbody');
  for (const row of rows) {
    const tr = el('tr', { class: row.archived_at ? 'is-archived' : '' });
    for (const column of config.columns) {
      const value = column.render ? column.render(row) : row[column.key];
      const text = value === null || value === undefined ? '' : String(value);
      tr.appendChild(el('td', { text }));
    }
    tr.appendChild(el('td', { text: row.archived_at ? 'В архиве' : 'Активна' }));
    const cell = el('td');
    cell.appendChild(ghostButton('Открыть', () => onDetail(row)));
    if (canManage) {
      cell.appendChild(
        ghostButton('Изменить', () => onEdit(row))
      );
      cell.appendChild(
        row.archived_at
          ? ghostButton('Восстановить', () => onRestore(row))
          : ghostButton('В архив', () => onArchive(row))
      );
    }
    tr.appendChild(cell);
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  return table;
}

export async function mountCatalogEntity(view, kind) {
  const config = ENTITY_CONFIGS[kind];
  clear(view);
  if (!config) {
    view.appendChild(el('div', { class: 'state', text: 'Неизвестный раздел.' }));
    return;
  }

  let identity;
  try {
    identity = await getIdentity();
  } catch {
    identity = { permissions: [] };
  }
  const canManage = identity.permissions.includes(config.permission);

  let includeArchived = false;
  let parentFilter = '';

  const toolbar = el('div', { class: 'toolbar' });
  const archivedLabel = el('label', { text: '' });
  const archivedCheckbox = el('input', { type: 'checkbox' });
  archivedLabel.appendChild(archivedCheckbox);
  archivedLabel.appendChild(document.createTextNode(' Показывать архивные'));
  toolbar.appendChild(archivedLabel);

  let parentSelect = null;
  if (config.parentRef) {
    parentSelect = el('select');
    parentSelect.appendChild(el('option', { value: '', text: `Все (${config.parentLabel})` }));
    toolbar.appendChild(parentSelect);
    populateSelectOptions(parentSelect, config.parentRef);
  }

  const createButton = primaryButton('+ Создать');
  if (canManage) toolbar.appendChild(createButton);

  const panelHost = el('div');
  const tableHost = el('div');
  view.appendChild(toolbar);
  view.appendChild(panelHost);
  view.appendChild(tableHost);

  async function load() {
    clear(tableHost);
    tableHost.appendChild(el('div', { class: 'state is-loading', text: 'Загрузка' }));
    let rows;
    try {
      rows = await fetchEntityRows(kind, includeArchived, parentFilter);
    } catch (error) {
      clear(tableHost);
      const message = error.message || 'Не удалось загрузить данные';
      tableHost.appendChild(el('div', { class: 'state', text: message }));
      return;
    }
    clear(tableHost);
    if (!rows.length) {
      tableHost.appendChild(el('div', { class: 'state', text: 'Нет записей' }));
      return;
    }
    tableHost.appendChild(
      renderTable(config, rows, canManage, openDetail, openEdit, doArchive, doRestore)
    );
  }

  function openDetail(row) {
    clear(panelHost);
    panelHost.appendChild(el('h2', { text: `${row.code} — ${row.name}` }));
    const table = el('table', { class: 'grid' });
    const tbody = el('tbody');
    for (const [label, value] of entityDetailRows(kind, row)) {
      const tr = el('tr');
      tr.appendChild(el('td', { text: label }));
      tr.appendChild(el('td', { text: value }));
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    panelHost.appendChild(table);
    panelHost.appendChild(ghostButton('Закрыть', () => clear(panelHost)));
  }

  async function doArchive(row) {
    try {
      await api(`${config.apiPath}/${row.id}/archive`, {
        method: 'POST', json: { lock_version: row.lock_version },
      });
      flash('Запись отправлена в архив.', 'ok');
      load();
    } catch (error) {
      flash(error.message || 'Не удалось отправить в архив.', 'error');
    }
  }

  async function doRestore(row) {
    try {
      await api(`${config.apiPath}/${row.id}/restore`, {
        method: 'POST', json: { lock_version: row.lock_version },
      });
      flash('Запись восстановлена.', 'ok');
      load();
    } catch (error) {
      flash(error.message || 'Не удалось восстановить запись.', 'error');
    }
  }

  async function openEdit(row) {
    clear(panelHost);
    const fields = config.editFields.map((name) => config.fields.find((f) => f.name === name));
    const form = await buildForm(fields, row, async (payload) => {
      await api(`${config.apiPath}/${row.id}`, { method: 'PATCH', json: payload });
      flash('Изменения сохранены.', 'ok');
      clear(panelHost);
      load();
    });
    form.appendChild(
      ghostButton('Отмена', () => clear(panelHost))
    );
    panelHost.appendChild(el('h2', { text: `Изменить: ${row.code}` }));
    panelHost.appendChild(form);
  }

  createButton.addEventListener('click', async () => {
    clear(panelHost);
    const form = await buildForm(config.fields, null, async (payload) => {
      await api(config.apiPath, { method: 'POST', json: payload });
      flash('Запись создана.', 'ok');
      clear(panelHost);
      load();
    });
    form.appendChild(
      ghostButton('Отмена', () => clear(panelHost))
    );
    panelHost.appendChild(el('h2', { text: `Новая запись: ${config.label}` }));
    panelHost.appendChild(form);
  });

  archivedCheckbox.addEventListener('change', () => {
    includeArchived = archivedCheckbox.checked;
    load();
  });
  if (parentSelect) {
    parentSelect.addEventListener('change', () => {
      parentFilter = parentSelect.value;
      load();
    });
  }

  load();
}
"""

NOTIFICATIONS_JS = """import { api } from './http.js';
import { flash } from './app.js';
import { el } from './catalog_ui.js';

const EVENT_LABEL = {
  APPROVAL_REQUIRED: 'Требуется согласование',
  OVERPLAN_REVIEW_REQUIRED: 'Требуется проверка переплана',
  CORRECTION_SUBMITTED: 'Подано исправление',
  APPROVAL_REASSIGNED: 'Назначен другой согласующий',
  REVISION_REQUIRED: 'Требуется доработка',
  REJECTION_AWARENESS: 'Отчёт отклонён',
  APPROVAL_REMINDER_YELLOW: 'Напоминание о согласовании',
  APPROVAL_REMINDER_RED: 'Просроченное согласование',
  APPROVAL_ESCALATION: 'Передача просроченного согласования',
  DAILY_DIGEST: 'Ежедневная рассылка', WEEKLY_DIGEST: 'Еженедельная рассылка',
};
const DELIVERY_STATUS_LABEL = {
  PENDING: 'В очереди', CLAIMED: 'Обрабатывается', DELIVERED: 'Доставлено',
  RETRY_WAIT: 'Ожидает повтора', FAILED_TERMINAL: 'Ошибка доставки',
  OBSOLETE: 'Неактуально', SENT: 'Отправлено', FAILED: 'Ошибка',
  READ: 'Прочитано', ACKNOWLEDGED: 'Подтверждено', CANCELLED: 'Отменено',
};
function failureText(message) {
  if (!message) return '—';
  return /[А-Яа-яЁё]/.test(message) && !/[A-Za-z]{3,}/.test(message)
    ? message : 'Не удалось доставить уведомление.';
}

export async function mount(view) {
  view.replaceChildren(el('div', { class: 'state is-loading', text: 'Загрузка уведомлений' }));
  try {
    const payload = await api('/api/v1/notifications?limit=100&offset=0');
    const table = el('table', { class: 'data-table' });
    const head = el('tr');
    ['Событие', 'Статус', 'Проект', 'Создано', 'Ошибка', 'Действие'].forEach((text) => head.appendChild(el('th', { text })));
    table.appendChild(el('thead', {}, [head]));
    const body = el('tbody');
    (payload.items || []).forEach((row) => {
      const retry = row.status === 'FAILED_TERMINAL'
        ? el('button', { type: 'button', class: 'btn btn-ghost', text: 'Повторить' })
        : el('span', { text: '' });
      if (row.status === 'FAILED_TERMINAL') retry.addEventListener('click', async () => {
        try { await api(`/api/v1/notifications/${row.id}/retry`, { method: 'POST' }); await mount(view); }
        catch (error) { flash(error.message || 'Повторная отправка запрещена.', 'error'); }
      });
      body.appendChild(el('tr', {}, [
        el('td', { text: EVENT_LABEL[row.event_type] || 'Неизвестное событие' }),
        el('td', { text: DELIVERY_STATUS_LABEL[row.status] || 'Неизвестный статус' }),
        el('td', { text: row.project_id || '—' }),
        el('td', { text: row.created_at ? new Date(row.created_at).toLocaleString('ru-RU') : '—' }),
        el('td', { text: failureText(row.failure_message) }), el('td', {}, [retry]),
      ]));
    });
    table.appendChild(el('tbody', {}, Array.from(body.children)));
    const preferences = el('div', { class: 'kpi' });
    const projects = [...new Set((payload.items || []).map((row) => row.project_id).filter(Boolean))];
    for (const projectId of projects) {
      for (const eventType of ['DAILY_DIGEST', 'WEEKLY_DIGEST']) {
        let current = await api(`/api/v1/notifications/preferences?project_id=${projectId}&event_type=${eventType}`);
        const checkbox = el('input', { type: 'checkbox' }); checkbox.checked = current.enabled;
        checkbox.addEventListener('change', async () => {
          checkbox.disabled = true;
          try {
            current = await api('/api/v1/notifications/preferences', { method: 'PUT', json: { project_id: projectId, event_type: eventType, enabled: checkbox.checked, lock_version: current.lock_version } });
            checkbox.checked = current.enabled;
          } catch (error) { checkbox.checked = current.enabled; flash(error.message || 'Настройка не сохранена.', 'error'); }
          finally { checkbox.disabled = false; }
        });
        preferences.appendChild(el('label', { text: `${EVENT_LABEL[eventType]} — проект ${projectId}: ` }, [checkbox]));
      }
    }
    view.replaceChildren(preferences, table);
  } catch (error) { view.replaceChildren(el('div', { class: 'state', text: error.message || 'Не удалось загрузить уведомления.' })); }
}
"""

LOCATIONS_JS = """import { api, getIdentity } from './http.js';
import { fetchAllPages } from './paging.js';
import { flash } from './app.js';
import {
  el, clear, buildForm, ghostButton, primaryButton, LOCATION_TYPE_LABEL,
} from './catalog_ui.js';

async function fetchObjects() {
  try {
    return await fetchAllPages('/api/v1/objects');
  } catch {
    return [];
  }
}

export function buildTree(rows) {
  const byId = new Map();
  for (const row of rows) byId.set(row.id, { ...row, children: [] });
  const roots = [];
  for (const row of byId.values()) {
    if (row.parent_id && byId.has(row.parent_id)) {
      byId.get(row.parent_id).children.push(row);
    } else {
      roots.push(row);
    }
  }
  const sortFn = (a, b) => (a.sort_order - b.sort_order) || a.code.localeCompare(b.code);
  roots.sort(sortFn);
  for (const row of byId.values()) row.children.sort(sortFn);
  return roots;
}

export function flatten(nodes, out) {
  const stack = [...nodes].reverse();
  while (stack.length) {
    const node = stack.pop();
    out.push(node);
    for (let index = node.children.length - 1; index >= 0; index -= 1) {
      stack.push(node.children[index]);
    }
  }
  return out;
}

function renderNode(node, canManage, handlers) {
  function item(current) {
    const li = el('li', { class: current.archived_at ? 'is-archived' : '' });
    const line = el('div', { class: 'tree-row' });
    const typeLabel = LOCATION_TYPE_LABEL[current.location_type] || 'Неизвестный тип локации';
    const label = `${current.code} — ${current.name} (${typeLabel})`
      + (current.archived_at ? ' [архив]' : '');
    line.appendChild(el('span', { text: label }));
    if (canManage) {
      line.appendChild(ghostButton('Добавить дочернюю', () => handlers.onAddChild(current)));
      line.appendChild(ghostButton('Изменить', () => handlers.onEdit(current)));
      line.appendChild(ghostButton('Переместить', () => handlers.onMove(current)));
      line.appendChild(
        current.archived_at
          ? ghostButton('Восстановить', () => handlers.onRestore(current))
          : ghostButton('В архив', () => handlers.onArchive(current))
      );
    }
    li.appendChild(line);
    return li;
  }

  const root = item(node);
  const stack = [{ node, li: root }];
  while (stack.length) {
    const current = stack.pop();
    if (!current.node.children.length) continue;
    const ul = el('ul');
    current.li.appendChild(ul);
    const children = [];
    for (const child of current.node.children) {
      const childItem = item(child);
      ul.appendChild(childItem);
      children.push({ node: child, li: childItem });
    }
    for (let index = children.length - 1; index >= 0; index -= 1) {
      stack.push(children[index]);
    }
  }
  return root;
}

const LOCATION_FIELDS = [
  { name: 'code', label: 'Код', required: true },
  { name: 'name', label: 'Название', required: true },
  {
    name: 'location_type', label: 'Тип локации', type: 'select',
    options: LOCATION_TYPE_LABEL, required: true,
  },
  {
    name: 'custom_type', label: 'Свой тип (только для «Пользовательский тип»)', nullable: true,
  },
  { name: 'sort_order', label: 'Порядок сортировки', inputType: 'number', defaultValue: 0 },
];

function friendlyLocationError(error) {
  const text = (error && error.message) || '';
  if (text.includes('cycle')) {
    return 'Нельзя переместить локацию внутрь самой себя или её потомков.';
  }
  if (text.includes('Archive active children')) {
    return 'Сначала переведите в архив все дочерние локации.';
  }
  if (text.includes('same object')) {
    return 'Родительская локация должна принадлежать тому же объекту.';
  }
  return text || 'Не удалось выполнить операцию.';
}

export async function mount(view) {
  clear(view);
  let identity;
  try {
    identity = await getIdentity();
  } catch {
    identity = { permissions: [] };
  }
  const canManage = identity.permissions.includes('dictionary.manage');

  const toolbar = el('div', { class: 'toolbar' });
  toolbar.appendChild(el('label', { text: 'Объект: ' }));
  const objectSelect = el('select');
  objectSelect.appendChild(el('option', { value: '', text: 'Выберите объект…' }));
  toolbar.appendChild(objectSelect);
  const archivedWrap = el('label', { text: '' });
  const archivedCheckbox = el('input', { type: 'checkbox' });
  archivedWrap.appendChild(archivedCheckbox);
  archivedWrap.appendChild(document.createTextNode(' Показывать архивные'));
  toolbar.appendChild(archivedWrap);
  view.appendChild(toolbar);

  const panelHost = el('div');
  view.appendChild(panelHost);
  const treeHost = el('div');
  view.appendChild(treeHost);

  const objects = await fetchObjects();
  for (const obj of objects) {
    const label = `${obj.code} — ${obj.name}`;
    objectSelect.appendChild(el('option', { value: obj.id, text: label }));
  }

  let currentRows = [];
  let currentObjectId = '';
  let activePanelForm = null;

  function closePanel() {
    clear(panelHost);
    activePanelForm = null;
  }

  function preparePanelTransition() {
    if (activePanelForm && activePanelForm.isDirty && activePanelForm.isDirty()) {
      const confirmed = typeof window === 'undefined' || typeof window.confirm !== 'function'
        || window.confirm('Есть несохранённые изменения. Отменить их?');
      if (!confirmed) return false;
    }
    closePanel();
    return true;
  }

  async function loadTree() {
    const objectId = objectSelect.value;
    currentObjectId = objectId;
    clear(treeHost);
    if (!objectId) {
      treeHost.appendChild(
        el('div', { class: 'state', text: 'Выберите объект, чтобы увидеть дерево локаций.' })
      );
      return;
    }
    treeHost.appendChild(el('div', { class: 'state is-loading', text: 'Загрузка' }));
    const params = new URLSearchParams({
      parent_id: objectId,
      include_archived: archivedCheckbox.checked ? 'true' : 'false',
    });
    let rows;
    try {
      rows = await fetchAllPages(`/api/v1/locations?${params.toString()}`);
    } catch (error) {
      clear(treeHost);
      const message = error.message || 'Не удалось загрузить локации';
      treeHost.appendChild(el('div', { class: 'state', text: message }));
      return;
    }
    currentRows = rows;
    clear(treeHost);
    if (canManage) {
      treeHost.appendChild(primaryButton('+ Корневая локация', () => openForm(null, null)));
    }
    if (!rows.length) {
      treeHost.appendChild(
        el('div', { class: 'state', text: 'В этом объекте пока нет локаций.' })
      );
      return;
    }
    const roots = buildTree(rows);
    const ul = el('ul', { class: 'tree' });
    for (const root of roots) ul.appendChild(renderNode(root, canManage, handlers));
    treeHost.appendChild(ul);
  }

  async function doArchive(node) {
    try {
      await api(`/api/v1/locations/${node.id}/archive`, {
        method: 'POST', json: { lock_version: node.lock_version },
      });
      flash('Локация отправлена в архив.', 'ok');
      loadTree();
    } catch (error) {
      flash(friendlyLocationError(error), 'error');
    }
  }

  async function doRestore(node) {
    try {
      await api(`/api/v1/locations/${node.id}/restore`, {
        method: 'POST', json: { lock_version: node.lock_version },
      });
      flash('Локация восстановлена.', 'ok');
      loadTree();
    } catch (error) {
      flash(friendlyLocationError(error), 'error');
    }
  }

  async function openForm(parentNode, editNode) {
    if (!preparePanelTransition()) return;
    const heading = editNode ? `Изменить: ${editNode.code}` : 'Новая локация';
    panelHost.appendChild(el('h2', { text: heading }));
    const form = await buildForm(LOCATION_FIELDS, editNode, async (payload) => {
      if (!editNode) {
        payload.object_id = objectSelect.value;
        payload.parent_id = parentNode ? parentNode.id : null;
      }
      try {
        if (editNode) {
          await api(`/api/v1/locations/${editNode.id}`, { method: 'PATCH', json: payload });
          flash('Локация обновлена.', 'ok');
        } else {
          await api('/api/v1/locations', { method: 'POST', json: payload });
          flash('Локация создана.', 'ok');
        }
        closePanel();
        loadTree();
      } catch (error) {
        const friendly = new Error(friendlyLocationError(error));
        friendly.fields = error.fields;
        throw friendly;
      }
    });
    activePanelForm = form;
    form.appendChild(ghostButton('Отмена', closePanel));
    panelHost.appendChild(form);
  }

  async function openMove(node) {
    if (!preparePanelTransition()) return;
    panelHost.appendChild(el('h2', { text: `Переместить: ${node.code}` }));
    const select = el('select');
    select.appendChild(el('option', { value: '', text: '— сделать корневой в объекте —' }));
    const all = flatten(buildTree(currentRows), []);
    for (const candidate of all) {
      if (candidate.id === node.id) continue;
      const candidateLabel = `${candidate.code} — ${candidate.name}`;
      select.appendChild(el('option', { value: candidate.id, text: candidateLabel }));
    }
    if (node.parent_id) select.value = node.parent_id;
    const err = el('div', { class: 'field-error' });
    const form = el('form');
    const initialParentId = select.value;
    form.isDirty = () => select.value !== initialParentId;
    form.markClean = () => {};
    form.appendChild(el('label', { text: 'Новая родительская локация' }));
    form.appendChild(select);
    form.appendChild(err);
    const moveBtn = el('button', { type: 'submit', class: 'btn btn-primary', text: 'Переместить' });
    form.appendChild(moveBtn);
    form.appendChild(ghostButton('Отмена', closePanel));
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      err.textContent = '';
      try {
        await api(`/api/v1/locations/${node.id}`, {
          method: 'PATCH',
          json: { parent_id: select.value || null, lock_version: node.lock_version },
        });
        flash('Локация перемещена.', 'ok');
        closePanel();
        loadTree();
      } catch (error) {
        err.textContent = friendlyLocationError(error);
      }
    });
    activePanelForm = form;
    panelHost.appendChild(form);
  }

  const handlers = {
    onAddChild: (node) => openForm(node, null),
    onEdit: (node) => openForm(null, node),
    onMove: (node) => openMove(node),
    onArchive: doArchive,
    onRestore: doRestore,
  };

  objectSelect.addEventListener('change', () => {
    const nextObjectId = objectSelect.value;
    if (!preparePanelTransition()) {
      objectSelect.value = currentObjectId;
      return;
    }
    currentObjectId = nextObjectId;
    loadTree();
  });
  archivedCheckbox.addEventListener('change', loadTree);

  if (objects.length === 1) {
    objectSelect.value = objects[0].id;
  }
  loadTree();
}
"""

WORK_ITEMS_JS = """import { api, getIdentity } from './http.js';
import { fetchAllPages } from './paging.js';
import { el, clear, ghostButton, primaryButton, fetchRefOptions } from './catalog_ui.js';
import { flash } from './app.js';

const STATUS_LABEL = {
  DRAFT: 'Черновик',
  ACTIVE: 'Активна',
  CLOSED: 'Закрыта',
  CANCELLED: 'Отменена',
};

const BLOCKER_LABEL = {
  UNIT_MISMATCH: 'Единица измерения не совпадает с исходной позицией',
  SOURCE_FINANCE_MISMATCH: 'Финансовое несоответствие с исходной позицией',
  ZERO_SOURCE_COST_DIVISOR: 'Нулевая база для расчёта цены',
  OVER_ALLOCATION: 'Превышение доступного количества по исходной позиции',
  RESTRICTED_VALIDATION: 'Финансовая проверка (подробности скрыты)',
};

const CHANGE_TYPE_LABEL = {
  NEW: 'Новая строка',
  UNCHANGED: 'Без изменений',
  NAME_CHANGED: 'Изменилось название',
  VOLUME_CHANGED: 'Изменился объём',
  UNIT_CHANGED: 'Изменилась единица измерения',
  PRICE_CHANGED: 'Изменилась цена',
  COST_CHANGED: 'Изменилась сумма',
  REMOVED: 'Строка удалена',
  MANUAL_MATCH_REQUIRED: 'Требуется ручное сопоставление',
};

const DECISION_LABEL = {
  ACKNOWLEDGE_NO_CHANGE: 'Оставить как есть',
  UPDATE_WORKITEM_FIELDS: 'Обновить поля позиции из новой строки',
  CREATE_ADDITIONAL_WORKITEMS: 'Создать новую позицию из строки',
  CLOSE_WORKITEM: 'Закрыть позицию',
  CANCEL_WORKITEM: 'Отменить позицию',
  REPLACE_ALLOCATION: 'Заменить распределение',
};

function fmt(value) {
  return value === null || value === undefined || value === '' ? '—' : String(value);
}

function errorText(error, fallback) {
  return (error && error.message) || fallback;
}

async function labelMap(kind) {
  const options = await fetchRefOptions(kind);
  const map = new Map();
  for (const option of options) map.set(option.id, option.label);
  return map;
}

function renderFieldTable(rows) {
  const table = el('table', { class: 'grid' });
  const tbody = el('tbody');
  for (const [label, value] of rows) {
    const tr = el('tr');
    tr.appendChild(el('td', { text: label }));
    tr.appendChild(el('td', { text: fmt(value) }));
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  return table;
}

function optionsFrom(select, rows, placeholder) {
  clear(select);
  if (placeholder) select.appendChild(el('option', { value: '', text: placeholder }));
  for (const row of rows) {
    select.appendChild(el('option', { value: row.id, text: `${row.code} — ${row.name}` }));
  }
}

export async function loadWorkItemReferences(projectId, objectId, purpose) {
  return await api(
    `/api/production/references?project_id=${projectId}&object_id=${objectId}&purpose=${purpose}`
  );
}

export async function loadSourceRows(projectId, objectId) {
  return await fetchAllPages(
    `/api/production/source-rows?project_id=${projectId}&object_id=${objectId}`
  );
}

export function workItemUpdatePayload(item, values) {
  const payload = {
    expected_lock_version: item.lock_version,
    name: values.name,
    characteristic: values.characteristic || null,
    planned_start_date: values.planned_start_date || null,
    planned_end_date: values.planned_end_date || null,
    photo_required: values.photo_required,
  };
  const initialContractor = item.contractor_organization_id || '';
  const selectedContractor = values.contractor_organization_id || '';
  if (selectedContractor !== initialContractor) {
    payload.contractor_organization_id = selectedContractor || null;
  }
  return payload;
}

export async function previewWorkItems(payload) {
  return await api('/api/production/work-item-previews', { method: 'POST', json: payload });
}

export async function confirmWorkItems(preview, idempotencyKey) {
  return await api(`/api/production/work-item-previews/${preview.id}/confirm`, {
    method: 'POST',
    json: {
      preview_token: preview.preview_token,
      expected_lock_version: preview.lock_version,
      line_tokens: preview.lines.map((line) => line.line_token),
      confirm: true,
    },
    headers: { 'Idempotency-Key': idempotencyKey },
  });
}

export async function terminateWorkItem(item, kind, reason) {
  return await api(`/api/production/work-items/${item.id}/${kind}`, {
    method: 'POST', json: { expected_lock_version: item.lock_version, reason },
  });
}

export async function previewReconciliation(payload) {
  return await api('/api/production/reconciliation-previews', { method: 'POST', json: payload });
}

export async function confirmReconciliation(preview, idempotencyKey) {
  return await api(`/api/production/reconciliation-previews/${preview.id}/confirm`, {
    method: 'POST',
    json: {
      preview_token: preview.preview_token,
      expected_lock_version: preview.lock_version,
      line_tokens: preview.lines.map((line) => line.line_token),
      confirm: true,
    },
    headers: { 'Idempotency-Key': idempotencyKey },
  });
}

async function loadProductionContexts() {
  const items = [];
  let offset = 0;
  for (let pageNumber = 0; pageNumber < 500; pageNumber += 1) {
    const page = await api(`/api/production/contexts?limit=200&offset=${offset}`);
    items.push(...page.items);
    offset += page.items.length;
    if (!page.has_more) return items;
    if (!page.items.length) throw new Error('Некорректная пагинация производственных объектов.');
  }
  throw new Error('Превышен безопасный предел постраничной загрузки.');
}

export async function mount(view) {
  clear(view);

  let identity;
  try {
    identity = await getIdentity();
  } catch {
    identity = { permissions: [] };
  }
  if (!identity.permissions.includes('workitem.view')) {
    view.appendChild(
      el('div', { class: 'state', text: 'Недостаточно прав для этого раздела.' })
    );
    return;
  }
  const canCreate = identity.permissions.includes('workitem.create');
  const canConfirm = identity.permissions.includes('workitem.confirm');
  const canUpdate = identity.permissions.includes('workitem.update');
  const canReconcile = identity.permissions.includes('workitem.reconcile')
    && identity.permissions.includes('vor.import');

  const toolbar = el('div', { class: 'toolbar' });
  toolbar.appendChild(el('label', { text: 'Объект: ' }));
  const objectSelect = el('select');
  objectSelect.appendChild(el('option', { value: '', text: 'Выберите объект…' }));
  toolbar.appendChild(objectSelect);
  const createHost = el('span');
  toolbar.appendChild(createHost);
  view.appendChild(toolbar);

  const host = el('div');
  view.appendChild(host);

  let objects = [];
  try {
    const contexts = await loadProductionContexts();
    objects = contexts.map((item) => ({
      id: item.object_id,
      code: item.object_code,
      name: item.object_name,
      project_id: item.project_id,
    }));
  } catch {
    objects = [];
  }
  const objectById = new Map();
  for (const obj of objects) {
    objectById.set(obj.id, obj);
    objectSelect.appendChild(el('option', { value: obj.id, text: `${obj.code} — ${obj.name}` }));
  }

  const canViewCatalogs = identity.permissions.includes('data.view');
  const [sectionLabels, systemLabels, unitLabels, orgLabels] = canViewCatalogs
    ? await Promise.all([
      labelMap('sections'),
      labelMap('systems'),
      labelMap('units'),
      labelMap('organizations'),
    ])
    : [new Map(), new Map(), new Map(), new Map()];

  const LIMIT = 100;
  let offset = 0;
  let currentObjectId = '';
  let currentProjectId = '';

  function renderMessage(text) {
    clear(host);
    host.appendChild(el('div', { class: 'state', text }));
  }

  async function loadList(reset) {
    if (!currentObjectId) {
      renderMessage('Выберите объект, чтобы увидеть производственные позиции.');
      return;
    }
    if (reset) offset = 0;
    clear(host);
    host.appendChild(el('div', { class: 'state is-loading', text: 'Загрузка' }));
    const params = new URLSearchParams({
      project_id: currentProjectId,
      object_id: currentObjectId,
      limit: String(LIMIT),
      offset: String(offset),
    });
    let rows;
    try {
      rows = await api(`/api/production/work-items?${params.toString()}`);
    } catch (error) {
      clear(host);
      host.appendChild(el('div', { class: 'state', text: errorText(error, 'Ошибка') }));
      return;
    }
    clear(host);
    if (!rows.length && offset === 0) {
      host.appendChild(
        el('div', { class: 'state', text: 'В этом объекте пока нет производственных позиций.' })
      );
      return;
    }
    const table = el('table', { class: 'grid' });
    const headRow = el('tr');
    for (const label of ['Код', 'Название', 'Статус', 'Начало', 'Окончание']) {
      headRow.appendChild(el('th', { text: label }));
    }
    table.appendChild(el('thead', {}, headRow));
    const tbody = el('tbody');
    for (const row of rows) {
      const tr = el('tr', { 'data-clickable': 'true', onclick: () => openDetail(row.id) });
      tr.appendChild(el('td', { text: row.registry_code }));
      tr.appendChild(el('td', { text: fmt(row.name) }));
      tr.appendChild(el('td', { text: STATUS_LABEL[row.status] || 'Неизвестный статус' }));
      tr.appendChild(el('td', { text: fmt(row.planned_start_date) }));
      tr.appendChild(el('td', { text: fmt(row.planned_end_date) }));
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    host.appendChild(table);
    if (rows.length === LIMIT) {
      host.appendChild(
        ghostButton('Показать ещё', () => {
          offset += LIMIT;
          loadList(false);
        })
      );
    }
  }

  async function openDetail(id) {
    clear(host);
    host.appendChild(el('div', { class: 'state is-loading', text: 'Загрузка' }));
    let item;
    try {
      item = await api(`/api/production/work-items/${id}`);
    } catch (error) {
      clear(host);
      host.appendChild(el('div', { class: 'state', text: errorText(error, 'Ошибка') }));
      return;
    }
    clear(host);
    host.appendChild(ghostButton('← К списку', () => loadList(false)));

    host.appendChild(el('h2', { text: `${item.registry_code} — ${fmt(item.name)}` }));
    host.appendChild(
      renderFieldTable([
        ['Характеристика', item.characteristic],
        ['Статус', STATUS_LABEL[item.status] || 'Неизвестный статус'],
        ['Раздел', sectionLabels.get(item.section_id) || item.section_id],
        ['Система', systemLabels.get(item.system_id) || item.system_id],
        ['Единица измерения', unitLabels.get(item.unit_id) || item.unit_id],
        [
          'Подрядчик',
          item.contractor_organization_id
            ? orgLabels.get(item.contractor_organization_id) || item.contractor_organization_id
            : null,
        ],
        ['Локация (ID)', item.location_id],
        ['Плановое начало', item.planned_start_date],
        ['Плановое окончание', item.planned_end_date],
        ['Фотофиксация обязательна', item.photo_required ? 'Да' : 'Нет'],
      ])
    );

    if (canUpdate && item.status === 'ACTIVE') {
      const actions = el('div', { class: 'toolbar' });
      actions.appendChild(ghostButton('Изменить', () => openEditForm(item)));
      actions.appendChild(ghostButton('Закрыть', () => openTerminalForm(item, 'close')));
      actions.appendChild(ghostButton('Отменить', () => openTerminalForm(item, 'cancel')));
      host.appendChild(actions);
    }

    host.appendChild(el('h3', { text: 'Распределения' }));
    if (!item.allocations.length) {
      host.appendChild(el('div', { class: 'state', text: 'Нет распределений.' }));
      return;
    }
    const hasFinance = item.allocations.some((allocation) => 'unit_price' in allocation);
    const allocTable = el('table', { class: 'grid' });
    const allocHeadRow = el('tr');
    const columns = ['Количество'];
    if (hasFinance) columns.push('Цена', 'Сумма');
    columns.push('Источник', 'Статус');
    for (const label of columns) allocHeadRow.appendChild(el('th', { text: label }));
    allocTable.appendChild(el('thead', {}, allocHeadRow));
    const allocBody = el('tbody');
    for (const allocation of item.allocations) {
      const tr = el('tr', { class: allocation.superseded_at ? 'is-archived' : '' });
      tr.appendChild(el('td', { text: fmt(allocation.allocated_quantity) }));
      if (hasFinance) {
        tr.appendChild(el('td', { text: fmt(allocation.unit_price) }));
        tr.appendChild(el('td', { text: fmt(allocation.amount) }));
      }
      tr.appendChild(el('td', { text: allocation.source_row_id ? 'из ВОР' : 'вручную' }));
      tr.appendChild(el('td', { text: allocation.superseded_at ? 'Заменено' : 'Активно' }));
      allocBody.appendChild(tr);
    }
    allocTable.appendChild(allocBody);
    host.appendChild(allocTable);
  }

  // --- Edit / close / cancel an ACTIVE WorkItem (Task 4) ---

  async function openEditForm(item) {
    clear(host);
    host.appendChild(ghostButton('← Отмена', () => openDetail(item.id)));
    host.appendChild(el('h2', { text: 'Изменить позицию' }));

    let references;
    try {
      references = await loadWorkItemReferences(item.project_id, item.object_id, 'update');
    } catch (error) {
      host.appendChild(el('div', {
        class: 'state', text: errorText(error, 'Не удалось загрузить справочники.'),
      }));
      return;
    }
    const organizations = references.organizations;

    const nameInput = el('input', { type: 'text', required: 'required' });
    nameInput.value = item.name || '';
    const characteristicInput = el('input', { type: 'text' });
    characteristicInput.value = item.characteristic || '';
    const startInput = el('input', { type: 'date' });
    startInput.value = item.planned_start_date || '';
    const endInput = el('input', { type: 'date' });
    endInput.value = item.planned_end_date || '';
    const photoBox = el('input', { type: 'checkbox' });
    photoBox.checked = Boolean(item.photo_required);
    const contractorSelect = el('select');
    contractorSelect.appendChild(el('option', { value: '', text: 'Без подрядчика' }));
    for (const org of organizations) {
      contractorSelect.appendChild(
        el('option', { value: org.id, text: `${org.code} — ${org.name}` })
      );
    }
    if (
      item.contractor_organization_id
      && !organizations.some((org) => org.id === item.contractor_organization_id)
    ) {
      contractorSelect.appendChild(el('option', {
        value: item.contractor_organization_id,
        text: item.contractor_organization_id,
      }));
    }
    contractorSelect.value = item.contractor_organization_id || '';

    const form = el('form');
    const rows = [
      ['Название *', nameInput],
      ['Характеристика', characteristicInput],
      ['Подрядчик', contractorSelect],
      ['Плановое начало', startInput],
      ['Плановое окончание', endInput],
    ];
    for (const [label, input] of rows) {
      const wrap = el('label', { text: label });
      wrap.appendChild(input);
      form.appendChild(wrap);
    }
    const photoWrap = el('label', { text: '' });
    photoWrap.appendChild(photoBox);
    photoWrap.appendChild(document.createTextNode(' Требуется фотофиксация'));
    form.appendChild(photoWrap);

    const err = el('div', { class: 'field-error' });
    form.appendChild(err);
    form.appendChild(
      el('button', { type: 'submit', class: 'btn btn-primary', text: 'Сохранить' })
    );
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      err.textContent = '';
      try {
        await api(`/api/production/work-items/${item.id}`, {
          method: 'PATCH',
          json: workItemUpdatePayload(item, {
            name: nameInput.value,
            characteristic: characteristicInput.value,
            planned_start_date: startInput.value,
            planned_end_date: endInput.value,
            photo_required: photoBox.checked,
            contractor_organization_id: contractorSelect.value,
          }),
        });
        flash('Позиция изменена.', 'ok');
        openDetail(item.id);
      } catch (error) {
        err.textContent = errorText(error, 'Не удалось сохранить изменения.');
      }
    });
    host.appendChild(form);
  }

  function openTerminalForm(item, kind) {
    const isClose = kind === 'close';
    clear(host);
    host.appendChild(ghostButton('← Отмена', () => openDetail(item.id)));
    host.appendChild(el('h2', { text: isClose ? 'Закрыть позицию' : 'Отменить позицию' }));

    const reasonInput = el('textarea', { required: 'required', maxlength: '4000' });
    const form = el('form');
    const wrap = el('label', { text: 'Причина *' });
    wrap.appendChild(reasonInput);
    form.appendChild(wrap);

    const err = el('div', { class: 'field-error' });
    form.appendChild(err);
    const submitLabel = isClose ? 'Подтвердить закрытие' : 'Подтвердить отмену';
    form.appendChild(el('button', { type: 'submit', class: 'btn btn-primary', text: submitLabel }));
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      err.textContent = '';
      try {
        await terminateWorkItem(item, kind, reasonInput.value);
        flash(isClose ? 'Позиция закрыта.' : 'Позиция отменена.', 'ok');
        loadList(true);
      } catch (error) {
        err.textContent = errorText(
          error,
          isClose ? 'Не удалось закрыть позицию.' : 'Не удалось отменить позицию.'
        );
      }
    });
    host.appendChild(form);
  }

  // --- Manual creation (Task 2): form -> preview (with blockers) -> confirm ---

  function buildLineCard(sections, locations, units, organizations, onRemove) {
    const card = el('div', { class: 'entity-form' });
    const fields = {};

    const nameInput = el('input', { type: 'text', required: 'required' });
    const characteristicInput = el('input', { type: 'text' });
    const sectionSelect = el('select', { required: 'required' });
    optionsFrom(sectionSelect, sections, 'Выберите раздел…');
    const systemSelect = el('select', { required: 'required' });
    systemSelect.appendChild(el('option', { value: '', text: 'Сначала выберите раздел…' }));
    const locationSelect = el('select', { required: 'required' });
    optionsFrom(locationSelect, locations, 'Выберите локацию…');
    const unitSelect = el('select', { required: 'required' });
    unitSelect.appendChild(el('option', { value: '', text: 'Выберите единицу…' }));
    for (const unit of units) {
      unitSelect.appendChild(
        el('option', { value: unit.id, text: `${unit.code} — ${unit.name}` })
      );
    }
    const contractorSelect = el('select');
    contractorSelect.appendChild(el('option', { value: '', text: 'Без подрядчика' }));
    for (const org of organizations) {
      contractorSelect.appendChild(el('option', { value: org.id, text: `${org.code} — ${org.name}` }));
    }
    const quantityInput = el('input', {
      type: 'number', step: 'any', min: '0', required: 'required',
    });
    const startInput = el('input', { type: 'date' });
    const endInput = el('input', { type: 'date' });
    const photoBox = el('input', { type: 'checkbox' });
    const overBox = el('input', { type: 'checkbox' });
    const overReasonInput = el('input', { type: 'text', maxlength: '128' });
    const overCommentInput = el('textarea', { maxlength: '4000' });
    const overWrap = el('div', { hidden: 'hidden' });
    overWrap.appendChild(el('label', { text: 'Причина превышения *' }));
    overWrap.appendChild(overReasonInput);
    overWrap.appendChild(el('label', { text: 'Комментарий *' }));
    overWrap.appendChild(overCommentInput);

    sectionSelect.addEventListener('change', async () => {
      systemSelect.disabled = true;
      systemSelect.innerHTML = '';
      systemSelect.appendChild(el('option', { value: '', text: 'Загрузка…' }));
      if (!sectionSelect.value) {
        systemSelect.appendChild(el('option', { value: '', text: 'Сначала выберите раздел…' }));
        systemSelect.disabled = false;
        return;
      }
      let systems = [];
      try {
        systems = fields.systems.filter((system) => system.section_id === sectionSelect.value);
      } catch {
        systems = [];
      }
      optionsFrom(systemSelect, systems, 'Выберите систему…');
      systemSelect.disabled = false;
    });
    overBox.addEventListener('change', () => {
      overWrap.hidden = !overBox.checked;
    });

    const rows = [
      ['Название *', nameInput],
      ['Характеристика', characteristicInput],
      ['Раздел *', sectionSelect],
      ['Система *', systemSelect],
      ['Локация *', locationSelect],
      ['Единица измерения *', unitSelect],
      ['Подрядчик', contractorSelect],
      ['Количество *', quantityInput],
      ['Плановое начало', startInput],
      ['Плановое окончание', endInput],
    ];
    for (const [label, input] of rows) {
      const wrap = el('label', { text: label });
      wrap.appendChild(input);
      card.appendChild(wrap);
    }
    const photoWrap = el('label', { text: '' });
    photoWrap.appendChild(photoBox);
    photoWrap.appendChild(document.createTextNode(' Требуется фотофиксация'));
    card.appendChild(photoWrap);
    const overCheckWrap = el('label', { text: '' });
    overCheckWrap.appendChild(overBox);
    overCheckWrap.appendChild(
      document.createTextNode(' Разрешить превышение доступного количества')
    );
    card.appendChild(overCheckWrap);
    card.appendChild(overWrap);
    card.appendChild(ghostButton('Удалить строку', onRemove));

    fields.getPayload = () => {
      const payload = {
        name: nameInput.value,
        characteristic: characteristicInput.value || null,
        location_id: locationSelect.value,
        section_id: sectionSelect.value,
        system_id: systemSelect.value,
        unit_id: unitSelect.value,
        contractor_organization_id: contractorSelect.value || null,
        quantity: quantityInput.value,
        planned_start_date: startInput.value || null,
        planned_end_date: endInput.value || null,
        photo_required: photoBox.checked,
      };
      if (overBox.checked) {
        payload.over_allocation = true;
        payload.over_allocation_reason = overReasonInput.value;
        payload.over_allocation_comment = overCommentInput.value;
      }
      return payload;
    };
    fields.systems = [];
    fields.node = card;
    return fields;
  }

  async function openCreateForm() {
    clear(host);
    host.appendChild(ghostButton('← Отмена', () => loadList(false)));
    host.appendChild(el('h2', { text: 'Новая производственная позиция (вручную)' }));

    let references;
    try {
      references = await loadWorkItemReferences(currentProjectId, currentObjectId, 'create');
    } catch (error) {
      host.appendChild(
        el('div', { class: 'state', text: errorText(error, 'Не удалось загрузить справочники.') })
      );
      return;
    }
    const { sections, systems, locations, units, organizations } = references;

    const form = el('form');
    host.appendChild(form);
    const linesHost = el('div');
    form.appendChild(linesHost);
    const lines = [];

    function addLine() {
      const line = buildLineCard(sections, locations, units, organizations, () => {
        const index = lines.indexOf(line);
        if (index >= 0) lines.splice(index, 1);
        line.node.remove();
      });
      line.systems = systems;
      lines.push(line);
      linesHost.appendChild(line.node);
    }
    addLine();

    form.appendChild(ghostButton('+ Добавить строку', addLine));

    const err = el('div', { class: 'field-error' });
    form.appendChild(err);
    form.appendChild(
      el('button', { type: 'submit', class: 'btn btn-primary', text: 'Построить предпросмотр' })
    );
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      err.textContent = '';
      const payloadLines = lines.map((line) => line.getPayload());
      let preview;
      try {
        preview = await previewWorkItems({
          project_id: currentProjectId,
          object_id: currentObjectId,
          mode: 'MANUAL',
          lines: payloadLines,
        });
      } catch (error) {
        err.textContent = errorText(error, 'Не удалось построить предпросмотр.');
        return;
      }
      openPreview(preview, () => openCreateForm());
    });
  }

  function openPreview(preview, onBack) {
    clear(host);
    host.appendChild(ghostButton('← Назад', () => onBack()));
    host.appendChild(el('h2', { text: 'Предпросмотр создания' }));

    if (preview.blockers.length) {
      host.appendChild(el('h3', { text: 'Блокеры (создание невозможно, пока они есть)' }));
      const list = el('ul');
      for (const blocker of preview.blockers) {
        const label = BLOCKER_LABEL[blocker.code] || blocker.code;
        list.appendChild(el('li', { text: `Строка ${blocker.line}: ${label}` }));
      }
      host.appendChild(list);
    }

    const table = el('table', { class: 'grid' });
    const headRow = el('tr');
    for (const label of ['#', 'Название', 'Количество']) {
      headRow.appendChild(el('th', { text: label }));
    }
    table.appendChild(el('thead', {}, headRow));
    const tbody = el('tbody');
    for (const line of preview.lines) {
      const tr = el('tr');
      tr.appendChild(el('td', { text: String(line.line_order) }));
      tr.appendChild(el('td', { text: fmt(line.name) }));
      tr.appendChild(el('td', { text: fmt(line.quantity) }));
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    host.appendChild(table);

    const err = el('div', { class: 'field-error' });
    host.appendChild(err);

    if (!canConfirm) {
      host.appendChild(
        el('div', { class: 'state', text: 'Недостаточно прав для подтверждения создания.' })
      );
      return;
    }

    const confirmationKey = crypto.randomUUID();
    const confirmButton = primaryButton('Подтвердить создание', async () => {
      err.textContent = '';
      confirmButton.disabled = true;
      try {
        await confirmWorkItems(preview, confirmationKey);
        flash('Производственная позиция создана.', 'ok');
        loadList(true);
      } catch (error) {
        err.textContent = errorText(error, 'Не удалось подтвердить создание.');
        confirmButton.disabled = false;
      }
    });
    if (preview.blockers.length) confirmButton.disabled = true;
    host.appendChild(confirmButton);
  }

  // --- Creation from imported ВОР rows (Task 3): picker -> preview -> confirm ---

  function buildSourceRowEntry(row, locations) {
    const checkbox = el('input', { type: 'checkbox' });
    const quantityInput = el('input', {
      type: 'number', step: 'any', min: '0', required: 'required', disabled: 'disabled',
    });
    quantityInput.value = row.remaining_quantity;
    const locationSelect = el('select', { required: 'required', disabled: 'disabled' });
    optionsFrom(locationSelect, locations, 'Выберите локацию…');

    checkbox.addEventListener('change', () => {
      quantityInput.disabled = !checkbox.checked;
      locationSelect.disabled = !checkbox.checked;
    });

    const tr = el('tr');
    const checkTd = el('td');
    checkTd.appendChild(checkbox);
    tr.appendChild(checkTd);
    tr.appendChild(el('td', { text: row.external_code || '—' }));
    tr.appendChild(el('td', { text: fmt(row.name) }));
    tr.appendChild(el('td', { text: fmt(row.characteristic) }));
    tr.appendChild(el('td', { text: fmt(row.remaining_quantity) }));
    const qtyTd = el('td');
    qtyTd.appendChild(quantityInput);
    tr.appendChild(qtyTd);
    const locTd = el('td');
    locTd.appendChild(locationSelect);
    tr.appendChild(locTd);

    return { row, checkbox, quantityInput, locationSelect, node: tr };
  }

  async function openImportedCreateForm() {
    clear(host);
    host.appendChild(ghostButton('← Отмена', () => loadList(false)));
    host.appendChild(el('h2', { text: 'Новая производственная позиция (из ВОР)' }));

    let sourceRows = [];
    let references;
    try {
      [sourceRows, references] = await Promise.all([
        loadSourceRows(currentProjectId, currentObjectId),
        loadWorkItemReferences(currentProjectId, currentObjectId, 'create'),
      ]);
    } catch (error) {
      host.appendChild(
        el('div', { class: 'state', text: errorText(error, 'Не удалось загрузить строки ВОР.') })
      );
      return;
    }
    const { locations, organizations } = references;
    if (!sourceRows.length) {
      host.appendChild(
        el('div', { class: 'state', text: 'Нет доступных строк ВОР для этого объекта.' })
      );
      return;
    }

    const form = el('form');
    host.appendChild(form);

    const table = el('table', { class: 'grid' });
    const headRow = el('tr');
    const headers = ['', 'Код', 'Название', 'Характеристика', 'Остаток', 'Кол-во', 'Локация *'];
    for (const label of headers) headRow.appendChild(el('th', { text: label }));
    table.appendChild(el('thead', {}, headRow));
    const tbody = el('tbody');
    const entries = [];
    for (const row of sourceRows) {
      const entry = buildSourceRowEntry(row, locations);
      entries.push(entry);
      tbody.appendChild(entry.node);
    }
    table.appendChild(tbody);
    form.appendChild(table);

    const contractorSelect = el('select');
    contractorSelect.appendChild(el('option', { value: '', text: 'Без подрядчика' }));
    for (const org of organizations) {
      contractorSelect.appendChild(
        el('option', { value: org.id, text: `${org.code} — ${org.name}` })
      );
    }
    const contractorWrap = el('label', { text: 'Подрядчик (для всех отмеченных строк)' });
    contractorWrap.appendChild(contractorSelect);
    form.appendChild(contractorWrap);

    const overBox = el('input', { type: 'checkbox' });
    const overReasonInput = el('input', { type: 'text', maxlength: '128' });
    const overCommentInput = el('textarea', { maxlength: '4000' });
    const overWrap = el('div', { hidden: 'hidden' });
    overWrap.appendChild(el('label', { text: 'Причина превышения *' }));
    overWrap.appendChild(overReasonInput);
    overWrap.appendChild(el('label', { text: 'Комментарий *' }));
    overWrap.appendChild(overCommentInput);
    overBox.addEventListener('change', () => {
      overWrap.hidden = !overBox.checked;
    });
    const overCheckWrap = el('label', { text: '' });
    overCheckWrap.appendChild(overBox);
    overCheckWrap.appendChild(
      document.createTextNode(' Разрешить превышение (для всех отмеченных строк)')
    );
    form.appendChild(overCheckWrap);
    form.appendChild(overWrap);

    const err = el('div', { class: 'field-error' });
    form.appendChild(err);
    form.appendChild(
      el('button', { type: 'submit', class: 'btn btn-primary', text: 'Построить предпросмотр' })
    );

    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      err.textContent = '';
      const checked = entries.filter((entry) => entry.checkbox.checked);
      if (!checked.length) {
        err.textContent = 'Отметьте хотя бы одну строку.';
        return;
      }
      const versionIds = new Set(checked.map((entry) => entry.row.document_version_id));
      if (versionIds.size > 1) {
        err.textContent = 'Отмеченные строки относятся к разным версиям документа ВОР.';
        return;
      }
      const contractorId = contractorSelect.value || null;
      const lines = checked.map((entry) => {
        const payload = {
          source_row_id: entry.row.id,
          location_id: entry.locationSelect.value,
          section_id: entry.row.section_id,
          system_id: entry.row.system_id,
          unit_id: entry.row.unit_id,
          contractor_organization_id: contractorId,
          quantity: entry.quantityInput.value,
        };
        if (overBox.checked) {
          payload.over_allocation = true;
          payload.over_allocation_reason = overReasonInput.value;
          payload.over_allocation_comment = overCommentInput.value;
        }
        return payload;
      });
      let preview;
      try {
        preview = await previewWorkItems({
          project_id: currentProjectId,
          object_id: currentObjectId,
          mode: 'IMPORTED',
          document_version_id: [...versionIds][0],
          lines,
        });
      } catch (error) {
        err.textContent = errorText(error, 'Не удалось построить предпросмотр.');
        return;
      }
      openPreview(preview, () => openImportedCreateForm());
    });
  }

  // --- Version reconciliation (Task 5): picker -> diff review -> preview -> confirm ---

  async function openReconciliationPicker() {
    clear(host);
    host.appendChild(ghostButton('← Отмена', () => loadList(false)));
    host.appendChild(el('h2', { text: 'Сверка версий ВОР' }));

    let documents = [];
    try {
      documents = await api(
        `/api/v1/imports/documents?project_id=${currentProjectId}&object_id=${currentObjectId}`
      );
    } catch (error) {
      host.appendChild(
        el('div', {
          class: 'state',
          text: errorText(error, 'Недостаточно прав для просмотра документов ВОР.'),
        })
      );
      return;
    }
    if (!documents.length) {
      host.appendChild(
        el('div', { class: 'state', text: 'Нет документов ВОР для этого объекта.' })
      );
      return;
    }

    const documentSelect = el('select');
    documentSelect.appendChild(el('option', { value: '', text: 'Выберите документ…' }));
    for (const doc of documents) {
      documentSelect.appendChild(
        el('option', { value: doc.id, text: `${doc.document_code} — ${doc.title}` })
      );
    }
    const documentWrap = el('label', { text: 'Документ ВОР' });
    documentWrap.appendChild(documentSelect);
    host.appendChild(documentWrap);

    const versionsHost = el('div');
    host.appendChild(versionsHost);

    documentSelect.addEventListener('change', async () => {
      clear(versionsHost);
      if (!documentSelect.value) return;
      let versions = [];
      try {
        versions = await api(`/api/v1/imports/documents/${documentSelect.value}/versions`);
      } catch (error) {
        versionsHost.appendChild(
          el('div', { class: 'state', text: errorText(error, 'Не удалось загрузить версии.') })
        );
        return;
      }
      const current = versions.find((version) => version.is_current);
      const older = versions.filter(
        (version) => !version.is_current && version.status === 'IMPORTED'
      );
      if (!current || !older.length) {
        versionsHost.appendChild(
          el('div', {
            class: 'state',
            text: 'Нужны минимум две завершённые версии импорта, чтобы сравнивать.',
          })
        );
        return;
      }
      const oldSelect = el('select');
      for (const version of older) {
        oldSelect.appendChild(
          el('option', { value: version.id, text: `Версия ${version.version_number}` })
        );
      }
      const oldWrap = el('label', { text: 'Старая (несущая) версия' });
      oldWrap.appendChild(oldSelect);
      versionsHost.appendChild(oldWrap);
      versionsHost.appendChild(
        el('div', { class: 'state', text: `Новая (текущая) версия: ${current.version_number}` })
      );
      versionsHost.appendChild(
        primaryButton('Построить сравнение', () =>
          openReconciliationReview(oldSelect.value, current.id)
        )
      );
    });
  }

  function buildReconciliationLineCard(line, refs) {
    const card = el('div', { class: 'entity-form' });
    card.appendChild(el('h3', { text: CHANGE_TYPE_LABEL[line.change_type] || 'Неизвестное изменение' }));
    card.appendChild(
      renderFieldTable([
        ['Было', line.old_row ? `${line.old_row.name} · ${fmt(line.old_row.quantity)}` : '—'],
        ['Стало', line.new_row ? `${line.new_row.name} · ${fmt(line.new_row.quantity)}` : '—'],
      ])
    );
    if (line.work_items.length) {
      const list = el('ul');
      for (const item of line.work_items) {
        list.appendChild(
          el('li', {
            text:
              `${item.registry_code} — ${item.name} ` +
              `(${STATUS_LABEL[item.status] || 'Неизвестный статус'}), ` +
              `распределено: ${fmt(item.allocated_quantity)}`,
          })
        );
      }
      card.appendChild(list);
    }

    const availableDecisions = ['ACKNOWLEDGE_NO_CHANGE'];
    if (line.new_source_row_id) availableDecisions.push('CREATE_ADDITIONAL_WORKITEMS');
    if (line.old_source_row_id && line.new_source_row_id && line.work_items.length) {
      availableDecisions.push('UPDATE_WORKITEM_FIELDS');
    }
    if (line.old_source_row_id && line.work_items.length) {
      availableDecisions.push('CLOSE_WORKITEM', 'CANCEL_WORKITEM');
      if (line.new_source_row_id) availableDecisions.push('REPLACE_ALLOCATION');
    }

    const decisionSelect = el('select');
    for (const decision of availableDecisions) {
      decisionSelect.appendChild(
        el('option', { value: decision, text: DECISION_LABEL[decision] })
      );
    }
    const decisionWrap = el('label', { text: 'Решение' });
    decisionWrap.appendChild(decisionSelect);
    card.appendChild(decisionWrap);

    const workItemSelect = el('select');
    for (const item of line.work_items) {
      workItemSelect.appendChild(
        el('option', { value: item.work_item_id, text: `${item.registry_code} — ${item.name}` })
      );
    }
    const workItemWrap = el('label', { text: 'Позиция' });
    workItemWrap.appendChild(workItemSelect);
    card.appendChild(workItemWrap);

    const reasonInput = el('textarea', { maxlength: '4000' });
    const reasonWrap = el('label', { text: 'Причина *' });
    reasonWrap.appendChild(reasonInput);
    card.appendChild(reasonWrap);

    const sectionSelect = el('select');
    optionsFrom(sectionSelect, refs.sections, 'Выберите раздел…');
    const systemSelect = el('select');
    systemSelect.appendChild(el('option', { value: '', text: 'Сначала выберите раздел…' }));
    const locationSelect = el('select');
    optionsFrom(locationSelect, refs.locations, 'Выберите локацию…');
    const unitSelect = el('select');
    unitSelect.appendChild(el('option', { value: '', text: 'Выберите единицу…' }));
    optionsFrom(unitSelect, refs.units, 'Выберите единицу…');
    if (line.new_row && line.new_row.unit_id) unitSelect.value = line.new_row.unit_id;
    const contractorSelect = el('select');
    contractorSelect.appendChild(el('option', { value: '', text: 'Без подрядчика' }));
    for (const org of refs.organizations) {
      contractorSelect.appendChild(
        el('option', { value: org.id, text: `${org.code} — ${org.name}` })
      );
    }
    sectionSelect.addEventListener('change', () => {
      if (!sectionSelect.value) {
        clear(systemSelect);
        systemSelect.appendChild(el('option', { value: '', text: 'Сначала выберите раздел…' }));
        return;
      }
      const systems = refs.systems.filter(
        (system) => system.section_id === sectionSelect.value
      );
      optionsFrom(systemSelect, systems, 'Выберите систему…');
    });
    const creationWrap = el('div');
    for (const [label, input] of [
      ['Раздел *', sectionSelect],
      ['Система *', systemSelect],
      ['Локация *', locationSelect],
      ['Единица измерения *', unitSelect],
      ['Подрядчик', contractorSelect],
    ]) {
      const rowWrap = el('label', { text: label });
      rowWrap.appendChild(input);
      creationWrap.appendChild(rowWrap);
    }
    card.appendChild(creationWrap);

    const quantityInput = el('input', { type: 'number', step: 'any', min: '0' });
    if (line.new_row) quantityInput.value = line.new_row.quantity;
    const quantityWrap = el('label', { text: 'Количество *' });
    quantityWrap.appendChild(quantityInput);
    card.appendChild(quantityWrap);

    const overBox = el('input', { type: 'checkbox' });
    const overReasonInput = el('input', { type: 'text', maxlength: '128' });
    const overCommentInput = el('textarea', { maxlength: '4000' });
    const overDetailsWrap = el('div', { hidden: 'hidden' });
    overDetailsWrap.appendChild(el('label', { text: 'Причина превышения *' }));
    overDetailsWrap.appendChild(overReasonInput);
    overDetailsWrap.appendChild(el('label', { text: 'Комментарий *' }));
    overDetailsWrap.appendChild(overCommentInput);
    overBox.addEventListener('change', () => {
      overDetailsWrap.hidden = !overBox.checked;
    });
    const overCheckWrap = el('label', { text: '' });
    overCheckWrap.appendChild(overBox);
    overCheckWrap.appendChild(document.createTextNode(' Разрешить превышение количества'));
    const overWrap = el('div');
    overWrap.appendChild(overCheckWrap);
    overWrap.appendChild(overDetailsWrap);
    card.appendChild(overWrap);

    const NEEDS_WORK_ITEM = [
      'UPDATE_WORKITEM_FIELDS',
      'CLOSE_WORKITEM',
      'CANCEL_WORKITEM',
      'REPLACE_ALLOCATION',
    ];
    const NEEDS_REASON = ['CLOSE_WORKITEM', 'CANCEL_WORKITEM', 'REPLACE_ALLOCATION'];
    const NEEDS_QUANTITY = ['CREATE_ADDITIONAL_WORKITEMS', 'REPLACE_ALLOCATION'];

    function refresh() {
      const decision = decisionSelect.value;
      workItemWrap.hidden = !NEEDS_WORK_ITEM.includes(decision);
      reasonWrap.hidden = !NEEDS_REASON.includes(decision);
      creationWrap.hidden = decision !== 'CREATE_ADDITIONAL_WORKITEMS';
      quantityWrap.hidden = !NEEDS_QUANTITY.includes(decision);
      overWrap.hidden = !NEEDS_QUANTITY.includes(decision);
    }
    decisionSelect.addEventListener('change', refresh);
    refresh();

    return {
      node: card,
      getPayload() {
        const decision = decisionSelect.value;
        const payload = {
          old_source_row_id: line.old_source_row_id,
          new_source_row_id: line.new_source_row_id,
          decision,
        };
        if (NEEDS_WORK_ITEM.includes(decision)) {
          if (!workItemSelect.value) throw new Error('Выберите позицию для этого решения.');
          const item = line.work_items.find((entry) => entry.work_item_id === workItemSelect.value);
          payload.work_item_id = workItemSelect.value;
          payload.old_allocation_id = item ? item.allocation_id : null;
        }
        if (NEEDS_REASON.includes(decision)) {
          if (!reasonInput.value) throw new Error('Укажите причину решения.');
          payload.reason = reasonInput.value;
        }
        if (decision === 'CREATE_ADDITIONAL_WORKITEMS') {
          if (
            !sectionSelect.value ||
            !systemSelect.value ||
            !locationSelect.value ||
            !unitSelect.value
          ) {
            throw new Error('Заполните раздел, систему, локацию и единицу измерения.');
          }
          payload.location_id = locationSelect.value;
          payload.section_id = sectionSelect.value;
          payload.system_id = systemSelect.value;
          payload.unit_id = unitSelect.value;
          payload.contractor_organization_id = contractorSelect.value || null;
        }
        if (NEEDS_QUANTITY.includes(decision)) {
          if (!quantityInput.value) throw new Error('Укажите количество.');
          payload.quantity = quantityInput.value;
          if (overBox.checked) {
            payload.over_allocation = true;
            payload.over_allocation_reason = overReasonInput.value;
            payload.over_allocation_comment = overCommentInput.value;
          }
        }
        return payload;
      },
    };
  }

  async function openReconciliationReview(oldVersionId, newVersionId, offset = 0) {
    clear(host);
    host.appendChild(ghostButton('← Отмена', () => openReconciliationPicker()));
    host.appendChild(el('h2', { text: 'Сравнение версий' }));

    let reconciliationContext;
    try {
      reconciliationContext = await api(
        `/api/production/reconciliation-context?project_id=${currentProjectId}` +
          `&object_id=${currentObjectId}&old_document_version_id=${oldVersionId}` +
          `&new_document_version_id=${newVersionId}&limit=200&offset=${offset}`
      );
    } catch (error) {
      host.appendChild(
        el('div', { class: 'state', text: errorText(error, 'Не удалось построить сравнение.') })
      );
      return;
    }

    if (reconciliationContext.existing_reconciliation) {
      const status = reconciliationContext.existing_reconciliation.status;
      host.appendChild(
        el('div', { class: 'state', text: `Для этой пары версий уже есть сверка: ${status}.` })
      );
    }
    host.appendChild(
      el('div', {
        class: 'muted',
        text: `Строки ${offset + 1}–${offset + reconciliationContext.lines.length}`
          + ` из ${reconciliationContext.total}`,
      })
    );
    if (!reconciliationContext.lines.length) {
      host.appendChild(
        el('div', { class: 'state', text: 'Различий между версиями не найдено.' })
      );
      return;
    }

    const refs = reconciliationContext.references;

    const form = el('form');
    host.appendChild(form);
    const cards = reconciliationContext.lines.map((line) =>
      buildReconciliationLineCard(line, refs)
    );
    for (const card of cards) form.appendChild(card.node);

    const pageActions = el('div', { class: 'toolbar' });
    if (offset > 0) {
      pageActions.appendChild(ghostButton('← Предыдущие строки', () =>
        openReconciliationReview(oldVersionId, newVersionId, Math.max(0, offset - 200))
      ));
    }
    if (reconciliationContext.has_more) {
      pageActions.appendChild(ghostButton('Следующие строки →', () =>
        openReconciliationReview(oldVersionId, newVersionId, offset + 200)
      ));
    }
    form.appendChild(pageActions);

    const err = el('div', { class: 'field-error' });
    form.appendChild(err);
    form.appendChild(
      el('button', { type: 'submit', class: 'btn btn-primary', text: 'Построить предпросмотр' })
    );

    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      err.textContent = '';
      const lines = [];
      for (const card of cards) {
        try {
          lines.push(card.getPayload());
        } catch (error) {
          err.textContent = errorText(error, 'Проверьте заполнение строк.');
          return;
        }
      }
      let preview;
      try {
        preview = await previewReconciliation({
          project_id: currentProjectId,
          object_id: currentObjectId,
          old_document_version_id: oldVersionId,
          new_document_version_id: newVersionId,
          lines,
        });
      } catch (error) {
        err.textContent = errorText(error, 'Не удалось построить предпросмотр сверки.');
        return;
      }
      openReconciliationConfirm(
        preview,
        () => openReconciliationReview(oldVersionId, newVersionId, offset),
        reconciliationContext.has_more
          ? () => openReconciliationReview(oldVersionId, newVersionId, offset + 200)
          : null
      );
    });
  }

  function openReconciliationConfirm(preview, onBack, onNext) {
    clear(host);
    host.appendChild(ghostButton('← Назад', () => onBack()));
    host.appendChild(el('h2', { text: 'Подтверждение сверки' }));
    host.appendChild(
      el('div', { class: 'state', text: `Строк к применению: ${preview.lines.length}` })
    );

    const err = el('div', { class: 'field-error' });
    host.appendChild(err);

    if (!canReconcile) {
      host.appendChild(
        el('div', { class: 'state', text: 'Недостаточно прав для подтверждения сверки.' })
      );
      return;
    }

    const confirmationKey = crypto.randomUUID();
    const confirmButton = primaryButton('Подтвердить сверку', async () => {
      err.textContent = '';
      confirmButton.disabled = true;
      try {
        await confirmReconciliation(preview, confirmationKey);
        flash('Пакет сверки подтверждён.', 'ok');
        if (onNext) onNext();
        else loadList(true);
      } catch (error) {
        err.textContent = errorText(error, 'Не удалось подтвердить сверку.');
        confirmButton.disabled = false;
      }
    });
    host.appendChild(confirmButton);
  }

  objectSelect.addEventListener('change', () => {
    currentObjectId = objectSelect.value;
    const obj = objectById.get(currentObjectId);
    currentProjectId = obj ? obj.project_id : '';
    clear(createHost);
    if (canCreate && currentObjectId) {
      createHost.appendChild(primaryButton('+ Создать вручную', () => openCreateForm()));
      createHost.appendChild(ghostButton('+ Создать из ВОР', () => openImportedCreateForm()));
    }
    if (canReconcile && currentObjectId) {
      createHost.appendChild(ghostButton('Сверка версий ВОР', () => openReconciliationPicker()));
    }
    loadList(true);
  });

  renderMessage('Выберите объект, чтобы увидеть производственные позиции.');
}
"""

CATALOGS_JS = """import { el, clear, mountCatalogEntity } from './catalog_ui.js';

const TABS = [
  { key: 'sections', label: 'Разделы' },
  { key: 'systems', label: 'Системы' },
  { key: 'units', label: 'Единицы измерения' },
];

export async function mount(view) {
  clear(view);
  const tabBar = el('div', { class: 'toolbar' });
  const body = el('div');
  view.appendChild(tabBar);
  view.appendChild(body);

  let active = TABS[0].key;

  function renderTabs() {
    clear(tabBar);
    for (const tab of TABS) {
      tabBar.appendChild(el('button', {
        type: 'button',
        class: 'btn' + (tab.key === active ? ' btn-primary' : ' btn-ghost'),
        text: tab.label,
        onclick: () => {
          active = tab.key;
          renderTabs();
          mountCatalogEntity(body, active);
        },
      }));
    }
  }

  renderTabs();
  await mountCatalogEntity(body, active);
}
"""

IMPORTS_JS = """import { api, getIdentity, localizeServiceText } from './http.js';
import { fetchAllPages } from './paging.js';
import { flash } from './app.js';
import { el, clear, ghostButton, primaryButton, fetchRefOptions } from './catalog_ui.js';

const DOC_KIND_LABEL = { VOR: 'ВОР', ESTIMATE: 'Смета', OTHER: 'Другое' };
const VERSION_STATUS_LABEL = {
  UPLOADED: 'Загружена', VALIDATED: 'Проверена', IMPORTED: 'Импортирована', FAILED: 'Ошибка',
};
const JOB_STATUS_LABEL = {
  PENDING: 'В очереди', RUNNING: 'Выполняется', PREVIEW_READY: 'Предпросмотр готов',
  AWAITING_CONFIRMATION: 'Ожидает подтверждения', COMPLETED: 'Завершён',
  FAILED: 'Ошибка', CANCELLED: 'Отменён',
};
const CHANGE_TYPE_LABEL = {
  NEW: 'Новая', UNCHANGED: 'Без изменений', MANUAL_MATCH_REQUIRED: 'Нужна сверка',
  PRICE_CHANGED: 'Изменилась цена', COST_CHANGED: 'Изменилась сумма',
  RESTRICTED_CHANGE: 'Финансовое изменение (скрыто)', REMOVED: 'Удалена',
  FIELD_CHANGED: 'Изменено поле',
};

const MAPPING_FIELDS = [
  { name: 'external_code', label: 'Код позиции (внешний)', required: false },
  { name: 'name', label: 'Наименование', required: true },
  { name: 'characteristic', label: 'Характеристика', required: false },
  { name: 'raw_section', label: 'Раздел (как в файле)', required: false },
  { name: 'raw_system', label: 'Система (как в файле)', required: false },
  { name: 'raw_location', label: 'Локация (как в файле)', required: false },
  { name: 'raw_unit', label: 'Единица измерения', required: true },
  { name: 'planned_quantity', label: 'Плановое количество', required: true },
  { name: 'unit_price', label: 'Цена за единицу', required: false },
  { name: 'amount', label: 'Сумма', required: false },
];

function backRow(label, onClick) {
  const row = el('div', { class: 'toolbar' });
  row.appendChild(ghostButton(`← ${label}`, onClick));
  return row;
}

function errorText(error, fallback) {
  return (error && error.message) || fallback;
}

export function canUseImports(identity) {
  return identity.permissions.includes('vor.import')
    && identity.permissions.includes('finance.view');
}

export async function uploadImportVersion(documentId, picked) {
  return await api(
    `/api/v1/imports/documents/${documentId}/versions?filename=${encodeURIComponent(picked.name)}`,
    { method: 'POST', body: picked }
  );
}

export async function createImportMapping(payload) {
  return await api('/api/v1/imports/mappings', { method: 'POST', json: payload });
}

export async function createImportPreview(versionId, mappingId, idempotencyKey) {
  return await api(`/api/v1/imports/versions/${versionId}/preview`, {
    method: 'POST', json: { mapping_id: mappingId, idempotency_key: idempotencyKey },
  });
}

export async function saveImportReview(jobId, job, decisions) {
  return await api(`/api/v1/imports/jobs/${jobId}/review`, {
    method: 'POST',
    json: {
      lock_version: job.lock_version,
      excluded_rows: decisions.excluded_rows,
      manual_matches: decisions.manual_matches,
      new_rows: decisions.new_rows,
    },
  });
}

export async function confirmImport(jobId, job, idempotencyKey) {
  return await api(`/api/v1/imports/jobs/${jobId}/confirm`, {
    method: 'POST',
    json: { lock_version: job.lock_version, idempotency_key: idempotencyKey, confirmed: true },
  });
}

export function reviewPage(rows, page, pageSize = 200) {
  const start = page * pageSize;
  return rows.slice(start, start + pageSize);
}

export async function loadImportDocuments(projectId, objectId) {
  return await fetchAllPages(
    `/api/v1/imports/documents?project_id=${projectId}&object_id=${objectId}`
  );
}

export async function loadDocumentVersions(documentId) {
  return await fetchAllPages(`/api/v1/imports/documents/${documentId}/versions`);
}

export async function loadImportMappings(projectId) {
  return await fetchAllPages(`/api/v1/imports/mappings?project_id=${projectId}`);
}

export async function mount(view) {
  clear(view);
  let identity;
  try {
    identity = await getIdentity();
  } catch {
    identity = { permissions: [] };
  }
  if (!canUseImports(identity)) {
    view.appendChild(el('div', {
      class: 'state',
      text: 'Для раздела «ВОР-сметы» требуются права импорта и просмотра финансов.',
    }));
    return;
  }
  const ctx = {
    canFinance: identity.permissions.includes('finance.view'),
    projectId: '', objectId: '',
    panelHost: el('div'), mainHost: el('div'),
  };
  view.appendChild(ctx.panelHost);
  view.appendChild(ctx.mainHost);
  renderPicker(ctx);
}

async function renderPicker(ctx) {
  clear(ctx.panelHost);
  clear(ctx.mainHost);
  const toolbar = el('div', { class: 'toolbar' });
  const projectLabel = el('label', { text: 'Проект' });
  const projectSelect = el('select');
  projectSelect.appendChild(el('option', { value: '', text: 'Выберите проект' }));
  projectLabel.appendChild(projectSelect);
  toolbar.appendChild(projectLabel);

  const objectLabel = el('label', { text: 'Объект' });
  const objectSelect = el('select', { disabled: 'disabled' });
  objectSelect.appendChild(el('option', { value: '', text: 'Сначала выберите проект' }));
  objectLabel.appendChild(objectSelect);
  toolbar.appendChild(objectLabel);
  ctx.mainHost.appendChild(toolbar);

  const bodyHost = el('div');
  ctx.mainHost.appendChild(bodyHost);

  const projects = await fetchRefOptions('projects');
  for (const option of projects) {
    projectSelect.appendChild(el('option', { value: option.id, text: option.label }));
  }

  async function loadObjects(projectId) {
    clear(objectSelect);
    if (!projectId) {
      objectSelect.appendChild(el('option', { value: '', text: 'Сначала выберите проект' }));
      objectSelect.disabled = true;
      return;
    }
    objectSelect.appendChild(el('option', { value: '', text: 'Загрузка…' }));
    objectSelect.disabled = true;
    let rows;
    try {
      rows = await fetchAllPages(`/api/v1/objects?parent_id=${projectId}`);
    } catch (error) {
      flash(errorText(error, 'Не удалось загрузить объекты.'), 'error');
      rows = [];
    }
    clear(objectSelect);
    objectSelect.appendChild(el('option', { value: '', text: 'Выберите объект' }));
    for (const row of rows) {
      objectSelect.appendChild(el('option', { value: row.id, text: `${row.code} — ${row.name}` }));
    }
    objectSelect.disabled = false;
  }

  async function renderDocuments() {
    clear(ctx.panelHost);
    clear(bodyHost);
    if (!ctx.projectId || !ctx.objectId) {
      bodyHost.appendChild(el('div', {
        class: 'state', text: 'Выберите проект и объект, чтобы увидеть документы.',
      }));
      return;
    }
    const docToolbar = el('div', { class: 'toolbar' });
    docToolbar.appendChild(primaryButton('+ Новый документ', () => {
      openCreateDocument(ctx, renderDocuments);
    }));
    bodyHost.appendChild(docToolbar);
    const tableHost = el('div');
    bodyHost.appendChild(tableHost);
    tableHost.appendChild(el('div', { class: 'state is-loading', text: 'Загрузка' }));
    let docs;
    try {
      docs = await loadImportDocuments(ctx.projectId, ctx.objectId);
    } catch (error) {
      clear(tableHost);
      tableHost.appendChild(el('div', { class: 'state', text: errorText(error, 'Ошибка') }));
      return;
    }
    clear(tableHost);
    if (!docs.length) {
      tableHost.appendChild(el('div', { class: 'state', text: 'Документов пока нет' }));
      return;
    }
    const table = el('table', { class: 'grid' });
    const headRow = el('tr');
    for (const label of ['Код', 'Название', 'Тип', '']) {
      headRow.appendChild(el('th', { text: label }));
    }
    table.appendChild(el('thead', {}, headRow));
    const tbody = el('tbody');
    for (const doc of docs) {
      const tr = el('tr');
      tr.appendChild(el('td', { text: doc.document_code }));
      tr.appendChild(el('td', { text: doc.title }));
      tr.appendChild(el('td', { text: DOC_KIND_LABEL[doc.kind] || 'Неизвестный тип документа' }));
      const cell = el('td');
      cell.appendChild(ghostButton('Версии', () => openDocument(ctx, doc, renderDocuments)));
      tr.appendChild(cell);
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    tableHost.appendChild(table);
  }

  projectSelect.addEventListener('change', async () => {
    ctx.projectId = projectSelect.value;
    ctx.objectId = '';
    await loadObjects(ctx.projectId);
    renderDocuments();
  });
  objectSelect.addEventListener('change', () => {
    ctx.objectId = objectSelect.value;
    renderDocuments();
  });

  renderDocuments();
}

function openCreateDocument(ctx, onDone) {
  clear(ctx.panelHost);
  ctx.panelHost.appendChild(el('h2', { text: 'Новый документ' }));
  const form = el('form');
  const code = el('input', { type: 'text', required: 'required' });
  const title = el('input', { type: 'text', required: 'required' });
  const kind = el('select');
  for (const [value, label] of Object.entries(DOC_KIND_LABEL)) {
    kind.appendChild(el('option', { value, text: label }));
  }
  for (const [label, input] of [['Код документа *', code], ['Название *', title], ['Тип', kind]]) {
    const wrap = el('label', { text: label });
    wrap.appendChild(input);
    form.appendChild(wrap);
  }
  const err = el('div', { class: 'field-error' });
  form.appendChild(err);
  form.appendChild(el('button', { type: 'submit', class: 'btn btn-primary', text: 'Создать' }));
  form.appendChild(ghostButton('Отмена', () => clear(ctx.panelHost)));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    err.textContent = '';
    try {
      await api('/api/v1/imports/documents', {
        method: 'POST',
        json: {
          project_id: ctx.projectId, object_id: ctx.objectId,
          document_code: code.value, title: title.value, kind: kind.value,
        },
      });
      flash('Документ создан.', 'ok');
      clear(ctx.panelHost);
      onDone();
    } catch (error) {
      err.textContent = errorText(error, 'Не удалось создать документ.');
    }
  });
  ctx.panelHost.appendChild(form);
}

async function openDocument(ctx, doc, onBack) {
  clear(ctx.panelHost);
  clear(ctx.mainHost);
  ctx.mainHost.appendChild(backRow('Документы', onBack));
  ctx.mainHost.appendChild(el('h2', { text: `${doc.document_code} — ${doc.title}` }));
  const toolbar = el('div', { class: 'toolbar' });
  toolbar.appendChild(primaryButton('+ Загрузить версию', () => {
    openUploadVersion(ctx, doc, () => openDocument(ctx, doc, onBack));
  }));
  toolbar.appendChild(ghostButton('Архивировать документ', async () => {
    try {
      await api(`/api/v1/imports/documents/${doc.id}/archive`, { method: 'POST' });
      flash('Документ архивирован.', 'ok');
      onBack();
    } catch (error) {
      flash(errorText(error, 'Не удалось архивировать документ.'), 'error');
    }
  }));
  ctx.mainHost.appendChild(toolbar);

  const tableHost = el('div');
  ctx.mainHost.appendChild(tableHost);
  tableHost.appendChild(el('div', { class: 'state is-loading', text: 'Загрузка' }));
  let versions;
  try {
    versions = await loadDocumentVersions(doc.id);
  } catch (error) {
    clear(tableHost);
    tableHost.appendChild(el('div', { class: 'state', text: errorText(error, 'Ошибка') }));
    return;
  }
  clear(tableHost);
  if (!versions.length) {
    tableHost.appendChild(el('div', { class: 'state', text: 'Версий пока нет' }));
    return;
  }
  const table = el('table', { class: 'grid' });
  const headRow = el('tr');
  for (const label of ['№', 'Статус', 'Текущая', 'Загружена', '']) {
    headRow.appendChild(el('th', { text: label }));
  }
  table.appendChild(el('thead', {}, headRow));
  const tbody = el('tbody');
  for (const version of versions) {
    const tr = el('tr');
    tr.appendChild(el('td', { text: String(version.version_number) }));
    tr.appendChild(el('td', { text: VERSION_STATUS_LABEL[version.status] || 'Неизвестный статус' }));
    tr.appendChild(el('td', { text: version.is_current ? 'Да' : 'Нет' }));
    tr.appendChild(el('td', { text: new Date(version.uploaded_at).toLocaleString('ru-RU') }));
    const cell = el('td');
    cell.appendChild(ghostButton('Открыть', () => {
      openVersion(ctx, doc, version, () => openDocument(ctx, doc, onBack));
    }));
    tr.appendChild(cell);
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  tableHost.appendChild(table);
}

function openUploadVersion(ctx, doc, onDone) {
  clear(ctx.panelHost);
  ctx.panelHost.appendChild(el('h2', { text: 'Загрузить версию (XLSX, до 20 МБ)' }));
  const form = el('form');
  const file = el('input', { type: 'file', accept: '.xlsx', required: 'required' });
  const wrap = el('label', { text: 'Файл *' });
  wrap.appendChild(file);
  form.appendChild(wrap);
  const err = el('div', { class: 'field-error' });
  form.appendChild(err);
  form.appendChild(el('button', { type: 'submit', class: 'btn btn-primary', text: 'Загрузить' }));
  form.appendChild(ghostButton('Отмена', () => clear(ctx.panelHost)));
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    err.textContent = '';
    const picked = file.files && file.files[0];
    if (!picked) {
      err.textContent = 'Выберите файл.';
      return;
    }
    try {
      await uploadImportVersion(doc.id, picked);
      flash('Версия загружена.', 'ok');
      clear(ctx.panelHost);
      onDone();
    } catch (error) {
      err.textContent = errorText(error, 'Не удалось загрузить файл.');
    }
  });
  ctx.panelHost.appendChild(form);
}

async function openVersion(ctx, doc, version, onBack) {
  clear(ctx.panelHost);
  clear(ctx.mainHost);
  ctx.mainHost.appendChild(backRow('Версии документа', onBack));
  ctx.mainHost.appendChild(el('h2', { text: `Версия №${version.version_number}` }));

  const toolbar = el('div', { class: 'toolbar' });
  toolbar.appendChild(ghostButton('Перебазировать (сделать основой)', async () => {
    try {
      await api(`/api/v1/imports/versions/${version.id}/rebase`, { method: 'POST' });
      flash('Версия перебазирована.', 'ok');
      onBack();
    } catch (error) {
      flash(errorText(error, 'Не удалось перебазировать версию.'), 'error');
    }
  }));
  ctx.mainHost.appendChild(toolbar);

  const templateHost = el('div');
  const newMappingHost = el('div');
  ctx.mainHost.appendChild(el('h3', { text: 'Сопоставление колонок' }));
  ctx.mainHost.appendChild(templateHost);
  ctx.mainHost.appendChild(newMappingHost);

  await renderTemplatePicker(ctx, doc, version, templateHost, onBack);
  renderNewMappingBuilder(ctx, doc, version, newMappingHost, onBack);
}

async function renderTemplatePicker(ctx, doc, version, host, onBack) {
  clear(host);
  host.appendChild(el('h4', { text: 'Использовать сохранённый шаблон' }));
  let mappings;
  try {
    mappings = await loadImportMappings(ctx.projectId);
  } catch (error) {
    host.appendChild(el('div', { class: 'state', text: errorText(error, 'Ошибка') }));
    return;
  }
  if (!mappings.length) {
    host.appendChild(el('div', { class: 'muted', text: 'Сохранённых шаблонов ещё нет.' }));
    return;
  }
  const form = el('form');
  const select = el('select');
  for (const mapping of mappings) {
    select.appendChild(el('option', {
      value: mapping.id,
      text: `${mapping.name} (лист «${mapping.sheet_name}», строка ${mapping.header_row})`,
    }));
  }
  form.appendChild(select);
  const submit = el('button', {
    type: 'submit', class: 'btn btn-primary', text: 'Предпросмотр',
  });
  form.appendChild(submit);
  const err = el('div', { class: 'field-error' });
  form.appendChild(err);
  let intentMappingId = '';
  let intentKey = '';
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    err.textContent = '';
    if (intentMappingId !== select.value) {
      intentMappingId = select.value;
      intentKey = crypto.randomUUID();
    }
    submit.disabled = true;
    const opened = await startPreview(
      ctx, doc, version, select.value, intentKey, onBack, (message) => {
        err.textContent = message;
      }
    );
    if (!opened) submit.disabled = false;
  });
  host.appendChild(form);
}

function renderNewMappingBuilder(ctx, doc, version, host, onBack) {
  clear(host);
  host.appendChild(el('h4', { text: 'Или создать новое сопоставление' }));
  const sheetForm = el('form');
  const sheetSelect = el('select');
  sheetSelect.appendChild(el('option', { value: '', text: 'Загрузка листов…' }));
  sheetForm.appendChild(el('label', { text: 'Лист' }));
  sheetForm.appendChild(sheetSelect);
  const headerRow = el('input', { type: 'number', min: '1', value: '1' });
  sheetForm.appendChild(el('label', { text: 'Строка заголовка' }));
  sheetForm.appendChild(headerRow);
  const startRow = el('input', { type: 'number', min: '1', value: '2' });
  sheetForm.appendChild(el('label', { text: 'Показать образец с строки' }));
  sheetForm.appendChild(startRow);
  sheetForm.appendChild(ghostButton('Показать образец', () => {
    renderSample(ctx, version, sheetSelect.value, Number(startRow.value), sampleHost);
  }));
  host.appendChild(sheetForm);

  const sampleHost = el('div');
  host.appendChild(sampleHost);

  const mappingForm = el('form');
  const mappingName = el('input', { type: 'text', required: 'required' });
  mappingForm.appendChild(el('label', { text: 'Название шаблона *' }));
  mappingForm.appendChild(mappingName);
  const fieldInputs = {};
  for (const field of MAPPING_FIELDS) {
    const input = el('input', { type: 'number', min: '1', max: '256' });
    fieldInputs[field.name] = input;
    const wrap = el('label', { text: field.label + (field.required ? ' *' : '') + ' — колонка №' });
    wrap.appendChild(input);
    mappingForm.appendChild(wrap);
  }
  const err = el('div', { class: 'field-error' });
  mappingForm.appendChild(err);
  const submit = el('button', {
    type: 'submit', class: 'btn btn-primary', text: 'Сохранить и продолжить',
  });
  mappingForm.appendChild(submit);
  let savedMappingId = '';
  let savedMappingFingerprint = '';
  let intentKey = '';
  mappingForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    err.textContent = '';
    if (!sheetSelect.value) {
      err.textContent = 'Выберите лист.';
      return;
    }
    const columnMapping = {};
    for (const field of MAPPING_FIELDS) {
      const raw = fieldInputs[field.name].value;
      if (raw) columnMapping[field.name] = Number(raw);
    }
    const mappingPayload = {
      project_id: ctx.projectId, name: mappingName.value, document_kind: doc.kind,
      sheet_name: sheetSelect.value, header_row: Number(headerRow.value),
      column_mapping: columnMapping,
    };
    const mappingFingerprint = JSON.stringify(mappingPayload);
    submit.disabled = true;
    if (mappingFingerprint !== savedMappingFingerprint) {
      try {
        const created = await createImportMapping(mappingPayload);
        savedMappingId = created.id;
        savedMappingFingerprint = mappingFingerprint;
        intentKey = crypto.randomUUID();
      } catch (error) {
        err.textContent = errorText(error, 'Не удалось сохранить сопоставление.');
        submit.disabled = false;
        return;
      }
    }
    flash('Сопоставление сохранено.', 'ok');
    const opened = await startPreview(
      ctx, doc, version, savedMappingId, intentKey, onBack, (message) => {
      err.textContent = message;
      }
    );
    if (!opened) submit.disabled = false;
  });
  host.appendChild(mappingForm);

  api(`/api/v1/imports/versions/${version.id}/sheets`)
    .then((sheets) => {
      clear(sheetSelect);
      for (const sheet of sheets) {
        sheetSelect.appendChild(el('option', {
          value: sheet.name, text: `${sheet.name} (${sheet.rows}×${sheet.columns})`,
        }));
      }
    })
    .catch((error) => {
      clear(sheetSelect);
      sheetSelect.appendChild(el('option', { value: '', text: 'Не удалось загрузить листы' }));
      flash(errorText(error, 'Не удалось загрузить список листов.'), 'error');
    });
}

async function renderSample(ctx, version, sheetName, startRow, host) {
  clear(host);
  if (!sheetName) {
    host.appendChild(el('div', { class: 'state', text: 'Сначала выберите лист.' }));
    return;
  }
  host.appendChild(el('div', { class: 'state is-loading', text: 'Загрузка образца' }));
  let rows;
  try {
    rows = await api(
      `/api/v1/imports/versions/${version.id}/sample`
      + `?sheet_name=${encodeURIComponent(sheetName)}&start_row=${startRow || 1}&limit=20`
    );
  } catch (error) {
    clear(host);
    host.appendChild(el('div', { class: 'state', text: errorText(error, 'Ошибка') }));
    return;
  }
  clear(host);
  if (!rows.length) {
    host.appendChild(el('div', { class: 'state', text: 'Строк не найдено.' }));
    return;
  }
  const columnCount = Math.max(...rows.map((row) => row.cells.length));
  const table = el('table', { class: 'grid' });
  const headRow = el('tr');
  headRow.appendChild(el('th', { text: '№ строки' }));
  for (let index = 1; index <= columnCount; index += 1) {
    headRow.appendChild(el('th', { text: `Кол. ${index}` }));
  }
  table.appendChild(el('thead', {}, headRow));
  const tbody = el('tbody');
  for (const row of rows) {
    const tr = el('tr');
    tr.appendChild(el('td', { text: String(row.excel_row_number) }));
    for (let index = 0; index < columnCount; index += 1) {
      tr.appendChild(el('td', { text: row.cells[index] ?? '' }));
    }
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  host.appendChild(table);
}

async function startPreview(ctx, doc, version, mappingId, idempotencyKey, onBack, onError) {
  if (!mappingId) {
    onError('Выберите или создайте сопоставление.');
    return false;
  }
  try {
    const job = await createImportPreview(version.id, mappingId, idempotencyKey);
    openJob(
      ctx, doc, version, job.id, idempotencyKey, () => openVersion(ctx, doc, version, onBack)
    );
    return true;
  } catch (error) {
    onError(errorText(error, 'Не удалось построить предпросмотр.'));
    return false;
  }
}

async function openJob(ctx, doc, version, jobId, idempotencyKey, onBack) {
  clear(ctx.panelHost);
  clear(ctx.mainHost);
  ctx.mainHost.appendChild(backRow('Сопоставление', onBack));
  const host = el('div');
  ctx.mainHost.appendChild(host);
  await renderJob(ctx, doc, jobId, idempotencyKey, host, onBack);
}

const IMPORT_REVIEW_PAGE_SIZE = 200;

export async function loadCompleteJob(jobId) {
  const first = await api(
    `/api/v1/imports/jobs/${jobId}?limit=${IMPORT_REVIEW_PAGE_SIZE}`
      + '&offset=0&removed_offset=0'
  );
  const rows = [...first.rows];
  const removedRows = [...(first.removed_rows || [])];
  let rowOffset = rows.length;
  let removedOffset = removedRows.length;
  let rowsHaveMore = first.rows_has_more;
  let removedHaveMore = first.removed_has_more;
  while (rowsHaveMore) {
    const page = await api(
      `/api/v1/imports/jobs/${jobId}?limit=${IMPORT_REVIEW_PAGE_SIZE}`
        + `&offset=${rowOffset}&removed_offset=0`
    );
    rows.push(...page.rows);
    rowOffset += page.rows.length;
    rowsHaveMore = page.rows_has_more;
  }
  while (removedHaveMore) {
    const page = await api(
      `/api/v1/imports/jobs/${jobId}?limit=${IMPORT_REVIEW_PAGE_SIZE}`
        + `&offset=0&removed_offset=${removedOffset}`
    );
    removedRows.push(...page.removed_rows);
    removedOffset += page.removed_rows.length;
    removedHaveMore = page.removed_has_more;
  }
  return { ...first, rows, removed_rows: removedRows };
}

async function renderJob(ctx, doc, jobId, idempotencyKey, host, onBack) {
  clear(host);
  host.appendChild(el('div', { class: 'state is-loading', text: 'Загрузка результата' }));
  let job;
  try {
    job = await loadCompleteJob(jobId);
  } catch (error) {
    clear(host);
    host.appendChild(el('div', { class: 'state', text: errorText(error, 'Ошибка') }));
    return;
  }
  clear(host);
  const statusLabel = JOB_STATUS_LABEL[job.status] || 'Неизвестный статус';
  host.appendChild(el('h2', { text: `Задание импорта — ${statusLabel}` }));

  const counters = el('div', { class: 'muted' });
  counters.appendChild(document.createTextNode(
    `Всего: ${job.total_rows} · Обработано: ${job.processed_rows} · `
    + `Импортировано: ${job.imported_rows} · Ошибок: ${job.error_rows} · `
    + `Исключено: ${job.excluded_rows} · Дубликатов: ${job.duplicates} · `
    + `Валидных: ${job.valid_rows} · Удалённых позиций: ${job.removed_count}`
  ));
  host.appendChild(counters);

  if (job.status === 'COMPLETED') {
    host.appendChild(el('div', { class: 'state', text: 'Импорт подтверждён и завершён.' }));
    if (ctx.canFinance) {
      const downloads = el('div', { class: 'toolbar' });
      downloads.appendChild(el('a', {
        href: `/api/v1/imports/jobs/${jobId}/errors.xlsx`, class: 'btn btn-ghost',
        text: 'Скачать протокол ошибок',
      }));
      downloads.appendChild(el('a', {
        href: `/api/v1/imports/versions/${job.version_id}/original.xlsx`, class: 'btn btn-ghost',
        text: 'Скачать исходный файл',
      }));
      host.appendChild(downloads);
    }
    return;
  }

  const excludedSet = new Set(
    job.rows.filter((row) => row.excluded).map((row) => row.excel_row_number)
  );
  const manualMatches = new Map(
    job.rows
      .filter((row) => row.match_method === 'MANUAL' && row.previous_source_row_id)
      .map((row) => [row.excel_row_number, row.previous_source_row_id])
  );
  const newRowsSet = new Set(
    job.rows
      .filter((row) => row.match_method === 'MANUAL' && !row.previous_source_row_id)
      .map((row) => row.excel_row_number)
  );

  const table = el('table', { class: 'grid' });
  const headRow = el('tr');
  for (const label of [
    '№', 'Наименование', 'Ед.', 'Кол-во', 'Статус', 'Ошибки', 'Искл.', 'Сопоставить с ID', 'Новая',
  ]) {
    headRow.appendChild(el('th', { text: label }));
  }
  table.appendChild(el('thead', {}, headRow));
  const tbody = el('tbody');
  table.appendChild(tbody);
  host.appendChild(table);
  const rowPager = el('div', { class: 'toolbar' });
  host.appendChild(rowPager);
  let rowPage = 0;

  function renderRowsPage() {
    clear(tbody);
    clear(rowPager);
    const start = rowPage * IMPORT_REVIEW_PAGE_SIZE;
    const pageRows = reviewPage(job.rows, rowPage, IMPORT_REVIEW_PAGE_SIZE);
    for (const row of pageRows) {
      const tr = el('tr');
      tr.appendChild(el('td', { text: String(row.excel_row_number) }));
      tr.appendChild(el('td', { text: row.values.name || '—' }));
      tr.appendChild(el('td', { text: row.values.raw_unit || '—' }));
      tr.appendChild(el('td', { text: row.values.planned_quantity || '—' }));
      tr.appendChild(el('td', { text: CHANGE_TYPE_LABEL[row.change_type] || 'Неизвестное изменение' }));
      tr.appendChild(el('td', {
        text: row.errors.map((issue) => localizeServiceText(issue.message, 422)).join('; ') || '—',
      }));
      const excludeCell = el('td');
      const excludeBox = el('input', { type: 'checkbox' });
      excludeBox.checked = excludedSet.has(row.excel_row_number);
      excludeBox.addEventListener('change', () => {
        if (excludeBox.checked) excludedSet.add(row.excel_row_number);
        else excludedSet.delete(row.excel_row_number);
      });
      excludeCell.appendChild(excludeBox);
      tr.appendChild(excludeCell);
      const matchCell = el('td');
      const matchInput = el('input', { type: 'text', size: '10' });
      matchInput.value = manualMatches.get(row.excel_row_number) || '';
      matchInput.addEventListener('change', () => {
        if (matchInput.value) manualMatches.set(row.excel_row_number, matchInput.value);
        else manualMatches.delete(row.excel_row_number);
      });
      matchCell.appendChild(matchInput);
      tr.appendChild(matchCell);
      const newCell = el('td');
      const newBox = el('input', { type: 'checkbox' });
      newBox.checked = newRowsSet.has(row.excel_row_number);
      newBox.addEventListener('change', () => {
        if (newBox.checked) newRowsSet.add(row.excel_row_number);
        else newRowsSet.delete(row.excel_row_number);
      });
      newCell.appendChild(newBox);
      tr.appendChild(newCell);
      tbody.appendChild(tr);
    }
    rowPager.appendChild(el('span', {
      class: 'muted',
      text: `Строки ${start + 1}–${start + pageRows.length} из ${job.rows.length}`,
    }));
    if (rowPage > 0) {
      rowPager.appendChild(ghostButton('← Предыдущие', () => {
        rowPage -= 1;
        renderRowsPage();
      }));
    }
    if (start + pageRows.length < job.rows.length) {
      rowPager.appendChild(ghostButton('Следующие →', () => {
        rowPage += 1;
        renderRowsPage();
      }));
    }
  }
  renderRowsPage();

  const err = el('div', { class: 'field-error' });
  host.appendChild(err);
  const actions = el('div', { class: 'toolbar' });
  const reviewButton = ghostButton('Сохранить проверку', async () => {
    err.textContent = '';
    reviewButton.disabled = true;
    try {
      await saveImportReview(jobId, job, {
        excluded_rows: [...excludedSet],
        manual_matches: Object.fromEntries(manualMatches),
        new_rows: [...newRowsSet],
      });
      flash('Проверка сохранена.', 'ok');
      renderJob(ctx, doc, jobId, idempotencyKey, host, onBack);
    } catch (error) {
      err.textContent = errorText(error, 'Не удалось сохранить проверку.');
      reviewButton.disabled = false;
    }
  });
  actions.appendChild(reviewButton);
  const confirmButton = primaryButton('Подтвердить импорт', async () => {
    err.textContent = '';
    confirmButton.disabled = true;
    try {
      await confirmImport(jobId, job, idempotencyKey);
      flash('Импорт подтверждён.', 'ok');
      renderJob(ctx, doc, jobId, idempotencyKey, host, onBack);
    } catch (error) {
      err.textContent = errorText(error, 'Не удалось подтвердить импорт.');
      confirmButton.disabled = false;
    }
  });
  actions.appendChild(confirmButton);
  host.appendChild(actions);

  if (job.removed_rows && job.removed_rows.length) {
    host.appendChild(el('h3', { text: 'Позиции, отсутствующие в новой версии' }));
    const removedTable = el('table', { class: 'grid' });
    const removedHead = el('tr');
    for (const label of ['№', 'Наименование', 'Ед.', 'Кол-во']) {
      removedHead.appendChild(el('th', { text: label }));
    }
    removedTable.appendChild(el('thead', {}, removedHead));
    const removedBody = el('tbody');
    removedTable.appendChild(removedBody);
    host.appendChild(removedTable);
    const removedPager = el('div', { class: 'toolbar' });
    host.appendChild(removedPager);
    let removedPage = 0;
    function renderRemovedPage() {
      clear(removedBody);
      clear(removedPager);
      const start = removedPage * IMPORT_REVIEW_PAGE_SIZE;
      const pageRows = reviewPage(job.removed_rows, removedPage, IMPORT_REVIEW_PAGE_SIZE);
      for (const row of pageRows) {
        const tr = el('tr', { class: 'is-archived' });
        tr.appendChild(el('td', { text: String(row.excel_row_number) }));
        tr.appendChild(el('td', { text: row.values.name || '—' }));
        tr.appendChild(el('td', { text: row.values.raw_unit || '—' }));
        tr.appendChild(el('td', { text: row.values.planned_quantity || '—' }));
        removedBody.appendChild(tr);
      }
      removedPager.appendChild(el('span', {
        class: 'muted',
        text: `Удалённые ${start + 1}–${start + pageRows.length} из ${job.removed_rows.length}`,
      }));
      if (removedPage > 0) {
        removedPager.appendChild(ghostButton('← Предыдущие', () => {
          removedPage -= 1;
          renderRemovedPage();
        }));
      }
      if (start + pageRows.length < job.removed_rows.length) {
        removedPager.appendChild(ghostButton('Следующие →', () => {
          removedPage += 1;
          renderRemovedPage();
        }));
      }
    }
    renderRemovedPage();
  }
}
"""

USERS_JS = """import { api, getIdentity } from './http.js';
import { fetchAllPages } from './paging.js';
import { flash } from './app.js';
import { el, clear, ghostButton, primaryButton } from './catalog_ui.js';

const STATUS_LABEL = { PENDING: 'Ожидает', ACTIVE: 'Активен', BLOCKED: 'Заблокирован' };

export function filterUsers(rows, search, status, orgNames) {
  const needle = search.trim().toLocaleLowerCase('ru-RU');
  return rows.filter((row) => {
    if (status && row.status !== status) return false;
    if (!needle) return true;
    const organization = row.organization_id ? (orgNames.get(row.organization_id) || '') : '';
    return [row.full_name, row.email || '', organization]
      .some((value) => String(value).toLocaleLowerCase('ru-RU').includes(needle));
  });
}

export function userDetailRows(row, orgNames) {
  const organization = row.organization_id
    ? (orgNames.get(row.organization_id) || row.organization_id)
    : '—';
  const lastActive = row.last_activity_at
    ? new Date(row.last_activity_at).toLocaleString('ru-RU')
    : '—';
  return [
    ['ФИО', row.full_name],
    ['Электронная почта', row.email || '—'],
    ['Идентификатор Telegram', row.telegram_id || '—'],
    ['Организация', organization],
    ['Статус', STATUS_LABEL[row.status] || 'Неизвестный статус'],
    ['Последняя активность', lastActive],
  ];
}

async function fetchOrgNames() {
  try {
    const rows = await fetchAllPages('/api/v1/organizations?include_archived=true');
    const map = new Map();
    for (const row of rows) map.set(row.id, `${row.code} — ${row.name}`);
    return map;
  } catch {
    return new Map();
  }
}

export async function mount(view) {
  clear(view);
  let identity;
  try {
    identity = await getIdentity();
  } catch {
    identity = { permissions: [] };
  }
  const canManage = identity.permissions.includes('user.manage');

  const toolbar = el('div', { class: 'toolbar' });
  const searchInput = el('input', { type: 'search', placeholder: 'Поиск' });
  const statusFilter = el('select');
  statusFilter.appendChild(el('option', { value: '', text: 'Все статусы' }));
  for (const [value, label] of Object.entries(STATUS_LABEL)) {
    statusFilter.appendChild(el('option', { value, text: label }));
  }
  toolbar.appendChild(searchInput);
  toolbar.appendChild(statusFilter);
  const createButton = primaryButton('+ Новый пользователь');
  if (canManage) toolbar.appendChild(createButton);
  view.appendChild(toolbar);

  const panelHost = el('div');
  view.appendChild(panelHost);
  view.appendChild(el('div', {
    class: 'muted',
    text: 'Управление ролями временно отключено: сервер пока не предоставляет список текущих '
      + 'назначений, поэтому назначение ролей из интерфейса недоступно до появления '
      + 'безопасного интерфейса чтения данных (см. «Доступ — роли и права»).',
  }));
  const tableHost = el('div');
  view.appendChild(tableHost);

  const orgNames = await fetchOrgNames();
  let allRows = [];

  function openDetail(row) {
    clear(panelHost);
    panelHost.appendChild(el('h2', { text: row.full_name }));
    const table = el('table', { class: 'grid' });
    const tbody = el('tbody');
    for (const [label, value] of userDetailRows(row, orgNames)) {
      const tr = el('tr');
      tr.appendChild(el('td', { text: label }));
      tr.appendChild(el('td', { text: String(value) }));
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    panelHost.appendChild(table);
    panelHost.appendChild(ghostButton('Закрыть', () => clear(panelHost)));
  }

  function renderRows() {
    clear(tableHost);
    const rows = filterUsers(allRows, searchInput.value, statusFilter.value, orgNames);
    if (!rows.length) {
      tableHost.appendChild(el('div', { class: 'state', text: 'Нет пользователей' }));
      return;
    }
    const table = el('table', { class: 'grid' });
    const headRow = el('tr');
    for (const label of ['ФИО', 'Электронная почта', 'Организация', 'Статус', 'Последняя активность']) {
      headRow.appendChild(el('th', { text: label }));
    }
    headRow.appendChild(el('th', { text: 'Действия' }));
    table.appendChild(el('thead', {}, headRow));
    const tbody = el('tbody');
    for (const row of rows) {
      const tr = el('tr', { class: row.status === 'BLOCKED' ? 'is-archived' : '' });
      tr.appendChild(el('td', { text: row.full_name }));
      tr.appendChild(el('td', { text: row.email || '—' }));
      const orgLabel = row.organization_id
        ? (orgNames.get(row.organization_id) || row.organization_id)
        : '—';
      tr.appendChild(el('td', { text: orgLabel }));
      tr.appendChild(el('td', { text: STATUS_LABEL[row.status] || 'Неизвестный статус' }));
      const lastActive = row.last_activity_at
        ? new Date(row.last_activity_at).toLocaleString('ru-RU')
        : '—';
      tr.appendChild(el('td', { text: lastActive }));
      const cell = el('td');
      cell.appendChild(ghostButton('Открыть', () => openDetail(row)));
      if (canManage) {
        cell.appendChild(
          row.status === 'BLOCKED'
            ? el('button', {
                type: 'button', class: 'btn btn-ghost', text: 'Разблокировать',
                onclick: () => setBlocked(row, false),
              })
            : el('button', {
                type: 'button', class: 'btn btn-ghost', text: 'Заблокировать',
                onclick: () => setBlocked(row, true),
              })
        );
      }
      tr.appendChild(cell);
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    tableHost.appendChild(table);
  }

  async function load() {
    clear(tableHost);
    tableHost.appendChild(el('div', { class: 'state is-loading', text: 'Загрузка' }));
    try {
      allRows = await fetchAllPages('/api/v1/admin/users');
    } catch (error) {
      clear(tableHost);
      const message = error.message || 'Не удалось загрузить пользователей';
      tableHost.appendChild(el('div', { class: 'state', text: message }));
      return;
    }
    renderRows();
  }

  searchInput.addEventListener('input', renderRows);
  statusFilter.addEventListener('change', renderRows);

  async function setBlocked(row, blocked) {
    try {
      const action = blocked ? 'block' : 'unblock';
      await api(`/api/v1/admin/users/${row.id}/${action}`, { method: 'POST' });
      flash(blocked ? 'Пользователь заблокирован.' : 'Пользователь разблокирован.', 'ok');
      load();
    } catch (error) {
      flash(error.message || 'Не удалось изменить статус.', 'error');
    }
  }

  function openCreatePanel() {
    clear(panelHost);
    panelHost.appendChild(el('h2', { text: 'Новый пользователь' }));
    const form = el('form');
    const fullName = el('input', { type: 'text', required: 'required' });
    const email = el('input', { type: 'email' });
    const password = el('input', { type: 'password', autocomplete: 'new-password' });
    const telegramId = el('input', { type: 'number' });
    const statusSelect = el('select');
    for (const [value, label] of Object.entries(STATUS_LABEL)) {
      statusSelect.appendChild(el('option', { value, text: label }));
    }
    const orgSelect = el('select');
    orgSelect.appendChild(el('option', { value: '', text: '—' }));
    for (const [id, label] of orgNames.entries()) {
      orgSelect.appendChild(el('option', { value: id, text: label }));
    }

    const rows = [
      ['ФИО *', fullName], ['Электронная почта', email], ['Пароль', password],
      ['Идентификатор Telegram', telegramId], ['Статус', statusSelect], ['Организация', orgSelect],
    ];
    for (const [label, input] of rows) {
      const wrap = el('label', { text: label });
      wrap.appendChild(input);
      form.appendChild(wrap);
    }
    const err = el('div', { class: 'field-error' });
    form.appendChild(err);
    const createBtn = el('button', { type: 'submit', class: 'btn btn-primary', text: 'Создать' });
    form.appendChild(createBtn);
    form.appendChild(ghostButton('Отмена', () => clear(panelHost)));

    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      err.textContent = '';
      const payload = {
        full_name: fullName.value,
        email: email.value || null,
        password: password.value || null,
        telegram_id: telegramId.value ? Number(telegramId.value) : null,
        status: statusSelect.value,
        organization_id: orgSelect.value || null,
      };
      try {
        await api('/api/v1/admin/users', { method: 'POST', json: payload });
        flash('Пользователь создан.', 'ok');
        clear(panelHost);
        load();
      } catch (error) {
        err.textContent = error.message || 'Не удалось создать пользователя.';
      }
    });
    panelHost.appendChild(form);
  }

  createButton.addEventListener('click', openCreatePanel);
  load();
}
"""

REPORTS_JS = """import { api, getIdentity } from './http.js';
import { el, clear } from './catalog_ui.js';

const VIEWS = {
  'plan-fact': 'План–факт', daily: 'По дням', weekly: 'По неделям', systems: 'Системы',
  zones: 'Зоны', contractors: 'Подрядчики', 'responsible-persons': 'Ответственные',
  labor: 'Трудозатраты', delays: 'Задержки', overplan: 'Переплан', corrections: 'Корректировки',
  approvals: 'Согласования', photos: 'Реестр фото',
};
const REPORT_COLUMN_LABEL = {
  work_item_id: 'Производственная позиция', project_id: 'Проект', object_id: 'Объект',
  location_id: 'Локация', section_id: 'Раздел', system_id: 'Система',
  allocation_id: 'Распределение', work_report_id: 'Отчёт о работе',
  correction_id: 'Исправление', contractor_organization_id: 'Подрядчик',
  responsible_user_id: 'Ответственный', crew_size: 'Численность бригады',
  crew_name: 'Бригада', labor_hours: 'Трудозатраты, ч', unit_price: 'Цена за единицу',
  amount: 'Сумма', plan: 'План', confirmed_fact: 'Подтверждённый факт',
  remaining: 'Остаток', completion_pct: 'Выполнение, %',
  pending_quantity: 'Ожидает подтверждения', pace_state: 'Темп работ',
  pace_risk: 'Риск по темпу', overplan: 'Превышение плана',
  planned_start_date: 'Плановое начало', planned_end_date: 'Плановое окончание',
  has_activity: 'Есть движение', activity_anchor: 'Начало наблюдения',
  status: 'Статус', key: 'Группа', date: 'Дата',
  week_start: 'Начало недели', week_end: 'Конец недели',
  work_item_count: 'Число позиций', quantity: 'Количество',
  submitted_at: 'Дата подачи', performed_on: 'Дата выполнения',
  target_type: 'Тип заявки', created_at: 'Создано', captured_at: 'Дата съёмки',
  reference: 'Ссылка', sha256: 'Контрольная сумма',
};
const REPORT_GROUP_LABEL = {
  systems: 'Система', zones: 'Зона', contractors: 'Подрядчик',
  'responsible-persons': 'Ответственный',
};
const REPORT_STATE_LABEL = {
  DRAFT: 'Черновик', ACTIVE: 'Активна', CLOSED: 'Закрыта', CANCELLED: 'Отменена',
  SUBMITTED: 'Подан', UNDER_REVIEW: 'На согласовании', OVERPLAN_REVIEW: 'Проверка переплана',
  APPROVED: 'Согласован', REJECTED: 'Отклонён', REVISION_REQUIRED: 'Требует доработки',
  CORRECTION_PENDING: 'Исправление на согласовании',
  CORRECTION_APPROVED: 'Исправление согласовано',
  CORRECTION_REJECTED: 'Исправление отклонено',
  REVISION_DRAFT: 'Черновик доработки', PARTIALLY_APPROVED: 'Частично согласовано',
  GREEN: 'Низкий риск', YELLOW: 'Средний риск',
  RED: 'Высокий риск', UNAVAILABLE: 'Нет данных',
};
const REPORT_TARGET_LABEL = {
  WORK_REPORT: 'Производственный факт', CORRECTION: 'Исправление',
};
const THRESHOLD_LABEL = {
  no_movement_yellow_days: 'Без движения: предупреждение, дней',
  no_movement_red_days: 'Без движения: высокий риск, дней',
  approval_sla_yellow_business_days: 'Согласование: предупреждение, рабочих дней',
  approval_sla_red_business_days: 'Согласование: высокий риск, рабочих дней',
  pace_gap_yellow_pp: 'Отставание по темпу: предупреждение, п.п.',
  pace_gap_red_pp: 'Отставание по темпу: высокий риск, п.п.',
  delay_yellow_days: 'Просрочка: предупреждение, дней',
  delay_red_days: 'Просрочка: высокий риск, дней',
};
export function reportColumnLabel(key, view) {
  return key === 'key' ? REPORT_GROUP_LABEL[view] || 'Группа'
    : REPORT_COLUMN_LABEL[key] || 'Дополнительный показатель';
}
const ENTITY_LABEL_FIELDS = new Set([
  'work_item_id', 'project_id', 'object_id', 'location_id', 'section_id', 'system_id',
  'contractor_organization_id',
]);
export function reportValue(key, item, labels = {}) {
  if (item === null || item === undefined) return '—';
  if (typeof item === 'boolean') return item ? 'Да' : 'Нет';
  if (key === 'target_type') return REPORT_TARGET_LABEL[item] || 'Неизвестный тип заявки';
  if (['status', 'pace_state', 'pace_risk'].includes(key)) {
    return REPORT_STATE_LABEL[item] || 'Неизвестное значение';
  }
  if (ENTITY_LABEL_FIELDS.has(key)) {
    const resolved = labels[key] && labels[key][item];
    if (resolved) return resolved;
  }
  return String(item);
}
const PAGE_SIZE = 200;
const PAGED_VIEWS = new Set(['plan-fact', 'labor', 'corrections', 'approvals', 'photos']);
const KPI = [
  ['plan', 'План'], ['confirmed_fact', 'Подтверждённый факт'], ['completion_pct', 'Выполнение, %'],
  ['remaining_quantity', 'Остаток'], ['submitted_pending_quantity', 'Ожидает подтверждения'],
  ['completed_positions', 'Завершено'], ['active_positions', 'Активно'],
  ['without_movement_positions', 'Без движения'], ['overplan_positions', 'Переплан'],
  ['pending_approvals', 'Ожидает согласования'], ['overdue_approvals', 'Просрочено'], ['corrections', 'Корректировки'],
];
function query(form) { const q = new URLSearchParams(); for (const input of form.querySelectorAll('[name]')) if (input.value) q.set(input.name, input.value); return q; }
function value(v) { return v === null || v === undefined ? '—' : String(v); }
async function table(rows, identity, active, labels = {}) {
  if (!rows.length) return el('div', { class: 'state', text: 'Нет данных' });
  const keys = Object.keys(rows[0]).filter((key) => {
    if (key.includes('contractor')) return identity.permissions.includes('contractor_data.view');
    if (key.includes('labor') || key === 'crew_size' || key === 'crew_name') return identity.permissions.includes('labor.view');
    if (key === 'unit_price' || key === 'amount') return identity.permissions.includes('finance.view');
    return true;
  });
  const t = el('table', { class: 'grid' }); const head = el('tr');
  keys.forEach((key) => head.appendChild(el('th', { text: reportColumnLabel(key, active) })));
  t.appendChild(el('thead', {}, head));
  const body = el('tbody');
  rows.forEach((row) => {
    const tr = el('tr');
    keys.forEach((key) => tr.appendChild(el('td', { text: reportValue(key, row[key], labels) })));
    body.appendChild(tr);
  });
  t.appendChild(body); return t;
}
function filterForm() {
  const form = el('form', { class: 'report-filters' });
  [['project_id', 'Проект'], ['object_id', 'Объект'], ['location_id', 'Локация'], ['section_id', 'Раздел'], ['system_id', 'Система'], ['contractor_id', 'Подрядчик'], ['responsible_user_id', 'Ответственный'], ['work_item_id', 'Производственная позиция'], ['period_start', 'Период с'], ['period_end', 'Период по']].forEach(([name, label]) => { const wrap = el('label', { text: label }); wrap.appendChild(el('input', { name, type: name.startsWith('period_') ? 'date' : 'text' })); form.appendChild(wrap); });
  return form;
}
export async function mount(view) {
  clear(view); const identity = await getIdentity(); const form = filterForm();
  const actions = el('div', { class: 'toolbar' }); const apply = el('button', { type: 'submit', class: 'btn btn-primary', text: 'Применить фильтры' }); actions.appendChild(apply);
  const exportButton = el('button', { type: 'button', class: 'btn btn-primary', text: 'Скачать XLSX' });
  if (identity.permissions.includes('report.export')) actions.appendChild(exportButton); form.appendChild(actions); view.appendChild(form);
  if (identity.permissions.includes('report.threshold.manage')) {
    const thresholdButton = el('button', { type: 'button', class: 'btn', text: 'Пороговые значения' });
    actions.appendChild(thresholdButton);
    thresholdButton.addEventListener('click', async () => {
      try {
        const queryString = query(form).toString();
        const current = await api(`/api/v1/reports/thresholds?${queryString}`);
        const panel = el('div', { class: 'kpi' });
        const fields = ['no_movement_yellow_days', 'no_movement_red_days', 'approval_sla_yellow_business_days', 'approval_sla_red_business_days', 'pace_gap_yellow_pp', 'pace_gap_red_pp', 'delay_yellow_days', 'delay_red_days'];
        const inputs = {};
        fields.forEach((name) => { const label = el('label', { text: THRESHOLD_LABEL[name] }); const input = el('input', { name, type: 'number', value: current[name] }); inputs[name] = input; label.appendChild(input); panel.appendChild(label); });
        const save = el('button', { type: 'button', class: 'btn btn-primary', text: 'Сохранить пороги' }); panel.appendChild(save); host.before(panel);
        save.addEventListener('click', async () => { const payload = { lock_version: current.lock_version }; fields.forEach((name) => { payload[name] = Number(inputs[name].value); }); await api(`/api/v1/reports/thresholds?${queryString}`, { method: 'PUT', json: payload }); panel.remove(); });
      } catch (error) { host.replaceChildren(el('div', { class: 'state', text: error.message || 'Не удалось загрузить пороги.' })); }
    });
  }
  const tabs = el('div', { class: 'report-tabs' }); const kpis = el('div', { class: 'kpi-grid' }); const host = el('div'); view.appendChild(tabs); view.appendChild(kpis); view.appendChild(host);
  let active = 'plan-fact'; let offset = 0;
  function pagination(payload, rows) {
    if (!PAGED_VIEWS.has(active)) return null;
    const total = Number(payload.total || 0); const limit = Number(payload.limit || PAGE_SIZE);
    const currentOffset = Number(payload.offset || 0);
    if (total <= limit && currentOffset === 0) return null;
    const end = Math.min(currentOffset + rows.length, total);
    const controls = el('div', { class: 'toolbar report-pagination' });
    controls.appendChild(el('span', { class: 'muted', text: total ? `Показано ${currentOffset + 1}–${end} из ${total}` : 'Нет данных' }));
    const previous = el('button', { type: 'button', class: 'btn', text: 'Предыдущая', disabled: currentOffset === 0 });
    previous.addEventListener('click', () => { offset = Math.max(0, currentOffset - limit); load(); });
    const next = el('button', { type: 'button', class: 'btn', text: 'Следующая', disabled: currentOffset + rows.length >= total });
    next.addEventListener('click', () => { offset = currentOffset + limit; load(); });
    controls.appendChild(previous); controls.appendChild(next); return controls;
  }
  for (const [key, label] of Object.entries(VIEWS)) { const button = el('button', { type: 'button', class: 'btn', text: label }); button.addEventListener('click', () => { active = key; offset = 0; load(); }); tabs.appendChild(button); }
  async function load() {
    host.replaceChildren(el('div', { class: 'state is-loading', text: 'Загрузка' }));
    for (const button of tabs.children) button.classList.toggle('is-active', button.textContent === VIEWS[active]);
    try {
      const qs = query(form); qs.set('limit', '200'); qs.set('offset', '0');
      if (PAGED_VIEWS.has(active)) qs.set('offset', String(offset));
      if (active === 'plan-fact') { const dash = await api(`/api/v1/reports/dashboard?${qs}`); kpis.replaceChildren(...KPI.map(([key, label]) => el('div', { class: 'kpi' }, [el('span', { class: 'muted', text: label }), el('strong', { text: value(dash.summary[key]) })]))); }
      const payload = await api(`/api/v1/reports/${active}?${qs}`); const rows = payload.rows || [];
      host.replaceChildren(await table(rows, identity, active, payload.labels || {})); const controls = pagination(payload, rows);
      if (controls) host.appendChild(controls);
    } catch (error) { host.replaceChildren(el('div', { class: 'state', text: error.message || 'Не удалось загрузить отчёт.' })); }
  }
  form.addEventListener('submit', (event) => { event.preventDefault(); offset = 0; load(); });
  exportButton.addEventListener('click', () => window.location.assign(`/api/v1/reports/export.xlsx?${query(form)}`)); await load();
}
"""

ASSETS: dict[str, tuple[str, str]] = {
    "access-request.js": (REQUEST_JS, "application/javascript"),
    "activate-account.js": (ACTIVATE_JS, "application/javascript"),
    "access-admin.js": (ADMIN_JS, "application/javascript"),
    "app.css": (APP_CSS + MATERIALS_CSS, "text/css"),
    "http.js": (HTTP_JS, "application/javascript"),
    "paging.js": (PAGING_JS, "application/javascript"),
    "login.js": (LOGIN_JS, "application/javascript"),
    "app.js": (APP_JS, "application/javascript"),
    "dashboard.js": (DASHBOARD_JS, "application/javascript"),
    "catalog_ui.js": (CATALOG_UI_JS, "application/javascript"),
    "locations.js": (LOCATIONS_JS, "application/javascript"),
    "catalogs.js": (CATALOGS_JS, "application/javascript"),
    "users.js": (USERS_JS, "application/javascript"),
    "imports.js": (IMPORTS_JS, "application/javascript"),
    "work-items.js": (WORK_ITEMS_JS, "application/javascript"),
    "reports.js": (REPORTS_JS, "application/javascript"),
    "notifications.js": (NOTIFICATIONS_JS, "application/javascript"),
}


ASSETS["materials.js"] = (MATERIALS_JS, "text/javascript")


def build_asset_router() -> APIRouter:
    router = APIRouter(prefix="/assets", tags=["assets"], include_in_schema=False)

    @router.get("/{name}")
    async def asset(name: str) -> Response:
        entry = ASSETS.get(name)
        if entry is None:
            return Response(status_code=404)
        body, media_type = entry
        return Response(
            body,
            media_type=media_type,
            headers={"Cache-Control": "no-cache"},
        )

    return router
