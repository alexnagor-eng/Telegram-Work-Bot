"""Bounded local extraction and a conservative Russian screening parser."""

from __future__ import annotations

# ruff: noqa: RUF001  Russian source labels require Cyrillic characters.
import re
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from importlib import import_module
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from openpyxl.utils.cell import column_index_from_string, coordinate_from_string
from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 12_000_000
MAX_BYTES = 24 * 1024**2
MAX_PAGES = 24
MAX_CELLS = 25_000
FIELDS = {
    "number": r"(?:номер|№)\s*[:№]?\s*([\w/.-]+)",
    "date": r"(?:дата|\bот)\s*:?\s*(\d{2}[./]\d{2}[./]\d{4})",
    "supplier": r"поставщик\s*:\s*(.+)",
    "tax_id": r"\bИНН\s*:?\s*(\d{10}|\d{12})\b",
    "order": r"заказ\s*:\s*(.+)",
    "manufacturer": r"производитель\s*:\s*(.+)",
    "model": r"модель\s*:\s*(.+)",
    "article": r"артикул\s*:\s*(.+)",
    "packaging": r"упаковка\s*:\s*(.+)",
    "conversion": r"пересч[её]т\s*:\s*(.+)",
    "price": r"цена\s*:\s*(.+)",
    "vat": r"НДС\s*:\s*(.+)",
    "total": r"итого\s*:\s*(.+)",
    "batch": r"партия\s*:\s*(.+)",
    "serial": r"серийный номер\s*:\s*(.+)",
}
CATEGORIES = {
    "upd": r"^(?:УПД\b|универсальный\s+передаточный\b)",
    "ttn": r"\bТТН\b|товарно-транспортная накладная",
    "waybill": r"^транспортная накладная",
    "torg12": r"ТОРГ[ -]?12",
    "invoice": r"^сч[её]т(?:\s*[-–]\s*фактура|\s+на\s+оплату)?\s*(?:№|номер|от|$)",
    "specification": r"^спецификация",
    "packing_list": r"упаковочный лист",
    "passport": r"^(?:технический\s+)?паспорт(?:\s+(?:оборудования|изделия))?\b",
    "certificate": r"сертификат",
}
ROW = re.compile(
    r"^(.+?)\s*(?:\||\s)\s*(\d+(?:[.,]\d+)?)\s*(?:\||\s)\s*"
    r"(шт|компл|упак|рул|кг|м|л|м²|м2)\.?$",
    re.I,
)

DATE_VALUE = (
    r"(?:\d{1,2}[./]\d{1,2}[./]\d{4}|"
    r"\d{1,2}\s+(?:января|февраля|марта|апреля|мая|июня|июля|"
    r"августа|сентября|октября|ноября|декабря)\s+\d{4})"
)
DATED_DOCUMENT = re.compile(
    r"^\s*(?:сч[её]т(?:\s*[-–]\s*фактура|\s+на\s+оплату)?|"
    r"(?:товарная|транспортная)\s+накладная|упд|документ)\s*"
    r"№\s*([\w][\w/.-]*?)\s+от\s+(" + DATE_VALUE + r")\b",
    re.I,
)
MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()


def date_value(value: str) -> str | None:
    parts = re.split(r"[./\s]+", value.casefold().strip())
    if len(parts) != 3:
        return None
    day, month, year = parts
    try:
        index = MONTHS.index(month) + 1 if month in MONTHS else int(month)
        return date(int(year), index, int(day)).strftime("%d.%m.%Y") if len(year) == 4 else None
    except ValueError:
        return None


@dataclass(frozen=True)
class Line:
    text: str
    source: dict[str, Any]
    confidence: float | None = None
    table_parts: tuple[tuple[str, dict[str, Any] | None], ...] = ()

    def field(self, value: str) -> dict[str, Any]:
        return {
            "value": value,
            "original": self.text,
            "source": self.source,
            "confidence": self.confidence,
            "state": "candidate",
        }


def parse(lines: list[Line]) -> dict[str, Any]:
    candidates: dict[str, list[dict[str, Any]]] = {key: [] for key in ("category", *FIELDS)}
    rows = []
    dated_headers: list[tuple[Line, str, str]] = []
    columns: dict[str, int] = {}
    table_sheet = ""
    table_header: Line | None = None
    for index, line in enumerate(lines):
        label = line.text.strip()
        if index < 24 and table_header is None:
            dated = DATED_DOCUMENT.match(label)
            if dated is not None and (normalized := date_value(dated[2])) is not None:
                dated_headers.append((line, dated[1], normalized))
            for category, pattern in CATEGORIES.items():
                if re.search(pattern, label, re.I):
                    candidates["category"].append(line.field(category))
        delimited = label.count("|") >= 2 and "cells" not in line.source
        if delimited:
            segments = re.split(r"\s*\|\s*", label)
        elif line.table_parts:
            segments = [text for text, _ in line.table_parts]
        else:
            segments = re.split(r"\s*\|\s*|\s{2,}", label)
        sheet = line.source.get("sheet", "")
        header = table_columns(segments)
        if {"description", "quantity", "unit"} <= header.keys():
            columns = header
            table_sheet = sheet
            table_header = line
            continue
        for key, pattern in FIELDS.items():
            if key == "number" and (
                table_header is not None
                or re.search(r"серийн|^№\s*п\s*/\s*п\b|телефон|договор|постановлен", label, re.I)
            ):
                continue
            if key == "date":
                pattern = r"(?:^дата|\bот)\s*:?\s*(" + DATE_VALUE + ")"
                if table_header is not None:
                    continue
            match = re.search(pattern, label, re.I)
            if match:
                value = match[1].strip()
                if key == "date":
                    normalized = date_value(value)
                    if normalized is None:
                        continue
                    value = normalized
                candidates[key].append(line.field(value))
        structured = {}
        if table_header is not None and sheet == table_sheet:
            current = line
            if delimited:
                current = Line(line.text, line.source, line.confidence)
                structured = commercial_row(current, segments, columns)
            elif line.source.get("segments") or line.source.get("raster_segments"):
                aligned = geometric_parts(table_header, line)
                if aligned is not None:
                    current = Line(line.text, line.source, line.confidence, aligned)
                    segments = [value for value, _ in aligned]
                    structured = commercial_row(current, segments, columns)
            else:
                structured = commercial_row(current, segments, columns)
        if structured:
            rows.append(structured)
            continue
        match = ROW.fullmatch(label)
        if match and "|" not in match[1] and not re.match(r"^(итого|всего|ндс)\b", label, re.I):
            rows.append(
                {
                    "description": line.field(match[1].strip(" |")),
                    "quantity": line.field(match[2].replace(",", ".")),
                    "unit": line.field(match[3].lower()),
                }
            )

    if dated_headers:
        candidates["number"] = [line.field(number) for line, number, _ in dated_headers]
        candidates["date"] = [line.field(value) for line, _, value in dated_headers]
        upd = [item for item in candidates["category"] if item["value"] == "upd"]
        if upd:
            candidates["category"] = upd
        elif all(re.match(r"^сч[её]т", line.text, re.I) for line, _, _ in dated_headers):
            candidates["category"] = [line.field("invoice") for line, _, _ in dated_headers]

    fields: dict[str, dict[str, Any]] = {}
    for key, values in candidates.items():
        if not values:
            fields[key] = {"state": "missing", "value": None}
        elif len({item["value"] for item in values}) == 1:
            fields[key] = values[0] | {"evidence": values}
        else:
            fields[key] = {"state": "ambiguous", "value": None, "alternatives": values}
    warnings = ["operator_review_required", "document_quantity_only"]
    if any(line.source.get("ocr_region_failed") for line in lines):
        warnings.append("ocr_region_failed")
    if not rows:
        warnings.append("table_rows_unavailable")
    if any(fields[key]["state"] != "candidate" for key in ("category", "number", "date")):
        warnings.append("document_identification_incomplete")
    return {
        "fields": fields,
        "rows": rows,
        "warnings": warnings,
        "review_required": True,
    }


COLUMN_LABELS = {
    "description": r"(?:наименование\b.*|товары?|материал|номенклатура)(?:\s*\([^)]*\))?",
    "quantity": r"кол(?:ичество(?:\s*\(об[ъь][её]м\))?|[. ‐–-]*во)[.]?",
    "unit": r"ед(?:иница)?[.]?(?:\s*изм(?:ерения)?[.]?)?|условное обозначение|единицы измерения",
    "article": r"артикул|код(?: товара)?",
    "unit_price": r"цена(?: за ед[.]?| без ндс)?(?:\s*\([^)]*\))?",
    "vat_rate": r"ставка ндс|ндс[ ,]*%?",
    "vat_amount": r"сумма ндс",
    "line_total": r"всего с ндс|сумма с ндс|сумма|итого|стоимость с ндс",
}
UNIT_TOKEN = re.compile(r"(?:шт|компл|упак|рул|кг|т|м|л|пог\.\s*м|м²|м2|м³|м3)\.?", re.I)

NUMBER = re.compile(r"(?:[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+|[0-9]+)(?:[.,][0-9]+)?")


def table_columns(segments: list[str]) -> dict[str, int]:
    return {
        key: index
        for index, value in enumerate(segments)
        for key, pattern in COLUMN_LABELS.items()
        if re.fullmatch(pattern, value.strip(), re.I)
    }


def geometric_parts(
    header: Line, line: Line
) -> tuple[tuple[str, dict[str, Any] | None], ...] | None:
    if len(header.table_parts) < 3 or not line.table_parts:
        return None
    frame = (
        "page",
        "coordinates",
        "raster_size",
        "raster_offset",
        "original_size",
        "rotation_counterclockwise",
    )
    same_frame = all(header.source.get(key) == line.source.get(key) for key in frame)
    native_continuation = (
        header.source.get("layer", "native") == line.source.get("layer", "native") == "native"
        and header.source.get("page_size") is not None
        and header.source.get("page_size") == line.source.get("page_size")
        and header.source.get("page_rotation") == line.source.get("page_rotation")
    )
    pdf_frame = header.source.get("coordinates") == line.source.get(
        "coordinates"
    ) == "pdf_points_bottom_left" and (
        header.source.get("page") == line.source.get("page") or native_continuation
    )
    if not same_frame and not pdf_frame:
        return None

    def center(source: dict[str, Any] | None) -> float | None:
        if source is None or "bbox" not in source:
            return None
        if same_frame and "raster_bbox" in source and line.source.get("layer") != "mixed":
            box = source["raster_bbox"]
            return (float(box[0]) + float(box[2])) / 2
        if pdf_frame:
            rotation = source.get("page_rotation", 0)
            return page_order(Line("", source), rotation)[1]
        box = source["bbox"]
        return (float(box[0]) + float(box[2])) / 2

    positions = [
        position for _, source in header.table_parts if (position := center(source)) is not None
    ]
    if len(positions) != len(header.table_parts) or positions != sorted(set(positions)):
        return None
    left = positions[0] - (positions[1] - positions[0]) / 2
    right = positions[-1] + (positions[-1] - positions[-2]) / 2
    assignments: dict[int, tuple[str, dict[str, Any] | None]] = {}
    for value, source in line.table_parts:
        position = center(source)
        if position is None:
            return None
        if not left <= position <= right:
            continue
        index = min(range(len(positions)), key=lambda column: abs(position - positions[column]))
        if index in assignments:
            return None
        assignments[index] = (value, source)
    return tuple(assignments.get(i, ("", None)) for i in range(len(positions)))


def commercial_row(
    line: Line, segments: list[str], columns: dict[str, int]
) -> dict[str, dict[str, Any]]:
    values = {
        key: segments[index].strip() for key, index in columns.items() if index < len(segments)
    }
    if not all(values.get(key) for key in ("description", "quantity", "unit")):
        return {}
    if not NUMBER.fullmatch(values["quantity"]) or re.match(
        r"^(?:итого|всего)\b", values["description"], re.I
    ):
        return {}
    values["quantity"] = re.sub(r"\s+", "", values["quantity"]).replace(",", ".")
    values["unit"] = values["unit"].lower().rstrip(".")
    refs = (
        [source for _, source in line.table_parts]
        if line.table_parts
        else line.source.get("cells", [])
    )
    result = {}
    for key, value in values.items():
        if not value:
            continue
        item = line.field(value)
        if len(refs) == len(segments):
            index = columns[key]
            if refs[index] is not None:
                item["source"] = refs[index]
                item["original"] = segments[index]
        result[key] = item
    return result


def spreadsheet(path: Path) -> tuple[list[Line], list[dict[str, Any]]]:
    cells: list[dict[str, Any]] = []
    lines: list[Line] = []
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook

        with ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) > 512 or sum(member.file_size for member in members) > 64 * 1024**2:
                raise ValueError("spreadsheet expansion budget")
        book = load_workbook(path, read_only=False, data_only=False, keep_links=False)
        try:
            if len(book.worksheets) > MAX_PAGES:
                raise ValueError("spreadsheet sheet budget")
            for sheet in book.worksheets:
                if sheet.max_row * sheet.max_column > MAX_CELLS:
                    raise ValueError("spreadsheet grid budget")
                for row in sheet.iter_rows():
                    record = []
                    for cell in row:
                        if cell.value is None and not cell.has_style:
                            continue
                        fill = cell.fill.fgColor
                        color = {"type": fill.type, "value": fill.value, "tint": fill.tint}
                        source = {"sheet": sheet.title, "cell": cell.coordinate, "color": color}
                        item = {
                            "source": source,
                            "original": cell.value,
                            "type": cell.data_type,
                        }
                        record.append(item)
                    cell_row(record, cells, lines, formula_types={"f", "e"})
        finally:
            book.close()
    else:
        from openpyxl.utils import get_column_letter

        xlrd = import_module("xlrd")

        legacy = xlrd.open_workbook(path, formatting_info=True, on_demand=True)
        try:
            if legacy.nsheets > MAX_PAGES:
                raise ValueError("spreadsheet sheet budget")
            for legacy_sheet in legacy.sheets():
                if legacy_sheet.nrows * legacy_sheet.ncols > MAX_CELLS:
                    raise ValueError("spreadsheet grid budget")
                for row_index in range(legacy_sheet.nrows):
                    record = []
                    for col_index, cell in enumerate(legacy_sheet.row(row_index)):
                        if cell.ctype == xlrd.XL_CELL_EMPTY:
                            continue
                        xf = legacy.xf_list[legacy_sheet.cell_xf_index(row_index, col_index)]
                        palette = xf.background.pattern_colour_index
                        source = {
                            "sheet": legacy_sheet.name,
                            "cell": f"{get_column_letter(col_index + 1)}{row_index + 1}",
                            "color": {"index": palette, "rgb": legacy.colour_map.get(palette)},
                        }
                        record.append(
                            {"source": source, "original": cell.value, "type": cell.ctype}
                        )
                    cell_row(record, cells, lines, formula_types={xlrd.XL_CELL_ERROR})
        finally:
            legacy.release_resources()
    return lines, cells


def cell_row(
    record: list[dict[str, Any]],
    cells: list[dict[str, Any]],
    lines: list[Line],
    formula_types: set[Any],
) -> None:
    cells.extend(record)
    if len(cells) > MAX_CELLS:
        raise ValueError("spreadsheet cell budget")
    values = [
        item
        for item in record
        if item["original"] not in ("", None) and item["type"] not in formula_types
    ]
    if not values:
        return
    # Resolve commercial columns against actual cell positions, including blanks and formulas.
    by_column = {
        column_index_from_string(coordinate_from_string(item["source"]["cell"])[0]): item
        for item in values
    }
    parts = tuple(
        ("", None)
        if (item := by_column.get(index)) is None
        else (display(item["original"]), item["source"])
        for index in range(1, max(by_column) + 1)
    )
    text = " | ".join(display(item["original"]) for item in values)
    lines.append(
        Line(
            text,
            values[0]["source"] | {"cells": [item["source"] for item in values]},
            table_parts=parts,
        )
    )


def display(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def text_pdf(page: Any, page_index: int) -> list[Line]:
    with closing(page.get_textpage()) as textpage:
        count = textpage.count_chars()
        if count > 12_000:
            raise ValueError("PDF text budget")
        text = textpage.get_text_range()
        short_text = len(re.findall(r"\w", text)) < 32
        if "\ufffd" in text or (
            short_text and not any(ROW.fullmatch(line.strip()) for line in text.splitlines())
        ):
            return []
        lines = []
        offset = 0
        for original in text.splitlines(keepends=True):
            line = original.strip()
            if line:
                query = textpage.search(line, index=offset)
                hit = query.get_next()
                query.close()
                if hit is None:
                    return []
                index, length = hit
                for portion in re.finditer(r"\S+", line):
                    lower = index + portion.start()
                    upper = min(index + length, index + portion.end())
                    if lower >= upper:
                        continue
                    boxes = [textpage.get_charbox(i) for i in range(lower, upper)]
                    lines.append(
                        Line(
                            portion[0],
                            {
                                "page": page_index,
                                "bbox": bounds(boxes),
                                "coordinates": "pdf_points_bottom_left",
                                "page_rotation": page.get_rotation(),
                                "page_size": page.get_size(),
                            },
                        )
                    )
                offset = index + length
        return merge_segments(lines, coalesce_words=True, pdf_rotation=page.get_rotation())


def bounds(boxes: list[Any]) -> list[float]:
    return [
        float(min(box[0] for box in boxes)),
        float(min(box[1] for box in boxes)),
        float(max(box[2] for box in boxes)),
        float(max(box[3] for box in boxes)),
    ]


class OCR:
    def __init__(self, engine: str, models: Path) -> None:
        self.engine = engine
        self.inference_seconds = 0.0
        if engine == "tesseract":
            tesserocr = import_module("tesserocr")

            self.model: Any = tesserocr.PyTessBaseAPI(
                path=str(models / "rus"),
                lang="rus",
                oem=tesserocr.OEM.LSTM_ONLY,
                psm=tesserocr.PSM.AUTO,
            )
        else:
            paddleocr = import_module("paddleocr")

            self.model = paddleocr.PaddleOCR(
                text_detection_model_name="PP-OCRv5_mobile_det",
                text_detection_model_dir=str(models / "PP-OCRv5_mobile_det"),
                text_recognition_model_name="cyrillic_PP-OCRv5_mobile_rec",
                text_recognition_model_dir=str(models / "cyrillic_PP-OCRv5_mobile_rec"),
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
                device="cpu",
                cpu_threads=4,
                text_det_limit_side_len=960,
                text_det_limit_type="max",
                enable_mkldnn=False,
            )

    def image(self, image: Image.Image, page: int) -> list[Line]:
        return self._image(image, page, (0, 90, 270, 180))

    def region(self, image: Image.Image, page: int) -> list[Line]:
        return self._image(image, page, (0,))

    def _image(self, image: Image.Image, page: int, rotations: tuple[int, ...]) -> list[Line]:
        if image.width * image.height > 12_000_000:
            raise ValueError("image pixel budget")
        initial: list[Line] = []
        for rotation in rotations:
            rotated = image.rotate(rotation, expand=True)
            started = time.monotonic()
            try:
                words = self._recognize(rotated, page, rotation)
            finally:
                self.inference_seconds += time.monotonic() - started
            if rotation == 0:
                initial = words
            result = parse(words)
            identity = result["fields"]
            if (
                identity["category"]["state"] == "candidate"
                or len(result["rows"]) >= 2
                or (identity["number"]["state"] == identity["date"]["state"] == "candidate")
            ):
                return words
        return initial

    def _recognize(self, image: Image.Image, page: int, rotation: int) -> list[Line]:
        def source(box: Any) -> dict[str, Any]:
            return {
                "page": page,
                "bbox": [int(value) for value in box],
                "coordinates": "normalized_image_pixels_top_left",
                "rotation_counterclockwise": rotation,
            }

        if self.engine == "tesseract":
            tesserocr = import_module("tesserocr")
            word_level = tesserocr.RIL.WORD

            self.model.SetImage(image)
            self.model.Recognize()
            iterator = self.model.GetIterator()
            if iterator is None:
                return []
            words = []
            for item in tesserocr.iterate_level(iterator, word_level):
                box = item.BoundingBox(word_level)
                if box is None or item.Empty(word_level):
                    continue
                label = item.GetUTF8Text(word_level)
                if label and box:
                    words.append(
                        Line(label.strip(), source(box), item.Confidence(word_level) / 100)
                    )
            return merge_segments(words, coalesce_words=True)

        np = import_module("numpy")

        words = []
        for output in self.model.predict(np.array(image)[:, :, ::-1].copy()):
            for value, box, score in zip(
                output["rec_texts"], output["rec_boxes"], output["rec_scores"], strict=True
            ):
                words.append(Line(value, source(box), float(score)))
        return merge_segments(words)


def merge_segments(
    segments: list[Line], *, coalesce_words: bool = False, pdf_rotation: int = 0
) -> list[Line]:
    def geometry(line: Line) -> list[float]:
        left, bottom, right, top = [float(value) for value in line.source["bbox"]]
        if pdf_rotation == 90:
            return [bottom, left, top, right]
        if pdf_rotation == 180:
            return [-right, bottom, -left, top]
        if pdf_rotation == 270:
            return [-top, -right, -bottom, -left]
        return [left, bottom, right, top]

    grouped: list[list[Line]] = []
    for segment in sorted(segments, key=lambda item: sum(geometry(item)[1::2])):
        box = geometry(segment)
        if grouped:
            anchor = geometry(grouped[-1][0])
            if abs(sum(box[1::2]) - sum(anchor[1::2])) < min(
                box[3] - box[1], anchor[3] - anchor[1]
            ):
                grouped[-1].append(segment)
                continue
        grouped.append([segment])
    lines = []
    for group in grouped:
        ordered = sorted(group, key=lambda item: geometry(item)[0])
        source = ordered[0].source | {
            "bbox": bounds([item.source["bbox"] for item in ordered]),
            "segments": [item.source["bbox"] for item in ordered],
        }
        scores = [item.confidence for item in ordered if item.confidence is not None]
        confidence = min(scores) if scores else None
        parts = coalesce_spans(ordered, geometry) if coalesce_words else ordered
        source["segments"] = [item.source["bbox"] for item in parts]
        lines.append(
            Line(
                " ".join(item.text for item in ordered),
                source,
                confidence,
                tuple((item.text, item.source) for item in parts),
            )
        )
    return lines


def coalesce_spans(words: list[Line], geometry: Callable[[Line], list[float]]) -> list[Line]:
    # A gap is compared with local glyph size, not the page resolution.
    spans: list[Line] = []
    for word in words:
        if spans:
            previous = spans[-1]
            old = geometry(previous)
            new = geometry(word)
            glyph = min(
                (old[2] - old[0]) / max(len(previous.text), 1),
                (new[2] - new[0]) / max(len(word.text), 1),
            )
            separate_unit = bool(
                re.search(r"(?:кол[-. ]*во|количество)$", previous.text, re.I)
                and re.match(r"ед\.?(?:$|\s)", word.text, re.I)
            ) or bool(NUMBER.fullmatch(previous.text) and UNIT_TOKEN.fullmatch(word.text))
            if not separate_unit and new[0] - old[2] <= max(4, glyph * 2.4):
                source = previous.source | {
                    "bbox": bounds([previous.source["bbox"], word.source["bbox"]])
                }
                spans[-1] = Line(f"{previous.text} {word.text}", source, previous.confidence)
                continue
        spans.append(word)
    return spans


PageData = tuple[list[Line], list[dict[str, Any]]]


def unrotate(x: int, y: int, width: int, height: int, rotation: int) -> tuple[int, int]:
    if rotation == 90:
        return width - y, x
    if rotation == 270:
        return y, height - x
    if rotation == 180:
        return width - x, height - y
    return x, y


def original_pixel(x: int, y: int, width: int, height: int, orientation: int) -> tuple[int, int]:
    return (
        (x, y),
        (width - x, y),
        (width - x, height - y),
        (x, height - y),
        (y, x),
        (y, height - x),
        (width - y, height - x),
        (width - y, x),
    )[orientation - 1]


def photograph_source(
    line: Line, raw_size: tuple[int, int], shown_size: tuple[int, int], orientation: int
) -> Line:
    left, top, right, bottom = line.source["bbox"]
    rotation = line.source["rotation_counterclockwise"]
    corners = [
        original_pixel(*unrotate(x, y, *shown_size, rotation), *raw_size, orientation)
        for x, y in ((left, top), (left, bottom), (right, top), (right, bottom))
    ]
    xs, ys = zip(*corners, strict=True)
    source = line.source | {
        "bbox": [min(xs), min(ys), max(xs), max(ys)],
        "coordinates": "original_image_pixels_top_left",
        "raster_bbox": line.source["bbox"],
        "raster_segments": line.source.get("segments", []),
        "original_size": list(raw_size),
        "exif_orientation": orientation,
    }
    source.pop("segments", None)
    parts = tuple(
        (text, photograph_source(Line(text, part), raw_size, shown_size, orientation).source)
        if part is not None
        else (text, None)
        for text, part in line.table_parts
    )
    return Line(line.text, source, line.confidence, parts)


def raster_to_pdf(
    line: Line,
    conversion: Any,
    width: int,
    height: int,
    offset: tuple[int, int] = (0, 0),
    *,
    page_rotation: int = 0,
) -> Line:
    left, top, right, bottom = line.source["bbox"]
    rotation = line.source["rotation_counterclockwise"]
    corners = []
    for x, y in ((left, top), (left, bottom), (right, top), (right, bottom)):
        u, v = unrotate(x, y, width, height, rotation)
        corners.append(conversion.to_page(round(u + offset[0]), round(v + offset[1])))
    xs, ys = zip(*corners, strict=True)
    source = line.source | {
        "bbox": [min(xs), min(ys), max(xs), max(ys)],
        "coordinates": "pdf_points_bottom_left",
        "raster_bbox": line.source["bbox"],
        "raster_segments": line.source.get("segments", []),
        "raster_size": [width, height],
        "raster_offset": list(offset),
        "page_rotation": page_rotation,
        "layer": "ocr",
    }
    source.pop("segments", None)
    parts = tuple(
        (
            text,
            raster_to_pdf(
                Line(text, part), conversion, width, height, offset, page_rotation=page_rotation
            ).source,
        )
        if part is not None
        else (text, None)
        for text, part in line.table_parts
    )
    return Line(line.text, source, line.confidence, parts)


def same_placed_text(left: Line, right: Line) -> bool:
    a = [float(value) for value in left.source["bbox"]]
    b = [float(value) for value in right.source["bbox"]]
    width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    same_text = " ".join(left.text.casefold().split()) == " ".join(right.text.casefold().split())
    if same_text:
        return min(area_a, area_b) > 0 and width * height >= min(area_a, area_b) / 2
    # Prefer native text when raster OCR reads essentially the same physical line.
    return max(area_a, area_b) > 0 and width * height >= 0.85 * max(area_a, area_b)


def page_order(line: Line, rotation: int = 0) -> tuple[float, float]:
    left, bottom, right, top = line.source["bbox"]
    x, y = (left + right) / 2, (top + bottom) / 2
    if rotation == 90:
        return x, y
    if rotation == 180:
        return y, -x
    if rotation == 270:
        return -x, -y
    return -y, x


def raster_regions(
    objects: list[tuple[float, float, float, float]], conversion: Any, size: tuple[int, int]
) -> list[tuple[int, int, int, int]]:
    regions: list[tuple[int, int, int, int]] = []
    for left, bottom, right, top in objects:
        points = [conversion.to_bitmap(x, y) for x in (left, right) for y in (bottom, top)]
        xs, ys = zip(*points, strict=True)
        a, b = max(0, min(xs) - 8), max(0, min(ys) - 8)
        c, d = min(size[0], max(xs) + 8), min(size[1], max(ys) + 8)
        if c <= a or d <= b:
            continue
        index = 0
        while index < len(regions):
            old_left, old_top, old_right, old_bottom = regions[index]
            if old_left <= c and a <= old_right and old_top <= d and b <= old_bottom:
                a, b = min(a, old_left), min(b, old_top)
                c, d = max(c, old_right), max(d, old_bottom)
                regions.pop(index)
                index = 0
            else:
                index += 1
        regions.append((a, b, c, d))
    return regions


def fuse_mixed_rows(native: list[Line], raster: list[Line], rotation: int) -> list[Line]:
    combined = list(native)
    for line in raster:
        if any(same_placed_text(line, found) for found in combined):
            continue
        if rotation == 0:
            left, bottom, right, top = line.source["bbox"]
            for index, anchor in enumerate(combined[: len(native)]):
                a, b, c, d = anchor.source["bbox"]
                if (right <= a or c <= left) and abs((bottom + top) - (b + d)) < min(
                    top - bottom, d - b
                ):
                    parts = [
                        part
                        for span in (anchor, line)
                        for part in (span.table_parts or ((span.text, span.source),))
                    ]
                    parts.sort(key=lambda part: (part[1] or {})["bbox"][0])
                    source = anchor.source | {
                        "bbox": bounds([anchor.source["bbox"], line.source["bbox"]]),
                        "segments": [(part[1] or {})["bbox"] for part in parts],
                        "layer": "mixed",
                    }
                    combined[index] = Line(
                        " ".join(part[0] for part in parts), source, line.confidence, tuple(parts)
                    )
                    break
            else:
                combined.append(line)
        else:
            combined.append(line)
    return sorted(combined, key=lambda line: page_order(line, rotation))


def pdf_extract(page: Any, page_number: int, ocr: OCR) -> list[Line]:
    image_object = import_module("pypdfium2.raw").FPDF_PAGEOBJ_IMAGE

    lines = text_pdf(page, page_number)
    rotation = page.get_rotation()
    width, height = page.get_size()
    objects = []
    for index, image in enumerate(page.get_objects(filter=[image_object])):
        if index >= 100:
            raise ValueError("PDF image object budget")
        left, bottom, right, top = image.get_bounds()
        image_width = right - left
        image_height = top - bottom
        if image_width * image_height >= 0.15 * width * height or (
            image_width >= min(0.06 * width, 22) and image_height >= 7
        ):
            objects.append((left, bottom, right, top))
    if lines and not objects:
        return sorted(lines, key=lambda line: page_order(line, rotation))
    scale = 200 / 72
    if (width * scale + 1) * (height * scale + 1) > 12_000_000:
        raise ValueError("PDF render pixel budget")
    with closing(page.render(scale=scale)) as bitmap:
        rendered = bitmap.to_pil().convert("RGB")
        converter = bitmap.get_posconv(page)
        clips = (
            raster_regions(objects, converter, rendered.size)
            if lines
            else [(0, 0, rendered.width, rendered.height)]
        )
        raster: list[Line] = []
        for clip in clips:
            image = rendered.crop(clip)
            recognize = ocr.region if lines else ocr.image
            try:
                raster.extend(
                    raster_to_pdf(
                        line, converter, image.width, image.height, clip[:2], page_rotation=rotation
                    )
                    for line in recognize(image, page_number)
                )
            except (ValueError, RuntimeError, OSError):
                if not lines:
                    raise
                anchor = lines[0]
                lines[0] = Line(
                    anchor.text,
                    anchor.source | {"ocr_region_failed": True},
                    anchor.confidence,
                    anchor.table_parts,
                )
    return fuse_mixed_rows(lines, raster, rotation)


def pages(path: Path, ocr: OCR) -> Iterator[tuple[str, Callable[[], PageData]]]:
    """Yield one callable per page so the caller measures decoding and recognition."""
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("document byte budget")
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xls"}:
        yield suffix[1:], lambda: spreadsheet(path)
    elif suffix == ".pdf":
        pdfium = import_module("pypdfium2")

        with pdfium.PdfDocument(path) as pdf:
            if not 1 <= len(pdf) <= MAX_PAGES:
                raise ValueError("PDF page budget")
            for index in range(len(pdf)):
                with closing(pdf[index]) as page:

                    def inspect(page: Any = page, page_number: int = index + 1) -> PageData:
                        return pdf_extract(page, page_number, ocr), []

                    yield "pdf", inspect
    elif suffix in {".jpg", ".jpeg", ".png"}:

        def image_page() -> tuple[list[Line], list[dict[str, Any]]]:
            with Image.open(path, formats=["JPEG", "PNG"]) as image:
                if image.width * image.height > 12_000_000 or getattr(image, "n_frames", 1) != 1:
                    raise ValueError("image frame or pixel budget")
                orientation = image.getexif().get(274, 1)
                if not isinstance(orientation, int) or not 1 <= orientation <= 8:
                    orientation = 1
                displayed = ImageOps.exif_transpose(image).convert("RGB")
                lines = ocr.image(displayed, 1)
                return [
                    photograph_source(line, image.size, displayed.size, orientation)
                    for line in lines
                ], []

        yield "image", image_page
    else:
        raise ValueError("unsupported document format")
