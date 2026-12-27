"""Reproducible 100 MP high-entropy RGBA memory (RSS) & timing benchmark."""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes
import gc
import os
import subprocess
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

import numpy as np
from PIL import Image

from app.analyzers.base import AnalyzerContext
from app.analyzers.bitplanes import BitPlanesAnalyzer


def _get_rss_bytes() -> tuple[int, int]:
    """Return (current_rss_bytes, peak_rss_bytes) for the current process."""
    if os.name == "nt":
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.wintypes.DWORD),
                ("PageFaultCount", ctypes.wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        kernel32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [
            ctypes.wintypes.HANDLE,
            ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
            ctypes.wintypes.DWORD,
        ]
        handle = kernel32.GetCurrentProcess()
        if not psapi.GetProcessMemoryInfo(
            handle, ctypes.byref(counters), counters.cb
        ):
            raise OSError("GetProcessMemoryInfo failed")
        return int(counters.WorkingSetSize), int(counters.PeakWorkingSetSize)

    import resource

    usage = resource.getrusage(resource.RUSAGE_SELF)
    # Linux ru_maxrss is in KiB; macOS (darwin) ru_maxrss is already in bytes.
    peak = int(usage.ru_maxrss) if sys.platform == "darwin" else int(usage.ru_maxrss) * 1024

    current = 0
    if sys.platform.startswith("linux"):
        try:
            statm = Path("/proc/self/statm").read_text(encoding="utf-8").split()
            current = int(statm[1]) * os.sysconf("SC_PAGE_SIZE")
        except (OSError, ValueError, IndexError):
            current = 0
    elif sys.platform == "darwin":
        try:
            out = subprocess.check_output(
                ["ps", "-o", "rss=", "-p", str(os.getpid())], text=True
            )
            current = int(out.strip()) * 1024
        except (OSError, ValueError, subprocess.SubprocessError):
            current = 0

    return current, peak


def _mib(n: int) -> str:
    return f"{n / (1024 * 1024):.2f} MiB"


def main() -> None:
    parser = argparse.ArgumentParser(description="100 MP bit-plane RSS benchmark")
    parser.add_argument("--deep", action="store_true", help="Enable ctx.deep reconstruction")
    args = parser.parse_args()

    width, height = 10_000, 10_000
    pixels = width * height

    gc.collect()
    baseline_rss, _ = _get_rss_bytes()

    rng = np.random.default_rng(20261225)
    raw = rng.integers(0, 256, size=(height, width, 4), dtype=np.uint8)
    with tempfile.TemporaryDirectory(prefix="tartarus-100mp-") as tmp:
        tmp_path = Path(tmp)
        src_path = tmp_path / "100mp_high_entropy.png"
        Image.fromarray(raw, mode="RGBA").save(src_path, format="PNG", compress_level=1)
        del raw
        gc.collect()

        after_gen_rss, _ = _get_rss_bytes()
        out_dir = tmp_path / "results"
        out_dir.mkdir(parents=True, exist_ok=True)
        ctx = AnalyzerContext(
            file_path=src_path,
            result_dir=out_dir,
            mime="image/png",
            deep=args.deep,
        )
        analyzer = BitPlanesAnalyzer()

        tracemalloc.start()
        started = time.monotonic()
        res = analyzer.run(ctx)
        duration = time.monotonic() - started
        _, peak_py = tracemalloc.get_traced_memory()
        tracemalloc.stop()

    gc.collect()
    after_rss, peak_rss = _get_rss_bytes()
    recon = res.meta.get("reconstruction")

    print(f"=== 100 MP High-Entropy RGBA Benchmark (deep={args.deep}) ===")
    print(f"Input dimensions       : {width}x{height} ({pixels:,} pixels)")
    print("Input mode & dtype     : RGBA uint8")
    print(f"Raw RGBA buffer size   : {_mib(pixels * 4)} ({pixels * 4:,} bytes)")
    print(f"Baseline RSS           : {_mib(baseline_rss)}")
    print(f"RSS after image gen    : {_mib(after_gen_rss)}")
    print(f"Peak RSS (OS)          : {_mib(peak_rss)}")
    print(f"RSS after cleanup      : {_mib(after_rss)}")
    print(f"Peak Python tracemalloc: {_mib(peak_py)}")
    print(f"Duration               : {duration:.2f}s")
    print(f"Status / Outputs       : {res.status} | {len(res.files)} files ({res.meta.get('total_output_bytes', 0):,} bytes)")
    print(f"Reconstruction         : {recon['exact_vs_normalized'] if recon is not None else 'skipped (deep=False)'}")


if __name__ == "__main__":
    main()
