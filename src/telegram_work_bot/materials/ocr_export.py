"""Private editable XLSX projection. Every source value is literal text."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.worksheet.worksheet import Worksheet

from telegram_work_bot.materials.ocr_contract import MAX_RESULT


def render_xlsx(revision: dict[str, object]) -> bytes:
    book = Workbook(write_only=True)
    metadata = book.create_sheet("Revision")
    fields = book.create_sheet("Fields")
    rows = book.create_sheet("Rows")
    cells = book.create_sheet("Source cells")

    def append(sheet: Worksheet, *values: object) -> None:
        # Force the XLSX type, including for values beginning with "=".
        items = [
            WriteOnlyCell(sheet, value=str(value) if value is not None else "") for value in values
        ]
        for item in items:
            item.data_type = "s"
        sheet.append(items)

    data = revision.get("data")
    if not isinstance(data, dict):
        raise ValueError("Invalid documentary revision")
    append(metadata, "Attribute", "Value")
    for key in (
        "version",
        "kind",
        "actor_id",
        "created_at",
        "document_sha256",
        "operational_review_required",
    ):
        append(metadata, key, revision.get(key))
    for key in ("engine", "engine_version", "parser_version", "warnings", "note"):
        if key in data:
            append(metadata, key, data[key])
    append(fields, "Field", "Value", "Raw", "Source", "State", "Confidence")
    for key, value in data.get("fields", {}).items():
        if isinstance(value, dict):
            for item in value.get("alternatives", [value]):
                append(
                    fields,
                    key,
                    item.get("value"),
                    item.get("original"),
                    item.get("source"),
                    value.get("state"),
                    item.get("confidence"),
                )
        else:
            append(fields, key, value)
    append(rows, "Row", "Field", "Value", "Raw", "Source", "State", "Confidence")
    for index, row in enumerate(data.get("rows", []), 1):
        for key, value in row.get("values", row).items():
            if isinstance(value, dict):
                append(
                    rows,
                    index,
                    key,
                    value.get("value"),
                    value.get("original"),
                    value.get("source"),
                    value.get("state"),
                    value.get("confidence"),
                )
            else:
                append(rows, index, key, value, None, row.get("source_row"), row.get("state"))
    append(cells, "Sheet", "Cell", "Color", "Original")
    for cell in data.get("cells", []):
        source = cell["source"]
        append(cells, source["sheet"], source["cell"], source.get("color"), cell.get("original"))
    stream = BytesIO()
    book.save(stream)
    book.close()
    if stream.tell() > MAX_RESULT:
        raise ValueError("Documentary export exceeds limit")
    return stream.getvalue()
