"""Render documentary snapshots as separate, unsigned inspection forms."""

from datetime import UTC, datetime
from io import BytesIO
from os import getenv

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter
from PIL import Image, ImageDraw, ImageFont

from telegram_work_bot.materials.journal import Snapshot

SP_PROFILE = "SP_543_2024_APPENDIX_G"
SP_TITLE = (
    "Приложение Г",
    "(рекомендуемое)",
    "ТИПОВАЯ ФОРМА ЖУРНАЛА",
    "ВХОДНОГО КОНТРОЛЯ И КОНТРОЛЯ КАЧЕСТВА ПОЛУЧАЕМЫХ ДЕТАЛЕЙ,",
    "МАТЕРИАЛОВ, ИЗДЕЛИЙ, КОНСТРУКЦИЙ И ОБОРУДОВАНИЯ",
    "Журнал",
    "входного контроля и контроля качества получаемых деталей,",
    "материалов, изделий, конструкций и оборудования",
)
SP = (
    "N п.п.",
    "Дата доставки",
    "Наименование деталей, материалов, изделий, конструкций, оборудования",
    "Количество",
    "Поставщик",
    "Наименование и номер документа изготовителя",
    "Результат проверки сопроводительных документов изготовителя и визуального осмотра "
    "на соответствие требованиям утвержденной проектной документации "
    "и соответствующим документам по стандартизации",
    "Решение о необходимости проведения инструментального контроля",  # noqa: RUF001 — exact normative wording
    "Результат инструментального контроля",
    "Подпись лица, осуществляющего контроль со стороны лица, осуществляющего строительство, "  # noqa: RUF001 — exact normative wording
    "и застройщика (технического заказчика)",
)
SP_CLOSING = (
    "В журнале пронумеровано и прошнуровано _____ страниц",  # noqa: RUF001 — exact normative wording
    '"__" __________ 20__ г.',  # noqa: RUF001 — exact normative wording
    "___________________________________________________________________________",
    "(должность, фамилия, инициалы и подпись руководителя организации, выдавшего журнал)",
    "М.П.",  # noqa: RUF001 — seal placeholder from source
)
SP_WIDTHS = (50, 125, 235, 118, 128, 176, 286, 164, 164, 214)

GOST = (
    "Дата поступления",
    "Номер вагона (автомашины)",
    "Поставщик",
    "Наименование продукции",
    "Сертификат качества (паспорт, сертификат и т.д.)",
    "Вид упаковки",
    "Масса, партия, номер",  # noqa: RUF001 — verified Russian label
    "Дата изготовления",
    "Место отбора образца (выборки или пробы)",
    "Дата отбора образца (выборки или пробы)",
    "Заключение о качестве, подпись лица, ответственного за верификацию",  # noqa: RUF001 — verified Russian label
)
INTERNAL = (
    "№ записи",
    "Дата поставки",
    "Материал",
    "Поставщик",
    "Количество",
    "Документы",
    "Решение",
    "Примечание",
    "Партия, серийный номер",
    "Дата проверки",
    "Контроль подрядчика",
    "Контроль заказчика",
    "Инструментальный протокол",
    "Основания и фото",
    "Несоответствие",
    "Причина решения",
)
STATUS = {"APPROVED": "Допущено", "HOLD": "Приостановлено", "REJECTED": "Отклонено"}
UNKNOWN = {
    "UNKNOWN": "Не установлено",  # noqa: RUF001 — Russian label
    "MISSING": "Отсутствует",
    "NOT_APPLICABLE": "Не применимо",  # noqa: RUF001 — Russian label
}


class JournalExportLimit(ValueError):
    """The printable snapshot exceeds the bounded renderer capacity."""


def field(values: dict[str, object], key: str) -> str:
    value = values.get(key)
    if isinstance(value, dict):
        state = str(value["state"])
        return str(value["text"]) if state == "KNOWN" else UNKNOWN[state]
    return UNKNOWN["UNKNOWN"]


def _headers(snapshot: Snapshot) -> tuple[list[str], tuple[str, ...]]:
    profile = snapshot.profile
    if profile == "GOST_24297_2013_APPENDIX_A":
        return [
            "Приложение А (справочное)",  # noqa: RUF001 — verified Russian label
            "Форма журнала верификации закупленной продукции",
            "Журнал верификации закупленной продукции",
        ], GOST
    if profile == SP_PROFILE:
        documents: list[object] = []
        if snapshot.cover_documents is not None:
            documents.extend(snapshot.cover_documents)
        else:
            documents.extend(row["document"] for row in snapshot.rows)

        def cover(key: str, blank: str, section: str = "fields") -> str:
            verified: set[str] = set()
            states: set[str] = set()
            for document in documents:
                assert isinstance(document, dict)
                data = document.get(section, {})
                assert isinstance(data, dict)
                if (value := data.get(key)) is None:
                    continue
                if section == "facts":
                    verified.add(str(value))
                elif isinstance(value, dict) and value.get("state") == "KNOWN":
                    verified.add(str(value["text"]))
                else:
                    states.add(field(data, key))
            if len(verified) > 1:
                raise JournalExportLimit(f"Conflicting verified SP cover field: {key}")
            if verified:
                return next(iter(verified))
            return next(iter(states)) if len(states) == 1 else blank

        return [
            *SP_TITLE,
            f"Наименование объекта {cover('object_name', '___________________________', 'facts')}",
            "Адрес объекта "
            f"{cover('object_address', '__________________________________', 'facts')}",
            "Наименование строительной организации "
            f"{cover('construction_organization', '__________')}",
            f"Начат {cover('journal_opened', '__________ 20__ г.')}",  # noqa: RUF001 — exact normative wording
            f"Окончен {cover('journal_closed', '__________ 20__ г.')}",  # noqa: RUF001 — exact normative wording
        ], SP
    return ["Внутренний расширенный журнал входного контроля"], INTERNAL


def _row(revision: dict[str, object], profile: str) -> list[str]:
    document = revision["document"]
    assert isinstance(document, dict)
    facts, values = document["facts"], document["fields"]
    assert isinstance(facts, dict) and isinstance(values, dict)
    docs = facts.get("document_checks") or {}
    references = "; ".join(str(item["evidence"]["reference"]) for item in docs.values())
    if "document_reference" in values:
        references = field(values, "document_reference")
    date = str(facts.get("delivery_date") or UNKNOWN["UNKNOWN"])
    supplier = str(facts.get("supplier") or UNKNOWN["UNKNOWN"])
    material = str(facts.get("material") or UNKNOWN["UNKNOWN"])
    disposition = STATUS.get(str(facts.get("disposition")), UNKNOWN["UNKNOWN"])
    if profile == SP_PROFILE:
        observations = facts.get("checks") or {}

        def outcome(observation: dict[str, object]) -> str:
            return "пройден" if observation.get("passed") is True else "не пройден"

        checks = []
        critical_failures = []
        for key, label in (
            ("design", "Проектная документация"),
            ("specification", "Спецификация"),
            ("visual", "Визуальный осмотр"),
        ):
            observation = observations.get(key)
            if isinstance(observation, dict):
                checks.append(
                    (
                        observation["passed"] is True,
                        f"{label}: {outcome(observation)} ({observation['reference']})",
                    )
                )
                if observation["passed"] is not True:
                    critical_failures.append(label)
            elif key == "visual":
                checks.append((True, f"{label}: {UNKNOWN['UNKNOWN']}"))
        checks.extend(
            (item["passed"] is True, f"{label}: {outcome(item)}") for label, item in docs.items()
        )
        if not docs:
            checks.append((True, f"Сопроводительные документы: {UNKNOWN['UNKNOWN']}"))
        checks.sort(key=lambda check: check[0])
        report = [result for _, result in checks]
        if critical_failures:
            report.insert(0, "Несоответствия: " + "; ".join(critical_failures))
        instrumental = facts.get("instrumental")
        required = facts.get("instrumental_required")
        return [
            str(revision["number"]),
            date,
            material,
            f"{facts.get('quantity') or '—'} {facts.get('unit') or ''}".strip(),
            supplier,
            references or UNKNOWN["UNKNOWN"],
            "; ".join(report),
            "Да" if required is True else "Нет" if required is False else UNKNOWN["UNKNOWN"],
            " / ".join(
                str(value)
                for value in (
                    outcome(instrumental),
                    instrumental["method"],
                    instrumental["results"],
                    instrumental["protocol"],
                )
            )
            if isinstance(instrumental, dict)
            else UNKNOWN["UNKNOWN"],
            "",
        ]
    if profile == "GOST_24297_2013_APPENDIX_A":
        packaging = field(values, "packaging")
        mass_batch = " / ".join(
            [field(values, "mass"), str(facts.get("batch") or "—"), str(facts.get("serial") or "—")]
        )
        return [
            date,
            field(values, "vehicle"),
            supplier,
            material,
            references or UNKNOWN["UNKNOWN"],
            packaging,
            mass_batch,
            field(values, "manufacturing_date"),
            field(values, "sampling_place"),
            field(values, "sampling_date"),
            f"{disposition}\nПодпись: _________________",  # noqa: RUF001 — verified Russian label
        ]
    return [
        str(revision["number"]),
        date,
        material,
        supplier,
        f"{facts.get('quantity') or '—'} {facts.get('unit') or ''}".strip(),
        references or UNKNOWN["UNKNOWN"],
        disposition,
        field(values, "remarks"),
        " / ".join(str(facts.get(key) or "—") for key in ("batch", "serial")),
        str(facts.get("inspected_at") or "—"),
        str(facts.get("inspector") or "—"),
        str(facts.get("customer") or "—"),
        str((facts.get("instrumental") or {}).get("protocol", "—")),
        "; ".join(
            str(item["reference"])
            for kind in ("evidence", "photographs")
            for item in facts.get(kind, [])
        )
        or "—",
        str((facts.get("nonconformity") or {}).get("defect", "—")),
        str(facts.get("inspection_reason") or "—"),
    ]


def _workbook(
    titles: list[str],
    columns: tuple[str, ...],
    rows: list[list[str]],
    snapshot: Snapshot,
    timestamp: str,
) -> bytes:
    book = Workbook()
    active = book.active
    assert active is not None
    active.title = "Журнал"
    for index, title in enumerate(titles, 1):
        active.merge_cells(start_row=index, start_column=1, end_row=index, end_column=len(columns))
        cell = active.cell(index, 1, title)
        cell.font = Font(bold=True)
        alignment = "center"
        if snapshot.profile == SP_PROFILE:
            alignment = (
                "right" if index in (1, 2, 12, 13) else "left" if index in (9, 10, 11) else "center"
            )
            active.row_dimensions[index].height = 20 * max(1, (len(title) + 119) // 120)
        cell.alignment = Alignment(horizontal=alignment, wrap_text=True)
    label_row = len(titles) + 2
    side = Side(style="thin")
    grid_border = Border(top=side, bottom=side, left=side, right=side)
    for index, title in enumerate(columns, 1):
        active.column_dimensions[get_column_letter(index)].width = (
            SP_WIDTHS[index - 1] / 7 if snapshot.profile == SP_PROFILE else 23
        )
        cell = active.cell(label_row, index, title)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        if snapshot.profile == SP_PROFILE:
            cell.border = grid_border
    active.row_dimensions[label_row].height = 132 if snapshot.profile == SP_PROFILE else 72
    numbering = snapshot.profile == "GOST_24297_2013_APPENDIX_A"
    if numbering:
        for index in range(1, len(columns) + 1):
            active.cell(label_row + 1, index, index)
    data_at = label_row + 1 + numbering
    for index, values in enumerate(rows, data_at):
        active.row_dimensions[index].height = min(
            210, 16 * max(2, max(len(v) // 22 for v in values))
        )
        for column, value in enumerate(values, 1):
            cell = active.cell(index, column, value)
            cell.data_type = "s"
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if snapshot.profile == SP_PROFILE:
                cell.border = grid_border
    if snapshot.profile == SP_PROFILE:
        for index, label in enumerate(SP_CLOSING, data_at + max(1, len(rows)) + 1):
            active.merge_cells(
                start_row=index, start_column=1, end_row=index, end_column=len(columns)
            )
            active.cell(index, 1, label)
    active.freeze_panes = f"A{data_at}"
    props = active.sheet_properties.pageSetUpPr
    assert props is not None
    props.fitToPage = True
    active.page_setup.orientation = "landscape"
    active.page_setup.fitToWidth = 1
    if snapshot.profile == SP_PROFILE:
        active.page_setup.paperSize = active.PAPERSIZE_A4
        active.page_setup.fitToHeight = 0
        active.print_title_rows = f"{label_row}:{label_row}"
    manifest = book.create_sheet("Сведения о редакции")  # noqa: RUF001 — verified Russian label
    manifest.append(
        [
            "Без подписей",
            snapshot.profile,
            "Редакция шаблона 1",
            timestamp,
            f"Срез журнала {snapshot.as_of}",
        ]
    )
    manifest.append(
        ["Номер записи", "Стабильный идентификатор", "Номер версии", "Идентификатор версии"]
    )
    for row in snapshot.rows:
        manifest.append([row["number"], str(row["entry_id"]), row["version"], str(row["id"])])
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def _pdf(
    titles: list[str],
    columns: tuple[str, ...],
    rows: list[list[str]],
    snapshot: Snapshot,
    timestamp: str,
    page_from: int,
    page_count: int,
) -> tuple[bytes, int]:
    font_file = getenv("MATERIALS_JOURNAL_FONT", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    font = ImageFont.truetype(font_file, 17)
    is_sp = snapshot.profile == SP_PROFILE
    body_bottom = 1150 if is_sp else 1070
    paper_height = 1230 if is_sp else 1150
    pages: list[Image.Image] = []
    widths = (
        SP_WIDTHS
        if snapshot.profile == SP_PROFILE
        else ((1740 - 80) // len(columns),) * len(columns)
    )

    def wrap(value: str, limit: int) -> list[str]:
        lines = []
        for paragraph in value.splitlines():
            line = ""
            for word in paragraph.split():
                proposed = f"{line} {word}" if line else word
                if font.getlength(proposed) > limit:
                    if line:
                        lines.append(line)
                    line = ""
                    for char in word:
                        if font.getlength(line + char) > limit:
                            lines.append(line)
                            line = char
                        else:
                            line += char
                else:
                    line = proposed
            lines.append(line)
        return lines

    page_number = 0

    def start() -> tuple[ImageDraw.ImageDraw | None, int]:
        nonlocal page_number
        page_number += 1
        y = 28
        lines = [
            (index, line) for index, title in enumerate(titles, 1) for line in wrap(title, 1620)
        ]
        if not page_from <= page_number < page_from + page_count:
            return None, y + 27 * len(lines) + 10
        page = Image.new("RGB", (1740, paper_height), "white")
        pages.append(page)
        draw = ImageDraw.Draw(page)
        for index, line in lines:
            x, anchor = 40, "lt"
            if snapshot.profile == SP_PROFILE:
                if index in (1, 2, 12, 13):
                    x, anchor = 1700, "rt"
                elif 3 <= index <= 8:
                    x, anchor = 870, "mt"
            draw.text((x, y), line, anchor=anchor, font=font, fill="black")
            y += 27
        draw.text(
            (40, body_bottom + 25),
            f"Без подписей. {snapshot.profile} / 1 / {timestamp} / "
            f"{snapshot.as_of} / стр. {page_number}",
            font=font,
            fill="black",
        )
        return draw, y + 10

    def grid(draw: ImageDraw.ImageDraw | None, cells: list[list[str]], y: int) -> int:
        height = 22 * max(1, *(len(lines) for lines in cells)) + 12
        if draw is None:
            return y + height
        x = 40
        for width, lines in zip(widths, cells, strict=True):
            draw.rectangle((x, y, x + width, y + height), outline="black")
            for row, line in enumerate(lines):
                draw.text((x + 4, y + 4 + row * 22), line, font=font, fill="black")
            x += width
        return y + height

    def page() -> tuple[ImageDraw.ImageDraw | None, int]:
        draw, y = start()
        y = grid(
            draw,
            [wrap(header, width - 12) for header, width in zip(columns, widths, strict=True)],
            y,
        )
        if snapshot.profile == "GOST_24297_2013_APPENDIX_A":
            y = grid(draw, [[str(number)] for number in range(1, len(columns) + 1)], y)
        return draw, y

    draw, y = page()
    row_chunk = min(22, (body_bottom - y - 12) // 22)
    if row_chunk < 1:
        raise JournalExportLimit("Journal header exceeds the printable page")
    for row in rows:
        cells = [wrap(value, width - 12) for value, width in zip(row, widths, strict=True)]
        for offset in range(0, max(1, *(len(lines) for lines in cells)), row_chunk):
            chunk = [lines[offset : offset + row_chunk] for lines in cells]
            height = 22 * max(1, *(len(lines) for lines in chunk)) + 12
            if y + height > body_bottom:
                draw, y = page()
            y = grid(draw, chunk, y)
    if snapshot.profile == SP_PROFILE:
        if y + len(SP_CLOSING) * 27 + 20 > body_bottom:
            draw, y = start()
        if draw is not None:
            for index, line in enumerate(SP_CLOSING, 1):
                draw.text((40, y + index * 27), line, font=font, fill="black")
    if not pages:
        raise JournalExportLimit("Requested PDF page is outside the journal")
    output = BytesIO()
    sizing = {"resolution": 149} if is_sp else {}
    pages[0].save(output, "PDF", save_all=True, append_images=pages[1:], **sizing)
    for image in pages:
        image.close()
    return output.getvalue(), page_number


def render(
    snapshot: Snapshot,
    format: str,
    *,
    page_from: int = 1,
    page_count: int = 12,
) -> tuple[bytes, dict[str, object]]:
    titles, columns = _headers(snapshot)
    timestamp = datetime.now(UTC).isoformat()
    rows = [_row(row, snapshot.profile) for row in snapshot.rows]
    if snapshot.profile == SP_PROFILE:
        rows.extend([[""] * len(columns) for _ in range(max(0, 2 - len(rows)))])
    metadata: dict[str, object] = {
        "template_id": snapshot.profile,
        "template_revision": 1,
        "exported_at": timestamp,
        "signed": False,
    }
    if format == "pdf":
        if page_from < 1 or not 1 <= page_count <= 24:
            raise JournalExportLimit("Invalid page range")
        result, total = _pdf(titles, columns, rows, snapshot, timestamp, page_from, page_count)
        metadata.update(
            page_from=page_from, page_to=min(total, page_from + page_count - 1), page_total=total
        )
        return result, metadata
    return _workbook(titles, columns, rows, snapshot, timestamp), metadata
