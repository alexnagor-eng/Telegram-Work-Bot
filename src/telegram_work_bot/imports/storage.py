"""Local immutable files; generated keys only, atomic publish without replacement."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path
from uuid import uuid4


class ImportStorage:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        repository = Path(__file__).resolve().parents[3]
        if self.root == repository or repository in self.root.parents:
            raise ValueError("Import storage must be outside the source repository")

    def path(self, key: str) -> Path:
        if re.fullmatch(r"[a-f0-9]{32}\.(xlsx|json)", key) is None:
            raise ValueError("Invalid storage key")
        path = self.root / key
        if path.is_symlink():
            raise ValueError("Storage symlinks are forbidden")
        return path

    def write(self, content: bytes, suffix: str = "xlsx") -> str:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        key = f"{uuid4().hex}.{suffix}"
        target = self.path(key)
        descriptor, temporary = tempfile.mkstemp(dir=self.root, prefix=".pending-")
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.link(temporary, target)
            directory = os.open(self.root, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            os.unlink(temporary)
        return key

    def read(self, key: str, sha256: str | None = None) -> bytes:
        content = self.path(key).read_bytes()
        if sha256 is not None and hashlib.sha256(content).hexdigest() != sha256:
            raise ValueError("Stored source integrity check failed")
        return content
