# DATA_MODEL.md

## 1. Назначение и границы M01

Этот документ фиксирует базовую реляционную модель Telegram Work Bot для milestones
M02–M12. В M01 создаются только схема PostgreSQL, SQLAlchemy-модели, миграции и проверки
целостности. Импорт XLSX, пользовательские сценарии Telegram/Web, согласование, отчеты,
уведомления и backup/restore пока не реализуются.

PostgreSQL является единственным source of truth для структурированных данных. Файлы
(исходные документы, фотографии, отчеты и backup) находятся во внешнем runtime storage;
в БД хранятся только относительные ключи и метаданные.

## 2. Общие правила

- Всего в M01 создается 31 прикладная таблица.
- Основные сущности используют UUIDv4. PostgreSQL создает UUID через
  `gen_random_uuid()`, а SQLAlchemy имеет совместимую application-side генерацию для новых
  ORM-объектов. Telegram ID, Excel row number, коды ВОР и другие внешние идентификаторы не
  являются PK.
- Время хранится как `TIMESTAMP WITH TIME ZONE`; приложению предписано записывать UTC.
  Рабочий день хранится как `DATE`, а IANA timezone проекта — отдельно.
- Объемы: `NUMERIC(20, 6)`, цены: `NUMERIC(20, 4)`, деньги: `NUMERIC(20, 2)`,
  трудозатраты: `NUMERIC(14, 2)`. `float` для этих значений запрещен.
- Изменяемые сущности имеют `created_at`, `updated_at` и, где возможны конкурентные
  команды, `lock_version >= 1`.
- Критические справочники и агрегаты архивируются через `archived_at`; физическое удаление
  не является штатной бизнес-операцией.
- Статусы хранятся как `VARCHAR` с именованными `CHECK`, а не как PostgreSQL ENUM. Это
  позволяет добавлять статусы будущими миграциями без недетерминированного удаления типов.
- Все FK имеют явно заданное `ON DELETE RESTRICT`. ORM delete/delete-orphan cascade не
  используется. Исторические записи нельзя случайно удалить каскадом.
- Имена PK/FK/UQ/CK/IX создаются по единой naming convention SQLAlchemy metadata.

## 3. Каталог таблиц

### Пользователи и доступ (7)

1. `organizations` — организации и подрядчики; уникальный код, тип, реквизиты,
   self-reference `parent_id`, архивирование.
2. `users` — Telegram/Web-пользователи; внешний `telegram_id` уникален, но nullable для
   системных/Web-учетных записей; организация, контакты, статус, активность, архивирование.
3. `roles` — именованные роли. Базовые роли будут заполнены в M02.
4. `permissions` — функциональные permissions. Начальные permissions будут заполнены в M02.
5. `user_roles` — исторические назначения ролей, включая автора, делегирующего,
   интервал действия и отзыв. Одновременно допустимо только одно неотозванное назначение
   пары user/role.
6. `role_permissions` — связь many-to-many роли и permission с атрибуцией выдачи.
7. `user_access_scopes` — область конкретного назначения роли. `scope_type` и
   `num_nonnulls(...)` гарантируют ровно один типизированный target: project, object,
   location, section, system или contractor organization.

### Структура проектов (6)

8. `projects` — проект, организация-владелец, код, timezone, плановые даты, статус.
9. `objects` — строительный объект внутри проекта; `(project_id, code)` уникален.
10. `locations` — adjacency list произвольной глубины. Составной self-FK
    `(parent_id, object_id)` запрещает родителя из другого объекта; trigger запрещает
    непрямые циклы. Корневые и дочерние коды уникальны в пределах объекта и родителя.
11. `sections` — раздел проекта.
12. `systems` — система внутри раздела.
13. `units` — единицы измерения и допустимая точность количества.

Составные FK у производственных сущностей не позволяют соединить объект, location, раздел
или систему из разных проектов/ветвей.

### Исходные документы (5)

14. `source_documents` — логический документ ВОР/сметы, принадлежащий проекту и объекту.
    Файл здесь не хранится.
15. `document_versions` — неизменяемые версии файла: номер, предыдущая версия того же
    документа, относительный storage key, SHA-256, размер, автор и статус. Новая версия не
    обновляет и не удаляет старую.
16. `source_rows` — нормализованная строка конкретной версии с координатами Excel,
    внешним кодом, исходными строковыми значениями, нормализованными справочниками,
    Decimal-планом/ценой/стоимостью и исходным JSON.
17. `import_mappings` — архивируемый шаблон сопоставления колонок проекта.
18. `import_jobs` — исторический запуск preview/валидации/подтверждения с immutable snapshot
    mapping, idempotency key, счетчиками и протоколом ошибок.

Одна завершенная import job на версию защищается частичным unique index. Фактический импорт
будет реализован в M04.

### Производственный реестр (2)

19. `work_items` — производственная позиция в точном контексте project/object/location/
    section/system/unit и, при необходимости, подрядчика. Контекст позиции после появления
    факта не должен переписываться: позиция архивируется, а новая создается отдельно.
20. `work_item_allocations` — ledger распределения планового объема. Обязательная ссылка на
    `work_item`, nullable `source_row_id` (только для ручного плана), Decimal-объем и
    supersession. Одна `source_row` может иметь несколько allocations к разным work items.

Сумма активных allocations не дублируется в `work_items`. Проверка распределенного,
нераспределенного и превышенного объема выполняется SQL-агрегацией. Нормальное правило
`SUM(allocation) <= source_row.plan` проверяется M05 service layer под блокировкой SourceRow и
повторно защищается deferred PostgreSQL constraint trigger на INSERT/UPDATE/DELETE allocation.
Превышение допустимо только как отдельная явно подтвержденная ветка с причиной, комментарием,
actor/time, аудитом и сохраненными абсолютным/процентным отклонениями. Trigger допускает excess
только для allocation, связанного с подтвержденной operation line; прямой SQL bypass отклоняется.

`WorkItem` после создания является независимой производственной сущностью. Новая версия
SourceDocument не изменяет его или allocation автоматически. M05 использует жизненный цикл
`DRAFT → ACTIVE → CLOSED/CANCELLED`; последние два статуса терминальные. `archived_at` остается
единственным временем входа в терминальное состояние и согласуется со статусом CHECK-ограничением.
Источник цены/суммы в WorkItemAllocation — неизменяемый снимок договора/ВОР, а не фактическая
производственная себестоимость.

### Реализованное расширение M05

Ревизия `0005_m05_work_items` добавляет четыре таблицы, не заменяя
WorkItem/WorkItemAllocation:

- `work_item_creation_operations` — persisted preview/confirmation, Project/Object/version,
    actor, opaque token, fingerprint, idempotency key, lock/status and confirmation metadata.
- `work_item_creation_lines` — server line token, стабильный line order/split ordinal и
    server-derived intent fingerprint, nullable SourceRow только для MANUAL,
    целевой контекст, quantity/source-finance/variance snapshot, причина превышения и уникальные
    ссылки на созданные WorkItem/WorkItemAllocation.
- `work_item_reconciliation_operations` — idempotent preview/confirmation решения между
    старой и новой версиями с Project/Object, actor/time/reason и audit attribution.
- `work_item_reconciliation_lines` — реляционные ссылки на old/new SourceRow, affected WorkItem,
    old/new allocations и явное решение. Allocation не перепривязывается: старый supersede,
    новый создается, а факт остается на старом.

Эти таблицы входят в текущие 36 application tables. Для обычной целостности цепочки используются
composite keys/FKs Project/Object/
SourceDocument/DocumentVersion/SourceRow/WorkItemAllocation/WorkItem; deferred triggers остаются
только для aggregate и decision-specific межстрочных правил. Миграция также заменяет WorkItem status CHECK,
согласует terminal status с `archived_at`, добавляет пять permission seed rows и database triggers
для aggregate over-allocation, lifecycle и immutable confirmed provenance. Downgrade отказывается
при наличии непредставимых M05 данных/статусов и ничего не remap/delete. Полный контракт —
ревизию 0005_m05_work_items.

### Фактическое выполнение (5)

21. `work_reports` — факт по конкретной allocation, поэтому историческая цепочка до
    work item и версии ВОР сохраняется. Содержит дату, Decimal-объемы, трудовые показатели,
    подрядчика, автора, idempotency key, контроль превышения и статус.
22. `work_report_photos` — неизменяемая метаинформация фото с относительным storage key;
    Telegram `file_id` не является единственным источником.
23. `work_report_comments` — append-only комментарии факта.
24. `work_report_status_history` — append-only история переходов и действий.
25. `corrections` — отдельная корректировка утвержденного факта с signed deltas/JSON patch,
    причиной и собственным статусом. Исходный `work_report` не меняется.

DB trigger запрещает `UPDATE` и `DELETE`, если прежний статус work report равен `APPROVED`.
Переход в APPROVED разрешен, но дальнейшие изменения выполняются только correction.

### Согласование (2)

26. `approval_routes` — отдельная попытка маршрута для ровно одного target: work report или
    correction. Повторная отправка создает новый `attempt_number`, сохраняя историю.
27. `approval_steps` — упорядоченные шаги маршрута; назначен ровно user или role. Проверки
    защищают порядок, частичное подтверждение и обязательный комментарий для отрицательных/
    частичных решений.

### Уведомления (2)

28. `notifications` — очередь/история сообщений получателю с категорией, каналом,
    состоянием, расписанием, dedupe key и связанным entity reference.
29. `notification_settings` — настройки категории/события/канала пользователя, опционально
    в проекте, с timezone и quiet hours.

### Системные данные (2)

30. `audit_log` — append-only аудит действий с actor, entity UUID, correlation/request ID и
    JSON before/after. Секреты запрещено помещать в payload.
31. `backups` — журнал заданий backup/restore-test с относительным storage key, checksum,
    размером, Alembic revision и retention. Реальные файлы находятся вне OneDrive.

## 4. Главная историческая цепочка

```text
SourceDocument
  -> DocumentVersion (N, старые версии неизменны)
    -> SourceRow (N, координаты Excel уникальны внутри версии)
      -> WorkItemAllocation (N, распределение Decimal-плана)
        -> WorkItem (1, производственный контекст)
        -> WorkReport (N, исторический факт)
          -> Correction (N, отдельные поправки)
          -> ApprovalRoute (N попыток) -> ApprovalStep (N)
```

`WorkReport` ссылается на allocation, а не одновременно на source row и work item. Это
устраняет дублирование provenance. Для ручной позиции создается allocation без source row.

## 5. PK, FK и cardinality

У всех сущностей, кроме чистой связи `role_permissions`, PK — `id UUID`. У
`role_permissions` составной PK `(role_id, permission_id)`. Основные FK/cardinality:

| Parent | Child | Cardinality | FK child |
|---|---|---:|---|
| Organization | User | 1:N | `users.organization_id` |
| User/Role | UserRole | 1:N | `user_roles.user_id`, `role_id` |
| UserRole | UserAccessScope | 1:N | `user_access_scopes.user_role_id` |
| Project | Object | 1:N | `objects.project_id` |
| Object | Location | 1:N | `locations.object_id` |
| Location | Location | 1:N | `locations.parent_id` |
| Project | Section | 1:N | `sections.project_id` |
| Section | System | 1:N | `systems.section_id` |
| SourceDocument | DocumentVersion | 1:N | `document_versions.source_document_id` |
| DocumentVersion | SourceRow | 1:N | `source_rows.document_version_id` |
| SourceRow | WorkItemAllocation | 1:N | `work_item_allocations.source_row_id` |
| WorkItem | WorkItemAllocation | 1:N | `work_item_allocations.work_item_id` |
| WorkItemAllocation | WorkReport | 1:N | `work_reports.allocation_id` |
| WorkReport | Photo/Comment/History/Correction | 1:N | соответствующий `work_report_id` |
| WorkReport/Correction | ApprovalRoute | 1:N attempts | XOR target FK |
| ApprovalRoute | ApprovalStep | 1:N | `approval_steps.route_id` |

Составные FK дополнительно проверяют согласованность project/object/location и
project/section/system, а не только существование каждого UUID отдельно.

## 6. Ограничения и индексы

- Business uniques: Telegram ID; role/permission/unit code; project/object/location/section/
  system codes в их естественном scope; document version number; Excel coordinates;
  storage keys; idempotency keys; route attempt and step order.
- `CHECK`: допустимые статусы/типы, положительные версии/строки/объемы, неотрицательные
  цены/деньги/трудозатраты, корректные интервалы дат, XOR targets/assignees, непустые причины.
- Partial unique indexes: активное назначение роли, текущая версия документа, завершенный
  import, активная allocation, активный approval route, nullable dedupe keys.
- Query indexes: дерево locations; user scopes; document rows; source allocations;
  work items по project, object/location, section/system и contractor; work reports по
  allocation/date и status/date; approval status/created queue; notification queue; audit
  entity/time и actor/time.
- Индекс на один status без дополнительной селективности не создается.

## 7. Delete/cascade и archive policy

Все 31 таблица используют `RESTRICT`/`NO ACTION` на FK. Даже чистые association/history
таблицы не удаляются автоматически. Удаление parent с зависимой историей должно завершаться
ошибкой FK. Штатные сценарии используют archive/revoke/supersede, а не `DELETE`.

Особенно защищены цепочки:

- source document -> version -> row -> allocation -> report;
- report -> photo/comment/status history/correction/approval;
- project/object/location и RBAC attribution;
- audit/backup attribution.

`archived_at` используется у organizations, users, roles, permissions, projects, objects,
locations, sections, systems, units, source_documents, import_mappings и work_items. Для WorkItem
в M05 это timestamp терминального CLOSED/CANCELLED, а не отдельный независимый lifecycle state.
Назначения прав используют `revoked_at`, а allocations — `superseded_at`, чтобы не смешивать
разные виды жизненного цикла.

## 8. Конкурентность и границы будущих services

- `lock_version` предназначен для optimistic locking изменяемых aggregates.
- Внешние команды импорта и факта имеют idempotency keys.
- Распределение объемов, смена статусов, двойное подтверждение и вычисление overplan требуют
  транзакции и row locks в service layer. M05 разрешает over-allocation только по явной
  подтвержденной ветке с сохраненной причиной/вариансом; M01 не реализует эти workflows.
- Ограничения, зависящие от нескольких строк или бизнес-permissions, не имитируются слабым
  `CHECK`, а явно оставлены для соответствующих milestones.
- Финансовая авторизация выполняется backend permissions в M02/M09; типы БД лишь сохраняют
  точность.

## 9. Проверяемость миграций

M01 должна пройти на отдельной чистой PostgreSQL database:

1. `upgrade head`;
2. сверка 31 таблицы, constraints, indexes и triggers;
3. `current`, `heads`, `check`;
4. `downgrade` до M00 baseline;
5. подтверждение удаления объектов M01;
6. повторный `upgrade head` и `check`.

Migration-cycle никогда не выполняется на общей development database или параллельно в
одной базе с pytest workers.

## 10. Реализованное расширение M02–M03

Текущая схема содержит 32 прикладные таблицы: M02 добавил `web_sessions` к 31 таблице M01.
M03 не создает повторные catalog tables. Ревизия `0004_m03_catalog` следует за
`0003_m02_security`; revisions 0001–0003 не изменены.

- `sections`, `systems`, `units` получили `lock_version >= 1`, как остальные изменяемые
  справочники M03; existing rows получают 1.
- У семи сущностей проверяются непустые `code`/`name`; у Unit — непустой symbol.
- Organization получила индекс `parent_id` и CHECK против ссылки на себя.
- Составные FK, uniqueness sibling codes с NULLS NOT DISTINCT и RESTRICT сохранены.
- Location trigger усилен против конкурентного образования циклов; `object_id` нельзя
  изменять. Обновления parent сериализуются через строку объекта, включая защиту старых
  REPEATABLE READ snapshots.
- Location types сохраняют исходные 11 кодов и CUSTOM label, отдельная таблица не создается.
- Новые сервис/API используют версии, archive/restore, актуальные RBAC scopes и append-only
  audit в одной транзакции. Обязательные parent links неизменяемы в API.

Семантика полей, uniqueness, архивирования, ordering и права указаны в
[CATALOG_API.md](CATALOG_API.md), [RBAC.md](RBAC.md), ADR-017–019.
Миграционный gate проверяет clean base → head, M03 → M02 → M03 с сохранением existing Unit,
M03 → M01 → M03, M03 → M00 → M03, один head и отсутствие schema/model diff.

## M04 source import implementation

M04 reuses all five source/import tables without schema changes; Alembic remains
`0004_m03_catalog`. `ImportJob.mapping_snapshot` contains the exact validated mapping command.
`error_summary` contains a preview storage key, its own based-on version ID, removed previous-row IDs and a generic failure code
where applicable. SourceRow.raw_payload contains `original`, `normalized`, `changed_fields`.
Removed rows remain in the historical version; the comparison projects them without tombstone
SourceRows that would collide with real Excel coordinates. Existing unique/FK/check constraints
are retained. See ADR-020 and IMPORT_API.md for workflow, concurrency and unsealed rebase semantics.

## M07 CP2 approval workflow foundation

Revision `0007_m07_approval_workflow` extends the schema to 41 application tables without changing
revisions 0000–0006. It adds:

- versioned `approval_route_templates` and ordered `approval_route_template_steps` by project,
  optional object and route kind;
- immutable template/scope snapshots on `approval_routes`, and required-role, step-kind, claimant
  and canonical comment links on `approval_steps`;
- versioned `REVISION`/`CORRECTION` full effective-value snapshots, predecessor links, submission
  fingerprints and one-active-version enforcement on `corrections`;
- append-only `correction_evidence`, including logical KEEP/REMOVE references to original photos or
  earlier included correction evidence, and immutable metadata for newly added files;
- append-only `approval_events` and `approval_command_results` for audit and exact command/backlog
  replay.

All new FKs use `RESTRICT`. Partial unique indexes enforce one active route per direct target, one
active correction/revision per WorkReport, one active step per route and one active template version
per applicable scope/kind. PostgreSQL guards enforce route/template/target scope consistency,
sequential active-step decisions, terminal immutability, correction predecessor/version rules,
append-only evidence/events/results/comments and the M07 WorkReport transition/result contract while
preserving the M06 submitted-evidence protections. No historical fact evidence is backfilled.
Downgrade to `0006` succeeds for empty M07 state and fails closed when M07-only workflow state exists.

## Материалы (0016–0025)

План, график, физическая приёмка и распределение хранятся отдельно. Партии и их части связывают входной контроль, складские движения, именную передачу, возврат и спор. Оригиналы OCR и версии документальных сведений сохраняются отдельно от физического учёта. Назначение партии и история корректировок сохраняются; последняя ревизия блока материалов — 0025_m13_purpose_export. См. [руководство](guides/Telegram_Work_Bot_User.md).


## Заявки на доступ (0026)

Единый текущий head — `0026_access_requests`. Заявка и одноразовые токены отделены от существующей модели пользователей: до подтверждения и согласования новая учётная запись не создаётся. Роль и проект назначаются администратором, события фиксируются существующим аудитом. См. [сценарий и ограничения](ACCESS_REQUESTS_PILOT.md).
