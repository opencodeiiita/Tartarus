"""Generate one eight-bit channel visualization at a time."""

from collections.abc import Iterator
from pathlib import Path

import numpy as np
from PIL import Image


def _rgba_pixels(image: Image.Image) -> np.ndarray:
    # Pillow's direct RGBA conversion clips 16-bit grayscale at 255.
    if image.mode.startswith("I;16"):
        gray = (np.asarray(image).astype(np.uint16, copy=False) >> 8).astype(np.uint8)
        rgba = np.empty((*gray.shape, 4), dtype=np.uint8)
        rgba[:, :, :3] = gray[:, :, None]
        rgba[:, :, 3] = 255
        return rgba
    return np.asarray(image.convert("RGBA"))


def decompose(
    image: Image.Image, *, seed: int = 0
) -> Iterator[tuple[str, Image.Image]]:
    """Yield full-resolution planes, a combined LSB view and four seeded remaps.

    Consume and save each yielded image before proceeding to the next one.
    """
    rgba = _rgba_pixels(image)
    for channel_index, channel_name in enumerate("rgba"):
        channel = rgba[:, :, channel_index]
        for bit in range(8):
            plane = np.packbits((channel >> bit) & 1, axis=1)
            yield (
                f"{channel_name}-bit-{bit}",
                Image.frombytes("1", image.size, plane.tobytes()),
            )

    rgb = rgba[:, :, :3]
    combined = (rgb & 1) * np.uint8(255)
    yield "rgb-lsb", Image.fromarray(combined)
    del combined

    random = np.random.default_rng(seed)
    for index in range(4):
        palette = random.integers(0, 256, (3, 256), dtype=np.uint8)
        mapped = np.empty_like(rgba)
        for channel in range(3):
            mapped[:, :, channel] = palette[channel, rgb[:, :, channel]]
        mapped[:, :, 3] = rgba[:, :, 3]
        yield f"palette-{index + 1}", Image.fromarray(mapped)


def write_bitplanes(
    image: Image.Image, result_dir: Path, *, preview_limit: int = 4096
) -> list[str]:
    """Save full outputs and create smaller previews only when needed."""
    if preview_limit < 1:
        raise ValueError("preview_limit must be positive")

    result_dir.mkdir(parents=True, exist_ok=True)
    files = []
    for name, output in decompose(image):
        filename = f"{name}.png"
        output.save(
            result_dir / filename,
            compress_level=0 if name.startswith("palette-") else 1,
        )
        files.append(filename)
        if max(output.size) > preview_limit:
            output.thumbnail((preview_limit, preview_limit), Image.Resampling.NEAREST)
            filename = f"{name}-preview.png"
            output.save(
                result_dir / filename,
                compress_level=0 if name.startswith("palette-") else 1,
            )
            files.append(filename)
    return files
