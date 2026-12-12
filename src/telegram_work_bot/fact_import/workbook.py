"""Bounded, non-executing XLSX facts with exact decimal XML values."""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import cast
from xml.etree import ElementTree
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.worksheet import Worksheet

from telegram_work_bot.imports.workbook import validate_file, xml_cells

VERSION = "1"
HEADERS = (
    "Объект",
    "Локация",
    "Раздел",
    "Система",
    "Код работы",
    "Наименование работы",
    "Дата",
    "Количество",
    "Рабочие / численность",
    "Чел.-часы",
    "Бригада / подрядчик",
    "Комментарий",
    "Распределение (ID)",
)
FIELDS = (
    "object_name",
    "location_name",
    "section_name",
    "system_name",
    "registry_code",
    "name",
    "performed_on",
    "quantity",
    "crew_size",
    "labor_hours",
    "crew_name",
    "comment",
    "allocation_id",
)
REQUIRED = FIELDS[:8]
NUMERIC = {"quantity", "crew_size", "labor_hours"}
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


@dataclass
class ParsedRow:
    row_number: int
    values: dict[str, object]
    errors: list[str] = field(default_factory=list)
    raw_values: list[object] = field(default_factory=list)


@dataclass
class ParsedWorkbook:
    rows: list[ParsedRow]
    errors: list[str] = field(default_factory=list)
    filename: str = ""


def _write(sheet: Worksheet, row: int, column: int, value: object) -> None:
    if value is None:
        return
    cell = sheet.cell(row, column)
    if isinstance(value, datetime | date | int | float | Decimal) and not isinstance(value, bool):
        cell.value = value
    else:
        cell.value = str(value)
        cell.data_type = "s"


def _save(book: Workbook) -> bytes:
    with io.BytesIO() as stream:
        book.save(stream)
        return stream.getvalue()


def generate_template(references: list[dict[str, object]], *, max_rows: int = 500) -> bytes:
    if not 1 <= max_rows <= 500:
        raise ValueError("Invalid row limit")
    book = Workbook()
    facts = cast(Worksheet, book.active)
    facts.title = "Факты"
    refs, instructions = book.create_sheet("Справочники"), book.create_sheet("Инструкция")
    facts.append(HEADERS)
    refs.append((*HEADERS[:6], "Распределение (ID)", "Единица", "Обязательное фото"))
    for number, ref in enumerate(references, 2):
        for column, key in enumerate(
            (*FIELDS[:6], "allocation_id", "unit_symbol", "photo_required"), 1
        ):
            _write(refs, number, column, ref.get(key))
    lines = [
        f"Версия шаблона: {VERSION}. Одна строка = один производственный факт.",
        "Обязательны все первые 8 столбцов: от объекта до количества. Остальные поля "
        "необязательны.",
        "Дата: ISO 8601 (например 2026-09-27) или дата Excel. Количество > 0. "
        "Численность: целое > 0. Чел.-часы >= 0.",
        "Числа: точка или запятая как десятичный разделитель. Формулы и макросы запрещены.",
        "Скопируйте все шесть значений одной строки справочника. Их сочетание "
        "проверяется сервером.",
        "При нескольких распределениях одной работы скопируйте ID распределения из справочника.",
        "Подрядчик наследуется от работы, как при ручном вводе. Бригада — необязательный текст.",
        f"Откройте /fact, выберите загрузку Excel и отправьте .xlsx, до {max_rows} строк. "
        "Пустые строки игнорируются.",
        "Проверяется весь файл. При любой ошибке факты не создаются; бот вернёт "
        "XLSX-протокол ошибок.",
        "После исправлений перенесите строки в актуальный шаблон без столбца "
        "«Ошибки» и загрузите снова.",
        "После успешной проверки выберите «Подтвердить импорт» или «Отмена». До "
        "подтверждения фактов нет.",
        "Импорт атомарный: все строки отправляются на обычное согласование либо не "
        "записывается ни одна.",
        "Фото в версии 1 нет. Для работ, требующих фото, и возможных дублей "
        "используйте ручной ввод.",
        "Повторная загрузка того же файла не создаёт повторных фактов. Отмена диалога: /cancel.",
    ]
    for line in lines:
        instructions.append([line])
    book.defined_names.add(DefinedName("TW_FACT_TEMPLATE_VERSION", attr_text=f'"{VERSION}"'))
    if references:
        book.defined_names.add(
            DefinedName("FACT_WORK_CODES", attr_text=f"'Справочники'!$E$2:$E${len(references) + 1}")
        )
        validation = DataValidation(type="list", formula1="FACT_WORK_CODES", allow_blank=False)
        validation.errorTitle, validation.error = "Код работы", "Выберите код из справочника."
        validation.showErrorMessage = True
        facts.add_data_validation(validation)
        validation.add(f"E2:E{max_rows + 1}")
    for sheet in (facts, refs):
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for column, cell in enumerate(sheet[1], 1):
            cell.font = Font(bold=True)
            sheet.column_dimensions[get_column_letter(column)].width = 24
    instructions.column_dimensions["A"].width = 140
    return _save(book)


def _number(value: object, field_name: str) -> Decimal | int | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise ValueError("логическое значение вместо числа")
    try:
        number = Decimal(str(value).replace(" ", "").replace(",", "."))
        if not number.is_finite() or abs(number) >= Decimal("1e14"):
            raise ValueError("недопустимое число")
        if (field_name in {"quantity", "crew_size"} and number <= 0) or (
            field_name == "labor_hours" and number < 0
        ):
            raise ValueError("недопустимый знак или нулевое количество")
        if field_name == "crew_size":
            if number != number.to_integral_value() or number > 2_147_483_647:
                raise ValueError("численность должна быть положительным целым числом")
            return int(number)
        scale = 6 if field_name == "quantity" else 2
        if number.quantize(Decimal(1).scaleb(-scale)) != number:
            raise ValueError(f"не более {scale} знаков после запятой")
        return number
    except InvalidOperation as error:
        raise ValueError("некорректное число") from error


def _date(value: object) -> date | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, datetime):
        if value.time().isoformat() != "00:00:00":
            raise ValueError("укажите дату без времени")
        return value.date()
    if isinstance(value, date):
        return value
    try:
        text = str(value).strip()
        result = date.fromisoformat(text)
        if result.isoformat() != text:
            raise ValueError
        return result
    except ValueError as error:
        raise ValueError("используйте дату ISO 8601 (например 2026-09-27)") from error


def parse_workbook(
    data: bytes, filename: str, *, max_bytes: int = 10 * 1024 * 1024, max_rows: int = 500
) -> ParsedWorkbook:
    if not 0 < len(data) <= max_bytes:
        raise ValueError("XLSX exceeds configured file limit")
    validate_file(data, filename)
    try:
        actual = xml_cells(data)
        formulas = False
        with ZipFile(io.BytesIO(data)) as archive:
            if b"macroenabled" in archive.read("[Content_Types].xml").lower():
                raise ValueError("Macro-enabled workbooks are unsupported")
            for name in archive.namelist():
                if name.startswith("xl/worksheets/") and name.endswith(".xml"):
                    with archive.open(name) as stream:
                        for _, element in ElementTree.iterparse(stream, events=("end",)):
                            if element.tag == f"{NS}f":
                                formulas = True
                            if element.tag == f"{NS}mergeCell":
                                raise ValueError("Merged cells are unsupported")
                            element.clear()
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
        try:
            result = ParsedWorkbook([], filename=filename)
            version = book.defined_names.get("TW_FACT_TEMPLATE_VERSION")
            if version is None or version.attr_text != f'"{VERSION}"':
                result.errors.append("Отсутствует или не поддерживается версия шаблона.")
            if formulas:
                result.errors.append("Формулы в книге запрещены. Замените их значениями.")
            if "Факты" not in actual:
                result.errors.append("Отсутствует лист «Факты».")
                return result
            rows, columns, numbers = actual["Факты"]
            sheet = book["Факты"]
            sheet.reset_dimensions()
            if columns != len(HEADERS):
                result.errors.append("Количество столбцов не соответствует шаблону.")
            header = next(sheet.iter_rows(min_row=1, max_row=1, max_col=len(HEADERS)))
            if tuple(cell.value for cell in header) != HEADERS:
                result.errors.append(
                    "Заголовки не соответствуют шаблону: отсутствуют, повторяются или неизвестны."
                )
            for number, cells in enumerate(
                sheet.iter_rows(min_row=2, max_row=rows, max_col=len(HEADERS)), 2
            ):
                raw: list[object] = [cell.value for cell in cells]
                if all(
                    value is None or (isinstance(value, str) and not value.strip()) for value in raw
                ):
                    continue
                if len(result.rows) >= max_rows:
                    result.errors.append(f"Превышен лимит фактов: {max_rows}.")
                    break
                row = ParsedRow(number, dict.fromkeys(FIELDS), raw_values=raw)
                for key, cell, label in zip(FIELDS, cells, HEADERS, strict=True):
                    value = cell.value
                    if cell.data_type in {"f", "e"}:
                        row.errors.append(f"{label}: формулы и ошибки Excel запрещены")
                        continue
                    try:
                        if key in NUMERIC:
                            coordinate = getattr(cell, "coordinate", "")
                            row.values[key] = _number(numbers.get(coordinate, value), key)
                        elif key == "performed_on":
                            row.values[key] = _date(value)
                        elif value is None or (isinstance(value, str) and not value.strip()):
                            row.values[key] = None
                        elif isinstance(value, str):
                            row.values[key] = value.strip()
                        else:
                            raise ValueError("ожидается текст")
                    except ValueError as error:
                        row.errors.append(f"{label}: {error}")
                for key in REQUIRED:
                    if row.values[key] is None:
                        row.errors.append(f"{HEADERS[FIELDS.index(key)]}: обязательное поле")
                for key, limit in (("crew_name", 200), ("comment", 10_000)):
                    if row.values[key] is not None and len(str(row.values[key])) > limit:
                        row.errors.append(
                            f"{HEADERS[FIELDS.index(key)]}: не более {limit} символов"
                        )
                result.rows.append(row)
            return result
        finally:
            book.close()
    except ValueError:
        raise
    except Exception as error:
        raise ValueError("Malformed XLSX workbook") from error


def error_workbook(parsed: ParsedWorkbook) -> bytes:
    book = Workbook()
    sheet = cast(Worksheet, book.active)
    sheet.title = "Факты"
    sheet.append((*HEADERS, "Ошибки"))
    for row in parsed.rows:
        values = row.raw_values or [row.values.get(key) for key in FIELDS]
        for column, value in enumerate(values, 1):
            _write(sheet, row.row_number, column, value)
        _write(sheet, row.row_number, len(HEADERS) + 1, "; ".join(row.errors))
    if parsed.errors:
        info = book.create_sheet("Ошибки файла")
        for number, message in enumerate(parsed.errors, 1):
            _write(info, number, 1, message)
    return _save(book)
