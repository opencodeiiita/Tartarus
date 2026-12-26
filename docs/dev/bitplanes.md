# Bit-Plane Decomposition Engine (`bitplanes`)

The `bitplanes` analyzer decomposes an image into its individual binary bit planes, a combined RGB least-significant-bit (LSB) visualization, and four deterministic colour-remapped views. It integrates directly with Tartarus's `BaseAnalyzer` plugin contract and automatic `@register_analyzer` registry.

## 1. What Bit-Plane Decomposition Is

An 8-bit pixel channel stores an integer from `0` to `255` (`8` bits). Visually, the most significant bits (bits `7`, `6`, `5`) carry structural shapes and shading, while the least significant bits (bits `0`, `1`, `2`) resemble noise in natural photographs. Steganography tools, hidden watermarks, and encoding artifacts frequently alter the lower bit planes, making bit-plane inspection a core forensic technique.

### Concrete Pixel Example

Suppose a single RGBA pixel has `R = 173` (`0b10101101` in binary):

| Bit Index | Weight | Formula `(173 >> bit) & 1` | Output Pixel (`0` = black, `1` = white) |
|---|---|---|---|
| `0` (LSB) | `2^0 = 1` | `1` | `255` (white) |
| `1` | `2^1 = 2` | `0` | `0` (black) |
| `2` | `2^2 = 4` | `1` | `255` (white) |
| `3` | `2^3 = 8` | `1` | `255` (white) |
| `4` | `2^4 = 16` | `0` | `0` (black) |
| `5` | `2^5 = 32` | `1` | `255` (white) |
| `6` | `2^6 = 64` | `0` | `0` (black) |
| `7` (MSB) | `2^7 = 128` | `1` | `255` (white) |

Summing `sum(bit_val * (1 << bit))` reconstructs `1 + 4 + 8 + 32 + 128 = 173` exactly.

## 2. Bit Ordering and Mathematical Contract

- **Bit `0`** is the **least significant bit (LSB)**.
- **Bit `7`** is the **most significant bit (MSB)**.
- For every channel `c in {r, g, b, a}` and bit `b in 0..7`:

  ```python
  plane(c, b) = (channel_value >> b) & 1
  ```

- `0` maps to **black** (`0`), and `1` maps to **white** (`255` / 1-bit `1`).
- Binary planes are encoded as packed 1-bit PNGs (`mode="1"` via `numpy.packbits(..., bitorder="big")`), keeping disk usage small while preserving exact 1-bit pixel values.

## 3. Output Artifacts (37 Mandatory PNGs + Supplementary Files)

All outputs are written inside `ctx.result_dir` under `bitplanes/` using safe relative paths:

| Output | Count | Description |
|---|---|---|
| `bitplanes/{r,g,b,a}_bit_{0..7}.png` | 32 | Individual binary bit planes for Red, Green, Blue, and Alpha |
| `bitplanes/rgb_lsb.png` | 1 | Combined RGB LSB image (`((rgb & 1) * 255)`); Alpha is excluded |
| `bitplanes/remap_{0..3}.png` | 4 | Four deterministic seeded 256-colour palette remaps |
| `bitplanes/contact_sheet.png` | 1 | Labeled visual overview grid (supplementary) |
| `bitplanes/manifest.json` | 1 | Metadata, SHA-256 inventory, per-plane stats, and reconstruction check |
| `bitplanes/previews/*.png` | 37 (conditional) | Downscaled previews (`<= 1024 px`) when `max(width, height) > 4096` |

### Combined RGB LSB (`rgb_lsb.png`)

Each pixel takes `(R & 1) * 255`, `(G & 1) * 255`, `(B & 1) * 255` as an `RGB` PNG. Alpha is explicitly excluded so transparency cannot contaminate RGB LSB patterns.

### Deterministic Full-RGB Colour Remaps (`remap_0..3.png`)

Each remap uses an isolated `numpy.random.default_rng(seed + idx)` (`DEFAULT_SEED = 20261226`, `idx in 0..3`) to generate three independent 256-entry permutation LUTs (one per R, G, B channel) and a random RGB channel-axis permutation. Because every channel LUT is bijective on `0..255`, distinct 24-bit `(R, G, B)` triples never collide, regardless of whether they differ in lower or higher bits. Outputs are written as `RGB` PNGs.

## 4. Image Modes, Transparency, and 16-Bit Policy

`normalize_to_rgba()` converts supported Pillow modes to `(H, W, 4)` `uint8` RGBA with explicit policies recorded in `manifest.json`:

- **`RGBA`, `LA`, `RGBa`**: Alpha channel is preserved verbatim.
- **`P`, `PA`**: Palette entries are expanded to RGBA; palette transparency (`image.info["transparency"]` or `PA`) is preserved in the Alpha channel.
- **`RGB`, `L`, `1`**: Missing alpha is initialized to `255` (fully opaque).
- **`I;16`, `I;16L`, `I;16B`, `I;16N`**: Original 16-bit samples are compared against PNG `tRNS` (`image.info["transparency"]`) **before** downshifting so 16-bit grayscale transparency is preserved accurately without colliding values that share the same upper 8 bits. Samples are then quantized to 8-bit via `(np.clip(raw, 0, 65535).astype(np.uint16) >> 8)`, expanded to RGBA, and flagged with `lossless_vs_source=False` and a warning noting that the lower 8 bits were omitted.
- **`I` (32-bit signed int)**: Values within `[0, 255]` map losslessly; values within `[0, 65535]` quantize via `>> 8`; values outside `[0, 65535]` are rejected with `ValueError`.
- **`CMYK`, `YCbCr`, `HSV`, `LAB`**: Converted to RGBA with `lossless_vs_source=False` and a warning.
- **Unsupported modes** (such as unbounded floating-point `F`): Rejected explicitly with `ValueError`.

## 5. Large Images, Memory Bounds, and Preview Generation

- **Pixel limit**: `MAX_IMAGE_PIXELS = 100_000_000` (100 megapixels). `validate_image_dimensions()` validates header dimensions **before** calling `image.load()`, rejecting oversized images prior to allocating decoded pixel buffers.
- **Large-image previews**: When `max(width, height) > 4096` (`PREVIEW_THRESHOLD_SIDE`), all 37 full-resolution PNGs are preserved at their exact original dimensions, and downscaled previews (`<= 1024 px` on the longest side) are generated in `bitplanes/previews/`.
- **Performance & bounded memory design**:
  - Binary planes are packed directly via `np.packbits` into 1-bit Pillow images without intermediate 8-bit `L` copies.
  - PNG encoding uses a bounded `ThreadPoolExecutor` (`max_outstanding_jobs = max(1, min(max_workers, 4))`) with `wait(..., return_when=FIRST_COMPLETED)` so pending image buffers never accumulate unboundedly across all 37 jobs.
  - `contact_sheet.png` thumbnails are strided directly from in-memory arrays rather than re-opening 37 PNG files from disk.

## 6. Reconstruction Verification and Plane Statistics

For every plane, `decompose()` computes `zero_count`, `one_count`, `zero_pct`, `one_pct`, and binary Shannon entropy `H(X)` in bits (`0.0` for constant planes, `1.0` for an equal 50/50 split). It also reconstructs each channel from its 8 extracted bit planes and compares against the normalized RGBA array (`exact_vs_normalized=True`, `mismatch_count=0`). `verify_reconstruction_from_files()` is also exposed for independent on-disk PNG verification.

## 7. Running Tests and Benchmarks

From `backend/`:

```powershell
# Run the bit-plane unit & integration tests
uv run --locked pytest tests/test_bitplanes.py -v

# Run the reproducible performance benchmark
uv run --locked python scripts/benchmark_bitplanes.py --runs 3

# Run the 100 MP high-entropy RGBA memory (RSS) benchmark
uv run --locked python scripts/benchmark_100mp_rss.py
```

## 8. Benchmark Summary

Measured on Windows 11 (Python 3.12.10, Pillow 12.3.0, NumPy 2.5.5, 6 logical cores) with uninstrumented timing runs (`tracemalloc` disabled) and a separate `tracemalloc` memory pass:

- **`2000x2000` (`scripts/benchmark_bitplanes.py --runs 3`)**:
  - RGB smooth: **1.795s** median (`100.34 MiB` `tracemalloc`, `exact=True`)
  - RGB high-entropy: **4.139s** median (`101.61 MiB` `tracemalloc`, `exact=True`)
  - RGBA high-entropy: **3.169s** median (`101.54 MiB` `tracemalloc`, `exact=True`)
  - `4200x3000` RGB (`>4096` preview): **4.342s** median (`314.84 MiB` `tracemalloc`, `exact=True`)
  - Transactional validation & swap overhead (`2000x2000`): **0.023s** (`0.021s` validate + `0.0019s` swap)
- **Through `get_default_registry().get("bitplanes")` + `run_analyzer()` (`timeout = 240.0s`, within `job_timeout_seconds = 300s`)**:
  - `4200x3000` RGB smooth PNG: `status="nothing"` in **15.75s** wall time (76 outputs)
  - `4200x3000` RGB high-entropy PNG: `status="nothing"` in **20.53s** wall time (76 outputs)
  - `10000x10000` (`100 MP`) smooth RGB PNG: `status="nothing"` in **59.67s** wall time (`duration_ms=54562`, 76 outputs, `exact=True`, child peak OS RSS `1,955.71 MiB`). Standalone 100 MP high-entropy RGBA completed in `171.14s` with `1,563.95 MiB` OS Peak RSS, also within the `240.0s` analyzer timeout and `300s` overall job budget.

## 9. Transactional Publication & Crash Recovery

`decompose()` never writes directly into `output_dir/bitplanes/`:
1. **Per-directory lock**: `_output_dir_lock(output_dir)` serializes concurrent threads (`threading.Lock` per resolved path) and processes (`msvcrt.locking` on Windows / `fcntl.flock` on POSIX via `.bitplanes.lock`) targeting the same `output_dir`, without blocking unrelated directories.
2. **Recovery**: `_recover_incomplete_transactions(output_dir)` cleans any abandoned `.bitplanes.stage.*` directories and restores `.bitplanes.backup` if `bitplanes/` is missing (or removes `.bitplanes.backup` if `bitplanes/` is already published).
3. **Stage & Validate**: All 37 mandatory PNGs, previews, `contact_sheet.png`, and `manifest.json` are generated inside `.bitplanes.stage.<pid>.<uuid>` and verified (`_validate_staged_outputs()`) before publication.
4. **Atomic Swap & Rollback**: `_publish_staged_directory()` moves an existing `bitplanes/` to `.bitplanes.backup`, swaps `stage_dir` into `bitplanes/` via `os.replace()`, rolls back `.bitplanes.backup -> bitplanes/` on swap failure, and removes `.bitplanes.backup` after success.
