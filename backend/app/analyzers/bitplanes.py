"""Bit-plane decomposition engine and Tartarus analyzer plugin."""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar
from uuid import uuid4

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from app.analyzers.base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
from app.analyzers.registry import register_analyzer

DEFAULT_SEED = 20261226
PREVIEW_THRESHOLD_SIDE = 4096
PREVIEW_MAX_SIDE = 1024
MAX_IMAGE_PIXELS = 100_000_000
CHANNELS: tuple[str, ...] = ("r", "g", "b", "a")
REMAP_COUNT = 4
_PNG_COMPRESS_LEVEL = 1
_THUMB_MAX_SIDE = 112
_STAGE_PREFIX = ".bitplanes.stage."
_BACKUP_DIRNAME = ".bitplanes.backup"
_LOCK_FILENAME = ".bitplanes.lock"
_DIR_LOCKS_GUARD = threading.Lock()
_DIR_LOCKS: dict[str, threading.Lock] = {}

_SUPPORTED_MODES: frozenset[str] = frozenset(
    {
        "1",
        "L",
        "LA",
        "P",
        "PA",
        "RGB",
        "RGBA",
        "RGBa",
        "CMYK",
        "YCbCr",
        "HSV",
        "LAB",
        "I",
        "I;16",
        "I;16L",
        "I;16B",
        "I;16N",
    }
)


@dataclass(frozen=True, slots=True)
class NormalizationInfo:
    """Metadata describing how a source image was normalized to 8-bit RGBA."""

    original_mode: str
    original_width: int
    original_height: int
    effective_bit_depth: int
    conversion_policy: str
    alpha_policy: str
    lossless_vs_source: bool
    warnings: tuple[str, ...]


def _shannon_entropy_bits(zero_count: int, one_count: int, total: int) -> float:
    """Compute binary Shannon entropy H(X) = -sum(p_i * log2(p_i)) in bits."""
    if total <= 0 or zero_count == 0 or one_count == 0:
        return 0.0
    p0 = zero_count / total
    p1 = one_count / total
    return -(p0 * math.log2(p0) + p1 * math.log2(p1))


def validate_image_dimensions(
    image: Image.Image,
    *,
    max_pixels: int = MAX_IMAGE_PIXELS,
) -> tuple[int, int]:
    """Validate image dimensions from header metadata before decoding pixels."""
    width, height = image.size
    if width <= 0 or height <= 0:
        raise ValueError("Image dimensions must be positive")
    if width * height > max_pixels:
        raise ValueError(
            f"Image pixel count ({width * height:,}) exceeds limit ({max_pixels:,})"
        )
    return width, height


def normalize_to_rgba(
    image: Image.Image,
    *,
    max_pixels: int = MAX_IMAGE_PIXELS,
) -> tuple[np.ndarray, NormalizationInfo]:
    """Normalize a Pillow image into an ``(H, W, 4)`` uint8 RGBA array.

    Explicitly preserves palette and 16-bit grayscale ``tRNS`` transparency
    before downshifting, and rejects unbounded float modes or inputs exceeding
    ``max_pixels``.
    """
    width, height = validate_image_dimensions(image, max_pixels=max_pixels)

    mode = image.mode
    if mode not in _SUPPORTED_MODES:
        raise ValueError(f"Unsupported image mode {mode!r} for bit-plane analysis")

    warnings: list[str] = []

    if mode in {"I;16", "I;16L", "I;16B", "I;16N"}:
        raw_u16 = np.clip(np.asarray(image), 0, 65535).astype(np.uint16)
        trns = image.info.get("transparency")
        if isinstance(trns, int) and 0 <= trns <= 65535:
            alpha: np.ndarray | None = np.where(
                raw_u16 == trns, np.uint8(0), np.uint8(255)
            )
            alpha_policy = (
                "preserved 16-bit grayscale tRNS transparency before downshift"
            )
        else:
            alpha = None
            alpha_policy = "opaque (255) added for missing alpha channel"

        scaled = (raw_u16 >> 8).astype(np.uint8)
        rgba = np.empty((height, width, 4), dtype=np.uint8)
        rgba[:, :, 0] = scaled
        rgba[:, :, 1] = scaled
        rgba[:, :, 2] = scaled
        rgba[:, :, 3] = 255 if alpha is None else alpha
        warnings.append(
            f"16-bit grayscale ({mode}) quantized to 8-bit via (value >> 8); lower 8 bits omitted."
        )
        return rgba, NormalizationInfo(
            original_mode=mode,
            original_width=width,
            original_height=height,
            effective_bit_depth=16,
            conversion_policy="16-bit grayscale shifted right by 8 bits (value >> 8) to 8-bit L, expanded to RGBA",
            alpha_policy=alpha_policy,
            lossless_vs_source=False,
            warnings=tuple(warnings),
        )

    if mode == "I":
        raw = np.asarray(image)
        min_val, max_val = int(raw.min()), int(raw.max())
        if 0 <= min_val and max_val <= 255:
            scaled = raw.astype(np.uint8)
            lossless = True
            policy = "32-bit integer values in [0, 255] cast directly to 8-bit L, expanded to RGBA"
        elif 0 <= min_val and max_val <= 65535:
            scaled = (raw.astype(np.uint16) >> 8).astype(np.uint8)
            lossless = False
            policy = "32-bit integer values in [0, 65535] shifted right by 8 bits (value >> 8) to 8-bit L"
            warnings.append("Integer mode 'I' quantized to 8-bit via (value >> 8).")
        else:
            raise ValueError(
                f"Integer mode 'I' range [{min_val}, {max_val}] exceeds supported 16-bit bounds"
            )
        rgba = np.empty((height, width, 4), dtype=np.uint8)
        rgba[:, :, 0] = scaled
        rgba[:, :, 1] = scaled
        rgba[:, :, 2] = scaled
        rgba[:, :, 3] = 255
        return rgba, NormalizationInfo(
            original_mode=mode,
            original_width=width,
            original_height=height,
            effective_bit_depth=8 if lossless else 16,
            conversion_policy=policy,
            alpha_policy="opaque (255) added for missing alpha channel",
            lossless_vs_source=lossless,
            warnings=tuple(warnings),
        )

    has_palette_transparency = mode in {"P", "PA"} and (
        "transparency" in image.info or mode == "PA"
    )
    if mode == "RGBA":
        rgba_img = image
        alpha_policy = "preserved original RGBA alpha channel"
        policy = "native 8-bit RGBA"
        lossless = True
    elif mode in {"LA", "RGBa"}:
        rgba_img = image.convert("RGBA")
        alpha_policy = f"preserved alpha channel from {mode}"
        policy = f"converted {mode} to 8-bit RGBA"
        lossless = mode == "LA"
    elif mode in {"P", "PA"}:
        rgba_img = image.convert("RGBA")
        alpha_policy = (
            "preserved palette transparency into RGBA alpha"
            if has_palette_transparency
            else "opaque (255) for palette without transparency"
        )
        policy = f"expanded palette mode {mode} to 8-bit RGBA"
        lossless = True
    elif mode in {"RGB", "L", "1"}:
        rgba_img = image.convert("RGBA")
        alpha_policy = "opaque (255) added for missing alpha channel"
        policy = f"converted {mode} to 8-bit RGBA"
        lossless = True
    else:
        rgba_img = image.convert("RGBA")
        alpha_policy = "opaque (255) added after colour-space conversion"
        policy = f"colour-space conversion from {mode} to 8-bit RGBA"
        lossless = False
        warnings.append(f"Colour-space conversion from {mode} to RGBA is lossy.")

    rgba = np.asarray(rgba_img, dtype=np.uint8)
    return rgba, NormalizationInfo(
        original_mode=mode,
        original_width=width,
        original_height=height,
        effective_bit_depth=1 if mode == "1" else 8,
        conversion_policy=policy,
        alpha_policy=alpha_policy,
        lossless_vs_source=lossless,
        warnings=tuple(warnings),
    )


def _encode_and_write_png(
    img: Image.Image,
    dest: Path,
    *,
    preview_dest: Path | None = None,
    preview_size: tuple[int, int] | None = None,
) -> list[tuple[Path, int, str]]:
    """Encode ``img`` to PNG bytes once, write to disk, and return hash/size metadata."""
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=_PNG_COMPRESS_LEVEL)
    data = buf.getvalue()
    dest.write_bytes(data)
    written: list[tuple[Path, int, str]] = [
        (dest, len(data), hashlib.sha256(data).hexdigest())
    ]

    if preview_dest is not None and preview_size is not None:
        pbuf = io.BytesIO()
        prev = img.resize(preview_size, resample=Image.Resampling.NEAREST)
        prev.save(pbuf, format="PNG", compress_level=_PNG_COMPRESS_LEVEL)
        pdata = pbuf.getvalue()
        preview_dest.write_bytes(pdata)
        written.append((preview_dest, len(pdata), hashlib.sha256(pdata).hexdigest()))

    return written


def _encode_bit_plane_job(
    packed_bytes: bytes,
    width: int,
    height: int,
    dest: Path,
    preview_dest: Path | None,
    preview_size: tuple[int, int] | None,
) -> list[tuple[Path, int, str]]:
    img = Image.frombytes("1", (width, height), packed_bytes)
    return _encode_and_write_png(
        img, dest, preview_dest=preview_dest, preview_size=preview_size
    )


def _encode_remap_job(
    channels_rgb: tuple[np.ndarray, np.ndarray, np.ndarray],
    width: int,
    height: int,
    remap_seed: int,
    dest: Path,
    preview_dest: Path | None,
    preview_size: tuple[int, int] | None,
) -> list[tuple[Path, int, str]]:
    """Build one deterministic full-RGB remap in-worker and write PNG(s)."""
    rng = np.random.default_rng(remap_seed)
    luts = [rng.permutation(256).astype(np.uint8) for _ in range(3)]
    ch_order = rng.permutation(3)

    remap_arr = np.empty((height, width, 3), dtype=np.uint8)
    for src_ch in range(3):
        remap_arr[:, :, int(ch_order[src_ch])] = luts[src_ch][channels_rgb[src_ch]]

    img = Image.fromarray(remap_arr, mode="RGB")
    del remap_arr
    return _encode_and_write_png(
        img, dest, preview_dest=preview_dest, preview_size=preview_size
    )


def _get_thread_dir_lock(resolved_dir: str) -> threading.Lock:
    with _DIR_LOCKS_GUARD:
        lock = _DIR_LOCKS.get(resolved_dir)
        if lock is None:
            lock = threading.Lock()
            _DIR_LOCKS[resolved_dir] = lock
        return lock


@contextmanager
def _output_dir_lock(output_dir: Path) -> Iterator[None]:
    """Serialize concurrent bitplanes transactions targeting the same ``output_dir``."""
    output_dir.mkdir(parents=True, exist_ok=True)
    resolved = str(output_dir.resolve())
    thread_lock = _get_thread_dir_lock(resolved)
    lock_path = output_dir / _LOCK_FILENAME

    with thread_lock, lock_path.open("a+b") as lock_file:
        if os.name == "nt":
            import msvcrt

            lock_file.seek(0)
            if lock_path.stat().st_size == 0:
                lock_file.write(b"\x00")
                lock_file.flush()
                lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _recover_incomplete_transactions(output_dir: Path) -> None:
    """Recover cleanly from any interrupted staging or publication transaction."""
    out_root = output_dir / "bitplanes"
    backup_dir = output_dir / _BACKUP_DIRNAME

    # 1. Remove any abandoned staging directories (previous generation untouched).
    if output_dir.exists():
        for entry in output_dir.iterdir():
            if entry.is_dir() and entry.name.startswith(_STAGE_PREFIX):
                shutil.rmtree(entry, ignore_errors=True)

    # 2. If backup exists and final output is missing, restore previous generation.
    if backup_dir.exists():
        if not out_root.exists():
            os.replace(backup_dir, out_root)
        else:
            shutil.rmtree(backup_dir, ignore_errors=True)


def _validate_png_file(path: Path, expected_size: tuple[int, int] | None = None) -> None:
    """Open and verify a staged PNG file before publication."""
    if not path.is_file() or path.stat().st_size <= 0:
        raise ValueError(f"Missing or empty staged PNG: {path}")
    with Image.open(path) as im:
        if im.format != "PNG":
            raise ValueError(f"Staged file is not a PNG: {path}")
        if expected_size is not None and im.size != expected_size:
            raise ValueError(
                f"Staged PNG {path} has size {im.size}, expected {expected_size}"
            )
        im.verify()


def _validate_staged_outputs(
    stage_dir: Path,
    *,
    width: int,
    height: int,
    preview_size: tuple[int, int] | None,
    include_extras: bool,
) -> None:
    """Validate all mandatory and supplementary outputs in ``stage_dir``."""
    expected_names = [
        f"{ch}_bit_{bit}.png" for ch in CHANNELS for bit in range(8)
    ] + ["rgb_lsb.png"] + [f"remap_{idx}.png" for idx in range(REMAP_COUNT)]

    for name in expected_names:
        _validate_png_file(stage_dir / name, expected_size=(width, height))
        if preview_size is not None:
            _validate_png_file(
                stage_dir / "previews" / name,
                expected_size=preview_size,
            )

    if include_extras:
        _validate_png_file(stage_dir / "contact_sheet.png")
        manifest_path = stage_dir / "manifest.json"
        if not manifest_path.is_file():
            raise ValueError(f"Missing staged manifest: {manifest_path}")
        json.loads(manifest_path.read_text(encoding="utf-8"))


def _publish_staged_directory(
    stage_dir: Path, out_root: Path, backup_dir: Path
) -> None:
    """Atomically swap ``stage_dir`` into ``out_root`` with backup/rollback."""
    had_existing = out_root.exists()
    if had_existing:
        if backup_dir.exists():
            shutil.rmtree(backup_dir)
        os.replace(out_root, backup_dir)

    try:
        os.replace(stage_dir, out_root)
    except BaseException:
        if had_existing and backup_dir.exists() and not out_root.exists():
            with suppress(OSError):
                os.replace(backup_dir, out_root)
        raise

    if had_existing and backup_dir.exists():
        shutil.rmtree(backup_dir, ignore_errors=True)


def _preview_dimensions(width: int, height: int) -> tuple[int, int]:
    scale = PREVIEW_MAX_SIDE / max(width, height)
    return max(1, round(width * scale)), max(1, round(height * scale))


def verify_reconstruction_from_files(
    rgba: np.ndarray,
    plane_paths: dict[tuple[str, int], Path],
    norm_info: NormalizationInfo,
) -> dict[str, Any]:
    """Independently reconstruct normalized RGBA values from saved bit-plane PNGs."""
    height, width, _ = rgba.shape
    total_pixels = width * height
    total_values = total_pixels * 4
    mismatch_count = 0
    max_abs_diff = 0
    per_channel: dict[str, dict[str, Any]] = {}

    for ch_idx, ch_name in enumerate(CHANNELS):
        reconstructed = np.zeros((height, width), dtype=np.uint8)
        for bit in range(8):
            with Image.open(plane_paths[(ch_name, bit)]) as plane_img:
                bit_arr = np.asarray(plane_img, dtype=np.uint8)
                reconstructed |= (bit_arr & 1) << bit

        diff = np.abs(
            reconstructed.astype(np.int16) - rgba[:, :, ch_idx].astype(np.int16)
        )
        ch_mismatches = int(np.count_nonzero(diff))
        ch_max_diff = int(diff.max()) if total_pixels > 0 else 0
        mismatch_count += ch_mismatches
        max_abs_diff = max(max_abs_diff, ch_max_diff)
        per_channel[ch_name] = {
            "mismatch_count": ch_mismatches,
            "max_abs_diff": ch_max_diff,
            "exact": ch_mismatches == 0,
        }

    mismatch_pct = (mismatch_count / total_values) * 100.0 if total_values else 0.0
    return {
        "target_representation": "normalized_8bit_rgba",
        "total_pixels_compared": total_pixels,
        "total_channel_values_compared": total_values,
        "mismatch_count": mismatch_count,
        "mismatch_percentage": round(mismatch_pct, 6),
        "max_abs_diff": max_abs_diff,
        "exact_vs_normalized": mismatch_count == 0,
        "lossless_vs_source": (mismatch_count == 0) and norm_info.lossless_vs_source,
        "per_channel": per_channel,
    }


def _make_thumb_from_array(arr: np.ndarray, mode: str) -> Image.Image:
    """Create a small thumbnail directly in memory using strided subsampling."""
    h, w = arr.shape[:2]
    step = max(1, max(h, w) // _THUMB_MAX_SIDE)
    sampled = arr[::step, ::step]
    img = Image.fromarray(sampled, mode=mode)
    return ImageOps.contain(
        img.convert("RGB"),
        (_THUMB_MAX_SIDE, _THUMB_MAX_SIDE),
        method=Image.Resampling.NEAREST,
    )


def _build_contact_sheet_from_thumbs(
    thumbs: dict[str, Image.Image],
    dest_path: Path,
) -> tuple[int, str]:
    """Assemble the labeled 5x8 contact sheet from in-memory thumbnails."""
    cell_w, cell_h = _THUMB_MAX_SIDE, _THUMB_MAX_SIDE
    label_h = 20
    pad = 8
    cols = 8
    rows = 5

    sheet_w = pad + cols * (cell_w + pad)
    sheet_h = pad + rows * (cell_h + label_h + pad)
    sheet = Image.new("RGB", (sheet_w, sheet_h), (24, 22, 20))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()

    def _paste_cell(col: int, row: int, thumb: Image.Image, title: str) -> None:
        x = pad + col * (cell_w + pad)
        y = pad + row * (cell_h + label_h + pad)
        offset_x = x + (cell_w - thumb.width) // 2
        offset_y = y + (cell_h - thumb.height) // 2
        draw.rectangle(
            [x - 1, y - 1, x + cell_w, y + cell_h], outline=(70, 65, 60)
        )
        sheet.paste(thumb, (offset_x, offset_y))
        draw.text((x + 2, y + cell_h + 3), title, fill=(235, 228, 220), font=font)

    for ch_idx, ch_name in enumerate(CHANNELS):
        for bit in range(8):
            key = f"{ch_name}{bit}"
            _paste_cell(bit, ch_idx, thumbs[key], f"{ch_name.upper()}{bit}")

    _paste_cell(0, 4, thumbs["ORIG"], "ORIG")
    _paste_cell(1, 4, thumbs["RGB_LSB"], "RGB_LSB")
    for idx in range(REMAP_COUNT):
        _paste_cell(2 + idx, 4, thumbs[f"REMAP_{idx}"], f"REMAP_{idx}")

    buf = io.BytesIO()
    sheet.save(buf, format="PNG", compress_level=_PNG_COMPRESS_LEVEL)
    data = buf.getvalue()
    dest_path.write_bytes(data)
    return len(data), hashlib.sha256(data).hexdigest()


def decompose(
    image: Image.Image,
    output_dir: Path,
    *,
    filename: str = "image",
    seed: int = DEFAULT_SEED,
    max_pixels: int = MAX_IMAGE_PIXELS,
    max_outstanding_jobs: int | None = None,
    include_extras: bool = True,
    verify_from_disk: bool = False,
) -> dict[str, Any]:
    """Decompose ``image`` into 37 mandatory PNGs (plus optional manifest/contact sheet)."""
    started = time.monotonic()
    rgba, norm_info = normalize_to_rgba(image, max_pixels=max_pixels)
    height, width, _ = rgba.shape
    total_pixels = width * height

    out_root = output_dir / "bitplanes"
    backup_dir = output_dir / _BACKUP_DIRNAME
    needs_preview = max(width, height) > PREVIEW_THRESHOLD_SIDE
    preview_size = _preview_dimensions(width, height) if needs_preview else None

    with _output_dir_lock(output_dir):
        _recover_incomplete_transactions(output_dir)
        stage_dir = output_dir / f"{_STAGE_PREFIX}{os.getpid()}.{uuid4().hex[:8]}"
        stage_dir.mkdir(parents=True, exist_ok=True)
        try:
            if needs_preview:
                (stage_dir / "previews").mkdir(parents=True, exist_ok=True)

            plane_buf = np.empty((height, width), dtype=np.uint8)
            plane_paths: dict[tuple[str, int], Path] = {}
            plane_stats: dict[str, dict[str, Any]] = {}
            channel_summaries: dict[str, dict[str, Any]] = {}
            mandatory_files: list[str] = []
            preview_map: dict[str, str] = {}
            thumbs: dict[str, Image.Image] = {}
            step = max(1, max(height, width) // _THUMB_MAX_SIDE)

            if include_extras:
                thumbs["ORIG"] = _make_thumb_from_array(rgba, "RGBA")

            max_workers = min(6, os.cpu_count() or 4)
            outstanding_limit = (
                max(1, min(max_workers, 6))
                if max_outstanding_jobs is None
                else max_outstanding_jobs
            )
            if isinstance(outstanding_limit, bool) or outstanding_limit <= 0:
                raise ValueError("max_outstanding_jobs must be a positive integer")

            file_meta_map: dict[str, tuple[int, str]] = {}
            pending: set[Future[list[tuple[Path, int, str]]]] = set()
            reconstructed_mismatch = 0
            reconstructed_max_diff = 0
            reconstructed_per_channel: dict[str, dict[str, Any]] = {}

            def _drain_one() -> None:
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for fut in done:
                    pending.remove(fut)
                    for written_path, size_bytes, sha256_hex in fut.result():
                        rel_key = f"bitplanes/{written_path.relative_to(stage_dir).as_posix()}"
                        file_meta_map[rel_key] = (size_bytes, sha256_hex)

            def _submit_bounded(
                fn: Callable[..., Any], *args: Any, **kwargs: Any
            ) -> None:
                while len(pending) >= outstanding_limit:
                    _drain_one()
                pending.add(pool.submit(fn, *args, **kwargs))

            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                try:
                    # 1. 32 binary bit-plane PNGs (4 channels x bits 0..7)
                    contiguous_channels: list[np.ndarray] = []
                    for ch_idx, ch_name in enumerate(CHANNELS):
                        channel = np.ascontiguousarray(rgba[:, :, ch_idx])
                        if ch_idx < 3:
                            contiguous_channels.append(channel)
                        reconstructed = np.zeros((height, width), dtype=np.uint8)
                        entropies: list[float] = []

                        for bit in range(8):
                            np.bitwise_and(channel, 1 << bit, out=plane_buf)
                            mask = plane_buf != 0
                            one_count = int(np.count_nonzero(mask))
                            zero_count = total_pixels - one_count
                            entropy = _shannon_entropy_bits(
                                zero_count, one_count, total_pixels
                            )
                            entropies.append(entropy)

                            reconstructed |= mask.view(np.uint8) << bit

                            if include_extras:
                                sampled_mask = (mask[::step, ::step].astype(np.uint8)) * 255
                                thumbs[f"{ch_name}{bit}"] = ImageOps.contain(
                                    Image.fromarray(sampled_mask, mode="L").convert("RGB"),
                                    (_THUMB_MAX_SIDE, _THUMB_MAX_SIDE),
                                    method=Image.Resampling.NEAREST,
                                )

                            packed_bytes = np.packbits(mask, axis=1).tobytes()
                            name = f"{ch_name}_bit_{bit}.png"
                            rel = f"bitplanes/{name}"
                            dest = stage_dir / name
                            plane_paths[(ch_name, bit)] = dest
                            mandatory_files.append(rel)

                            prev_dest: Path | None = None
                            if preview_size is not None:
                                prev_rel = f"bitplanes/previews/{name}"
                                prev_dest = stage_dir / "previews" / name
                                preview_map[rel] = prev_rel

                            _submit_bounded(
                                _encode_bit_plane_job,
                                packed_bytes,
                                width,
                                height,
                                dest,
                                prev_dest,
                                preview_size,
                            )

                            plane_stats[f"{ch_name}{bit}"] = {
                                "channel": ch_name,
                                "bit": bit,
                                "zero_count": zero_count,
                                "one_count": one_count,
                                "zero_pct": round((zero_count / total_pixels) * 100.0, 4),
                                "one_pct": round((one_count / total_pixels) * 100.0, 4),
                                "entropy_bits": round(entropy, 6),
                            }

                        if np.array_equal(reconstructed, channel):
                            ch_mismatches = 0
                            ch_max_diff = 0
                        else:
                            diff = np.abs(
                                reconstructed.astype(np.int16) - channel.astype(np.int16)
                            )
                            ch_mismatches = int(np.count_nonzero(diff))
                            ch_max_diff = int(diff.max()) if total_pixels > 0 else 0
                        reconstructed_mismatch += ch_mismatches
                        reconstructed_max_diff = max(
                            reconstructed_max_diff, ch_max_diff
                        )
                        reconstructed_per_channel[ch_name] = {
                            "mismatch_count": ch_mismatches,
                            "max_abs_diff": ch_max_diff,
                            "exact": ch_mismatches == 0,
                        }

                        channel_summaries[ch_name] = {
                            "min": int(channel.min()),
                            "max": int(channel.max()),
                            "mean": round(float(channel.mean()), 4),
                            "lsb_one_pct": plane_stats[f"{ch_name}0"]["one_pct"],
                            "mean_plane_entropy_bits": round(sum(entropies) / 8.0, 6),
                        }

                    del plane_buf

                    # 2. Combined RGB LSB visualization (alpha excluded)
                    rgb_lsb_arr = ((rgba[:, :, :3] & 1) * 255).astype(np.uint8)
                    rgb_lsb_rel = "bitplanes/rgb_lsb.png"
                    rgb_lsb_path = stage_dir / "rgb_lsb.png"
                    mandatory_files.append(rgb_lsb_rel)
                    if include_extras:
                        thumbs["RGB_LSB"] = _make_thumb_from_array(rgb_lsb_arr, "RGB")

                    prev_lsb_dest: Path | None = None
                    if preview_size is not None:
                        prev_lsb_rel = "bitplanes/previews/rgb_lsb.png"
                        prev_lsb_dest = stage_dir / "previews" / "rgb_lsb.png"
                        preview_map[rgb_lsb_rel] = prev_lsb_rel

                    _submit_bounded(
                        _encode_and_write_png,
                        Image.fromarray(rgb_lsb_arr, mode="RGB"),
                        rgb_lsb_path,
                        preview_dest=prev_lsb_dest,
                        preview_size=preview_size,
                    )
                    del rgb_lsb_arr

                    # 3. Four deterministic seeded full-RGB colour remaps
                    channels_rgb = (
                        contiguous_channels[0],
                        contiguous_channels[1],
                        contiguous_channels[2],
                    )
                    remap_seeds: list[int] = []
                    for idx in range(REMAP_COUNT):
                        remap_seed = seed + idx
                        remap_seeds.append(remap_seed)

                        if include_extras:
                            rng = np.random.default_rng(remap_seed)
                            luts = [rng.permutation(256).astype(np.uint8) for _ in range(3)]
                            ch_order = rng.permutation(3)
                            sampled_remap = np.empty_like(
                                rgba[::step, ::step, :3], dtype=np.uint8
                            )
                            for src_ch in range(3):
                                sampled_remap[:, :, int(ch_order[src_ch])] = luts[src_ch][
                                    channels_rgb[src_ch][::step, ::step]
                                ]
                            thumbs[f"REMAP_{idx}"] = ImageOps.contain(
                                Image.fromarray(sampled_remap, mode="RGB"),
                                (_THUMB_MAX_SIDE, _THUMB_MAX_SIDE),
                                method=Image.Resampling.NEAREST,
                            )
                            del sampled_remap

                        name = f"remap_{idx}.png"
                        rel = f"bitplanes/{name}"
                        dest = stage_dir / name
                        mandatory_files.append(rel)
                        prev_dest = None
                        if preview_size is not None:
                            prev_rel = f"bitplanes/previews/{name}"
                            prev_dest = stage_dir / "previews" / name
                            preview_map[rel] = prev_rel

                        _submit_bounded(
                            _encode_remap_job,
                            channels_rgb,
                            width,
                            height,
                            remap_seed,
                            dest,
                            prev_dest,
                            preview_size,
                        )

                    while pending:
                        _drain_one()
                except BaseException:
                    for fut in pending:
                        fut.cancel()
                    raise

            # 4. Reconstruction verification
            if verify_from_disk:
                reconstruction = verify_reconstruction_from_files(
                    rgba, plane_paths, norm_info
                )
            else:
                total_values = total_pixels * 4
                mismatch_pct = (
                    (reconstructed_mismatch / total_values) * 100.0
                    if total_values
                    else 0.0
                )
                reconstruction = {
                    "target_representation": "normalized_8bit_rgba",
                    "total_pixels_compared": total_pixels,
                    "total_channel_values_compared": total_values,
                    "mismatch_count": reconstructed_mismatch,
                    "mismatch_percentage": round(mismatch_pct, 6),
                    "max_abs_diff": reconstructed_max_diff,
                    "exact_vs_normalized": reconstructed_mismatch == 0,
                    "lossless_vs_source": (reconstructed_mismatch == 0)
                    and norm_info.lossless_vs_source,
                    "per_channel": reconstructed_per_channel,
                }

            all_files = list(mandatory_files) + list(preview_map.values())
            supplementary_files: list[str] = []

            if include_extras:
                contact_rel = "bitplanes/contact_sheet.png"
                c_size, c_sha = _build_contact_sheet_from_thumbs(
                    thumbs, stage_dir / "contact_sheet.png"
                )
                file_meta_map[contact_rel] = (c_size, c_sha)
                supplementary_files.append(contact_rel)
                all_files.append(contact_rel)

            duration_ms = int((time.monotonic() - started) * 1000)

            inventory: list[dict[str, Any]] = []
            for rel in all_files:
                size_bytes, sha256_hex = file_meta_map[rel]
                inventory.append(
                    {
                        "path": rel,
                        "size_bytes": size_bytes,
                        "sha256": sha256_hex,
                        "is_preview": rel.startswith("bitplanes/previews/"),
                    }
                )

            manifest: dict[str, Any] = {
                "source_filename": Path(filename).name,
                "original_dimensions": {
                    "width": norm_info.original_width,
                    "height": norm_info.original_height,
                },
                "original_mode": norm_info.original_mode,
                "normalized_dimensions": {"width": width, "height": height},
                "normalized_representation": "RGBA_uint8",
                "effective_bit_depth": norm_info.effective_bit_depth,
                "conversion_policy": norm_info.conversion_policy,
                "alpha_policy": norm_info.alpha_policy,
                "duration_ms": duration_ms,
                "mandatory_png_count": len(mandatory_files),
                "preview_generated": needs_preview,
                "preview_dimensions": (
                    {"width": preview_size[0], "height": preview_size[1]}
                    if preview_size is not None
                    else None
                ),
                "preview_map": preview_map,
                "random_seed": seed,
                "palette_configuration": {
                    "index_mapping": "bijective 24-bit RGB per-channel permutation LUTs + channel-axis permutation",
                    "remap_seeds": remap_seeds,
                },
                "warnings": list(norm_info.warnings),
                "reconstruction": reconstruction,
                "channel_summaries": channel_summaries,
                "plane_statistics": plane_stats,
                "output_inventory": inventory,
            }

            if include_extras:
                manifest_rel = "bitplanes/manifest.json"
                manifest_path = stage_dir / "manifest.json"
                manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
                supplementary_files.append(manifest_rel)
                all_files.append(manifest_rel)

            _validate_staged_outputs(
                stage_dir,
                width=width,
                height=height,
                preview_size=preview_size,
                include_extras=include_extras,
            )
            _publish_staged_directory(stage_dir, out_root, backup_dir)
        finally:
            if stage_dir.exists():
                shutil.rmtree(stage_dir, ignore_errors=True)

    return {
        "mandatory_files": mandatory_files,
        "supplementary_files": supplementary_files,
        "all_files": all_files,
        "preview_map": preview_map,
        "manifest": manifest,
        "reconstruction": reconstruction,
        "duration_ms": duration_ms,
    }


def format_analysis_report(result_data: dict[str, Any]) -> str:
    """Build a concise factual summary report from ``decompose()`` output."""
    manifest = result_data["manifest"]
    recon = manifest["reconstruction"]
    dims = manifest["original_dimensions"]
    lines = [
        f"Input: {manifest['source_filename']} ({dims['width']}x{dims['height']}, mode={manifest['original_mode']})",
        f"Normalization: {manifest['conversion_policy']} | Alpha: {manifest['alpha_policy']}",
        f"Outputs: {manifest['mandatory_png_count']} mandatory PNGs"
        + (
            f" + {len(manifest['preview_map'])} previews"
            if manifest["preview_generated"]
            else ""
        ),
        (
            f"Reconstruction: exact_vs_normalized={recon['exact_vs_normalized']} "
            + f"(mismatches={recon['mismatch_count']}/{recon['total_channel_values_compared']})"
        ),
        "Channel LSB (bit 0) one-% & mean entropy:",
    ]
    for ch in CHANNELS:
        cs = manifest["channel_summaries"][ch]
        lines.append(
            f"  {ch.upper()}: bit0_ones={cs['lsb_one_pct']:.2f}%, "
            f"mean_entropy={cs['mean_plane_entropy_bits']:.4f} bits"
        )
    if manifest["warnings"]:
        lines.append("Warnings: " + "; ".join(manifest["warnings"]))
    lines.append(f"Duration: {manifest['duration_ms']} ms")
    return "\n".join(lines)


@register_analyzer
class BitPlanesAnalyzer(BaseAnalyzer):
    """Split an uploaded image into 32 bit planes, RGB LSB, and 4 colour remaps."""

    name: ClassVar[str] = "bitplanes"
    label: ClassVar[str] = "Bit-Plane Decomposition"
    supported_mimes: ClassVar[frozenset[str]] = frozenset({"image/*"})
    needs_password: ClassVar[bool] = False
    deep_only: ClassVar[bool] = False
    # Sized for MAX_IMAGE_PIXELS (100 MP) within the 300s overall job_timeout_seconds budget.
    timeout: ClassVar[float] = 240.0

    def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
        try:
            with Image.open(ctx.file_path) as img:
                validate_image_dimensions(img, max_pixels=MAX_IMAGE_PIXELS)
                img.load()
                result_data = decompose(
                    img,
                    ctx.result_dir,
                    filename=ctx.file_path.name,
                )
        except (OSError, ValueError) as exc:
            return AnalyzerResult(
                status="error",
                summary=f"Bit-plane decomposition failed: {exc}",
                meta={"error_type": type(exc).__name__},
            )

        manifest = result_data["manifest"]
        dims = manifest["original_dimensions"]
        summary = (
            f"Generated {manifest['mandatory_png_count']} bit-plane PNGs "
            f"for {dims['width']}x{dims['height']} {manifest['original_mode']} image"
        )
        if manifest["preview_generated"]:
            summary += f" (+{len(manifest['preview_map'])} previews)"

        return AnalyzerResult(
            status="nothing",
            summary=summary,
            output=format_analysis_report(result_data),
            files=result_data["all_files"],
            meta={
                "mandatory_png_count": manifest["mandatory_png_count"],
                "preview_generated": manifest["preview_generated"],
                "original_mode": manifest["original_mode"],
                "dimensions": dims,
                "reconstruction_exact": manifest["reconstruction"][
                    "exact_vs_normalized"
                ],
                "duration_ms": manifest["duration_ms"],
                "manifest_path": "bitplanes/manifest.json",
                "contact_sheet_path": "bitplanes/contact_sheet.png",
            },
        )
