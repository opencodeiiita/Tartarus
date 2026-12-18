---
title: Colour-Palette Tricks in Steganography
slug: colour-palette-tricks
tags: [steganography, palette, png, gif, forensics]
---

# Colour-Palette Tricks

## What is it?

Indexed image formats such as GIF and 8-bit PNG do not store full red, green, and blue values inside every pixel. Instead, they store a lookup table called a palette (`PLTE` chunk in PNG) with up to 256 colours, and each pixel holds only an 8-bit index pointing to one slot in that table.

Colour-palette steganography hides secret data inside the palette order, unused palette slots, or very close colour shades without changing how the picture looks to the human eye.

## How does it work?

There are three common tricks used in CTF challenges:

1. **Duplicate or near-identical colours:** Two slots in the palette look almost identical (for example `#12403A` and `#12403B`). Selecting slot A vs slot B per pixel encodes a `0` or `1` bit while the image looks unchanged.
2. **Reordering palette indices:** Sorting or permuting palette entries encodes bits in the index mapping (`EzStego` uses a sorted palette so LSB flips stay visually smooth).
3. **Hidden data in unused palette slots:** If an image only draws with 60 colours, slots 60 through 255 still sit inside the `PLTE` chunk and can carry raw ASCII or hex bytes.

```text
Normal Indexed Image:
  Palette [0: #000000, 1: #102030, ... 255: #FFFFFF]
  Pixel (x, y) ---> Index 1 ---> Shows #102030

Palette Trick (Near-Duplicate Slots):
  Palette [1: #102030 (bit 0), 2: #102031 (bit 1)]
  Pixel (x, y) ---> Index 1 or 2 ---> Looks identical, leaks 1 bit
```

## How to detect it?

- Check the image colour mode and extract the raw `PLTE` / palette list using Python Pillow (`img.mode == "P"` and `img.getpalette()`).
- Look for repeated RGB triplets, RGB pairs differing by 1, or leftover entries never referenced by any pixel (`img.histogram()`).
- Randomize or remap palette slots to bright contrasting colours (for example alternating black, red, and neon green) in a script or tool like Stegsolve. Any message hidden between nearly identical shades immediately stands out as visible text.

## Tartarus tool

In Tartarus, indexed PNG and GIF uploads are routed to the image analysis pipeline under `backend/app/analyzers/` alongside the existing `samples/` CTF corpus. Palette-based checks inspect PNG `PLTE` entries, unused colour slots, and single-step palette index planes so hidden flags inside indexed images can be surfaced during automated analysis.

## Sources

- [HackTricks - Stego Tricks](https://book.hacktricks.xyz/crypto-and-stego/stego-tricks)
- [W3C PNG Specification - PLTE Palette Chunk](https://www.w3.org/TR/PNG/#11PLTE)
- [Pillow Documentation - Image Modes and Palettes](https://pillow.readthedocs.io/en/stable/handbook/concepts.html#modes)
