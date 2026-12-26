"""Comprehensive pixel-level and integration tests for BitPlanesAnalyzer."""

from __future__ import annotations

import json
import os
import signal
import struct
import subprocess
import sys
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.analyzers import bitplanes as bitplanes_mod
from app.analyzers.base import AnalyzerContext
from app.analyzers.bitplanes import (
    CHANNELS,
    DEFAULT_SEED,
    PREVIEW_MAX_SIDE,
    PREVIEW_THRESHOLD_SIDE,
    REMAP_COUNT,
    BitPlanesAnalyzer,
    decompose,
    normalize_to_rgba,
    verify_reconstruction_from_files,
)
from app.analyzers.registry import (
    get_default_registry,
    run_analyzer,
)


def _make_synthetic_rgba(width: int = 16, height: int = 16) -> Image.Image:
    """Create a synthetic RGBA image with distinct per-channel bit patterns."""
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    for y in range(height):
        for x in range(width):
            arr[y, x, 0] = (x * 17 + y * 3) & 0xFF
            arr[y, x, 1] = ((x * 5) ^ (y * 29)) & 0xFF
            arr[y, x, 2] = (255 - x * 11 - y * 7) & 0xFF
            arr[y, x, 3] = 0 if (x + y) % 5 == 0 else (128 if x % 2 == 0 else 255)
    return Image.fromarray(arr, mode="RGBA")


def _expected_binary_plane(rgba: np.ndarray, ch_idx: int, bit: int) -> np.ndarray:
    """Independent reference implementation: ((channel >> bit) & 1) * 255."""
    return (((rgba[:, :, ch_idx] >> bit) & 1) * 255).astype(np.uint8)


class TestMathematicalBitExtraction:
    """Verify exact mathematical correctness of all 37 mandatory PNG outputs."""

    def test_all_32_bit_planes_match_reference(self, tmp_path: Path) -> None:
        img = _make_synthetic_rgba(17, 13)
        rgba = np.asarray(img, dtype=np.uint8)

        result = decompose(img, tmp_path, filename="synth.png", verify_from_disk=True)

        assert len(result["mandatory_files"]) == 37
        assert result["manifest"]["mandatory_png_count"] == 37
        assert result["reconstruction"]["exact_vs_normalized"] is True
        assert result["reconstruction"]["mismatch_count"] == 0

        for ch_idx, ch_name in enumerate(CHANNELS):
            for bit in range(8):
                rel = f"bitplanes/{ch_name}_bit_{bit}.png"
                assert rel in result["mandatory_files"]
                plane_path = tmp_path / rel
                assert plane_path.is_file()

                with Image.open(plane_path) as plane_img:
                    assert plane_img.size == (17, 13)
                    actual = np.asarray(plane_img.convert("L"), dtype=np.uint8)

                expected = _expected_binary_plane(rgba, ch_idx, bit)
                np.testing.assert_array_equal(actual, expected)
                assert set(np.unique(actual).tolist()).issubset({0, 255})

    def test_bit_ordering_not_reversed(self, tmp_path: Path) -> None:
        """Bit 0 must be LSB (value=1 -> bit0=255, bit7=0); Bit 7 must be MSB (value=128 -> bit7=255, bit0=0)."""
        arr = np.zeros((2, 2, 4), dtype=np.uint8)
        arr[0, 0] = [1, 2, 4, 8]
        arr[0, 1] = [128, 64, 32, 16]
        arr[1, 0] = [0, 255, 1, 128]
        arr[1, 1] = [255, 0, 128, 1]
        img = Image.fromarray(arr, mode="RGBA")

        decompose(img, tmp_path, filename="order.png")

        with Image.open(tmp_path / "bitplanes/r_bit_0.png") as r0:
            r0_arr = np.asarray(r0.convert("L"))
        with Image.open(tmp_path / "bitplanes/r_bit_7.png") as r7:
            r7_arr = np.asarray(r7.convert("L"))

        assert r0_arr[0, 0] == 255 and r7_arr[0, 0] == 0
        assert r0_arr[0, 1] == 0 and r7_arr[0, 1] == 255

    def test_rgb_lsb_excludes_alpha_channel(self, tmp_path: Path) -> None:
        arr = np.zeros((4, 4, 4), dtype=np.uint8)
        arr[:, :, 0] = 2  # R LSB = 0
        arr[:, :, 1] = 3  # G LSB = 1
        arr[:, :, 2] = 4  # B LSB = 0
        arr[:, :, 3] = 1  # A LSB = 1 (must NOT leak into RGB LSB)
        img = Image.fromarray(arr, mode="RGBA")

        decompose(img, tmp_path, filename="lsb.png")
        with Image.open(tmp_path / "bitplanes/rgb_lsb.png") as lsb_img:
            assert lsb_img.mode == "RGB"
            lsb_arr = np.asarray(lsb_img, dtype=np.uint8)

        expected = np.zeros((4, 4, 3), dtype=np.uint8)
        expected[:, :, 1] = 255
        np.testing.assert_array_equal(lsb_arr, expected)

    def test_four_colour_remaps_are_valid_and_distinct(self, tmp_path: Path) -> None:
        img = _make_synthetic_rgba(24, 24)
        result = decompose(img, tmp_path, filename="remaps.png", seed=DEFAULT_SEED)

        remap_arrays: list[np.ndarray] = []
        for idx in range(REMAP_COUNT):
            rel = f"bitplanes/remap_{idx}.png"
            assert rel in result["mandatory_files"]
            with Image.open(tmp_path / rel) as rimg:
                assert rimg.mode == "RGB"
                assert rimg.size == (24, 24)
                remap_arrays.append(np.asarray(rimg, dtype=np.uint8))

        for i in range(REMAP_COUNT):
            for j in range(i + 1, REMAP_COUNT):
                assert not np.array_equal(remap_arrays[i], remap_arrays[j])


class TestImageModesAndTransparency:
    """Verify explicit handling of RGB, RGBA, L, LA, P, 16-bit, CMYK, and transparency."""

    def test_rgb_mode_expands_opaque_alpha(self, tmp_path: Path) -> None:
        arr = np.array([[[10, 20, 30], [201, 202, 203]]], dtype=np.uint8)
        img = Image.fromarray(arr, mode="RGB")
        result = decompose(img, tmp_path)

        assert result["manifest"]["original_mode"] == "RGB"
        assert result["manifest"]["reconstruction"]["lossless_vs_source"] is True
        with Image.open(tmp_path / "bitplanes/a_bit_0.png") as a0:
            assert np.all(np.asarray(a0.convert("L")) == 255)

    def test_grayscale_l_and_la_modes(self, tmp_path: Path) -> None:
        l_arr = np.array([[0, 1], [128, 255]], dtype=np.uint8)
        l_img = Image.fromarray(l_arr, mode="L")
        res_l = decompose(l_img, tmp_path / "l_out")
        assert res_l["manifest"]["original_mode"] == "L"
        assert res_l["manifest"]["reconstruction"]["lossless_vs_source"] is True
        with Image.open(tmp_path / "l_out/bitplanes/r_bit_0.png") as r0:
            assert np.asarray(r0.convert("L"))[0, 1] == 255
        with Image.open(tmp_path / "l_out/bitplanes/g_bit_7.png") as g7:
            assert np.asarray(g7.convert("L"))[1, 0] == 255

        la_arr = np.zeros((2, 2, 2), dtype=np.uint8)
        la_arr[:, :, 0] = [[5, 6], [7, 8]]
        la_arr[:, :, 1] = [[0, 128], [129, 255]]
        la_img = Image.fromarray(la_arr, mode="LA")
        res_la = decompose(la_img, tmp_path / "la_out")
        assert res_la["manifest"]["original_mode"] == "LA"
        assert res_la["manifest"]["reconstruction"]["lossless_vs_source"] is True
        with Image.open(tmp_path / "la_out/bitplanes/a_bit_0.png") as a0:
            a0_arr = np.asarray(a0.convert("L"))
            assert a0_arr[0, 0] == 0
            assert a0_arr[0, 1] == 0
            assert a0_arr[1, 0] == 255
            assert a0_arr[1, 1] == 255

    def test_palette_and_palette_transparency(self, tmp_path: Path) -> None:
        p_img = Image.new("P", (4, 2))
        palette = [0, 0, 0, 255, 128, 64, 1, 2, 3] + [0] * (256 * 3 - 9)
        p_img.putpalette(palette)
        p_img.putdata([0, 1, 2, 0, 1, 2, 0, 1])
        p_img.info["transparency"] = 0  # index 0 is transparent

        p_path = tmp_path / "pal.png"
        p_img.save(p_path)
        with Image.open(p_path) as loaded:
            result = decompose(loaded, tmp_path / "p_out")

        assert result["manifest"]["original_mode"] == "P"
        assert "transparency" in result["manifest"]["alpha_policy"]
        with Image.open(tmp_path / "p_out/bitplanes/a_bit_7.png") as a7:
            a7_arr = np.asarray(a7.convert("L"))
            assert a7_arr[0, 0] == 0  # transparent index 0
            assert a7_arr[0, 1] == 255  # opaque index 1

    def test_16_bit_grayscale_normalization_policy(self, tmp_path: Path) -> None:
        raw16 = np.array([[0x00FF, 0x0100], [0x8000, 0xFFFF]], dtype=np.uint16)
        img16 = Image.fromarray(raw16)
        result = decompose(img16, tmp_path)

        assert result["manifest"]["original_mode"] == "I;16"
        assert result["manifest"]["effective_bit_depth"] == 16
        assert result["manifest"]["reconstruction"]["lossless_vs_source"] is False
        assert result["manifest"]["reconstruction"]["exact_vs_normalized"] is True
        assert any("16-bit" in w for w in result["manifest"]["warnings"])

        # 0x00FF >> 8 == 0, 0x0100 >> 8 == 1, 0x8000 >> 8 == 128, 0xFFFF >> 8 == 255
        with Image.open(tmp_path / "bitplanes/r_bit_0.png") as r0:
            r0_arr = np.asarray(r0.convert("L"))
            assert r0_arr[0, 0] == 0
            assert r0_arr[0, 1] == 255
            assert r0_arr[1, 1] == 255

    def test_1bit_and_cmyk_modes_supported(self, tmp_path: Path) -> None:
        mono = Image.new("1", (4, 4), 1)
        res1 = decompose(mono, tmp_path / "m1")
        assert res1["manifest"]["mandatory_png_count"] == 37

        cmyk = Image.new("CMYK", (4, 4), (10, 20, 30, 40))
        resc = decompose(cmyk, tmp_path / "mcmyk")
        assert resc["manifest"]["original_mode"] == "CMYK"
        assert resc["manifest"]["reconstruction"]["lossless_vs_source"] is False

    def test_unsupported_float_mode_rejected(self) -> None:
        f_img = Image.fromarray(np.zeros((4, 4), dtype=np.float32), mode="F")
        with pytest.raises(ValueError, match="Unsupported image mode"):
            normalize_to_rgba(f_img)


class TestBoundariesStatisticsAndDeterminism:
    """Verify boundary dimensions, Shannon entropy, reconstruction, and determinism."""

    @pytest.mark.parametrize("size", [(1, 1), (1, 19), (19, 1), (7, 11)])
    def test_boundary_dimensions(self, tmp_path: Path, size: tuple[int, int]) -> None:
        img = Image.new("RGB", size, (170, 85, 255))
        result = decompose(img, tmp_path)
        assert result["manifest"]["mandatory_png_count"] == 37
        assert result["reconstruction"]["exact_vs_normalized"] is True
        with Image.open(tmp_path / "bitplanes/r_bit_0.png") as p:
            assert p.size == size

    def test_shannon_entropy_constant_vs_balanced_planes(self, tmp_path: Path) -> None:
        arr = np.zeros((2, 4, 4), dtype=np.uint8)
        arr[:, :2, 0] = 0  # r_bit_0: 4 zeros, 4 ones -> entropy 1.0
        arr[:, 2:, 0] = 1
        arr[:, :, 1] = 255  # g_bit_0: all ones -> entropy 0.0
        arr[:, :, 2] = 0  # b_bit_0: all zeros -> entropy 0.0
        img = Image.fromarray(arr, mode="RGBA")

        result = decompose(img, tmp_path)
        stats = result["manifest"]["plane_statistics"]
        assert stats["r0"]["entropy_bits"] == pytest.approx(1.0, abs=1e-6)
        assert stats["g0"]["entropy_bits"] == 0.0
        assert stats["b0"]["entropy_bits"] == 0.0

    def test_deterministic_outputs_across_runs(self, tmp_path: Path) -> None:
        img = _make_synthetic_rgba(20, 20)
        res1 = decompose(img, tmp_path / "run1", seed=DEFAULT_SEED)
        res2 = decompose(img, tmp_path / "run2", seed=DEFAULT_SEED)
        decompose(img, tmp_path / "run_diff", seed=DEFAULT_SEED + 99)

        inv1 = {item["path"]: item["sha256"] for item in res1["manifest"]["output_inventory"]}
        inv2 = {item["path"]: item["sha256"] for item in res2["manifest"]["output_inventory"]}
        for idx in range(REMAP_COUNT):
            rel = f"bitplanes/remap_{idx}.png"
            assert inv1[rel] == inv2[rel]
            with (
                Image.open(tmp_path / "run1" / rel) as im1,
                Image.open(tmp_path / "run_diff" / rel) as im_d,
            ):
                assert not np.array_equal(
                    np.asarray(im1.convert("RGB")),
                    np.asarray(im_d.convert("RGB")),
                )

    def test_verify_reconstruction_from_files_detects_tampering(
        self, tmp_path: Path
    ) -> None:
        img = _make_synthetic_rgba(8, 8)
        rgba, norm = normalize_to_rgba(img)
        decompose(img, tmp_path)

        plane_paths = {
            (ch, bit): tmp_path / f"bitplanes/{ch}_bit_{bit}.png"
            for ch in CHANNELS
            for bit in range(8)
        }
        clean = verify_reconstruction_from_files(rgba, plane_paths, norm)
        assert clean["exact_vs_normalized"] is True

        # Flip one pixel in r_bit_0.png on disk
        with Image.open(plane_paths[("r", 0)]) as p:
            tampered = np.asarray(p.convert("L"), dtype=np.uint8).copy()
        tampered[0, 0] = 0 if tampered[0, 0] == 255 else 255
        Image.fromarray(tampered, mode="L").convert("1").save(plane_paths[("r", 0)])

        tampered_res = verify_reconstruction_from_files(rgba, plane_paths, norm)
        assert tampered_res["exact_vs_normalized"] is False
        assert tampered_res["mismatch_count"] == 1


class TestLargeImagesAndErrorHandling:
    """Verify >4096 px preview generation, full-res preservation, and failure handling."""

    def test_large_image_generates_previews_and_preserves_full_res(
        self, tmp_path: Path
    ) -> None:
        # 4097 x 4 triggers PREVIEW_THRESHOLD_SIDE without huge RAM
        width = PREVIEW_THRESHOLD_SIDE + 1
        height = 4
        arr = np.zeros((height, width, 3), dtype=np.uint8)
        arr[:, ::2, 0] = 255
        img = Image.fromarray(arr, mode="RGB")

        result = decompose(img, tmp_path, filename="wide.png")
        assert result["manifest"]["preview_generated"] is True
        assert len(result["preview_map"]) == 37

        # Full-res output must remain 4097x4
        with Image.open(tmp_path / "bitplanes/r_bit_0.png") as full_plane:
            assert full_plane.size == (width, height)

        # Preview output must be downscaled to <= PREVIEW_MAX_SIDE
        with Image.open(tmp_path / "bitplanes/previews/r_bit_0.png") as prev_plane:
            assert max(prev_plane.size) <= PREVIEW_MAX_SIDE

    def test_max_pixels_guard_rejects_oversized_input(self) -> None:
        img = Image.new("RGB", (100, 100))
        with pytest.raises(ValueError, match="exceeds limit"):
            normalize_to_rgba(img, max_pixels=5000)

    def test_analyzer_handles_corrupt_and_missing_files_safely(
        self, tmp_path: Path
    ) -> None:
        corrupt = tmp_path / "corrupt.png"
        corrupt.write_bytes(b"not-a-valid-png")
        result_dir = tmp_path / "out_corrupt"
        result_dir.mkdir()

        analyzer = BitPlanesAnalyzer()
        res_corrupt = analyzer.run(
            AnalyzerContext(
                file_path=corrupt,
                result_dir=result_dir,
                mime="image/png",
                submission_id="sub-corrupt",
            )
        )
        assert res_corrupt.status == "error"
        assert "failed" in res_corrupt.summary.lower()

        res_missing = analyzer.run(
            AnalyzerContext(
                file_path=tmp_path / "missing.png",
                result_dir=result_dir,
                mime="image/png",
                submission_id="sub-missing",
            )
        )
        assert res_missing.status == "error"


class TestAnalyzerPluginIntegration:
    """Verify real discovery, MIME filtering, and run_analyzer execution."""

    def test_registry_discovers_and_plans_bitplanes_analyzer(self, tmp_path: Path) -> None:
        registry = get_default_registry()
        registry.discover("app.analyzers")

        analyzer = registry.get("bitplanes")
        assert isinstance(analyzer, BitPlanesAnalyzer)

        img_ctx = AnalyzerContext(
            file_path=tmp_path / "img.png",
            result_dir=tmp_path,
            mime="image/png",
            deep=False,
        )
        img_plan = registry.plan(img_ctx)
        assert any(
            isinstance(item.analyzer, BitPlanesAnalyzer) and item.skipped is None
            for item in img_plan
        )

        pdf_ctx = AnalyzerContext(
            file_path=tmp_path / "doc.pdf",
            result_dir=tmp_path,
            mime="application/pdf",
            deep=False,
        )
        pdf_plan = registry.plan(pdf_ctx)
        pdf_entry = next(
            item for item in pdf_plan if isinstance(item.analyzer, BitPlanesAnalyzer)
        )
        assert pdf_entry.skipped is not None
        assert pdf_entry.skipped.status == "skipped"

    def test_run_analyzer_end_to_end_produces_valid_result_contract(
        self, tmp_path: Path
    ) -> None:
        sample_path = tmp_path / "sample.png"
        _make_synthetic_rgba(12, 12).save(sample_path)
        result_dir = tmp_path / "results"
        result_dir.mkdir()

        default_reg = get_default_registry()
        analyzer = default_reg.get("bitplanes")
        ctx = AnalyzerContext(
            file_path=sample_path,
            result_dir=result_dir,
            mime="image/png",
            deep=False,
            submission_id="sub-e2e-1",
        )

        res = run_analyzer(analyzer, ctx)
        assert res.status == "nothing"
        assert res.meta["mandatory_png_count"] == 37
        assert res.meta["reconstruction_exact"] is True
        assert "bitplanes/manifest.json" in res.files
        assert "bitplanes/contact_sheet.png" in res.files
        assert len(res.files) == 39

        for rel in res.files:
            assert not Path(rel).is_absolute()
            assert ".." not in Path(rel).parts
            assert (result_dir / rel).is_file()

        manifest = json.loads(
            (result_dir / "bitplanes/manifest.json").read_text(encoding="utf-8")
        )
        assert manifest["mandatory_png_count"] == 37
        assert manifest["source_filename"] == "sample.png"


def _build_16bit_gray_png_with_trns(rows: np.ndarray, trns_val: int) -> bytes:
    """Build a valid 16-bit grayscale PNG (color type 0, bit depth 16) with tRNS."""
    height, width = rows.shape

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 16, 0, 0, 0, 0)
    trns = struct.pack(">H", trns_val)
    raw_scanlines = b"".join(b"\x00" + rows[y].astype(">u2").tobytes() for y in range(height))
    idat = zlib.compress(raw_scanlines)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"tRNS", trns)
        + _chunk(b"IDAT", idat)
        + _chunk(b"IEND", b"")
    )


class TestMaintainerReviewRegressions:
    """Focused regressions for all four PR #187 maintainer findings."""

    def test_16bit_grayscale_png_trns_compared_before_downshift(
        self, tmp_path: Path
    ) -> None:
        # tRNS is 0x0100 (256). Value 0x0101 (257) downshifts to 1 just like 256,
        # so comparing after >> 8 would wrongly mark (0, 1) transparent.
        pixels = np.array([[0x0100, 0x0101], [0x0000, 0xFFFF]], dtype=np.uint16)
        png_path = tmp_path / "gray16_trns.png"
        png_path.write_bytes(_build_16bit_gray_png_with_trns(pixels, trns_val=0x0100))

        with Image.open(png_path) as loaded:
            assert loaded.mode == "I;16"
            assert loaded.info.get("transparency") == 0x0100
            res = decompose(loaded, tmp_path / "out")

        assert "tRNS" in res["manifest"]["alpha_policy"]
        with Image.open(tmp_path / "out/bitplanes/a_bit_0.png") as a0:
            a0_arr = np.asarray(a0.convert("L"))
        with Image.open(tmp_path / "out/bitplanes/a_bit_7.png") as a7:
            a7_arr = np.asarray(a7.convert("L"))

        # (0, 0) == 0x0100 -> transparent (0); (0, 1), (1, 0), (1, 1) -> opaque (255)
        expected_alpha = np.array([[0, 255], [255, 255]], dtype=np.uint8)
        np.testing.assert_array_equal(a0_arr, expected_alpha)
        np.testing.assert_array_equal(a7_arr, expected_alpha)

    def test_oversized_image_rejected_before_load_is_called(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        img_path = tmp_path / "too_big.png"
        Image.new("RGB", (20, 20), (10, 20, 30)).save(img_path)
        result_dir = tmp_path / "out"
        result_dir.mkdir()

        load_called = False
        orig_load = Image.Image.load

        def spy_load(self: Image.Image):  # type: ignore[no-untyped-def]
            nonlocal load_called
            load_called = True
            return orig_load(self)

        monkeypatch.setattr(Image.Image, "load", spy_load)
        monkeypatch.setattr(bitplanes_mod, "MAX_IMAGE_PIXELS", 100)

        res = BitPlanesAnalyzer().run(
            AnalyzerContext(
                file_path=img_path,
                result_dir=result_dir,
                mime="image/png",
                submission_id="sub-oversized",
            )
        )
        assert res.status == "error"
        assert "exceeds limit" in res.summary
        assert load_called is False

    def test_all_four_remaps_distinguish_high_bit_rgb_differences(
        self, tmp_path: Path
    ) -> None:
        # All 6 distinct colours share the old 8-bit index ((R&7)<<5 | (G&7)<<2 | (B&3)) == 0.
        # Pixel (0, 6) duplicates (0, 1) to verify deterministic consistency.
        row = np.array(
            [
                [0, 0, 0],
                [8, 0, 0],
                [16, 0, 0],
                [0, 8, 0],
                [0, 0, 4],
                [248, 248, 252],
                [8, 0, 0],
            ],
            dtype=np.uint8,
        )
        img = Image.fromarray(row.reshape(1, 7, 3), mode="RGB")
        decompose(img, tmp_path, seed=DEFAULT_SEED)

        for idx in range(REMAP_COUNT):
            with Image.open(tmp_path / f"bitplanes/remap_{idx}.png") as rimg:
                assert rimg.mode == "RGB"
                pixels = np.asarray(rimg, dtype=np.uint8).reshape(7, 3)

            first_six = [tuple(int(c) for c in pixels[i]) for i in range(6)]
            assert len(set(first_six)) == 6, f"Collision in remap_{idx}"
            assert tuple(int(c) for c in pixels[6]) == first_six[1]

    def test_bounded_outstanding_jobs_never_exceeds_limit_and_propagates_errors(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        img = _make_synthetic_rgba(16, 16)
        lock = threading.Lock()
        in_flight = 0
        peak_in_flight = 0
        orig_encode = bitplanes_mod._encode_bit_plane_job

        def tracked_encode(*args, **kwargs):  # type: ignore[no-untyped-def]
            nonlocal in_flight, peak_in_flight
            with lock:
                in_flight += 1
                peak_in_flight = max(peak_in_flight, in_flight)
            try:
                time.sleep(0.01)
                return orig_encode(*args, **kwargs)
            finally:
                with lock:
                    in_flight -= 1

        monkeypatch.setattr(bitplanes_mod, "_encode_bit_plane_job", tracked_encode)
        res = decompose(img, tmp_path / "bounded", max_outstanding_jobs=2)
        assert res["manifest"]["mandatory_png_count"] == 37
        assert 1 <= peak_in_flight <= 2

        def failing_encode(*args, **kwargs):  # type: ignore[no-untyped-def]
            raise OSError("simulated disk write failure")

        monkeypatch.setattr(bitplanes_mod, "_encode_bit_plane_job", failing_encode)
        with pytest.raises(OSError, match="simulated disk write failure"):
            decompose(img, tmp_path / "failing", max_outstanding_jobs=2)

    def test_large_4200x3000_image_completes_through_real_registry(
        self, tmp_path: Path
    ) -> None:
        """Mandatory acceptance test: 4200x3000 completes through real registry."""
        width, height = 4200, 3000
        x = np.linspace(0, 255, width, dtype=np.uint8)
        y = np.linspace(0, 255, height, dtype=np.uint8)[:, None]
        r = np.broadcast_to(x, (height, width))
        g = np.broadcast_to(y, (height, width))
        b = ((r.astype(np.uint16) + g.astype(np.uint16)) // 2).astype(np.uint8)
        img = Image.fromarray(np.stack([r, g, b], axis=-1), mode="RGB")

        src_path = tmp_path / "large_4200x3000.png"
        img.save(src_path, format="PNG", compress_level=1)
        result_dir = tmp_path / "registry_4200"
        result_dir.mkdir()

        registry = get_default_registry()
        analyzer = registry.get("bitplanes")
        ctx = AnalyzerContext(
            file_path=src_path,
            result_dir=result_dir,
            mime="image/png",
            deep=False,
            submission_id="sub-4200x3000",
        )
        assert analyzer in registry.select(ctx)

        res = run_analyzer(analyzer, ctx)
        assert res.status == "nothing"
        assert res.meta["mandatory_png_count"] == 37
        assert res.meta["preview_generated"] is True
        assert res.meta["reconstruction_exact"] is True
        assert len(res.files) == 76

        for ch in CHANNELS:
            for bit in range(8):
                rel = f"bitplanes/{ch}_bit_{bit}.png"
                assert rel in res.files
                with Image.open(result_dir / rel) as plane_im:
                    assert plane_im.format == "PNG"
                    assert plane_im.size == (width, height)
                prev_rel = f"bitplanes/previews/{ch}_bit_{bit}.png"
                assert prev_rel in res.files
                with Image.open(result_dir / prev_rel) as prev_im:
                    assert prev_im.format == "PNG"
                    assert max(prev_im.size) <= PREVIEW_MAX_SIDE

        for extra_rel in ("bitplanes/rgb_lsb.png", *(f"bitplanes/remap_{i}.png" for i in range(REMAP_COUNT))):
            assert extra_rel in res.files
            with Image.open(result_dir / extra_rel) as full_im:
                assert full_im.format == "PNG"
                assert full_im.size == (width, height)

        with Image.open(result_dir / "bitplanes/contact_sheet.png") as sheet_im:
            assert sheet_im.format == "PNG"
            assert sheet_im.width > 0 and sheet_im.height > 0

        manifest = json.loads(
            (result_dir / "bitplanes/manifest.json").read_text(encoding="utf-8")
        )
        assert manifest["mandatory_png_count"] == 37
        assert manifest["preview_generated"] is True


class TestTransactionalPublicationAndRecovery:
    """Verify crash-safe staging, validation, rollback, SIGKILL, and concurrency."""

    @staticmethod
    def _assert_all_37_dimensions(
        out_root: Path, expected_size: tuple[int, int]
    ) -> None:
        names = [f"{ch}_bit_{b}.png" for ch in CHANNELS for b in range(8)] + [
            "rgb_lsb.png",
            *(f"remap_{i}.png" for i in range(REMAP_COUNT)),
        ]
        for name in names:
            with Image.open(out_root / name) as im:
                assert im.size == expected_size, f"{name} has {im.size}, expected {expected_size}"

    def test_encoding_failure_midway_preserves_previous_16x16_generation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        small = _make_synthetic_rgba(16, 16)
        decompose(small, tmp_path, filename="small.png")
        out_root = tmp_path / "bitplanes"
        self._assert_all_37_dimensions(out_root, (16, 16))

        # 2000x2000 run fails during remap encoding (after 32 bit planes staged).
        def fail_remap(*args, **kwargs):  # type: ignore[no-untyped-def]
            raise OSError("simulated remap encoding failure")

        monkeypatch.setattr(bitplanes_mod, "_encode_remap_job", fail_remap)
        large = Image.new("RGB", (2000, 2000), (12, 34, 56))
        with pytest.raises(OSError, match="simulated remap encoding failure"):
            decompose(large, tmp_path, filename="large.png")

        # Every published file must still belong to the 16x16 generation.
        self._assert_all_37_dimensions(out_root, (16, 16))
        assert not any(
            p.name.startswith(bitplanes_mod._STAGE_PREFIX) for p in tmp_path.iterdir()
        )

    def test_subprocess_kill_during_2000x2000_preserves_16x16_and_recovers(
        self, tmp_path: Path
    ) -> None:
        small = _make_synthetic_rgba(16, 16)
        decompose(small, tmp_path, filename="small.png")
        out_root = tmp_path / "bitplanes"
        self._assert_all_37_dimensions(out_root, (16, 16))

        child_code = (
            "from pathlib import Path\n"
            "from PIL import Image\n"
            "from app.analyzers.bitplanes import decompose\n"
            f"img = Image.new('RGB', (2000, 2000), (10, 20, 30))\n"
            f"decompose(img, Path({str(tmp_path)!r}), filename='killed.png')\n"
        )
        backend_dir = str(Path(__file__).resolve().parents[1])
        env = dict(os.environ)
        env["PYTHONPATH"] = backend_dir
        proc = subprocess.Popen([sys.executable, "-c", child_code], env=env)
        try:
            # Wait until staging directory has begun writing r_bit_0.png, then kill.
            deadline = time.monotonic() + 15.0
            staged_r0 = None
            while time.monotonic() < deadline:
                for entry in tmp_path.iterdir():
                    if entry.is_dir() and entry.name.startswith(
                        bitplanes_mod._STAGE_PREFIX
                    ):
                        cand = entry / "r_bit_0.png"
                        if cand.exists():
                            staged_r0 = cand
                            break
                if staged_r0 is not None or proc.poll() is not None:
                    break
                time.sleep(0.02)

            assert staged_r0 is not None, "Child did not enter staging before exiting"
            if os.name == "posix":
                os.kill(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
            proc.wait(timeout=5.0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5.0)

        # Previous 16x16 generation must remain completely intact (zero mixed files).
        self._assert_all_37_dimensions(out_root, (16, 16))

        # Subsequent run recovers abandoned staging and publishes 24x24 cleanly.
        next_img = _make_synthetic_rgba(24, 24)
        decompose(next_img, tmp_path, filename="next.png")
        self._assert_all_37_dimensions(out_root, (24, 24))
        assert not any(
            p.name.startswith(bitplanes_mod._STAGE_PREFIX) for p in tmp_path.iterdir()
        )

    def test_publication_rollback_and_idempotent_recovery(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        decompose(_make_synthetic_rgba(16, 16), tmp_path, filename="v1.png")
        out_root = tmp_path / "bitplanes"
        self._assert_all_37_dimensions(out_root, (16, 16))

        orig_replace = os.replace
        calls = 0

        def fail_second_replace(src, dst):  # type: ignore[no-untyped-def]
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("simulated swap failure")
            return orig_replace(src, dst)

        monkeypatch.setattr(bitplanes_mod.os, "replace", fail_second_replace)
        with pytest.raises(OSError, match="simulated swap failure"):
            decompose(_make_synthetic_rgba(24, 24), tmp_path, filename="v2.png")

        # Rollback restored 16x16 generation intact.
        self._assert_all_37_dimensions(out_root, (16, 16))

        # Simulate crash between backup move and stage swap, then recover twice.
        monkeypatch.undo()
        backup_dir = tmp_path / bitplanes_mod._BACKUP_DIRNAME
        os.replace(out_root, backup_dir)
        assert not out_root.exists()
        bitplanes_mod._recover_incomplete_transactions(tmp_path)
        bitplanes_mod._recover_incomplete_transactions(tmp_path)
        self._assert_all_37_dimensions(out_root, (16, 16))
        assert not backup_dir.exists()

    def test_stale_previews_removed_when_replacing_large_with_small(
        self, tmp_path: Path
    ) -> None:
        wide = Image.new("RGB", (PREVIEW_THRESHOLD_SIDE + 1, 4), (1, 2, 3))
        decompose(wide, tmp_path, filename="wide.png")
        assert (tmp_path / "bitplanes/previews/r_bit_0.png").is_file()

        decompose(_make_synthetic_rgba(16, 16), tmp_path, filename="small.png")
        assert not (tmp_path / "bitplanes/previews").exists()
        self._assert_all_37_dimensions(tmp_path / "bitplanes", (16, 16))

    def test_concurrent_executions_on_same_output_dir_stay_consistent(
        self, tmp_path: Path
    ) -> None:
        img_a = _make_synthetic_rgba(16, 16)
        img_b = _make_synthetic_rgba(32, 32)

        with ThreadPoolExecutor(max_workers=2) as pool:
            fa = pool.submit(decompose, img_a, tmp_path, filename="a.png")
            fb = pool.submit(decompose, img_b, tmp_path, filename="b.png")
            fa.result(timeout=30.0)
            fb.result(timeout=30.0)

        out_root = tmp_path / "bitplanes"
        with Image.open(out_root / "r_bit_0.png") as first_im:
            winning_size = first_im.size
        assert winning_size in {(16, 16), (32, 32)}
        self._assert_all_37_dimensions(out_root, winning_size)
        assert not any(
            p.name.startswith(bitplanes_mod._STAGE_PREFIX) for p in tmp_path.iterdir()
        )
        assert not (tmp_path / bitplanes_mod._BACKUP_DIRNAME).exists()

    def test_analyzer_timeout_sized_within_job_budget(self) -> None:
        from app.config import settings

        assert BitPlanesAnalyzer.timeout == 240.0
        assert BitPlanesAnalyzer.timeout < settings.job_timeout_seconds
