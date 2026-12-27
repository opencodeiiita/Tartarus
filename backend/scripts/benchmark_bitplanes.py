"""Reproducible benchmark suite for the Tartarus bit-plane analyzer.

Timing runs execute *without* ``tracemalloc`` enabled so allocation-tracing
overhead never skews wall-clock measurements. Peak Python heap usage is
measured in a separate ``tracemalloc`` pass.
"""

from __future__ import annotations

import argparse
import gc
import os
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

from app.analyzers.base import AnalyzerContext, AnalyzerResult
from app.analyzers.bitplanes import BitPlanesAnalyzer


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


def benchmark_timing(
    name: str,
    image: Image.Image,
    *,
    runs: int,
    deep: bool = False,
) -> dict[str, Any]:
    """Run ``BitPlanesAnalyzer().run(ctx)`` ``runs`` times *without* ``tracemalloc``."""
    durations: list[float] = []
    last_res: AnalyzerResult | None = None
    analyzer = BitPlanesAnalyzer()

    with tempfile.TemporaryDirectory(prefix="tartarus-bench-time-") as tmp:
        tmp_path = Path(tmp)
        src_path = tmp_path / "input.png"
        image.save(src_path, format="PNG", compress_level=1)
        input_bytes = src_path.stat().st_size

        # Warmup (not recorded)
        warm_dir = tmp_path / "warmup"
        warm_dir.mkdir(parents=True, exist_ok=True)
        analyzer.run(
            AnalyzerContext(
                file_path=src_path,
                result_dir=warm_dir,
                mime="image/png",
                deep=deep,
            )
        )

        for idx in range(runs):
            out_dir = tmp_path / f"run_{idx}"
            out_dir.mkdir(parents=True, exist_ok=True)
            ctx = AnalyzerContext(
                file_path=src_path,
                result_dir=out_dir,
                mime="image/png",
                deep=deep,
            )
            t0 = time.perf_counter()
            last_res = analyzer.run(ctx)
            durations.append(time.perf_counter() - t0)

    assert last_res is not None
    recon = last_res.meta.get("reconstruction")
    return {
        "name": name,
        "dimensions": f"{image.width}x{image.height}",
        "mode": image.mode,
        "input_bytes": input_bytes,
        "runs": runs,
        "median_s": round(statistics.median(durations), 3),
        "min_s": round(min(durations), 3),
        "max_s": round(max(durations), 3),
        "output_count": len(last_res.files),
        "output_bytes": int(last_res.meta.get("total_output_bytes", 0)),
        "preview_generated": bool(last_res.meta.get("previews_downscaled", False)),
        "reconstruction_exact": recon["exact_vs_normalized"] if recon is not None else None,
    }


def benchmark_memory(
    name: str,
    image: Image.Image,
    *,
    deep: bool = False,
) -> dict[str, Any]:
    """Measure peak Python heap allocation separately using ``tracemalloc``."""
    gc.collect()
    analyzer = BitPlanesAnalyzer()
    with tempfile.TemporaryDirectory(prefix="tartarus-bench-mem-") as tmp:
        tmp_path = Path(tmp)
        src_path = tmp_path / "input.png"
        image.save(src_path, format="PNG", compress_level=1)
        out_dir = tmp_path / "mem_run"
        out_dir.mkdir(parents=True, exist_ok=True)
        ctx = AnalyzerContext(
            file_path=src_path,
            result_dir=out_dir,
            mime="image/png",
            deep=deep,
        )

        tracemalloc.start()
        analyzer.run(ctx)
        _cur, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    return {
        "name": name,
        "dimensions": f"{image.width}x{image.height}",
        "peak_py_mem_mib": round(peak / (1024.0 * 1024.0), 2),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark Tartarus bit-plane analyzer")
    parser.add_argument("--runs", type=int, default=3, help="Timing iterations per case")
    parser.add_argument("--deep", action="store_true", help="Enable ctx.deep reconstruction")
    args = parser.parse_args()

    print("Environment:")
    print(f"  Python : {platform.python_version()}")
    print(f"  Pillow : {PIL.__version__}")
    print(f"  NumPy  : {np.__version__}")
    print(f"  OS     : {platform.platform()}")
    print(f"  CPU    : {platform.processor() or 'unknown'} ({os.cpu_count() or 1} logical cores)")
    print(f"  Runs   : {args.runs} uninstrumented timing runs (+ separate tracemalloc pass), deep={args.deep}")
    print()

    cases = [
        ("2000x2000 RGB smooth", _make_smooth_rgb(2000, 2000)),
        ("2000x2000 RGB high-entropy", _make_random_rgb(2000, 2000)),
        ("2000x2000 RGBA high-entropy", _make_random_rgba(2000, 2000)),
        ("4200x3000 RGB (>4096 preview)", _make_smooth_rgb(4200, 3000)),
    ]

    print("=== Uninstrumented Timing Results (tracemalloc disabled) ===")
    for label, img in cases:
        res = benchmark_timing(label, img, runs=args.runs, deep=args.deep)
        print(
            f"- {res['name']}: median={res['median_s']:.3f}s "
            f"(range {res['min_s']:.3f}s..{res['max_s']:.3f}s) | "
            f"outputs={res['output_count']} ({res['output_bytes'] / 1024.0:.1f} KiB) | "
            f"preview={res['preview_generated']} | exact={res['reconstruction_exact']}"
        )

    print("\n=== Separate Memory Profiling (tracemalloc enabled) ===")
    for label, img in cases:
        mem = benchmark_memory(label, img, deep=args.deep)
        print(f"- {mem['name']} ({mem['dimensions']}): peak_py_mem={mem['peak_py_mem_mib']:.2f} MiB")


if __name__ == "__main__":
    main()
