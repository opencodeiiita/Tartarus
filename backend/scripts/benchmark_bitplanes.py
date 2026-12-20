"""Benchmark full PNG export on a reproducible synthetic image."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
from PIL import Image

from app.analyzers.bitplanes import write_bitplanes


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", type=int, default=2000)
    args = parser.parse_args()
    if args.size < 1:
        parser.error("--size must be positive")

    pixels = np.random.default_rng(42).integers(
        0, 256, (args.size, args.size, 4), dtype=np.uint8
    )
    image = Image.fromarray(pixels)
    with TemporaryDirectory(prefix="bitplanes-bench-", dir=Path.cwd()) as directory:
        start = perf_counter()
        files = write_bitplanes(image, Path(directory))
        elapsed = perf_counter() - start
        total = sum((Path(directory) / file).stat().st_size for file in files)
        print(f"{args.size}x{args.size}: {len(files)} PNGs, {total:,} bytes")
        print(f"Export time: {elapsed:.3f}s")


if __name__ == "__main__":
    main()
