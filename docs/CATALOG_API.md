# M03 catalog API

The shared `catalog` service owns validation, authorization, row locking, version checks,
archive/restore and audit. The repository owns SQL reads; HTTP routes are adapters.
No Telegram catalog UI, Web Admin UI, imports or production mutations are implemented in M03.

## Routes and authentication

For each resource under `/api/v1`:

- `GET /{resource}` — visible collection;
- `GET /{resource}/{id}` — one visible record;
- `POST /{resource}` — create, HTTP 201;
- `PATCH /{resource}/{id}` — partial metadata update;
- `POST /{resource}/{id}/archive` — archive one record;
- `POST /{resource}/{id}/restore` — reactivate one record.

Resources: `projects`, `objects`, `locations`, `sections`, `systems`, `units`,
`organizations`. There is no physical DELETE endpoint. `GET /api/v1/location-types`
returns the eleven existing stable type codes and Russian labels.

Use the M02 session cookie obtained from `/api/v1/auth/login`. Every mutation requires
`X-CSRF-Token`. All reads are protected, including the type vocabulary. API errors:
401 unauthenticated; 403 insufficient permission/CSRF; 404 absent or inaccessible record;
409 duplicate, stale version, lifecycle or concurrent database conflict; 422 invalid input
or invalid relationship. Responses never include raw database exceptions.

## Fields

Every creation requires `code` (1–64 characters) and `name` (1–255). Strings are stripped;
unknown fields and blank required strings are rejected. Responses contain these fields,
entity-specific fields below, UUID `id`, UTC timestamps `created_at`, `updated_at`, nullable
`archived_at`, and integer `lock_version`.

| Resource | Additional create fields | Fields fixed after creation |
| --- | --- | --- |
| projects | `owner_organization_id`; `timezone` (IANA, default UTC); nullable `start_date`, `end_date`; `status` (DRAFT default, ACTIVE, PAUSED, COMPLETED) | owner_organization_id |
| objects | `project_id`; nullable `address` | project_id |
| locations | `object_id`, `location_type`; nullable `parent_id`, `custom_type`; integer `sort_order` (default 0) | object_id |
| sections | `project_id` | project_id |
| systems | `section_id` | section_id |
| units | `symbol`; `quantity_scale` (integer 0–6, default 3) | none |
| organizations | `kind` (OTHER default); nullable `parent_id`, `legal_name`, `tax_id`, `phone`, `email` | parent_id, kind |

Organization kinds retain the M01 vocabulary: OWNER, GENERAL_CONTRACTOR, CONTRACTOR,
SUBCONTRACTOR, DESIGNER, SUPPLIER, OTHER. No legal/tax validation is implied by storing a
bounded identifier. Location codes: BUILDING, STRUCTURE, SECTION, FLOOR, LEVEL, ROOM, ZONE,
AXES, TECHNICAL_ZONE, OUTDOOR, CUSTOM. CUSTOM requires a nonblank `custom_type`; all other
codes forbid that label. Location types are CHECK-backed vocabulary, not a managed table.

PATCH requires the current `lock_version` and at least one mutable field. Omitted fields
remain unchanged; explicit null clears only a nullable field. Full merged-record validation
checks date intervals, timezone and location type/label combinations. Every successful
mutation increments the version. Archive/restore bodies contain only `lock_version`.

## Queries and hierarchy

Collection parameters:

- `limit` 1–500 (default 100), `offset` >= 0;
- `include_archived` (default false), still restricted by the same access scopes;
- `parent_id`: project owner for projects; project for objects/sections; object for locations;
  section for systems; organization parent for organizations. Not supported for units;
- `roots_only=true`: only for locations, selects `parent_id IS NULL`.

SQL authorization is applied before pagination. Collections use `(code, id)` order;
locations use `(parent_id NULLS FIRST, sort_order, code, id)`. Within each sibling group,
`sort_order`, then code and UUID are deterministic. Location responses are flat records
with parent UUIDs. Fetch successive pages for arbitrary depth/size without recursive JSON
serialization or a fixed nesting limit. No per-row query is needed for collection serialization.

Projects own objects and sections; objects own the location tree; sections own systems.
The logical location → section → system selection hierarchy does not introduce a new
section-to-location FK: M01's project-scoped section model remains authoritative.

## Lifecycle and concurrency

Archive preserves identity, business codes, FK links and historical records. Active children
must be archived first: organization → organizations/projects/users; project → objects/sections;
object → locations; location → child locations; section → systems. No subtree is silently
archived, orphaned, deleted or restored. Restore requires active ownership parents and,
for a location, an active immediate parent. An archived record must be restored before editing.
Archiving a project sets status ARCHIVED; restoring sets DRAFT, with prior state retained in audit.

Codes remain reserved after archive. Global unit/organization codes, organization tax IDs,
project codes per owner, object/section codes per project, system codes per section and location
codes per sibling group are protected by PostgreSQL uniqueness constraints.

Writes lock ownership ancestry root-to-leaf, check current permissions again, lock the record
and compare versions. Writes sharing an owner organization are serialized: these are low-volume
administrative operations. M02 user creation locks the same organization row as archive.
The PostgreSQL location trigger serializes parent changes on the object row and rejects cycles
under both READ COMMITTED and REPEATABLE READ. On a concurrent conflict, reload state before
retrying. Audit and mutation belong to the caller's transaction and roll back together.

Migration 0004 adds checks without rewriting old data. A legacy blank code/name/symbol or an
organization that parents itself will stop upgrade and needs explicit correction of that data.
Downgrade removes only M03 constraints/reference version columns and restores the previous
location trigger; it preserves catalog records. Migration tests use disposable databases only.
