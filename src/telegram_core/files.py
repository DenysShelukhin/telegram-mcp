"""File validation and trusted internal reads; no document processing."""
from __future__ import annotations

import hashlib
import mimetypes
import os
import stat
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 10 * 1024 * 1024



class FileError(ValueError):
    """Messages are fixed codes, never inputs, URLs or content."""


@dataclass(frozen=True, slots=True)
class VerifiedFile:
    file_name: str
    mime_type: str
    size_bytes: int
    sha256: str

    def to_dict(self) -> dict[str, str | int]:
        return {"file_name": self.file_name, "mime_type": self.mime_type,
                "size_bytes": self.size_bytes, "sha256": self.sha256}


def verify_file(data: bytes, file_name: str, mime_type: str = "", expected_sha256: str | None = None) -> VerifiedFile:
    if not data or len(data) > MAX_BYTES:
        raise FileError("file_size_limit")
    try:
        name_length = len(file_name.encode("utf-8"))
    except UnicodeEncodeError:
        raise FileError("file_name_invalid") from None
    if (not file_name or name_length > 240 or file_name in {".", ".."}
            or any(c in file_name for c in '/\\') or any(ord(c) < 32 or ord(c) == 127 for c in file_name)):
        raise FileError("file_name_invalid")
    # Files are opaque transport bytes. Telegram/ChatGPT decide whether they
    # can interpret the contents; no extension, encoding or archive inspection.
    if len(mime_type) > 255 or any(ord(c) < 32 or ord(c) == 127 for c in mime_type):
        raise FileError("file_mime_invalid")
    media, separator, parameters = mime_type.partition(";")
    mime_type = media.strip().lower() + separator + parameters
    if not mime_type or mime_type == "application/octet-stream":
        mime_type = mimetypes.guess_type(file_name)[0] or "application/octet-stream"
    digest = hashlib.sha256(data).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise FileError("file_sha256_mismatch")
    return VerifiedFile(file_name, mime_type, len(data), digest)


def read_trusted_file(root: Path, path: Path) -> bytes:
    """Only internal TDLib/staging paths, beneath root with no symlink components.

    Walk via directory descriptors to avoid symlink and path-swap races.
    """
    try:
        relative = path.relative_to(root)
        if not relative.parts or any(part in {".", ".."} for part in relative.parts):
            raise FileError("file_path_rejected")
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in relative.parts[:-1]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                os.close(directory)
                directory = child
            descriptor = os.open(relative.parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(descriptor, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                    raise FileError("file_size_or_type_rejected")
                data = stream.read(MAX_BYTES + 1)
        finally:
            os.close(directory)
        if len(data) > MAX_BYTES:
            raise FileError("file_size_limit")
        return data
    except FileError:
        raise
    except (ValueError, OSError):
        raise FileError("file_path_rejected") from None
