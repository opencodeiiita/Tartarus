"""Comprehensive pixel-level and integration tests for BitPlanesAnalyzer."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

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
                assert rimg.mode == "P"
                assert rimg.size == (24, 24)
                remap_arrays.append(np.asarray(rimg.convert("RGB"), dtype=np.uint8))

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
