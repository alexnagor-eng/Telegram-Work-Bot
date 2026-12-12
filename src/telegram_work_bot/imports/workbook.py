"""Bounded, non-executing XLSX parsing with deterministic Decimal normalization."""

from __future__ import annotations

import hashlib
import io
import json
import posixpath
import re
import unicodedata
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from openpyxl import Workbook, load_workbook

from telegram_work_bot.imports.schemas import FIELDS, Candidate, Issue, MappingCommand

MAX_BYTES = 20 * 1024 * 1024
MAX_EXPANDED = 100 * 1024 * 1024
MAX_ROWS = 100000
MAX_COLUMNS = 256
MAX_CELLS = 2000000
NUMERIC = {"planned_quantity": 6, "unit_price": 4, "amount": 2}
LIMITS = {
    "external_code": 255,
    "name": 1000,
    "raw_section": 500,
    "raw_system": 500,
    "raw_location": 500,
    "raw_unit": 128,
    "characteristic": 32767,
}


def normalize(value: object) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(value)).split())


def validate_file(data: bytes, filename: str) -> None:
    if (
        not filename.lower().endswith(".xlsx")
        or len(filename) > 500
        or any(c in filename for c in ("/", "\\", "\x00"))
        or any(ord(c) < 32 for c in filename)
    ):
        raise ValueError("Invalid XLSX filename")
    if not 0 < len(data) <= MAX_BYTES:
        raise ValueError("XLSX file exceeds size limit or is empty")
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            names = [item.filename for item in members]
            if (
                len(members) > 2048
                or len(set(names)) != len(names)
                or sum(item.file_size for item in members) > MAX_EXPANDED
            ):
                raise ValueError("XLSX archive exceeds resource limits")
            if not {"[Content_Types].xml", "xl/workbook.xml"} <= set(names):
                raise ValueError("Not an XLSX workbook")
            for item in members:
                path = PurePosixPath(item.filename)
                if (
                    path.is_absolute()
                    or ".." in path.parts
                    or "\\" in item.filename
                    or item.flag_bits & 1
                    or item.file_size > 40 * 1024 * 1024
                    or item.file_size > max(1, item.compress_size) * 1000
                ):
                    raise ValueError("Unsafe XLSX archive member")
                lowered = item.filename.lower()
                if any(part in lowered for part in ("vbaproject", "externallinks/", "embeddings/")):
                    raise ValueError("Macros, external links and embedded objects are unsupported")
                if lowered.endswith((".xml", ".rels")):
                    content = archive.read(item)
                    if (
                        b"\x00" in content
                        or b"<!DOCTYPE" in content.upper()
                        or b"<!ENTITY" in content.upper()
                    ):
                        raise ValueError("XML declarations are unsupported")
                    if lowered.endswith(".rels") and re.search(
                        rb"TargetMode\s*=\s*[\"\']External[\"\']", content, re.IGNORECASE
                    ):
                        raise ValueError("External relationships are unsupported")
    except (BadZipFile, KeyError, OSError, RuntimeError) as error:
        raise ValueError("Malformed XLSX archive") from error


def xml_cells(data: bytes) -> dict[str, tuple[int, int, dict[str, str]]]:
    """Use actual coordinates and numeric XML text, never cached dimensions/floats."""
    validate_file(data, "source.xlsx")
    namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    relationships = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    result: dict[str, tuple[int, int, dict[str, str]]] = {}
    with ZipFile(io.BytesIO(data)) as archive:
        root = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        links = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        targets = {link.attrib["Id"]: link.attrib["Target"] for link in links}
        sheets = root.findall(f"{namespace}sheets/{namespace}sheet")
        if not 0 < len(sheets) <= 50:
            raise ValueError("Invalid sheet count")
        total_cells = 0
        for sheet in sheets:
            target = targets[sheet.attrib[f"{relationships}id"]]
            path = posixpath.normpath(
                target.lstrip("/") if target.startswith("/") else "xl/" + target
            )
            if not path.startswith("xl/worksheets/"):
                raise ValueError("Unsupported worksheet relationship")
            rows = columns = 0
            numbers: dict[str, str] = {}
            previous_coordinate = (0, 0)
            with archive.open(path) as stream:
                for _, element in ElementTree.iterparse(stream, events=("end",)):
                    if element.tag != f"{namespace}c":
                        continue
                    coordinate = element.attrib.get("r", "")
                    match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", coordinate)
                    if match is None:
                        raise ValueError("Invalid cell coordinate")
                    column = 0
                    for letter in match[1]:
                        column = column * 26 + ord(letter) - ord("A") + 1
                    coordinate_order = (int(match[2]), column)
                    if coordinate_order <= previous_coordinate:
                        raise ValueError("Duplicate or unordered worksheet coordinates")
                    previous_coordinate = coordinate_order
                    rows = max(rows, int(match[2]))
                    columns = max(columns, column)
                    total_cells += 1
                    if (
                        rows > MAX_ROWS
                        or columns > MAX_COLUMNS
                        or rows * columns > MAX_CELLS
                        or total_cells > MAX_CELLS
                    ):
                        raise ValueError("Worksheet exceeds resource limits")
                    value = element.find(f"{namespace}v")
                    if (
                        element.attrib.get("t", "n") == "n"
                        and element.find(f"{namespace}f") is None
                        and value is not None
                        and value.text is not None
                    ):
                        numbers[coordinate] = value.text
                    element.clear()
            result[sheet.attrib["name"]] = (rows, columns, numbers)
    return result


def inspect(data: bytes) -> list[dict[str, object]]:
    try:
        cells = xml_cells(data)
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
        book.close()
        return [
            {"name": name, "rows": values[0], "columns": values[1]}
            for name, values in cells.items()
        ]
    except ValueError:
        raise
    except Exception as error:
        raise ValueError("Malformed XLSX workbook") from error


def number(value: str, scale: int) -> str:
    try:
        decimal = Decimal(value.replace(" ", "").replace(",", "."))
        if not decimal.is_finite() or decimal < 0 or decimal >= Decimal(10) ** (20 - scale):
            raise ValueError("Number is negative, nonfinite or exceeds database precision")
        rounded = decimal.quantize(Decimal(1).scaleb(-scale))
        if rounded != decimal:
            raise ValueError("Number exceeds supported decimal scale")
        return format(rounded, "f")
    except InvalidOperation as error:
        raise ValueError("Invalid decimal number") from error


def row_hash(values: dict[str, str | None]) -> str:
    canonical = json.dumps(values, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def parse(data: bytes, mapping: MappingCommand) -> list[Candidate]:
    inspect(data)
    actual = xml_cells(data)
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
    try:
        if mapping.sheet_name not in book.sheetnames:
            raise ValueError("Selected sheet does not exist")
        sheet = book[mapping.sheet_name]
        columns = mapping.column_mapping
        actual_rows, actual_columns, numeric_cells = actual[mapping.sheet_name]
        sheet.reset_dimensions()
        if max(columns.values()) > actual_columns:
            raise ValueError("Mapped column does not exist")
        iterator = sheet.iter_rows(max_row=actual_rows, max_col=actual_columns)
        header = None
        for _ in range(mapping.header_row):
            header = next(iterator, None)
            if header is None:
                raise ValueError("Header row does not exist")
        if header is None or any(
            header[column - 1].value is None
            or not normalize(header[column - 1].value)
            or header[column - 1].data_type in {"f", "e"}
            for column in columns.values()
        ):
            raise ValueError("Mapped headers must be present and non-formula")
        result: list[Candidate] = []
        for row_number, cells in enumerate(iterator, mapping.header_row + 1):
            if row_number > MAX_ROWS or row_number * len(cells) > MAX_CELLS:
                raise ValueError("Worksheet exceeds resource limits")
            if all(cell.value is None or normalize(cell.value) == "" for cell in cells):
                continue
            original = {
                str(index): None
                if cell.value is None
                else numeric_cells.get(getattr(cell, "coordinate", ""), str(cell.value))
                for index, cell in enumerate(cells, 1)
            }
            values: dict[str, str | None] = dict.fromkeys(FIELDS)
            errors: list[Issue] = []
            for field, column in columns.items():
                cell = cells[column - 1]
                raw_value = numeric_cells.get(getattr(cell, "coordinate", ""), cell.value)
                value = None if raw_value is None else normalize(raw_value)
                values[field] = value or None
                if cell.data_type in {"f", "e"}:
                    errors.append(
                        Issue(
                            field=field,
                            code="FORMULA_OR_ERROR",
                            message="Replace formula/error with an explicit value",
                        )
                    )
                elif field in NUMERIC and getattr(cell, "is_date", False):
                    errors.append(
                        Issue(
                            field=field,
                            code="INVALID_TYPE",
                            message="Date is not a quantity or price",
                        )
                    )
                elif field in NUMERIC and value:
                    try:
                        values[field] = number(value, NUMERIC[field])
                    except ValueError as error:
                        errors.append(Issue(field=field, code="INVALID_NUMBER", message=str(error)))
                elif field in LIMITS and value and len(value) > LIMITS[field]:
                    errors.append(Issue(field=field, code="TOO_LONG", message="Value is too long"))
            for field in ("name", "raw_unit", "planned_quantity"):
                if values.get(field) is None:
                    errors.append(
                        Issue(field=field, code="REQUIRED", message="Required value missing")
                    )
            result.append(
                Candidate(
                    excel_row_number=row_number,
                    values=values,
                    original=original,
                    row_hash=row_hash(values),
                    errors=errors,
                )
            )
        hashes = Counter(row.row_hash for row in result)
        codes = Counter(
            row.values.get("external_code") for row in result if row.values.get("external_code")
        )
        for row in result:
            row.duplicate = hashes[row.row_hash] > 1 or codes[row.values.get("external_code")] > 1
        return result
    finally:
        book.close()


def error_report(filename: str, sheet: str, rows: list[Candidate]) -> bytes:
    book = Workbook(write_only=True)
    page = book.create_sheet("Errors")
    page.append(["Workbook", "Sheet", "Excel row", "Code", "Name", "Field", "Error", "Explanation"])
    for row in rows:
        issues = list(row.errors)
        if row.duplicate:
            issues.append(
                Issue(field="external_code", code="DUPLICATE", message="Review duplicate")
            )
        for issue in issues:
            values: list[str | int] = [
                filename,
                sheet,
                row.excel_row_number,
                row.values.get("external_code") or "",
                row.values.get("name") or "",
                issue.field,
                issue.code,
                issue.message,
            ]
            page.append(
                [
                    ("'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value)
                    if isinstance(value, str)
                    else value
                    for value in values
                ]
            )
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


def sample(data: bytes, sheet_name: str, start_row: int, limit: int) -> list[dict[str, object]]:
    if not 1 <= start_row <= MAX_ROWS or not 1 <= limit <= 50:
        raise ValueError("Invalid sample range")
    actual = xml_cells(data)
    if sheet_name not in actual:
        raise ValueError("Selected sheet does not exist")
    row_count, column_count, numbers = actual[sheet_name]
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
    try:
        sheet = book[sheet_name]
        sheet.reset_dimensions()
        return [
            {
                "excel_row_number": row_number,
                "cells": [
                    None
                    if cell.value is None
                    else numbers.get(getattr(cell, "coordinate", ""), str(cell.value))
                    for cell in cells
                ],
            }
            for row_number, cells in enumerate(
                sheet.iter_rows(
                    min_row=start_row,
                    max_row=min(row_count, start_row + limit - 1),
                    max_col=column_count,
                ),
                start_row,
            )
        ]
    finally:
        book.close()
