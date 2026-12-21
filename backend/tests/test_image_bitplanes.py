import numpy as np
from PIL import Image

from app.analyzers.bitplanes import decompose, write_bitplanes


def test_bit_order_combined_lsb_and_remap_names():
    image = Image.frombytes("RGBA", (1, 1), bytes((129, 2, 5, 128)))
    result = dict(decompose(image))

    assert len(result) == 37
    assert result["r-bit-0"].getpixel((0, 0)) == 255
    assert result["r-bit-7"].getpixel((0, 0)) == 255
    assert result["r-bit-1"].getpixel((0, 0)) == 0
    assert result["g-bit-1"].getpixel((0, 0)) == 255
    assert result["a-bit-7"].getpixel((0, 0)) == 255
    assert result["rgb-lsb"].getpixel((0, 0)) == (255, 0, 255)
    assert result["palette-1"].getpixel((0, 0))[3] == 128
    assert "palette-4" in result


def test_palette_transparency_is_retained_and_remaps_are_repeatable():
    image = Image.new("P", (2, 1))
    image.putpalette([1, 2, 3, 10, 20, 30] + [0] * 762)
    image.putdata([0, 1])
    image.info["transparency"] = 0
    first = dict(decompose(image, seed=11))
    second = dict(decompose(image, seed=11))

    assert list(first["a-bit-7"].convert("L").tobytes()) == [0, 255]
    assert first["palette-4"].tobytes() == second["palette-4"].tobytes()


def test_16_bit_grayscale_uses_high_byte_instead_of_clipping():
    image = Image.fromarray(np.array([[256, 32768, 65535]], dtype=np.uint16))
    result = dict(decompose(image))

    assert list(result["r-bit-0"].convert("L").tobytes()) == [255, 0, 255]
    assert list(result["g-bit-7"].convert("L").tobytes()) == [0, 255, 255]
    assert list(result["a-bit-0"].convert("L").tobytes()) == [255, 255, 255]


def test_full_resolution_files_and_smaller_previews(tmp_path):
    image = Image.new("RGB", (8, 4), (255, 1, 0))
    files = write_bitplanes(image, tmp_path, preview_limit=4)

    assert len(files) == 74
    with Image.open(tmp_path / "r-bit-0.png") as full:
        assert full.size == (8, 4)
        assert full.getpixel((0, 0)) == 255
    with Image.open(tmp_path / "r-bit-0-preview.png") as preview:
        assert preview.size == (4, 2)


def test_streamed_pngs_match_in_memory_planes_for_odd_widths(tmp_path):
    random = np.random.default_rng(7)
    pixels = random.integers(0, 256, (137, 19, 4), dtype=np.uint8)
    image = Image.fromarray(pixels)
    files = write_bitplanes(image, tmp_path, seed=42)
    expected = dict(decompose(image, seed=42))

    assert len(files) == 37
    for name, output in expected.items():
        with Image.open(tmp_path / f"{name}.png") as saved:
            assert saved.mode == output.mode
            assert saved.tobytes() == output.tobytes()


def test_streamed_palette_and_16_bit_images(tmp_path):
    palette = Image.new("P", (3, 2))
    palette.putpalette([20, 30, 40, 200, 210, 220] + [0] * 762)
    palette.putdata([0, 1, 0, 1, 0, 1])
    palette.info["transparency"] = 0
    gray = Image.fromarray(
        np.array([[0, 255, 256], [32768, 65000, 65535]], dtype=np.uint16)
    )

    for index, image in enumerate((palette, gray)):
        folder = tmp_path / str(index)
        write_bitplanes(image, folder)
        for name, output in decompose(image):
            with Image.open(folder / f"{name}.png") as saved:
                assert saved.tobytes() == output.tobytes()


def test_invalid_preview_limit_is_rejected(tmp_path):
    import pytest

    with pytest.raises(ValueError):
        write_bitplanes(Image.new("RGB", (1, 1)), tmp_path, preview_limit=0)


def test_analyzer_contract_returns_relative_files_when_available(tmp_path):
    import pytest

    base = pytest.importorskip("app.analyzers.base")
    from app.analyzers.registry import discover_analyzers

    from app.analyzers.bitplanes import BitPlanesAnalyzer

    source = tmp_path / "source.png"
    Image.new("RGB", (3, 2), (1, 2, 3)).save(source)
    ctx = base.AnalyzerContext(
        image_path=source, mime="image/png", result_dir=tmp_path / "results"
    )
    analyzer = BitPlanesAnalyzer()
    assert analyzer.skip_reason(ctx) is None
    assert any(item.name == analyzer.name for item in discover_analyzers())
    result = analyzer.run(ctx)
    assert result.status == "found"
    assert len(result.files) == 37
    assert all((ctx.result_dir / name).is_file() for name in result.files)


def test_16_bit_png_transparency_before_downshift(tmp_path):
    # Both samples have the same high byte. Only the exact tRNS match is clear.
    source = tmp_path / "gray.png"
    Image.fromarray(np.array([[0x1234, 0x1235]], dtype=np.uint16)).save(
        source, transparency=0x1234
    )
    with Image.open(source) as image:
        assert image.info["transparency"] == 0x1234
        write_bitplanes(image, tmp_path)
    for bit in range(8):
        with Image.open(tmp_path / f"a-bit-{bit}.png") as plane:
            assert plane.convert("L").tobytes() == bytes([0, 255])
    with Image.open(tmp_path / "palette-1.png") as remap:
        assert remap.getchannel("A").tobytes() == bytes([0, 255])


def test_preview_strips_match_whole_resize(tmp_path):
    pixels = np.random.default_rng(17).integers(0, 256, (417, 53, 4), dtype=np.uint8)
    image = Image.fromarray(pixels)
    write_bitplanes(image, tmp_path, preview_limit=259, seed=8)
    expected = image.resize((33, 259), Image.Resampling.NEAREST)
    for name, output in decompose(expected, seed=8):
        with Image.open(tmp_path / f"{name}-preview.png") as saved:
            assert saved.tobytes() == output.tobytes()
