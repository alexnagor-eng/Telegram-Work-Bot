# RBAC and authentication

This document describes the implemented M02 security boundary. It is not a design proposal.

## Authorization model

Every protected operation is evaluated by the shared security service as:

`active user -> active role assignment -> active permission -> matching access scopes`.

A user may have several roles. Permissions from active roles are additive, but each permission
is evaluated only against the scopes of the role that grants it. Scope types are intersected;
multiple targets of the same type are alternatives. A missing narrower dimension permits all
children inside the dimensions that are present. Supported dimensions are `PROJECT`, `OBJECT`,
`LOCATION`, `SECTION`, `SYSTEM`, and `CONTRACTOR`. Location scopes can include descendants.

`SYSTEM_ADMIN` is global only when directly assigned to a user outside a `CONTRACTOR` or
`SUBCONTRACTOR` organization. It cannot be delegated. A contractor/subcontractor user cannot be
assigned `SYSTEM_ADMIN`; if such an assignment exists in legacy or direct-database state, it grants
no global bypass. All other role assignments require at least one explicit scope. Authorization is
centralized in `AccessService`; handlers and routes do not define business permission rules.

## Base roles

| Role | Intended access |
| --- | --- |
| `SYSTEM_ADMIN` | Unrestricted system administration |
| `PROJECT_ADMIN` | Administration and operations inside assigned scopes |
| `PROJECT_MANAGER` | Project delivery, approval, finance, labor, and contractor data |
| `SITE_MANAGER` | Scoped execution, approval, corrections, labor, and contractor data |
| `FOREMAN` | Scoped field reporting and labor/contractor data |
| `CONTRACTOR` | Scoped reporting with a mandatory own-organization ceiling |
| `CONTROLLER` | Scoped verification, corrections, overplan decisions, and export |
| `VIEWER` | Read-only operational data |
| `MANAGEMENT` | Read-only management, finance, labor, contractor, audit, and export data |

Roles and permissions are database rows seeded idempotently by migration
`0003_m02_security`. A role assignment can be revoked but is not physically deleted.

## Permissions

The current granular permission codes are:

- `data.view`;
- `work_report.create`, `work_report.edit_draft`, `work_report.submit`;
- `approval.approve`, `approval.reject`, `overplan.approve`;
- `correction.manage`;
- `vor.import`, `dictionary.manage`;
- `user.manage`, `access.manage`;
- `report.export`;
- `finance.view`, `labor.view`, `contractor_data.view`, `audit.view`.

The mapping lives in `security/constants.py` and is covered against database seed data by a
PostgreSQL integration test. User creation/blocking and global role-permission changes require
a direct `SYSTEM_ADMIN`. Scoped non-system role management also checks the actor's permission
set and target scope. Every permission of the target role must be effective for the actor in
every resulting resource context; permissions from disjoint grants cannot be aggregated to
create a more powerful assignment. A location scope with descendants is checked against every
current descendant before it can be assigned or added.

## M05 approved WorkItem capabilities

M05 revision `0005_m05_work_items` adds five database-backed permission codes:

- `workitem.view` — read production WorkItems and their source linkage in scope;
- `workitem.create` — create immutable imported/manual creation previews;
- `workitem.update` — change approved ACTIVE fields and move a WorkItem to CLOSED/CANCELLED;
- `workitem.confirm` — explicitly activate a validated creation operation, including a justified
  controlled over-allocation;
- `workitem.reconcile` — preview and confirm explicit decisions for newer source versions.

Authorization checks permission codes, never organizational job titles. A role may contain several
capabilities. Creator, editor, confirmer and reconciliation authority can therefore be separated
through role-permission assignment without hard-coded personnel rules. Existing SYSTEM_ADMIN and
PROJECT_ADMIN all-permissions semantics include the five codes; no other operational role receives
them merely from its title. An access administrator assigns the required capabilities to roles.

Every operation applies the existing intersection of Project/Object/location/section/system/
contractor scopes and the contractor organization ceiling. Reconciliation effects require both
`workitem.reconcile` and the effect-specific create/update/confirm permission. Revoked access is
rechecked at confirmation and replay. New `/api/production` reads require `workitem.view`.
Compatibility is explicit: legacy `/api/v1/work-items` accepts scoped `data.view` OR scoped
`workitem.view`; this does not grant finance and remains covered by M02 isolation tests.

`finance.view` stays independent: it controls only protected source price/cost visibility. None of
the WorkItem permissions grants financial visibility, and `finance.view` grants no WorkItem write.
Users without it may operate on non-financial WorkItem data while the backend applies approved source
snapshot calculations without returning protected values through API, preview, errors, audit,
reconciliation, exports, filters, sorting, counts or replay. Generic AuditLog details contain no
user-readable price, cost, financial variance or mismatch values; protected financial snapshots
are projected only after a current `finance.view` check.

## Contractor isolation

Users belonging to an organization of kind `CONTRACTOR` or `SUBCONTRACTOR` have an additional
non-optional organization ceiling. Even a matching project/object/location/section/system
scope cannot expose another contractor's work item. List filtering occurs in SQL; direct item
lookup repeats the permission and context check and returns `404` for an inaccessible ID.

Authorization precedence is mandatory:
`CONTRACTOR/SUBCONTRACTOR ceiling > SYSTEM_ADMIN global bypass`. Role assignment rejects
`SYSTEM_ADMIN` for contractor/subcontractor users. Defense in depth applies the ceiling first even
to a legacy/direct-database `SYSTEM_ADMIN` assignment; access remains limited to permissions and
scopes from effective scoped assignments. Internal `SYSTEM_ADMIN` behavior is unchanged.

This M02 boundary is applied to the existing work-item read API. Later production workflows
must reuse the same service for reports, comments, corrections, and approvals.

## Financial security

Allocation price and amount are serialized only when the active role grant includes
`finance.view` in the requested resource context. Removing fields in the UI is not considered
a security control. Both collection and direct-item API paths enforce backend redaction.

## Web authentication

- passwords use Argon2id and plaintext is never stored;
- login failures return one generic response for unknown, blocked, and invalid users;
- rate limiting uses normalized-login and source-IP counters backed by immutable audit events;
- sessions and CSRF tokens are high-entropy opaque secrets; PostgreSQL stores SHA-256 hashes;
- session cookies are `HttpOnly`, `SameSite=Strict`, path `/`, and configurable `Secure`;
- production refuses to start with an insecure session cookie;
- sessions have absolute expiry and explicit revocation on logout;
- blocking a user revokes every active Web/API session in the same transaction, so unblocking
  never revives an old cookie;
- state-changing authenticated routes require the separate CSRF header;
- blocking/archiving a user invalidates authorization on the next request;
- authentication responses use `Cache-Control: no-store` and security headers.

The browser keeps the CSRF value in `sessionStorage`; it is not written into the cookie or
server logs. Bootstrap of the first administrator is interactive as documented in README.

## Telegram authorization

Telegram ID is a unique external identity attribute, not a primary key. Middleware resolves
each incoming user through the same active user, roles, permissions, and scopes model before a
handler executes. Unknown, blocked, inactive, and archived users receive exactly:

`Доступ к системе не предоставлен. Обратитесь к администратору.`

No production data is returned on denial. `/start` authorization outcomes are audited without
storing the raw denied Telegram ID. Addressed commands such as `/start@BotName` are recognized;
messages without a sender identity are stopped before a handler.

## Delegation

A delegation records the principal, delegate, role, explicit scope, start, end, and revocation
state using temporal `user_roles` and `user_access_scopes` rows. Only an active direct role can
be delegated; `SYSTEM_ADMIN` and already delegated roles cannot be delegated. The delegated
interval cannot outlive the source role, and its scope must be inside the source scope.

Effective access is continuously intersected with the current source assignment. If the
principal loses the source role, the delegation stops granting access. Delegation scopes are
immutable because removing a narrow dimension could accidentally broaden access; revoke and
recreate the delegation instead. Expired and explicitly revoked delegations are ineffective
and generate immutable audit events.

## Audit and historical safety

Login success/failure; user creation/block/unblock; role assignment/revocation; permission and
scope changes; and delegation create/revoke/expire actions create `audit_log` rows. A PostgreSQL
trigger rejects `UPDATE` and `DELETE` on this table for every database user, including normal
application code. Audit payload serialization redacts password, secret, token, authorization,
and cookie keys. Existing M01 history tables and migrations are unchanged.

Scope revocation is rejected when removing the last target in one dimension would broaden an
otherwise active role. Administrators must revoke and recreate that role assignment, preserving
an auditable and fail-closed transition.

## M03 catalog boundary

| Operation | Required access |
| --- | --- |
| Create project | Direct SYSTEM_ADMIN |
| Mutate/ archive/restore organizations or global units | Direct SYSTEM_ADMIN |
| Edit/archive/restore project, object, location, section, system; create their children | dictionary.manage in the actual resource context |
| Move a location between parents of the same object | dictionary.manage for the entire object, with no unresolved narrower scope |
| Read hierarchy | data.view, SQL scope intersection and read-only ancestor projection |
| Read organizations | Direct SYSTEM_ADMIN or own organization with data.view |
| Read units / fixed location type vocabulary | data.view |

A matching object/location/section/system scope may reveal the project and necessary catalog
context for navigation. It does not grant edit rights on that project. Sibling alternatives
are OR; scope dimensions and delegate/source grants remain intersected. A location grant with
`include_descendants` permits child creation below a matching parent; exact-node alternatives
cannot authorize new children. Reparenting requires whole-object access so narrow grants cannot
move scope boundaries. Ownership and organization kind cannot be changed through catalog PATCH.

Contractor/subcontractor users and CONTRACTOR-dimension grants read structural catalog records
only through existing M02-visible work items; they cannot enumerate another contractor's
structure through a broad project grant. There is no organization hierarchy-based access inheritance.
Every catalog mutation requires CSRF, refreshes grants after locking, and records an audited
before/after payload. Foreign references are denied before lifecycle checks and locks.
See [CATALOG_API.md](CATALOG_API.md) for concrete endpoints and archive behavior.

## M04 imports

M04 uses the same principal/grant intersection and contractor ceiling. The complete source
resource requires `vor.import` in its project/object context; project templates require whole-project
access. Upload, arbitrary mapping execution/preview, raw samples, originals and XLSX error reports
also require `finance.view` to prevent remapping a price column into an otherwise visible field.
Existing preview reads omit original payload, row hash, financial values/diagnostics and financial
changed-field names without finance access. Review/confirmation use vor.import and refresh access
after locking. Every write requires CSRF through the API and records transactional audit.

## Materials (0016–0025)

Scoped materials.view gates reading. materials.export is a separate grant for XLSX, together with the relevant registry permissions. Documentary access, upload and review are separate opt-in grants; originals and financial derivatives require the applicable direct finance access. See the [Russian administrator guide](guides/Telegram_Work_Bot_Start.md).
