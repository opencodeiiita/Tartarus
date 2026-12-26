"""Reproducible 100 MP high-entropy RGBA memory (RSS) & timing benchmark."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import gc
import os
import tempfile
import time
import tracemalloc
from pathlib import Path

import numpy as np
from PIL import Image

from app.analyzers.bitplanes import decompose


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
    peak = int(usage.ru_maxrss) * 1024
    return peak, peak


def _mib(n: int) -> str:
    return f"{n / (1024 * 1024):.2f} MiB"


def main() -> None:
    width, height = 10_000, 10_000
    pixels = width * height
    max_workers = min(6, os.cpu_count() or 4)
    max_outstanding = max(1, min(max_workers, 4))

    gc.collect()
    baseline_rss, _ = _get_rss_bytes()

    rng = np.random.default_rng(20261225)
    raw = rng.integers(0, 256, size=(height, width, 4), dtype=np.uint8)
    img = Image.fromarray(raw, mode="RGBA")
    del raw
    gc.collect()

    after_gen_rss, _ = _get_rss_bytes()

    tracemalloc.start()
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="tartarus-100mp-") as tmp:
        res = decompose(
            img,
            Path(tmp),
            filename="100mp_high_entropy.png",
            max_outstanding_jobs=max_outstanding,
        )
        duration = time.monotonic() - started
        _, peak_py = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    img.close()
    del img
    gc.collect()
    after_rss, peak_rss = _get_rss_bytes()

    print("=== 100 MP High-Entropy RGBA Benchmark ===")
    print(f"Input dimensions       : {width}x{height} ({pixels:,} pixels)")
    print("Input mode & dtype     : RGBA uint8")
    print(f"Raw RGBA buffer size   : {_mib(pixels * 4)} ({pixels * 4:,} bytes)")
    print(f"Workers / max outst.   : {max_workers} workers / {max_outstanding} max outstanding jobs")
    print(f"Baseline RSS           : {_mib(baseline_rss)}")
    print(f"RSS after image gen    : {_mib(after_gen_rss)}")
    print(f"Peak RSS (OS)          : {_mib(peak_rss)}")
    print(f"RSS after cleanup      : {_mib(after_rss)}")
    print(f"Peak Python tracemalloc: {_mib(peak_py)}")
    print(f"Duration               : {duration:.2f}s")
    print(f"Outputs / exact        : {len(res['all_files'])} files | exact={res['reconstruction']['exact_vs_normalized']}")


if __name__ == "__main__":
    main()
