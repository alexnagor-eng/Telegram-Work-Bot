"""One isolated production OCR child. No DB credentials or network access."""

from __future__ import annotations

import ctypes
import errno
import hashlib
import json
import os
import platform
import re
import resource
import socket
import sys
from decimal import Decimal
from importlib import import_module
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from defusedxml.ElementTree import fromstring

if TYPE_CHECKING:
    from scripts.m13_ocr.extract import COLUMN_LABELS, OCR, Line, pages, parse, spreadsheet
else:
    from extract import COLUMN_LABELS, OCR, Line, pages, parse, spreadsheet

MODEL_HASH = "e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225"
LIMIT = 16 * 1024**2


def linux_deny_network(parent: int) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, 9, 0, 0, 0) != 0 or os.getppid() != parent:
        raise RuntimeError("Unable to fence parser lifetime")
    if libc.prctl(38, 1, 0, 0, 0) != 0:
        raise RuntimeError("Unable to prevent new privileges")
    sec = ctypes.CDLL("libseccomp.so.2")
    sec.seccomp_init.argtypes = [ctypes.c_uint32]
    sec.seccomp_init.restype = ctypes.c_void_p
    sec.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    sec.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    sec.seccomp_load.argtypes = [ctypes.c_void_p]
    sec.seccomp_release.argtypes = [ctypes.c_void_p]
    context = sec.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
    if not context:
        raise RuntimeError("Unable to allocate parser filter")
    try:
        # The child inherits no open sockets. Disable io_uring as an alternative I/O interface.
        for syscall in (b"socket", b"socketpair", b"connect", b"io_uring_setup"):
            number = sec.seccomp_syscall_resolve_name(syscall)
            if number < 0 or sec.seccomp_rule_add(context, 0x00050000 | errno.EPERM, number, 0):
                raise RuntimeError("Unable to set parser filter")
        if sec.seccomp_load(context):
            raise RuntimeError("Unable to load parser filter")
    finally:
        sec.seccomp_release(context)


def isolate(parent: int) -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (100, 105))
    resource.setrlimit(resource.RLIMIT_FSIZE, (LIMIT, LIMIT))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if platform.system() == "Linux":
        resource.setrlimit(resource.RLIMIT_AS, (4 * 1024**3, 4 * 1024**3))
        linux_deny_network(parent)
    elif platform.system() != "Darwin":
        raise RuntimeError("Unsupported OCR sandbox")
    # Darwin uses sandbox-exec in the launcher. Fail closed if policy is absent.
    try:
        with socket.socket() as probe:
            probe.settimeout(1)
            probe.connect(("127.0.0.1", 9))
    except PermissionError:
        return
    except OSError as error:
        raise RuntimeError("OCR networking is not disabled") from error
    raise RuntimeError("OCR networking is not disabled")


def xlsx_numeric_lexemes(source: Path) -> dict[tuple[str, str], str]:
    sheet_ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    lexemes: dict[tuple[str, str], str] = {}
    with ZipFile(source) as archive:
        relations = {
            item.attrib["Id"]: item.attrib["Target"]
            for item in fromstring(archive.read("xl/_rels/workbook.xml.rels"))
            if item.get("TargetMode") != "External"
        }
        workbook = fromstring(archive.read("xl/workbook.xml"))
        for sheet in workbook.iter(sheet_ns + "sheet"):
            target = relations.get(sheet.attrib[rel_ns + "id"])
            if target is None:
                continue
            path = (
                PurePosixPath(target.removeprefix("/"))
                if target.startswith("/")
                else (PurePosixPath("xl") / target)
            )
            if path.parts[:2] != ("xl", "worksheets") or ".." in path.parts:
                continue
            for cell in fromstring(archive.read(str(path))).iter(sheet_ns + "c"):
                value = cell.findtext(sheet_ns + "v")
                if cell.get("t", "n") == "n" and cell.find(sheet_ns + "f") is None and value:
                    lexemes[sheet.attrib["name"], cell.attrib["r"]] = value
    return lexemes


def spreadsheet_decimal_lines(
    lines: list[Line], cells: list[dict[str, Any]], lexemes: dict[tuple[str, str], str]
) -> list[Line]:
    numeric = {}
    for item in cells:
        source = item["source"]
        key = (source["sheet"], source["cell"])
        if type(item["original"]) in (int, float):
            value = lexemes.get(key, str(item["original"]))
            if re.fullmatch(r"[+-]?[0-9]{1,90}(?:\.[0-9]{1,36})?(?:[eE][+-]?[0-9]{1,2})?", value):
                numeric[key] = value
                if key in lexemes:
                    item["original"] = value
    result = []
    for line in lines:
        parts = []
        for value, source in line.table_parts:
            if (
                source is not None
                and (raw := numeric.get((source["sheet"], source["cell"]))) is not None
            ):
                source = source | {"raw_numeric_text": raw}
                value = format(Decimal(raw), "f")
            parts.append((value, source))
        result.append(Line(line.text, line.source, line.confidence, tuple(parts)))
    return result


def check_engine(models: Path) -> tuple[str, str]:
    tesserocr = import_module("tesserocr")

    with (models / "rus" / "rus.traineddata").open("rb") as stream:
        model = hashlib.file_digest(stream, "sha256").hexdigest()
    engine_version = str(tesserocr.tesseract_version()).splitlines()[0]
    if model != MODEL_HASH or engine_version != "tesseract 5.5.4":
        raise RuntimeError("Unpinned OCR model or engine")
    return engine_version, model


def extract(source: Path, models: Path, expected_digest: str) -> dict[str, Any]:
    with source.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected_digest:
        raise ValueError("Invalid source digest")
    engine_version, model = check_engine(models)
    COLUMN_LABELS.update(
        {
            "manufacturer": r"производитель|изготовитель",
            "model": r"модель",
            "packaging": r"упаковка|тара",
            "conversion": r"пересч[её]т|коэффициент пересч[её]та",
            "batch": r"партия|номер партии",
            "serial": r"серийный номер|заводской номер",
        }
    )
    lines: list[Line] = []
    cells: list[dict[str, Any]] = []
    if source.suffix in {".xls", ".xlsx"}:
        if source.suffix == ".xlsx":
            with ZipFile(source) as archive:
                if any(
                    member.compress_type not in {ZIP_STORED, ZIP_DEFLATED}
                    for member in archive.infolist()
                ):
                    raise ValueError("Unsupported spreadsheet compression")
        lines, cells = spreadsheet(source)
        lexemes = xlsx_numeric_lexemes(source) if source.suffix == ".xlsx" else {}
        lines = spreadsheet_decimal_lines(lines, cells, lexemes)
    else:
        engine = OCR("tesseract", models)
        for _, read in pages(source, engine):
            part, sheet = read()
            lines.extend(part)
            cells.extend(sheet)
    result: dict[str, Any] = parse(lines)
    result.update(
        {
            "source_sha256": actual,
            "model_sha256": model,
            "lines": [line.field(line.text) for line in lines],
            "cells": cells,
            "engine": "tesseract",
            "engine_version": engine_version,
            "parser_version": hashlib.sha256(
                Path(__file__).with_name("extract.py").read_bytes()
                + b"\0"
                + Path(__file__).read_bytes()
            ).hexdigest(),
            "contract_version": 1,
        }
    )
    return result


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        _, _, models, parent = sys.argv
        isolate(int(parent))
        check_engine(Path(models))
        OCR("tesseract", Path(models))
        return
    source, model_root, output, digest, parent = sys.argv[1:]
    isolate(int(parent))
    try:
        check_engine(Path(model_root))
    except (OSError, RuntimeError, ImportError) as error:
        raise SystemExit(78) from error
    # Canonical JSON text preserves exact decimal strings and source markings.
    content = json.dumps(
        extract(Path(source), Path(model_root), digest),
        ensure_ascii=False,
        default=str,
        allow_nan=False,
    ).encode()
    if len(content) > LIMIT:
        raise ValueError("OCR result exceeds size limit")
    with Path(output).open("xb") as stream:
        stream.write(content)


if __name__ == "__main__":
    main()
