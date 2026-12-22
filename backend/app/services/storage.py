"""Validation, staging and atomic publication of uploaded images."""

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from fastapi import UploadFile
from starlette.concurrency import run_in_threadpool

CHUNK_SIZE = 64 * 1024


class UploadTooLarge(Exception):
    pass


class UnsupportedImage(Exception):
    pass


@dataclass(frozen=True)
class StagedImage:
    sha256: str
    mime: str
    size: int
    temp_path: Path
    destination: Path


@dataclass(frozen=True)
class StoredImage:
    sha256: str
    mime: str
    size: int
    path: Path
    created: bool


def detect_image_type(header: bytes) -> str:
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"

    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"

    if header.startswith(b"BM"):
        return "image/bmp"

    if header.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"

    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return "image/webp"

    if header.startswith((b"II\x2a\x00", b"MM\x00\x2a")):
        return "image/tiff"

    raise UnsupportedImage("Unsupported image format")


def safe_filename(filename: str | None) -> str:
    name = (filename or "").replace("\\", "/").split("/")[-1]
    name = "".join(char for char in name if char.isprintable())
    # Normalise after truncating: otherwise a long name can become '.' or '..'
    # plus trailing spaces after the model strips it.
    name = name[:255].strip()

    if not name or name in {".", ".."}:
        return "upload.bin"

    return name


async def stage_image(
    upload: UploadFile,
    upload_dir: str | Path,
    max_size: int,
) -> StagedImage:
    """Stream, validate and hash outside the per-content lock."""
    directory = Path(upload_dir)
    directory.mkdir(parents=True, exist_ok=True)

    digest = hashlib.sha256()
    size = 0
    header = bytearray()
    fd, temp_name = tempfile.mkstemp(
        prefix=".upload-", suffix=".tmp", dir=directory
    )
    temp_path = Path(temp_name)
    success = False

    try:
        with os.fdopen(fd, "wb") as output:
            while chunk := await upload.read(CHUNK_SIZE):
                size += len(chunk)
                if size > max_size:
                    raise UploadTooLarge("Upload exceeds size limit")
                if len(header) < 16:
                    header.extend(chunk[:16 - len(header)])
                digest.update(chunk)
                await run_in_threadpool(output.write, chunk)

        mime = detect_image_type(bytes(header))
        sha256 = digest.hexdigest()
        staged = StagedImage(
            sha256=sha256,
            mime=mime,
            size=size,
            temp_path=temp_path,
            destination=directory / f"{sha256}.bin",
        )
        success = True
        return staged
    finally:
        if not success:
            temp_path.unlink(missing_ok=True)


async def publish_image(staged: StagedImage) -> StoredImage:
    """Atomically publish under the per-SHA lock, without overwriting."""
    try:
        await run_in_threadpool(
            os.link, staged.temp_path, staged.destination
        )
        created = True
    except FileExistsError:
        created = False

    return StoredImage(
        sha256=staged.sha256,
        mime=staged.mime,
        size=staged.size,
        path=staged.destination,
        created=created,
    )
