# Excel Fact Import v1

`/fact` offers manual Telegram entry, upload, template download and cancellation.
Download a fresh template, fill `Факты`, upload the `.xlsx`, review the summary and choose
`Подтвердить импорт`. Until then no WorkReports exist. `/cancel` or the cancel button stops
import. After a restart, upload the same file again: the DB batch either resumes with a new
confirmation or reports the already completed import without creating duplicates.

## Template and limits

- Sheets: `Факты`, scoped `Справочники`, `Инструкция`.
- Required: object, location, section, system, work registry code, work name, performed date,
  positive quantity. Copy the entire reference tuple from one row of `Справочники`.
- Optional: positive integer headcount, nonnegative labor hours, crew label, comment.
  Contractor is inherited from the work item as in manual entry.
- `Распределение (ID)` uses the existing allocation UUID. Fill it when one reference tuple has
  several allocations. The server checks both its hierarchy and authorization.
- Date: ISO `YYYY-MM-DD` or an Excel date without time. Decimal separator: dot or comma.
- Defaults: 10 MiB (`FACT_IMPORT_MAX_BYTES`), 500 rows (`FACT_IMPORT_MAX_ROWS`), 10,000 eligible
  references (`FACT_IMPORT_MAX_REFERENCES`). Limits are configured through Settings/Compose.
- Template version: defined name `TW_FACT_TEMPLATE_VERSION`, currently `"1"`; missing or
  unsupported versions are rejected. Additional/duplicate/unknown columns are rejected.
- No macros, formulas, external links, embedded files, photos or ZIP upload. Mandatory-photo
  work and possible duplicates require the established manual entry/acknowledgement flow.

## Errors, confirmation and audit

Validation covers the whole workbook and canonical domain constraints. Any error prevents
all report creation. The returned XLSX preserves original fact cell values and row numbers,
adds `Ошибки`, and lists file-wide errors separately. Fix the source workbook or copy corrected
rows into a fresh template; do not upload the error column as part of the template.

Confirmation shows filename, row count, objects, dates, quantities by unit, sum of headcounts
across rows and labor hours. Current authorization, allocation, date, precision, duplicates,
photo requirements and approval configuration are checked again. Any write failure rolls back
all created facts/routes/history; the batch records failure and may be revalidated by upload.

SHA-256 plus author uniquely identifies an upload. Batch locks serialize confirmation and
upload retries. The exact nonce, author, chat, message and expected FSM state bind buttons to
their preview. A callback from an earlier preview cannot confirm a later upload. The source
XLSX, batch metadata and report-row relation are durable in PostgreSQL; audit entries carry
batch/file identity and outcome. Historical report source is UNKNOWN, new sources are
TELEGRAM, WEB or EXCEL. Imported facts follow ordinary submission and overplan approval.

Web import UI, photo/ZIP imports and automated duplicate acknowledgement are outside v1.
