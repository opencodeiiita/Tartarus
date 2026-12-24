"""Reproducible benchmark suite for the Tartarus bit-plane decomposition engine."""

from __future__ import annotations

import argparse
import platform
import statistics
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any

import numpy as np
import PIL
from PIL import Image

from app.analyzers.bitplanes import decompose


def _make_smooth_rgb(width: int, height: int) -> Image.Image:
    x = np.linspace(0, 255, width, dtype=np.uint8)
    y = np.linspace(0, 255, height, dtype=np.uint8)[:, None]
    r = np.broadcast_to(x, (height, width))
    g = np.broadcast_to(y, (height, width))
    b = ((r.astype(np.uint16) + g.astype(np.uint16)) // 2).astype(np.uint8)
    return Image.fromarray(np.stack([r, g, b], axis=-1), mode="RGB")


def _make_random_rgb(width: int, height: int, seed: int = 42) -> Image.Image:
    rng = np.random.default_rng(seed)
    arr = rng.integers(0, 256, size=(height, width, 3), dtype=np.uint8)
    return Image.fromarray(arr, mode="RGB")


def _make_random_rgba(width: int, height: int, seed: int = 43) -> Image.Image:
    rng = np.random.default_rng(seed)
    arr = rng.integers(0, 256, size=(height, width, 4), dtype=np.uint8)
    return Image.fromarray(arr, mode="RGBA")


def benchmark_case(
    name: str,
    image: Image.Image,
    *,
    runs: int,
) -> dict[str, Any]:
    """Run ``decompose()`` ``runs`` times and measure wall time + peak memory."""
    durations: list[float] = []
    peak_mibs: list[float] = []
    last_out: dict[str, Any] = {}
    input_bytes = 0

    with tempfile.TemporaryDirectory(prefix="tartarus-bench-") as tmp:
        tmp_path = Path(tmp)
        src_path = tmp_path / "input.png"
        image.save(src_path, format="PNG", compress_level=1)
        input_bytes = src_path.stat().st_size

        for idx in range(runs):
            out_dir = tmp_path / f"run_{idx}"
            out_dir.mkdir(parents=True, exist_ok=True)
            tracemalloc.start()
            t0 = time.perf_counter()
            with Image.open(src_path) as loaded:
                loaded.load()
                last_out = decompose(loaded, out_dir, filename=src_path.name)
            elapsed = time.perf_counter() - t0
            _cur, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            durations.append(elapsed)
            peak_mibs.append(peak / (1024.0 * 1024.0))

        output_bytes = sum(
            item["size_bytes"] for item in last_out["manifest"]["output_inventory"]
        )

    return {
        "name": name,
        "dimensions": f"{image.width}x{image.height}",
        "mode": image.mode,
        "input_bytes": input_bytes,
        "runs": runs,
        "median_s": round(statistics.median(durations), 3),
        "min_s": round(min(durations), 3),
        "max_s": round(max(durations), 3),
        "peak_mem_mib": round(max(peak_mibs), 2),
        "output_count": len(last_out["all_files"]),
        "output_bytes": output_bytes,
        "preview_generated": last_out["manifest"]["preview_generated"],
        "reconstruction_exact": last_out["reconstruction"]["exact_vs_normalized"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark Tartarus bit-plane engine")
    parser.add_argument("--runs", type=int, default=3, help="Repetitions per scenario")
    args = parser.parse_args()

    print("Environment:")
    print(f"  Python : {platform.python_version()}")
    print(f"  Pillow : {PIL.__version__}")
    print(f"  NumPy  : {np.__version__}")
    print(f"  OS     : {platform.platform()}")
    print(f"  CPU    : {platform.processor() or 'unknown'} ({os_cpu_count()} logical cores)")
    print(f"  Runs   : {args.runs} per scenario (tracemalloc peak Python memory)")
    print()

    cases = [
        ("2000x2000 RGB smooth", _make_smooth_rgb(2000, 2000)),
        ("2000x2000 RGB high-entropy", _make_random_rgb(2000, 2000)),
        ("2000x2000 RGBA high-entropy", _make_random_rgba(2000, 2000)),
        ("4200x3000 RGB (>4096 preview)", _make_smooth_rgb(4200, 3000)),
    ]

    for label, img in cases:
        res = benchmark_case(label, img, runs=args.runs)
        print(
            f"- {res['name']}: median={res['median_s']:.3f}s "
            f"(range {res['min_s']:.3f}s..{res['max_s']:.3f}s) | "
            f"peak_py_mem={res['peak_mem_mib']:.2f} MiB | "
            f"outputs={res['output_count']} ({res['output_bytes'] / 1024:.1f} KiB) | "
            f"preview={res['preview_generated']} | exact={res['reconstruction_exact']}"
        )


def os_cpu_count() -> int:
    import os

    return os.cpu_count() or 1


if __name__ == "__main__":
    main()
