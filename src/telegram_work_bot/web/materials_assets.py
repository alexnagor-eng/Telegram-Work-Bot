# ruff: noqa: E501, RUF001 — embedded assets or Russian operator wording.
"""Materials operator UI served by the existing same-origin Web Admin."""

MATERIALS_CSS = """
.mat-toolbar, .mat-tabs, .mat-actions {display:flex;flex-wrap:wrap;gap:.55rem;align-items:end;margin:.75rem 0}
.mat-tabs {border-bottom:1px solid #d5dce7;padding-bottom:.6rem}
.mat-tabs button[aria-current="page"] {background:#164a78;color:#fff}
.mat-cards {display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:.75rem}
.mat-card {display:grid;gap:.35rem;text-align:left;background:#fff;border:1px solid #d5dce7;padding:1rem}
.mat-card strong {font-size:1.55rem;color:#164a78}
.mat-table {overflow:auto}
.mat-panel {margin:1rem 0;border:1px solid #d5dce7;background:#fff;padding:1rem}
.mat-panel pre {white-space:pre-wrap;overflow-wrap:anywhere;max-height:24rem;overflow:auto}
.mat-field {display:grid;gap:.25rem;min-width:9rem}
.mat-field textarea {min-width:min(36rem,70vw);min-height:8rem;font-family:monospace}
.mat-subform {border:1px solid #d5dce7;padding:.65rem;margin:.5rem 0;min-width:0}
.mat-subform[hidden],.mat-subform [hidden] {display:none}
.mat-pager {display:flex;gap:.5rem;margin:.75rem 0;align-items:center}
.mat-ocr {display:grid;grid-template-columns:1fr 1fr;gap:1rem}
.mat-ocr-table {overflow:auto}
@media (max-width:760px){.mat-ocr{grid-template-columns:1fr}}
"""

MATERIALS_JS = r"""
import { api, csrfToken, ApiError } from './http.js';

const base = '/api/materials';
const url = base + '/web';
const PAGE = 25;
const tabs = [
  ['dashboard','Сводка'],['deliveries','Календарь'],['supply','Обеспечение'],
  ['receipts','Приёмка'],['inspection','Входной контроль'],['stock','Склад'],['balances','Остатки по локациям'],
  ['custody','Хранение и выдача'],['documents','Документы и OCR'],
  ['evidence','Свидетельства Telegram'],['bindings','Привязки'],['notices','Уведомления']
];
const statusNames = {
  draft:'Черновик', scheduled:'По графику', cancelled:'Отменена', PENDING:'Ожидает',
  PROCESSING:'В обработке', REVIEW_REQUIRED:'Требует сверки', FAILED:'Ошибка',
  COMPLETED:'Подтверждён', CANCELLED:'Отменён', APPROVED:'Принято',
  HOLD:'Карантин', REJECTED:'Отклонено', ON_SITE:'На площадке',
  WITH_CONTRACTOR:'У подрядчика', DELIVERED:'Отправлено', OBSOLETE:'Неактуально',
  confirmed:'Подтверждено', permit:'Разрешение', power_of_attorney:'Доверенность',
  receiving_personnel:'Принимающий', dock:'Док', elevator:'Подъёмник'
};
const columns = {
  id:'Идентификатор',created_at:'Создано',start:'Начало окна',end:'Конец окна',
  purpose:'Назначение партии',status:'Состояние',version:'Версия',ready:'Готовность',restrictions:'Ограничения',
  permit:'Разрешение',authorization:'Доверенность',receiving_user:'Принимающий',
  delivery_user:'Ответственный за доставку',vehicle:'Транспорт',arrived:'Прибытие',
  unloading_started:'Начало разгрузки',unloading_completed:'Конец разгрузки',
  shipment_id:'Поставка',material:'Материал',unit:'Ед.',order_reference:'Заказ',
  supplier:'Поставщик',planned:'План',actual:'Факт',outstanding:'Остаток',
  receipt_id:'Приёмка',missing_documents:'Не хватает документов',
  lot_id:'Партия',storage:'Фактическое место',quantity:'Количество',eligible:'К монтажной выдаче',
  location_id:'Локация',storage_location_id:'Текущее место',intended_location_id:'Место монтажа',
  section_id:'Раздел',system_id:'Система',owner_organization_id:'Владелец',
  contractor_organization_id:'Подрядчик',custody:'Физическое хранение',inspection:'Диспозиция',
  tool:'Инструмент',batch:'Серия',serial:'Серийный номер',kind:'Вид',
  actor_id:'Исполнитель',occurred_at:'Дата решения',profile_id:'Профиль',
  subject_id:'Исходная часть',result_slice_id:'Итоговая часть',related_id:'Связанная запись',
  deadline:'Срок устранения',pending_ack:'Ожидает подтверждения',open_dispute:'Открыт спор',
  error:'Ошибка',format:'Формат',attempts:'Попытки',chat_id:'Чат',thread_id:'Тема',
  message_id:'Сообщение',reply_to:'Ответ на',album:'Альбом',forwarded:'Переслано',
  linked_shipment:'Поставка после сверки',active:'Действует',stage:'Приём',publish:'Публикация',
  event_type:'Событие',sent_at:'Отправлено'
};
const filters = {
  deliveries:[['overdue','Просрочены'],['arrived','Прибыли'],['ready','Проблемы готовности'],
    ['permit','Нет разрешения'],['authorization','Нет доверенности'],['missing_personnel','Нет ответственного']],
  supply:[['outstanding','Есть остаток']],receipts:[['missing','Не хватает документов']],
  stock:[['ON_SITE','На площадке'],['WITH_CONTRACTOR','У подрядчика'],['PENDING','Ожидают контроля'],
    ['HOLD','Карантин'],['REJECTED','Отклонены'],['eligible','Доступны к монтажной выдаче']],
  custody:[['pending_ack','Ожидают подтверждения'],['open_dispute','Споры']],
  documents:['PENDING','PROCESSING','REVIEW_REQUIRED','FAILED','COMPLETED'].map(s=>[s,statusNames[s]])
};
const el = (tag, text, cls) => {
  const node=document.createElement(tag); if (text !== undefined) node.textContent=text;
  if (cls) node.className=cls; return node;
};
const button = (label, run, cls='btn') => {
  const b=el('button',label,cls); b.type='button'; b.addEventListener('click',run); return b;
};
const selection = (label, items, value) => {
  const field=el('label',label,'mat-field'); const input=el('select');
  for (const [k,v] of items) {const option=el('option',v); option.value=k; input.append(option);}
  if(value!==undefined)input.value=value;field.append(input);return {field,input};
};
const field = (label, value='', type='text') => {
  const wrapper=el('label',label,'mat-field');
  const input=el(type==='textarea'?'textarea':'input');
  if(type!=='textarea') input.type=type;
  input.value=value;wrapper.append(input);return {field:wrapper,input};
};
const formNames = {
  purpose:'Назначение партии',purpose_evidence:'Основание классификации',
  kind:'Вид операции', version:'Версия', reason:'Основание', note:'Примечание',
  lines:'Строки', supplier_id:'Поставщик UUID', material_id:'Материал UUID', order_line_id:'Строка заказа UUID',
  shipment_id:'Поставка UUID', shipment_line_id:'Строка поставки UUID', quantity:'Количество',
  recipient_id:'Получатель UUID', source_id:'Исходная часть UUID', destination_id:'Место назначения UUID',
  contractor_id:'Подрядчик UUID', physical_count:'Фактический пересчёт', document_count:'По документу',
  base_quantity:'Базовое количество', source_unit_id:'Единица исходника UUID', allocations:'Распределение',
  batches:'Партии', lot_id:'Партия UUID', profile_id:'Профиль UUID', subject_id:'Проверяемая часть UUID',
  receiving_location_id:'Место приёмки UUID', owner_organization_id:'Владелец UUID', counted_at:'Дата пересчёта',
  handover_reference:'Номер пересчёта', handover_evidence:'Доказательство пересчёта', measurements:'Измерения',
  missing_documents:'Не хватает документов', evidence:'Доказательства', evidence_reference:'Ссылка на доказательство',
  required_checks:'Обязательные проверки', required_documents:'Обязательные документы',
  disposition:'Решение', operator_id:'Ответственный UUID', section_id:'Раздел UUID', system_id:'Система UUID',
  occurred_at:'Дата и время события', arrived_at:'Фактическое прибытие', marked_at:'Время события',
  start:'Начало (с часовым поясом)',end:'Окончание (с часовым поясом)', stamp:'Текущая версия связи',
  damaged:'Повреждение', serial:'Серийный номер', rejected_quantity:'Отклонено', lots:'Партии',
};
const formTerms = {
  schedule:'График',evaluate:'Оценка готовности',logistics:'Ограничения и транспорт',arrived:'Прибытие',
  cancel:'Отмена',unloading_started:'Разгрузка начата',unloading_completed:'Разгрузка завершена',
  decide:'Решение',assign:'Назначение',documents:'Документы',resolve:'Устранение отклонения',
  issue:'Выдача',move:'Перемещение',return:'Возврат',supplier_return:'Возврат поставщику',
  ack:'Подтверждение',dispute:'Спор',propose_correction:'Предложить исправление',
  approve_correction:'Утвердить исправление', present:'Есть', missing:'Отсутствует', unexpected:'Лишняя строка',
};
function structuredForm(root, initial) {
  function resolve(node) {
    if (node.$ref) return root.$defs[node.$ref.split('/').at(-1)];
    return node;
  }
  function model(node, label, initialValue, required=true) {
    node=resolve(node);
    if(node.const!==undefined)return {element:el('p',label+': '+(formTerms[node.const]||node.const)),value:()=>node.const};
    const variants=(node.oneOf||node.anyOf||[]).map(resolve).filter(v=>v.type!=='null');
    if(variants.length && variants.some(v=>v.properties)){
      const pane=el('div',undefined,'mat-subform');
      const choose=selection(label,variants.map((variant,i)=>{
        const id=variant.properties?.kind?.const||variant.title||String(i+1);
        return [String(i),formTerms[id]||id];
      }),String(Math.max(0,variants.findIndex(v=>initialValue?.kind && v.properties?.kind?.const===initialValue.kind))));
      let part;
      const draw=()=>{part=model(variants[Number(choose.input.value)],label,initialValue,true);pane.replaceChildren(choose.field,part.element);};
      choose.input.addEventListener('change',draw);draw();
      return {element:pane,value:()=>part.value()};
    }
    if(variants.length)node=variants.find(v=>v.type==='string')||variants[0];
    if(node.type==='object' || node.properties){
      if(!node.properties)return dictionary(node,label,initialValue);
      const area=el('fieldset',undefined,'mat-subform');
      area.append(el('legend',label));
      const selected=field('Заполнить раздел','','checkbox');
      selected.input.checked=required||initialValue!==undefined;
      const fields=el('div',undefined,'mat-toolbar');
      const entries=Object.entries(node.properties).map(([key,child])=>[
        key,model(child,formNames[key]||key,initialValue?.[key],(node.required||[]).includes(key))
      ]);
      for(const [,entry] of entries) fields.append(entry.element);
      if(!required){
        area.append(selected.field);
        selected.input.addEventListener('change',()=>{fields.hidden=!selected.input.checked;});
        fields.hidden=!selected.input.checked;
      }
      area.append(fields);
      return {element:area,value:()=>{
        if(!selected.input.checked)return undefined;
        return Object.fromEntries(entries.map(([key,entry])=>[key,entry.value()]).filter(([,v])=>v!==undefined));
      }};
    }
    if(node.type==='array'){
      const area=el('fieldset',undefined,'mat-subform');area.append(el('legend',label));
      const items=el('div');const entries=[];
      const add=(value)=>{
        if(entries.length>=Math.min(node.maxItems||100,100))return;
        const entry=model(node.items,label,value);const row=el('section',undefined,'mat-subform');
        entries.push(entry);
        row.append(entry.element,button('Удалить строку',()=>{entries.splice(entries.indexOf(entry),1);row.remove();}));
        items.append(row);
      };
      area.append(items,button('Добавить: '+label,()=>add()));
      const current=Array.isArray(initialValue)?initialValue:[];
      current.forEach(add);
      for(let i=current.length;i<(node.minItems||0);i++)add();
      return {element:area,value:()=>entries.length||required?entries.map(e=>e.value()):undefined};
    }
    if(node.enum){
      const picks=selection(label,[['','Выберите'],...node.enum.map(k=>[k,formTerms[k]||statusNames[k]||k])],
                            initialValue??node.default??'');
      return {element:picks.field,value:()=>picks.input.value||undefined};
    }
    if(node.type==='boolean'){
      const picks=selection(label,[['','Не указано'],['true','Да'],['false','Нет']],
                            (initialValue??node.default) === undefined?'':String(initialValue??node.default));
      return {element:picks.field,value:()=>picks.input.value===''?undefined:picks.input.value==='true'};
    }
    const input=field(label,String(initialValue??node.default??''),node.type==='integer'?'number':'text');
    if(node.format==='date-time')input.input.placeholder='2026-12-16T23:00:00+03:00';
    return {element:input.field,value:()=>{
      const val=input.input.value.trim();
      return val===''?undefined:node.type==='integer'?Number(val):val;
    }};
  }
  function dictionary(schema,label,prior){
    const area=el('fieldset',undefined,'mat-subform');area.append(el('legend',label));
    const list=el('div');const entries=[];
    const add=(key,value)=>{
      const name=field('Ключ',key||'');
      const item=model(schema.additionalProperties||{type:'string'},'Значение',value);
      const row=el('div',undefined,'mat-toolbar');
      const record={name,item};
      entries.push(record);row.append(name.field,item.element,button('Удалить',()=>{
        entries.splice(entries.indexOf(record),1);row.remove();
      }));list.append(row);
    };
    Object.entries(prior||{}).forEach(([key,value])=>add(key,value));
    area.append(list,button('Добавить: '+label,()=>add()));
    return {element:area,value:()=>Object.fromEntries(entries.filter(x=>x.name.input.value)
      .map(x=>[x.name.input.value,x.item.value()]))};
  }
  return model(root,'Поля операции',initial);
}

function display(value) {
  if (value === true) return 'Да';
  if (value === false) return 'Нет';
  if (value === null || value === undefined || value === '') return '—';
  if (Array.isArray(value)) return value.map(display).join(', ');
  if (typeof value === 'object') return JSON.stringify(value);
  return statusNames[value] || String(value);
}
function download(path, label) {
  const link=el('a',label,'btn');link.href=path;link.target='_blank';link.rel='noopener';return link;
}
function table(rows, open, checked) {
  const frame=el('div',undefined,'mat-table');
  if (!rows.length) {frame.append(el('div','Записей нет.','state'));return frame;}
  const grid=el('table');const head=el('thead');const tr=el('tr');
  const keys=Object.keys(rows[0]);
  if (checked) tr.append(el('th','Выбор')); if(open) tr.append(el('th','Действие'));
  for(const key of keys) tr.append(el('th',columns[key]||key));
  head.append(tr);grid.append(head);
  const body=el('tbody');
  for (const row of rows) {
    const line=el('tr');
    if (checked) {const td=el('td');const input=el('input');input.type='checkbox';
      input.setAttribute('aria-label','Выбрать часть партии');input.checked=checked.has(row.id);
      input.addEventListener('change',()=>input.checked?checked.set(row.id,row):checked.delete(row.id));td.append(input);line.append(td);}
    if (open) {const td=el('td');td.append(button('Открыть',()=>open(row)));line.append(td);}
    for (const key of keys) line.append(el('td',display(row[key])));
    body.append(line);
  }
  grid.append(body);frame.append(grid);return frame;
}

export async function mount(view) {
  let scopes=[], scope=null, section='dashboard', status='', page=0, search='', direction=true, generation=0, detailGeneration=0;
  let calendarStart=new Date().toISOString().slice(0,10), days='7', calendarRange=true, picked=null;
  const checked=new Map();
  const toolbar=el('div',undefined,'mat-toolbar');
  const navigation=el('nav',undefined,'mat-tabs');navigation.setAttribute('aria-label','Материалы');
  const summary=el('div',undefined,'state');summary.setAttribute('aria-live','polite');
  const content=el('div');const detail=el('section',undefined,'mat-panel');detail.hidden=true;
  const ops=el('section',undefined,'mat-panel');ops.hidden=true;
  view.replaceChildren(toolbar,navigation,summary,content,detail,ops);
  function closeDetails(){picked=null;detailGeneration++;detail.hidden=true;ops.hidden=true;}
  function scopeParams(extra={}) {
    const result=new URLSearchParams();
    for(const key of ['project_id','object_id','location_id','section_id','system_id','contractor_id'])
      if(scope?.[key]) result.set(key,scope[key]);
    for(const [k,v] of Object.entries(extra)) if(v!==''&&v!==undefined) result.set(k,String(v));
    return result;
  }
  function message(text,error=false){ summary.textContent=text;summary.className=error?'state is-error':'state'; }
  function query(){return scopeParams({search,status,offset:page*PAGE,limit:PAGE,descending:direction,
    ...(section==='deliveries'&&calendarRange?{start:calendarStart,days}: {})});}
  function selectSection(key,state=''){
    section=key; status=state; calendarRange=!state; search='';page=0;checked.clear();closeDetails();void load();
  }
  function drawNav(){
    navigation.replaceChildren(...tabs.map(([key,label])=>{
      const b=button(label,()=>selectSection(key));if(section===key) b.setAttribute('aria-current','page');return b;
    }));
  }
  function drawToolbar(){
    const org=selection('Область доступа',scopes.map((value,i)=>[String(i),value.label]),
                        scope?String(scopes.indexOf(scope)):'');
    org.input.addEventListener('change',()=>{scope=scopes[Number(org.input.value)];selectSection(section);});
    toolbar.replaceChildren(org.field);
    if(!scope)return;
    toolbar.append(button('Операции',()=>actionPanel()));
    if(section==='dashboard')return;
    if(section==='deliveries'){
      const d=field('Начало периода',calendarStart,'date');const w=selection('Период',[['1','День'],['7','Неделя']],days);
      d.input.addEventListener('change',()=>{calendarStart=d.input.value;calendarRange=true;page=0;void load();});
      w.input.addEventListener('change',()=>{days=w.input.value;calendarRange=true;page=0;void load();});
      toolbar.append(d.field,w.field);
      if(!calendarRange)toolbar.append(button('Применить период',()=>{calendarRange=true;page=0;void load();}));
    }
    const s=field('Поиск',search);
    const scopedReceipts=section==='receipts'&&scope.contractor_id;
    const st=selection('Фильтр',[['','Все'],...(scopedReceipts?[]:filters[section]||[])],status);
    st.input.addEventListener('change',()=>{status=st.input.value;page=0;checked.clear();void load();});
    const apply=()=>{search=s.input.value.trim();page=0;checked.clear();void load();};
    s.input.addEventListener('keydown',e=>{if(e.key==='Enter')apply();});
    toolbar.append(s.field,st.field,button('Найти',apply),
      button(direction?'Сначала новые':'Сначала старые',()=>{direction=!direction;page=0;void load();}),
      download(url+'/registers/'+section+'/xlsx?'+query(),'Скачать XLSX'));
    if(section==='documents')toolbar.append(button('Загрузить документ',()=>uploadPanel()));
    if(section==='inspection')toolbar.append(button('Журнал XLSX / PDF',()=>journalPanel()));
    if(section==='stock')toolbar.append(button('Распределить выбранные',()=>bulkPanel()));
  }
  async function load(){
    const own=++generation;
    drawNav(); drawToolbar(); content.replaceChildren(); closeDetails();
    if(!scope){message('Нет доступных областей Materials.');return;}
    if(section==='receipts'&&scope.contractor_id){
      message('Скачайте XLSX, чтобы посмотреть распределение в выбранной области подрядчика.');
      return;
    }
    message('Загрузка…');
    try{
      if(section==='dashboard'){
        const data=await api(url+'/dashboard?'+scopeParams());
        if(own!==generation)return;
        const cards=el('div',undefined,'mat-cards');
        for(const row of data.cards){const tile=button(row.label,()=>selectSection(row.register,row.status),'mat-card');
          tile.append(el('strong',display(row.count)));cards.append(tile);}
        content.append(cards);
        if(data.units?.length) content.append(el('h2','План и факт по единицам'),table(data.units));
        message('Сводка по выбранной области.');return;
      }
      const data=await api(url+'/registers/'+section+'?'+query());
      if(own!==generation)return;
      content.append(table(data.items,openRow,section==='stock'?checked:null));
      const pager=el('div',undefined,'mat-pager');
      const prev=button('Назад',()=>{page--;void load();});prev.disabled=page===0;
      const next=button('Далее',()=>{page++;void load();});next.disabled=!data.has_more;
      pager.append(prev,el('span','Страница '+String(page+1)),next);content.append(pager);
      message('Записей: '+String(data.total)+' · Часовой пояс: '+data.timezone);
    }catch(error){if(own===generation)message(error.message||'Не удалось загрузить раздел.',true);}
  }

  function detailPaths(row){
    if(section==='deliveries')return [['График и версии',base+'/shipments/'+row.id],
      ['Фактическое исполнение',base+'/shipments/'+row.id+'/receipt-coverage']];
    if(section==='receipts')return [['Пересчёт и доказательства',base+'/receipt-intakes/'+row.id+'/review'],
      ...(row.receipt_id?[['Фактическая приёмка',base+'/receipts/'+row.receipt_id],['Распределение',base+'/receipts/'+row.receipt_id+'/allocations']]:[])];
    if(section==='stock'||section==='custody')return [['История партии',base+'/lots/'+row.lot_id+'/warehouse-history'],
      ['Сверка остатков',base+'/lots/'+row.lot_id+'/warehouse-reconciliation']];
    if(section==='evidence')return [['История связей',url+'/evidence/'+row.id+'/history?'+scopeParams()]];
    return [];
  }
  async function openRow(row){
    const owner=++detailGeneration;
    picked=row;detail.hidden=false;detail.replaceChildren(el('h2','Карточка'),table([row]));
    detail.append(button('Операции по записи',()=>actionPanel(row)));
    for(const [name,path] of detailPaths(row)){
      detail.append(button(name,async()=>{
        const local=el('div','Загрузка…','state');detail.append(local);
        try{
          const body=await api(path);
          if(owner===detailGeneration) local.replaceChildren(el('pre',JSON.stringify(body,null,2)));
        }catch(error){ local.textContent=error.message;}
      }));
    }
    if(section==='documents'){
      const actions=el('div',undefined,'mat-actions');detail.append(actions);
      actions.append(button('Передача оригинала',()=>handoverPanel(row)));
      if(row.version){
        actions.append(button('Сверка OCR',()=>reviewPanel(row)));
        const revisions=await api(base+'/ocr-documents/'+row.id+'/revisions').catch(()=>[]);
        if(owner!==detailGeneration)return;
        for(const rev of revisions) actions.append(
          download(base+'/ocr-documents/'+row.id+'/revisions/'+rev.version+'/xlsx','XLSX v'+rev.version));
        const latest=await api(base+'/ocr-documents/'+row.id+'/revisions/'+row.version).catch(()=>null);
        if(owner!==detailGeneration)return;
        if(latest?.finance_visible){
          actions.append(download(base+'/ocr-documents/'+row.id+'/original','Оригинал'));
          if(['jpg','png','pdf'].includes(row.format))actions.append(download(url+'/documents/'+row.id+'/preview','Предпросмотр'));
        }
      } else {
        actions.append(download(base+'/ocr-documents/'+row.id+'/original','Запросить оригинал'));
      }
    }
  }

  const scoped=()=>base+'/projects/'+scope.project_id+'/objects/'+scope.object_id;
  const post=async(path,payload,key=crypto.randomUUID())=>api(path,{method:'POST',json:payload,headers:{'Idempotency-Key':key}});
  function actionPanel(row=picked){
    ops.hidden=false; ops.replaceChildren(el('h2','Операции'));
    const actions={
      order:['Создать заказ',()=>scoped()+'/orders',{supplier_id:'',reference:'',lines:[{material_id:'',quantity:'1'}]}],
      shipment:['План поставки',()=>scoped()+'/shipments',{lines:[{order_line_id:'',quantity:'1'}]}],
      schedule:['Назначить окно',(id)=>base+'/shipments/'+id+'/events',{kind:'schedule',version:row?.version||1,start:'',end:'',reason:''}],
      logistics:['Ограничения и транспорт',(id)=>base+'/shipments/'+id+'/events',{kind:'logistics',version:row?.version||1,logistics:{}}],
      evaluate:['Проверить готовность',(id)=>base+'/shipments/'+id+'/events',{kind:'evaluate',version:row?.version||1}],
      cancel:['Отменить поставку',(id)=>base+'/shipments/'+id+'/events',{kind:'cancel',version:row?.version||1,reason:''}],
      arrival:['Фактическое прибытие',(id)=>base+'/shipments/'+id+'/events',{kind:'arrived',version:row?.version||1}],
      receive:['Зарезервировать фактический пересчёт',()=>scoped()+'/receipt-intakes',{}],
      revise:['Исправить пересчёт',(id)=>base+'/receipt-intakes/'+id+'/revisions',{version:row?.version||1,draft:{}}],
      receiptApprove:['Независимо согласовать исключение',(id)=>base+'/receipt-intakes/'+id+'/approve',{version:row?.version||1}],
      confirm:['Подтвердить физическую приёмку',(id)=>base+'/receipt-intakes/'+id+'/confirm',{version:row?.version||1}],
      conversion:['Утвердить пересчёт единиц',()=>scoped()+'/conversion-versions',{}],
      inspectionProfile:['Настроить входной контроль',(id)=>scoped()+'/inspection-profiles/'+id,{}],
      inspection:['Решение входного контроля',(id)=>base+'/lots/'+id+'/inspection',{}],
      journal:['Запись журнала',()=>base+'/journal-entries',{}],
      journalReview:['Версия записи журнала',(id)=>base+'/journal-entries/'+id+'/revisions',{}],
      classification:['Установить назначение партии',(id)=>base+'/lots/'+id+'/classification',{}],
      warehouse:['Складская операция',()=>base+'/warehouse/actions',{}],
      ocrDraft:['Ручной черновик по документу',(id)=>base+'/ocr-documents/'+id+'/receipt-draft',{}],
      relink:['Уточнить связь свидетельства',(id)=>url+'/evidence/'+id+'/link?'+scopeParams(),{}],
    };
    const sel=selection('Действие',Object.entries(actions).map(([id,[label]])=>[id,label]));
    const target=field('Идентификатор цели',row?.id||'');
    const data=el('div');const out=el('pre');let form=null;let generation=0;let commandKey=crypto.randomUUID();
    const apply=button('Выполнить',async()=>{
      if(!form)return;
      try{
        apply.disabled=true;
        const result=await post(actions[sel.input.value][1](encodeURIComponent(target.input.value)),form.value(),commandKey);
        out.textContent=JSON.stringify(result,null,2); commandKey=crypto.randomUUID();
      }catch(error){out.textContent=error.message||'Не удалось выполнить операцию.';}finally{apply.disabled=false;}
    });
    data.addEventListener('input',()=>{commandKey=crypto.randomUUID();});
    target.input.addEventListener('input',()=>{commandKey=crypto.randomUUID();});
    const configure=async()=>{
      const own=++generation;const operation=sel.input.value;
      if(['inspection','inspectionProfile','classification'].includes(operation) && row?.lot_id) target.input.value=row.lot_id;
      const initial={...actions[operation][2]};
      if(operation==='relink') Object.assign(initial,{shipment_id:row?.linked_shipment||row?.shipment_id||'',reason:'',stamp:row?.link_stamp||'unlinked'});
      commandKey=crypto.randomUUID();form=null;apply.disabled=true;data.replaceChildren(el('p','Загрузка формы…'));
      try{
        const schema=await api(url+'/forms/'+operation);
        if(own!==generation)return;
        form=structuredForm(schema,initial);
        data.replaceChildren(form.element);apply.disabled=false;
      }catch(error){if(own===generation)data.replaceChildren(el('p',error.message,'state is-error'));}
    };
    sel.input.addEventListener('change',()=>void configure());void configure();
    ops.append(sel.field,target.field,data,apply,out);
  }

  async function handoverPanel(row){
    const owner=++detailGeneration;
    ops.hidden=false; ops.replaceChildren(el('h2','Передача оригинала'),el('p','Загрузка…','state'));
    const path=url+'/documents/'+row.id+'/handovers';
    try{
      const history=await api(path+'?recent=true');
      if(owner!==detailGeneration)return;
      const last=history.at(-1);
      const receiver=field('Получатель UUID',last?.kind==='OFFERED'?last.recipient_id:'');
      const note=field('Основание');
      const out=el('p');
      let key=crypto.randomUUID();
      const save=button(last?.kind==='OFFERED'?'Подтвердить получение':'Зафиксировать передачу',async()=>{
        save.disabled=true;
        try{
          const result=await post(path,{version:last?.version||0,kind:last?.kind==='OFFERED'?'ACKNOWLEDGED':'OFFERED',
            recipient_id:receiver.input.value,note:note.input.value},key);
          out.textContent='Записана версия '+result.version;
        }catch(error){out.textContent=error.message;save.disabled=false;}
      });
      for(const input of [receiver.input,note.input])input.addEventListener('input',()=>{key=crypto.randomUUID();});
      ops.replaceChildren(el('h2','Физическая передача оригинала'),table(history),
        receiver.field,note.field,save,button('Обновить историю',()=>handoverPanel(row)),out);
    }catch(error){if(owner===detailGeneration)ops.replaceChildren(el('p',error.message,'state is-error'));}
  }

  function uploadPanel(){
    ops.hidden=false;ops.replaceChildren(el('h2','Загрузка документа'));
    const file=field('Оригинал PDF, Excel или изображение','','file');
    const out=el('p');out.setAttribute('aria-live','polite');
    let key=crypto.randomUUID();
    file.input.addEventListener('change',()=>{key=crypto.randomUUID();});
    const send=button('Поставить в очередь',async()=>{
      if(!file.input.files?.[0]){out.textContent='Выберите файл.';return;}
      try{
        send.disabled=true;
        if(scope.location_id||scope.section_id||scope.system_id){
          out.textContent='Выберите область объекта или подрядчика для загрузки документа.';return;
        }
        const params=new URLSearchParams();
        if(scope.contractor_id) params.set('contractor_id',scope.contractor_id);
        const result=await api(scoped()+'/ocr-documents?'+params,{method:'POST',body:file.input.files[0],
          headers:{'Idempotency-Key':key}});
        out.textContent='Документ '+result.id+' · '+display(result.status);key=crypto.randomUUID();
      }catch(error){out.textContent=error.message;}finally{send.disabled=false;}
    });
    ops.append(file.field,send,out);
  }

  async function reviewPanel(row){
    const owner=++detailGeneration;
    ops.hidden=false;ops.replaceChildren(el('h2','Ручная сверка OCR'),el('p','Загрузка…','state'));
    try{
      const path=base+'/ocr-documents/'+row.id+'/revisions/';
      const [original,current]=await Promise.all([api(path+'1'),api(path+row.version)]);
      if(owner!==detailGeneration)return;
      ops.replaceChildren(el('h2','Ручная сверка OCR'));
      const compare=el('div',undefined,'mat-ocr');
      for(const [title,revision] of [['Исходное извлечение v1',original],['Текущая версия',current]]){
        const pane=el('div');pane.append(el('h3',title),el('pre',JSON.stringify(revision.data,null,2)));compare.append(pane);
      }
      if(current.finance_visible){
        const preview=['jpg','png','pdf'].includes(row.format)
          ? url+'/documents/'+row.id+'/preview'
          : base+'/ocr-documents/'+row.id+'/original';
        compare.prepend(download(preview,'Открыть оригинал'));
      }
      const source=original.data?.rows||[];
      const override=current.data?.rows||[];
      const fields=current.data?.fields||{};
      const valueOf=(entry)=>entry && typeof entry==='object'?entry.value??'':entry??'';
      const keys=current.finance_visible?['category','number','date','supplier','tax_id','total']:['category'];
      const fieldNames={category:'Категория',number:'Номер',date:'Дата',supplier:'Поставщик',tax_id:'ИНН',total:'Сумма'};
      const inputs=keys.map(k=>[k,field(fieldNames[k],String(valueOf(fields[k])))]);
      const rowInputs=[];const rows=el('div',undefined,'mat-ocr-table');
      function add(item={},index=null){
        const line=el('div',undefined,'mat-toolbar');
        const cols=current.finance_visible?['description','quantity','unit','article','unit_price','vat_rate','vat_amount','line_total']:['quantity','unit'];
        const inputs=cols.map(k=>[k,field(({description:'Материал',unit_price:'Цена',vat_rate:'Ставка НДС',vat_amount:'Сумма НДС',line_total:'Сумма',article:'Артикул'})[k]||columns[k]||k,
          String(item.values?.[k]??item[k]?.value??''))]);
        const mode=selection('Строка',[['present','Присутствует'],['missing','Отсутствует'],['unexpected','Лишняя']],item.state||'present');
        const record={index:item.source_row??index,inputs,mode};
        rowInputs.push(record);
        line.append(mode.field,...inputs.map(([,input])=>input.field));
        rows.append(line);
      }
      if(row.version>1 && override.length) override.forEach(item=>add(item));
      else source.forEach((value,i)=>add(value,i+1));
      const note=field('Основание');
      const out=el('p');
      let key=crypto.randomUUID();
      const save=async(confirm)=>{
        try{
          const payload={version:row.version,note:note.input.value,confirm,fields:Object.fromEntries(inputs.filter(([k,v])=>v.input.value||valueOf(fields[k])!=='').map(([k,v])=>[k,v.input.value||null])),
            rows:rowInputs.map(r=>({source_row:r.index,state:r.mode.input.value,values:Object.fromEntries(r.inputs.filter(([,v])=>v.input.value).map(([k,v])=>[k,v.input.value]))}))};
          const result=await post(base+'/ocr-documents/'+row.id+'/revisions',payload,key);
          out.textContent='Сохранена версия '+result.version;key=crypto.randomUUID();row.version=result.version;
        }catch(error){out.textContent=error.message;}
      };
      ops.append(compare,...inputs.map(([,i])=>i.field),rows,button('Добавить строку',()=>add()),
        note.field,button('Сохранить правки',()=>save(false)),button('Подтвердить документ',()=>save(true)),out);
    }catch(error){if(owner===detailGeneration)ops.replaceChildren(el('p',error.message,'state is-error'));}
  }

  function bulkPanel(){
    ops.hidden=false;
    const items=[...checked].map(([source,row])=>({
      source,key:crypto.randomUUID(),controls:[
        ['quantity',field('Количество',String(row.quantity??''))],
        ['contractor_id',field('Подрядчик UUID, пусто — резерв',row.contractor_organization_id||'')],
        ['destination_id',field('Локация назначения UUID',row.intended_location_id||'')],
        ['section_id',field('Секция UUID',row.section_id||'')],
        ['system_id',field('Система UUID',row.system_id||'')],
      ],
    }));
    const lines=items.map(item=>{
      const line=el('fieldset');line.append(el('legend',item.source));
      for(const [,input] of item.controls){
        line.append(input.field);input.input.addEventListener('input',()=>{item.key=crypto.randomUUID();});
      }
      return line;
    });
    const out=el('pre');
    ops.replaceChildren(el('h2','Распределение частей'),el('p','Введите точное количество для каждой части. Результат сохраняется отдельно для каждой строки.'),
      ...lines,button('Распределить',async()=>{
        try{out.textContent=JSON.stringify(await post(url+'/allocate?'+scopeParams(),{rows:items.map(({source,key,controls})=>({source,key,allocation:Object.fromEntries(controls.map(([name,input])=>[name,input.input.value||null]))}))}),null,2);}
        catch(error){out.textContent=error.message;}
      }),out);
  }

  function journalPanel(){
    ops.hidden=false;
    if(scope.location_id||scope.section_id||scope.system_id||scope.contractor_id){
      ops.replaceChildren(el('p','Журнал формируется по объекту. Для выгрузки выберите область объекта без уточнений.','state is-error'));
      return;
    }
    const profile=selection('Форма',[['SP_543_2024_APPENDIX_G','СП 543.1325800.2024, приложение Г'],
      ['GOST_24297_2013_APPENDIX_A','ГОСТ 24297-2013, приложение А'],['INTERNAL_EXTENDED','Внутренняя расширенная']]);
    const asOf=field('Срез версии, необязательно','','number');
    const out=el('p');
    async function generate(format){
      const params=new URLSearchParams({profile:profile.input.value});
      if(asOf.input.value)params.set('as_of',asOf.input.value);
      try{
        const response=await fetch(scoped()+'/journal-exports/'+format+'?'+params,
          {method:'POST',headers:{'X-CSRF-Token':csrfToken()},credentials:'same-origin'});
        if(!response.ok)throw new ApiError(response.status,'Экспорт недоступен. Проверьте права и параметры.');
        const blob=await response.blob();const address=URL.createObjectURL(blob);
        const link=el('a');link.href=address;link.download='inspection.'+format;link.click();setTimeout(()=>URL.revokeObjectURL(address),3000);
        out.textContent='Сохранён неподписанный экспорт.';
      }catch(error){out.textContent=error.message;}
    }
    ops.replaceChildren(el('h2','Журнал входного контроля'),profile.field,asOf.field,
      button('Скачать XLSX',()=>generate('xlsx')),button('Скачать PDF',()=>generate('pdf')),out);
  }

  try{scopes=await api(url+'/scopes');scope=scopes[0]||null;await load();}
  catch(error){message(error.message,true);}
}
"""
