"""Extract bit planes and colour remaps from an image."""

from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from struct import pack
from typing import BinaryIO
from zlib import compressobj, crc32

import numpy as np
from PIL import Image

CHANNELS = "rgba"
OUTPUT_NAMES = (
    *(f"{channel}-bit-{bit}" for channel in CHANNELS for bit in range(8)),
    "rgb-lsb",
    *(f"palette-{index}" for index in range(1, 5)),
)


def _rgba_pixels(image: Image.Image) -> np.ndarray:
    # Pillow's direct RGBA conversion clips 16-bit grayscale at 255.
    if image.mode.startswith("I;16") or image.mode == "I":
        values = np.asarray(image)
        if image.mode == "I":
            values = np.clip(values, 0, 65535)
        gray = (values.astype(np.uint16, copy=False) >> 8).astype(np.uint8)
        rgba = np.empty((*gray.shape, 4), dtype=np.uint8)
        rgba[:, :, :3] = gray[:, :, None]
        rgba[:, :, 3] = 255
        return rgba
    return np.asarray(image.convert("RGBA"))


def _palettes(seed: int) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 256, (4, 3, 256), dtype=np.uint8)


def _output_arrays(
    rgba: np.ndarray, palettes: np.ndarray
) -> Iterator[tuple[str, np.ndarray, int, int]]:
    for channel_index, channel_name in enumerate(CHANNELS):
        channel = rgba[:, :, channel_index]
        for bit in range(8):
            packed = np.packbits((channel >> bit) & 1, axis=1)
            yield f"{channel_name}-bit-{bit}", packed, 1, 0

    rgb = rgba[:, :, :3]
    yield "rgb-lsb", (rgb & 1) * np.uint8(255), 8, 2
    for index, palette in enumerate(palettes, 1):
        mapped = np.empty_like(rgba)
        for channel in range(3):
            mapped[:, :, channel] = palette[channel, rgb[:, :, channel]]
        mapped[:, :, 3] = rgba[:, :, 3]
        yield f"palette-{index}", mapped, 8, 6


def decompose(
    image: Image.Image, *, seed: int = 0
) -> Iterator[tuple[str, Image.Image]]:
    """Yield the 32 planes, RGB LSB view and four deterministic remaps."""
    for name, data, depth, _ in _output_arrays(_rgba_pixels(image), _palettes(seed)):
        if depth == 1:
            output = Image.frombytes("1", image.size, data.tobytes())
        else:
            output = Image.fromarray(data)
        yield name, output


def _chunk(stream: BinaryIO, kind: bytes, data: bytes) -> None:
    stream.write(pack(">I", len(data)))
    stream.write(kind)
    stream.write(data)
    stream.write(pack(">I", crc32(data, crc32(kind)) & 0xFFFFFFFF))


class _PngWriter:
    """Write PNG scanlines incrementally so full-sized outputs need no extra image."""

    def __init__(
        self, stream: BinaryIO, size: tuple[int, int], depth: int, colour: int
    ) -> None:
        self.stream = stream
        self.compressor = compressobj(level=0 if colour == 6 else 1)
        stream.write(b"\x89PNG\r\n\x1a\n")
        _chunk(stream, b"IHDR", pack(">IIBBBBB", *size, depth, colour, 0, 0, 0))

    def write(self, data: np.ndarray) -> None:
        rows = data.shape[0]
        scanlines = np.empty((rows, 1 + data[0].size), dtype=np.uint8)
        scanlines[:, 0] = 0  # PNG filter: None
        scanlines[:, 1:] = data.reshape(rows, -1)
        compressed = self.compressor.compress(scanlines.tobytes())
        if compressed:
            _chunk(self.stream, b"IDAT", compressed)

    def finish(self) -> None:
        compressed = self.compressor.flush()
        if compressed:
            _chunk(self.stream, b"IDAT", compressed)
        _chunk(self.stream, b"IEND", b"")


def write_bitplanes(
    image: Image.Image, result_dir: Path, *, preview_limit: int = 4096, seed: int = 0
) -> list[str]:
    """Save full-resolution PNGs in strips and smaller previews when needed."""
    if preview_limit < 1 or min(image.size) < 1:
        raise ValueError("Image dimensions and preview limit must be positive.")

    result_dir.mkdir(parents=True, exist_ok=True)
    width, height = image.size
    palettes = _palettes(seed)
    files = [f"{name}.png" for name in OUTPUT_NAMES]
    strip_height = max(1, min(128, (1024 * 1024) // (width * 4)))

    with ExitStack() as stack:
        writers = {}
        for name, filename in zip(OUTPUT_NAMES, files, strict=True):
            stream = stack.enter_context((result_dir / filename).open("wb"))
            depth, colour = (
                (1, 0) if "-bit-" in name else (8, 2 if name == "rgb-lsb" else 6)
            )
            writers[name] = _PngWriter(stream, image.size, depth, colour)

        for top in range(0, height, strip_height):
            bottom = min(height, top + strip_height)
            strip = image.crop((0, top, width, bottom))
            for name, data, _, _ in _output_arrays(_rgba_pixels(strip), palettes):
                writers[name].write(data)
        for writer in writers.values():
            writer.finish()

    if max(image.size) > preview_limit:
        scale = preview_limit / max(image.size)
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        preview = image.resize(size, Image.Resampling.NEAREST)
        for name, output in decompose(preview, seed=seed):
            filename = f"{name}-preview.png"
            output.save(result_dir / filename, compress_level=1)
            files.append(filename)
    return files


# The analyzer contract is being introduced by #159. The core also works before
# that change is merged; discovery picks up this class once the contract lands.
try:
    from .base import AnalyzerContext, AnalyzerResult, BaseAnalyzer
except ModuleNotFoundError as exc:
    if exc.name != f"{__package__}.base":
        raise
else:

    class BitPlanesAnalyzer(BaseAnalyzer):
        name = "bitplanes"
        label = "Bit-plane decomposition"
        supported_mimes = frozenset(
            {
                "image/png",
                "image/jpeg",
                "image/bmp",
                "image/gif",
                "image/webp",
                "image/tiff",
            }
        )
        timeout = 120.0

        def run(self, ctx: AnalyzerContext) -> AnalyzerResult:
            try:
                with Image.open(ctx.image_path) as image:
                    files = write_bitplanes(image, ctx.result_dir)
            except (OSError, ValueError, Image.DecompressionBombError):
                return AnalyzerResult(
                    status="error", summary="Could not decompose the image."
                )
            return AnalyzerResult(
                status="found",
                summary="Extracted 32 bit planes, an RGB LSB view and four colour remaps.",
                files=files,
            )
