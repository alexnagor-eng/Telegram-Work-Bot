"""Render authorized internal inspection snapshots without application signatures."""

from io import BytesIO
from os import getenv
from textwrap import wrap

from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont

TITLE = "Внутренний журнал входного контроля. Без подписей."
COLUMNS = (
    "№",
    "Дата поставки",
    "Материал, изделие, оборудование",
    "Количество",
    "Поставщик",
    "Документы изготовителя",
    "Документарный и визуальный контроль",
    "Требуется инструментальный контроль",
    "Инструментальный контроль",
    "Контроль подрядчика",
    "Контроль заказчика",
    "Решение",
    "Примечание",
)
DISPOSITIONS = {"APPROVED": "Допущено", "HOLD": "Приостановлено", "REJECTED": "Отклонено"}
CHECKS = {
    "design": "проект",
    "specification": "спецификация",
    "manufacturer": "изготовитель",
    "model": "модель",
    "marking": "маркировка",
    "quantity": "количество",
    "completeness": "комплектность",
    "visual": "визуальный осмотр",
    "storage_conditions": "условия хранения",
}


def records(rows: list[dict[str, object]], offset: int) -> list[list[str]]:
    result = []
    for index, row in enumerate(rows, offset + 1):
        payload = row.get("payload")
        assert isinstance(payload, dict)
        documents = payload.get("document_checks") or {}
        checks = payload.get("checks") or {}
        checks_result = [
            f"{CHECKS.get(name, name)}: {'пройден' if item['passed'] else 'не пройден'} "
            f"({item['reference']})"
            for name, item in checks.items()
        ]
        instrument = payload.get("instrumental") or {}
        required = payload.get("instrumental_required")
        result.append(
            [
                str(index),
                str(row.get("delivery_date") or "—"),
                str(row.get("material") or "—"),
                f"{row.get('quantity') or '—'} {row.get('unit') or ''}".strip(),
                str(row.get("supplier") or "—"),
                "; ".join(
                    f"{key}: {value['evidence']['reference']} "
                    f"({'пройден' if value['passed'] else 'не пройден'})"
                    for key, value in documents.items()
                )
                or "—",
                "; ".join(checks_result) or "—",
                "Да" if required is True else "Нет" if required is False else "Не определено",  # noqa: RUF001 — Russian journal label
                " / ".join(
                    [
                        "пройден" if instrument["passed"] else "не пройден",
                        *(str(instrument[key]) for key in ("method", "results", "protocol")),
                    ]
                )
                if instrument
                else "—",
                str(payload.get("actor_name") or row.get("actor_id") or "—"),
                str(payload.get("customer_actor_name") or payload.get("customer_actor_id") or "—"),
                DISPOSITIONS.get(str(payload.get("disposition")), "—"),
                str(payload.get("reason") or "—"),
            ]
        )
    return result


EXTRA = (
    "№",
    "Основания",
    "Фото",
    "Несоответствие",
    "Срок и действие",
    "Партия, серийный номер",
    "Основания повторной проверки",
    "Идентификатор решения",
    "Предыдущее решение",
)


def management(rows: list[dict[str, object]], offset: int) -> list[list[str]]:
    result = []
    for index, row in enumerate(rows, offset + 1):
        payload = row.get("payload")
        assert isinstance(payload, dict)
        finding = payload.get("nonconformity") or {}
        result.append(
            [
                str(index),
                "; ".join(
                    f"{item['reference']} ({item['source']})"
                    for item in payload.get("evidence", [])
                ),
                "; ".join(
                    f"{item['reference']} ({item['source']})"
                    for item in payload.get("photographs", [])
                ),
                str(finding.get("defect", "")),
                " / ".join(
                    str(finding[key])
                    for key in ("responsible_party", "deadline", "corrective_action", "evidence")
                    if key in finding
                ),
                " / ".join(str(row[key]) for key in ("batch", "serial") if row.get(key)),
                "; ".join(
                    " / ".join(
                        str(value)
                        for value in (
                            record["decision_id"],
                            record["resolution_id"],
                            record["actor"],
                            record["time"],
                            record["reason"],
                            record["evidence"]["reference"],
                        )
                    )
                    for record in payload.get("resolved_findings", [])
                ),
                str(row.get("id") or ""),
                str(row.get("predecessor_id") or ""),
            ]
        )
    return result


def workbook(rows: list[dict[str, object]], offset: int) -> bytes:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Входной контроль"
    sheet.append([TITLE])
    sheet.append(list(COLUMNS))
    for row_index, row in enumerate(records(rows, offset), 3):
        for column, value in enumerate(row, 1):
            cell = sheet.cell(row_index, column, value)
            cell.data_type = "s"
    sheet.freeze_panes = "D3"
    extra = book.create_sheet("Управленческие сведения")
    extra.append(list(EXTRA))
    for row_index, row in enumerate(management(rows, offset), 2):
        for column, value in enumerate(row, 1):
            extra.cell(row_index, column, value).data_type = "s"
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def pdf(rows: list[dict[str, object]], offset: int) -> bytes:
    font_file = getenv(
        "MATERIALS_JOURNAL_FONT",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    )
    font = ImageFont.truetype(font_file, 17)
    pages: list[Image.Image] = []

    def make_page() -> tuple[ImageDraw.ImageDraw, int]:
        page = Image.new("RGB", (850, 1100), "white")
        pages.append(page)
        draw = ImageDraw.Draw(page)
        draw.text((40, 35), TITLE, fill="black", font=font)
        return draw, 76

    draw, y = make_page()
    combined = zip(records(rows, offset), management(rows, offset), strict=True)
    for entry, supplementary in combined:
        lines = list(zip(COLUMNS, entry, strict=True))
        lines.append(("Управленческие сведения", ""))
        lines.extend(zip(EXTRA[1:], supplementary[1:], strict=True))
        for label, value in lines:
            for line in wrap(f"{label}: {value}", width=69):
                if y > 1045:
                    draw, y = make_page()
                draw.text((40, y), line, fill="black", font=font)
                y += 24
        y += 20
    output = BytesIO()
    pages[0].save(output, "PDF", save_all=True, append_images=pages[1:])
    for page in pages:
        page.close()
    return output.getvalue()
