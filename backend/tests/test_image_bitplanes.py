import numpy as np
from PIL import Image

from app.image_bitplanes import decompose, write_bitplanes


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
