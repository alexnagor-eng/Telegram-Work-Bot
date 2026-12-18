"""Bounded OCR evidence and human correction inputs."""

from __future__ import annotations

from io import BytesIO
from pathlib import PurePosixPath
from typing import Annotated, Literal
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as ZlibError

from pydantic import Field, field_validator

from telegram_work_bot.materials.planning_schemas import Input
from telegram_work_bot.materials.receipt_schemas import count_text

MAX_BYTES = 24 * 1024**2
MAX_RESULT = 16 * 1024**2
DocumentFormat = Literal["pdf", "xlsx", "xls", "jpg", "png"]
Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
Value = Annotated[str, Field(max_length=4000)]


def document_format(content: bytes) -> DocumentFormat:
    if not 1 <= len(content) <= MAX_BYTES:
        raise ValueError("Invalid size")
    if content.startswith(b"%PDF-"):
        return "pdf"
    if content.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "xls"
    if content.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if not content.startswith(b"PK\x03\x04"):
        raise ValueError("Unsupported document")
    try:
        with ZipFile(BytesIO(content)) as archive:
            members = archive.infolist()
            names = {item.filename for item in members}
            if (
                len(members) > 512
                or len(names) != len(members)
                or sum(item.file_size for item in members) > 64 * 1024**2
                or not {"[Content_Types].xml", "xl/workbook.xml"} <= names
            ):
                raise ValueError("Invalid spreadsheet archive")
            for item in members:
                path = PurePosixPath(item.filename)
                if (
                    path.is_absolute()
                    or ".." in path.parts
                    or "\\" in item.filename
                    or ":" in item.filename
                    or item.flag_bits & 1
                    or item.compress_type not in {ZIP_STORED, ZIP_DEFLATED}
                    or "vbaproject" in item.filename.casefold()
                ):
                    raise ValueError("Unsafe spreadsheet archive")
            metadata = archive.getinfo("[Content_Types].xml")
            if metadata.file_size > 128 * 1024:
                raise ValueError("Spreadsheet metadata exceeds limit")
            types = archive.read(metadata)
            if b"spreadsheetml.sheet.main+xml" not in types or b"macroEnabled" in types:
                raise ValueError("Unsupported spreadsheet type")
    except (BadZipFile, RuntimeError, NotImplementedError, ZlibError) as error:
        raise ValueError("Invalid spreadsheet archive") from error
    return "xlsx"


CATEGORIES = frozenset(
    {
        "upd",
        "ttn",
        "waybill",
        "torg12",
        "invoice",
        "specification",
        "packing_list",
        "passport",
        "certificate",
        "other",
    }
)
UNITS = frozenset({"шт", "м", "м2", "м²", "м3", "м³", "л", "кг", "т", "упак", "компл", "рул"})


def safe_row_values(fields: dict[str, object]) -> dict[str, str]:
    def value(key: str) -> object:
        item = fields.get(key)
        return item.get("value") if isinstance(item, dict) else item

    result = {}
    if isinstance(quantity := value("quantity"), str):
        try:
            result["quantity"] = count_text(quantity)
        except ValueError:
            pass
    if isinstance(unit := value("unit"), str) and unit.casefold() in UNITS:
        result["unit"] = unit.casefold()
    return result


def redacted(payload: dict[str, object]) -> dict[str, object]:
    fields = payload.get("fields")
    category = fields.get("category") if isinstance(fields, dict) else None
    if isinstance(category, dict):
        category = category.get("value")
    if not isinstance(category, str) or category not in CATEGORIES:
        category = None
    rows = []
    items = payload.get("rows")
    if isinstance(items, list):
        for index, row in enumerate(items, 1):
            values = row.get("values", row)
            if isinstance(values, dict):
                projected = safe_row_values(values)
                state = row.get("state")
                if state in ("present", "missing", "unexpected"):
                    rows.append(
                        {"source_row": row.get("source_row"), "values": projected, "state": state}
                    )
                elif projected:
                    rows.append({"source_row": index, "values": projected})
    return {"fields": {"category": category}, "rows": rows, "redacted": True}


class CorrectedLine(Input):
    source_row: int | None = Field(default=None, ge=1, le=5000)
    state: Literal["present", "missing", "unexpected"]
    values: dict[Key, Value | None] = Field(max_length=24)

    @field_validator("values")
    @classmethod
    def validate_counts(cls, fields: dict[str, str | None]) -> dict[str, str | None]:
        if (quantity := fields.get("quantity")) is not None:
            fields["quantity"] = count_text(quantity)
        return fields


class DocumentReview(Input):
    version: int = Field(ge=1)
    confirm: bool = False
    note: Annotated[str, Field(min_length=1, max_length=1000)]
    fields: dict[Key, Value | None] = Field(default_factory=dict, max_length=24)
    rows: list[CorrectedLine] = Field(default_factory=list, max_length=1000)
