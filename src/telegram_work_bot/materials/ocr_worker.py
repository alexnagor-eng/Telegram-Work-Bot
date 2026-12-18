"""Single-job worker; PostgreSQL transactions never surround inference."""

from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import platform
import signal
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

from telegram_work_bot.core.database import session_scope
from telegram_work_bot.materials.ocr_contract import MAX_RESULT
from telegram_work_bot.materials.ocr_queue import Claim, OcrConflict, claim, original, publish

LOG = logging.getLogger(__name__)


class WorkerUnavailable(RuntimeError):
    """The pinned engine or runtime is temporarily unavailable."""


def launch(parser: Path, root: Path, arguments: list[str]) -> int:
    bootstrap = (
        "import runpy,sys; p=sys.argv.pop(1); "
        "sys.path.insert(0,p.rsplit('/',1)[0]); runpy.run_path(p,run_name='__main__')"
    )
    command = [
        os.environ.get("OCR_PYTHON", sys.executable),
        "-I",
        "-B",
        "-c",
        bootstrap,
        str(parser.resolve(strict=True)),
        *arguments,
        str(os.getpid()),
    ]
    if platform.system() == "Darwin":
        profile = (
            "(version 1) (allow default) (deny network*) (deny file-write*) "
            f'(allow file-write* (subpath {json.dumps(str(root))}) (literal "/dev/null"))'
        )
        command = ["/usr/bin/sandbox-exec", "-p", profile, *command]
    environment = {
        "HOME": str(root),
        "TMPDIR": str(root),
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "OMP_NUM_THREADS": "4",
        "OMP_THREAD_LIMIT": "4",
        "OPENBLAS_NUM_THREADS": "4",
        "VECLIB_MAXIMUM_THREADS": "4",
    }
    with subprocess.Popen(
        command,
        env=environment,
        cwd=root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as process:
        try:
            return process.wait(timeout=120)
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=10)


def preflight(parser: Path, models: Path) -> None:
    with TemporaryDirectory(prefix="twb-ocr-check-") as directory:
        if launch(parser, Path(directory).resolve(), ["--check", str(models)]) != 0:
            raise WorkerUnavailable("The pinned OCR engine, model or sandbox is unavailable")


def run_extraction(work: Claim, content: bytes, parser: Path, models: Path) -> dict[str, object]:
    if work.format not in {"pdf", "xlsx", "xls", "jpg", "png"}:
        raise ValueError("Unsupported queued document format")
    with TemporaryDirectory(prefix="twb-ocr-") as directory:
        root = Path(directory).resolve()
        source = root / f"source.{work.format}"
        target = root / "result.json"
        source.write_bytes(content)
        code = launch(parser, root, [str(source), str(models), str(target), work.sha256])
        if code == 78:
            raise WorkerUnavailable("Pinned model became unavailable")
        if code or not target.is_file() or target.stat().st_size > MAX_RESULT:
            raise ValueError("OCR child failed")
        result = json.loads(target.read_bytes())
        if not isinstance(result, dict):
            raise ValueError("Invalid OCR result")
        return cast(dict[str, object], result)


async def work_once(parser: Path, models: Path) -> bool:
    async with session_scope() as session:
        work = await claim(session)
    if work is None:
        return False
    result = None
    retry = False
    unavailable = False
    try:
        async with session_scope() as session:
            content = await original(session, work.document_id, work.sha256)
        result = await asyncio.to_thread(run_extraction, work, content, parser, models)
    except WorkerUnavailable:
        retry = unavailable = True
    except subprocess.TimeoutExpired:
        retry = True
    except (ValueError, RuntimeError, OSError):
        # Do not log filenames or untrusted parser output.
        LOG.warning("OCR processing failed for document %s", work.document_id)
    try:
        async with session_scope() as session:
            try:
                await publish(session, work, result, retry=retry)
            except ValueError as error:
                if isinstance(error, OcrConflict):
                    raise
                await publish(session, work, None)
    except OcrConflict:
        LOG.info("Discarded expired or cancelled OCR result for %s", work.document_id)
    if unavailable:
        raise WorkerUnavailable("The model became unavailable after a claim")
    return True


async def run() -> None:
    parser = Path(os.environ["OCR_PARSER"])
    models = Path(os.environ["OCR_MODELS"])
    if platform.system() == "Linux":
        # Prevent child processes from reading the worker's credential environment via /proc.
        if ctypes.CDLL(None).prctl(4, 0, 0, 0, 0):
            raise RuntimeError("Unable to protect OCR parent environment")
    await asyncio.to_thread(preflight, parser, models)
    while True:
        if not await work_once(parser, models):
            await asyncio.sleep(2)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(run())
    except Exception as error:
        LOG.error("OCR worker stopped (%s)", type(error).__name__)
        raise SystemExit(1) from None
