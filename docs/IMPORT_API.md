# M04 source import

All endpoints use `/api/v1/imports`, the M02 session cookie, and CSRF for POST.
The shared `ImportService` is available to future Web/Bot adapters. No M05 WorkItem
or allocation is created. This milestone provides API workflows, not a new Web UI.

## Access

`vor.import` is required for the whole project/object; a narrower location/section/system
or contractor grant cannot authorize a whole source workbook. Templates are project-level
and require project-wide import permission. The server refreshes grants at mutation boundaries.

Upload, workbook samples/originals, error-workbook download and creation of a parsed preview
also require `finance.view`: an untrusted mapping can map any price cell into a nominally
nonfinancial field. Nonfinance importers may read an existing approved mapping's normalized
preview, review exclusions/matches and confirm; raw cells, row hashes, price/amount values,
financial issue details and financial changed-field names are omitted server-side.
A financial-only change is labelled `RESTRICTED_CHANGE` in that projection.

## API sequence

1. `POST /documents`: `project_id`, `object_id`, `document_code`, `title`, `kind`
   (`VOR`, `ESTIMATE`, `OTHER`). `GET /documents?project_id=...&object_id=...` lists active documents.
2. `POST /documents/{id}/versions?filename=source.xlsx`: raw XLSX request body, not multipart.
   Maximum 20 MiB. Returns version ID, number, SHA-256, status. Identical bytes in the same
   logical document produce 409; the original is never overwritten.
3. `GET /versions/{id}/sheets`; `GET /versions/{id}/sample?sheet_name=VOR&start_row=1&limit=20`.
   Samples include original cell text and row coordinates; sample limit 50.
4. `POST /mappings`: example below. `GET /mappings?project_id=...` reuses templates.
   `POST /mappings/{id}/archive` retires a template without changing job snapshots.
5. `POST /versions/{id}/preview`: `mapping_id`, caller-generated UUID `idempotency_key`.
   Repeating the same command returns its existing job; another request needs a new key.
6. `GET /jobs/{id}?offset=0&limit=100`: counters, normalized rows, validation errors,
   duplicate markers, changed fields and removed rows/IDs. Page limit 500.
7. Optional `POST /jobs/{id}/review`: current `lock_version`, complete `excluded_rows` list,
   complete `manual_matches` object mapping Excel row numbers to previous SourceRow UUIDs,
   and `new_rows` list for explicit confirmation of genuinely new unmatched positions.
   Review replaces these choices; use the returned lock version for the next request.
8. `POST /jobs/{id}/confirm`: current `lock_version`, original `idempotency_key`,
   `confirmed: true`. Invalid/nonexcluded rows and unresolved matches block confirmation.
   Duplicate codes or normalized hashes must be excluded until the active set is unambiguous.
   Returns job status/counters. On persistence failure returns `FAILED` with no partial rows;
   a new preview job can retry. A completed job is idempotently returned on confirmation retry.
9. `GET /jobs/{id}/errors.xlsx` exports the protocol; `GET /versions/{id}/original.xlsx`
   returns immutable original bytes. `GET /documents/{id}/versions` exposes history.
10. `POST /documents/{id}/archive` prevents new mutations while preserving authorized history reads.

Mapping example (column numbers are one-based strict integers):

```json
{
  "project_id": "<project UUID>",
  "name": "VOR standard",
  "document_kind": "VOR",
  "sheet_name": "VOR",
  "header_row": 1,
  "column_mapping": {
    "external_code": 1, "name": 2, "raw_unit": 3,
    "planned_quantity": 4, "unit_price": 5, "amount": 6
  }
}
```

Other optional fields: `characteristic`, `raw_section`, `raw_system`, `raw_location`.
Name, unit and planned quantity mappings and nonempty headers are mandatory. Unresolved unit,
section or system is a row error; no arbitrary Excel string creates a catalog entry. Correct
catalog/source/mapping and create a new preview, or exclude the row. Merged cells are not
silently propagated: missing required values in their continuation rows are explicit errors.

## Version matching and concurrency

Unique external code wins, then exact normalized hash. Ambiguous or unmatched code-less
positions need manual association or explicit `new_rows`. Manual associations are one-to-one
and limited to the based-on version of the same logical document. Historical rows never change.
Removed positions stay in their original version; the new job stores their IDs and projects them
as REMOVED. `changed_fields` preserves every changed field even when the scalar classification
can represent only one. Auxiliary-only differences retain MANUAL_MATCH_REQUIRED; an explicit
MANUAL match acknowledges them and permits confirmation.

Project/object/document locks follow M03 order. Confirmation uses a savepoint for SourceRows,
current-version transition, job counters and audit. Independent PostgreSQL connections verify
that simultaneous confirmation returns one completed import. The existing unique indexes remain
the final protection for current versions, completed jobs, source coordinates and request keys.

If another draft becomes current, confirmation returns 409. `POST /versions/{id}/rebase`
explicitly selects the current base for an **unsealed** version and cancels old preview jobs;
create a new preview with a new idempotency key. Each job retains its own based-on version ID,
so cancelled preview comparisons remain readable after rebase. Original file/metadata is preserved; old and
new bases are audited. Sealed versions cannot rebase.

## Storage and resource limits

Set `IMPORT_STORAGE_ROOT` to an external runtime directory; default
`/var/lib/telegram-work-bot/imports` uses the existing Docker `app_runtime` named volume.
No environment file or local absolute workstation path is committed. Parsing is local, CPU-only;
no AI, network or external spreadsheet service processes uploaded data.

Files use generated UUID keys, mode 0600, fsync and atomic no-replace publication. Database records
are created only after publication. A rolled-back DB operation may leave an unreferenced immutable
file; do not delete by age alone. Any future cleanup must compare keys with DB references and allow
for in-flight transactions. Runtime backup must include PostgreSQL and the file volume together.

Preview candidates are persisted in external JSON files; the process does not keep them between
requests. A request loads a bounded workbook/preview, and response pagination limits output.
Limits: 20 MiB compressed, 100 MiB total expanded, 40 MiB per ZIP member, 2048 members, compression
ratio 1000, 50 sheets, 100000 rows, 256 columns, 2 million cells. XML coordinates, not cached XLSX
sheet dimensions, enforce row/cell bounds. XML numeric text goes directly to Decimal, preserving
precision and original values. Unsupported formulas/errors in mapped cells are diagnosed;
macros, external relationships, embedded objects, DTD/entities and unsafe archive paths are rejected.

Decimal scales: quantities 6, unit price 4, amount 2; overprecision/negative/nonfinite values
are rejected, not silently rounded. Hash input is sorted compact UTF-8 JSON of all mapped normalized
business fields (absent fields null), exact fixed-scale decimal strings and resolved reference IDs.
UUIDs of source rows/jobs, timestamps, sheet coordinates and processing order are excluded.
