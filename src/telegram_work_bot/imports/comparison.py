"""Conservative one-to-one version matching; all changed fields retained."""

from __future__ import annotations

from collections import defaultdict
from uuid import UUID

from telegram_work_bot.imports.schemas import Candidate

CLASSIFICATION = {
    "name": "NAME_CHANGED",
    "planned_quantity": "VOLUME_CHANGED",
    "raw_unit": "UNIT_CHANGED",
    "unit_id": "UNIT_CHANGED",
    "unit_price": "PRICE_CHANGED",
    "amount": "COST_CHANGED",
}


def compare(
    rows: list[Candidate],
    previous: dict[UUID, Candidate],
    manual: dict[int, UUID],
    new_rows: set[int] | None = None,
) -> list[UUID]:
    confirmed_new = new_rows or set()
    by_code: dict[str, list[UUID]] = defaultdict(list)
    by_hash: dict[str, list[UUID]] = defaultdict(list)
    for identifier, old in previous.items():
        code = old.values.get("external_code")
        if code:
            by_code[code].append(identifier)
        by_hash[old.row_hash].append(identifier)
    active = {row.excel_row_number for row in rows if not row.excluded}
    if not confirmed_new <= active or confirmed_new & manual.keys():
        raise ValueError("New row disposition must identify active, unmatched rows")
    if not manual.keys() <= active or not set(manual.values()) <= previous.keys():
        raise ValueError("Manual match must link active rows to the based-on document version")
    if len(set(manual.values())) != len(manual):
        raise ValueError("A previous row cannot be matched twice")
    proposed: dict[int, UUID] = dict(manual)
    for row in rows:
        row.previous_source_row_id = None
        row.change_type = "NEW"
        row.match_method = "NONE"
        row.changed_fields = []
        if row.excel_row_number in confirmed_new:
            code = row.values.get("external_code")
            if (code and by_code.get(code)) or by_hash.get(row.row_hash):
                raise ValueError("Explicit NEW cannot override an existing code or row hash match")
            row.match_method = "MANUAL"
            continue
        if row.excluded or row.excel_row_number in manual:
            continue
        code = row.values.get("external_code")
        matches = by_code.get(code, []) if code else []
        if not matches:
            matches = by_hash.get(row.row_hash, [])
        if len(matches) == 1:
            proposed[row.excel_row_number] = matches[0]
        elif len(matches) > 1 or (previous and not code):
            row.change_type = "MANUAL_MATCH_REQUIRED"
    reverse: dict[UUID, list[int]] = defaultdict(list)
    for number, identifier in proposed.items():
        reverse[identifier].append(number)
    matched: set[UUID] = set()
    for row in rows:
        matched_id = proposed.get(row.excel_row_number)
        if matched_id is None:
            continue
        if len(reverse[matched_id]) > 1:
            if row.excel_row_number not in manual:
                row.change_type = "MANUAL_MATCH_REQUIRED"
                continue
            # Explicit manual choice takes precedence over an automatic candidate.
        old = previous[matched_id]
        row.previous_source_row_id = matched_id
        row.match_method = "MANUAL" if row.excel_row_number in manual else "AUTO"
        row.changed_fields = sorted(
            key
            for key in row.values.keys() | old.values.keys()
            if row.values.get(key) != old.values.get(key)
        )
        row.change_type = next(
            (CLASSIFICATION[key] for key in CLASSIFICATION if key in row.changed_fields),
            "MANUAL_MATCH_REQUIRED" if row.changed_fields else "UNCHANGED",
        )
        matched.add(matched_id)
    return sorted(previous.keys() - matched, key=str)
