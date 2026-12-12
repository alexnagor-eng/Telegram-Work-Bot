"""Private, byte-preserving local storage for validated work-report photos."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import warnings
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from PIL import Image, UnidentifiedImageError

_CONTENT_TYPES = {
    "JPEG": ("image/jpeg", "jpg"),
    "PNG": ("image/png", "png"),
    "WEBP": ("image/webp", "webp"),
}


class PhotoValidationError(ValueError):
    """The supplied bytes are not safe M06 photo evidence."""


@dataclass(frozen=True)
class StoredPhoto:
    storage_key: str
    content_type: str
    size_bytes: int
    sha256: str
    width: int
    height: int


class PhotoStorage:
    def __init__(self, root: Path, max_bytes: int, max_pixels: int) -> None:
        configured_root = root.absolute()
        self._reject_symlink_components(configured_root)
        self.root = configured_root.resolve()
        self.max_bytes = max_bytes
        self.max_pixels = max_pixels
        repository = Path(__file__).resolve().parents[3]
        if self.root == repository or repository in self.root.parents:
            raise ValueError("Photo storage must be outside the source repository")
        if max_bytes <= 0 or max_pixels <= 0:
            raise ValueError("Photo limits must be positive")

    def path(self, key: str) -> Path:
        if re.fullmatch(r"[a-f0-9]{32}\.(jpg|png|webp)", key) is None:
            raise ValueError("Invalid photo storage key")
        path = self.root / key
        if path.is_symlink():
            raise ValueError("Photo storage symlinks are forbidden")
        return path

    def store(self, content: bytes) -> StoredPhoto:
        if not content:
            raise PhotoValidationError("Photo is empty")
        if len(content) > self.max_bytes:
            raise PhotoValidationError("Photo exceeds configured size limit")
        content_type, suffix, width, height = self._inspect(content)
        digest = hashlib.sha256(content).hexdigest()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.root.is_symlink():
            raise ValueError("Photo storage root symlink is forbidden")
        key = f"{uuid4().hex}.{suffix}"
        target = self.path(key)
        descriptor, temporary_name = tempfile.mkstemp(dir=self.root, prefix=".pending-")
        temporary = Path(temporary_name)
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
            temporary.unlink(missing_ok=True)
        return StoredPhoto(key, content_type, len(content), digest, width, height)

    @staticmethod
    def _reject_symlink_components(path: Path) -> None:
        current = path
        while current != current.parent:
            if current.exists() and current.is_symlink():
                raise ValueError("Photo storage symlinks are forbidden")
            current = current.parent

    def read(self, key: str, sha256: str) -> bytes:
        content = self.path(key).read_bytes()
        if hashlib.sha256(content).hexdigest() != sha256:
            raise PhotoValidationError("Stored photo integrity check failed")
        return content

    def discard_uncommitted(self, key: str) -> None:
        """Remove only a file whose metadata transaction did not commit."""
        self.path(key).unlink(missing_ok=True)

    def _inspect(self, content: bytes) -> tuple[str, str, int, int]:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(BytesIO(content)) as image:
                    image_format = image.format
                    width, height = image.size
                    if image_format not in _CONTENT_TYPES:
                        raise PhotoValidationError("Decoded photo format is not allowed")
                    if width <= 0 or height <= 0 or width * height > self.max_pixels:
                        raise PhotoValidationError("Photo dimensions exceed configured limit")
                    image.verify()
                self._require_exact_container(content, image_format)
                with Image.open(BytesIO(content)) as decoded:
                    decoded.load()
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
            raise PhotoValidationError("Photo decompression limit exceeded") from error
        except (UnidentifiedImageError, OSError, SyntaxError) as error:
            raise PhotoValidationError("Photo content is malformed or unsupported") from error
        content_type, suffix = _CONTENT_TYPES[image_format]
        return content_type, suffix, width, height

    @staticmethod
    def _require_exact_container(content: bytes, image_format: str) -> None:
        if image_format == "JPEG" and not content.endswith(b"\xff\xd9"):
            raise PhotoValidationError("JPEG has trailing or incomplete data")
        if image_format == "PNG" and not content.endswith(b"\x00\x00\x00\x00IEND\xaeB`\x82"):
            raise PhotoValidationError("PNG has trailing or incomplete data")
        if image_format == "WEBP" and (
            len(content) < 12
            or content[:4] != b"RIFF"
            or content[8:12] != b"WEBP"
            or int.from_bytes(content[4:8], "little") + 8 != len(content)
        ):
            raise PhotoValidationError("WebP has trailing or incomplete data")
