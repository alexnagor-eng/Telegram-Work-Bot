"""No third-party scripts; credentials and tokens never enter URLs sent to the server."""

REQUEST_JS = """
const form = document.getElementById('access-form');
const message = document.getElementById('access-message');
form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = form.querySelector('button');
  button.disabled = true;
  try {
    const response = await fetch('/access-request/submit', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify(Object.fromEntries(new FormData(form)))
    });
    if (!response.ok) throw Error(response.status === 429 ? 'Повторите позже.' : 'Проверьте поля.');
    const data = await response.json();
    const link = document.createElement('a');
    link.href = data.telegram_url;
    link.textContent = 'Открыть Telegram и подтвердить заявку';
    message.replaceChildren(link);
    form.hidden = true;
  } catch (error) {
    message.textContent = error.message || 'Нет связи с сервером.';
    button.disabled = false;
  }
});
"""

ACTIVATE_JS = """
const form = document.getElementById('activate-form');
const message = document.getElementById('access-message');
let token = new URLSearchParams(location.hash.slice(1)).get('token');
history.replaceState(null, '', location.pathname);
if (!token) { form.hidden = true; message.textContent = 'Получите новую ссылку: /access_status.'; }
form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const password = form.elements.password.value;
  if (password !== form.elements.repeat.value) { message.textContent = 'Пароли не совпадают.'; return; }
  const button = form.querySelector('button');
  button.disabled = true;
  try {
    const response = await fetch('/activate-account/submit', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({token, password})
    });
    if (!response.ok) throw Error(response.status === 409 ? 'Получите новую ссылку: /access_status.' : 'Проверьте пароль.');
    token = null; form.reset(); form.hidden = true;
    message.textContent = 'Аккаунт активирован. Войдите с согласованным логином и паролем.';
  } catch (error) {
    message.textContent = error.message || 'Нет связи с сервером.';
    button.disabled = false;
  }
});
"""

ADMIN_JS = """
import { api } from './http.js';
const root = document.getElementById('access-list');
function node(tag, text) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  return el;
}
function label(parent, text, control) {
  const el = node('label', text); el.append(control); parent.append(el);
}
function option(select, value, text) {
  const opt = node('option', text); opt.value = value; select.append(opt);
}
async function load() {
  try {
    const data = await api('/api/v1/access-requests');
    root.replaceChildren();
    if (!data.requests.length) { root.append(node('p', 'Нет новых подтверждённых заявок.')); return; }
    for (const row of data.requests) {
      const block = node('section'); block.className = 'card';
      block.append(node('h2', row.full_name));
      block.append(node('p', 'Организация: ' + row.organization));
      block.append(node('p', 'Запрошенный проект: ' + row.project_requested));
      block.append(node('p', 'Цель: ' + row.reason));
      block.append(node('p', 'Подтверждённый Telegram ID: ' + row.telegram_id));
      const form = node('form');
      const email = node('input'); email.type = 'email'; email.required = true; email.value = row.email;
      label(form, 'Проверьте личность и согласуйте логин', email);
      const project = node('select'); project.required = true; option(project, '', 'Выберите проект');
      for (const p of data.projects) option(project, p.id, p.label);
      label(form,'Объект доступа',project);
      const role = node('select'); role.required = true; option(role, '', 'Выберите роль');
      for (const [v,t] of [['VIEWER','Просмотр'],['FOREMAN','Прораб'],['CONTROLLER','Контролёр']]) option(role,v,t);
      label(form,'Роль (только выбранный проект)',role);
      const approve = node('button','Согласовать'); approve.className='btn btn-primary';
      const reject = node('button','Отклонить'); reject.type='button'; reject.className='btn';
      form.append(approve,reject);
      const status = node('p'); block.append(form,status);
      async function decide(action, json) {
        if (!confirm(action === 'approve' ? 'Подтверждаете личность и права этого сотрудника?' : 'Отклонить заявку?')) return;
        approve.disabled = reject.disabled = true;
        try {
          await api('/api/v1/access-requests/' + row.id + '/' + action, {method:'POST', json});
          await load();
        } catch (error) {
          status.textContent = error.message; approve.disabled = reject.disabled = false;
        }
      }
      form.addEventListener('submit', event => { event.preventDefault(); decide('approve', {email:email.value, role:role.value, project_id:project.value}); });
      reject.addEventListener('click', () => decide('reject'));
      root.append(block);
    }
  } catch (error) { root.textContent = error.message || 'Не удалось загрузить заявки.'; }
}
load();
"""
