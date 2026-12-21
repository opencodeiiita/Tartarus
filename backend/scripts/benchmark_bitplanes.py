"""Benchmark full PNG export on a reproducible synthetic image."""

import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
from PIL import Image

from app.analyzers.bitplanes import write_bitplanes


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", type=int, default=2000)
    parser.add_argument("--solid", action="store_true", help="Use a solid RGBA image")
    args = parser.parse_args()
    if args.size < 1:
        parser.error("--size must be positive")

    if args.solid:
        image = Image.new("RGBA", (args.size, args.size), (25, 80, 160, 255))
    else:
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
        if sys.platform == "win32":
            peak = int(
                subprocess.check_output(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-Command",
                        f"(Get-Process -Id {os.getpid()}).PeakWorkingSet64",
                    ]
                )
            )
        else:
            import resource

            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            if sys.platform != "darwin":
                peak *= 1024
        print(f"Peak RSS (including input): {peak / 2**20:.1f} MiB")
        print(f"Export time: {elapsed:.3f}s")


if __name__ == "__main__":
    main()
