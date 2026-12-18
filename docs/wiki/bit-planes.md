---
title: Bit Plane Steganography
slug: bit-planes
tags: [steganography, images, png, bit-planes, beginner]
---

# Bit Plane Steganography

## What It Is

Bit plane steganography is a technique that allows us to hide data like a flag, some text, or a QR code in one binary layer of an image. In a standard 24-bit image, every pixel is made up of three colour channels (RGB): Red, Green, and Blue. Each colour channel is represented by an 8-bit integer whose value lies from 0 to 255 (2⁸ − 1).

If we extract the exact same bit position from every pixel in one colour channel, we produce a 1-bit black-and-white image called a **bit plane**. Because each channel contains 8 bits, every channel splits into 8 separate bit planes (24 total for RGB). In an 8-bit channel, bit 7 is the Most Significant Bit (MSB), contributing 128 when set and carrying the main visual structure of the image. Bit 0 is the Least Significant Bit (LSB), contributing only 1 when set, so modifying it has a minimal effect on the overall colour.

## How It Works

Changing bit 0 (LSB) of a pixel changes its colour intensity by only 1 out of 255, which is usually hard to notice. For example, changing a pixel's Red value from `182` (`10110110`) to `183` (`10110111`) only alters the rightmost bit, leaving the pixel looking virtually identical to the human eye.

To hide a message, we create a black-and-white pattern of our text or image matching the cover image's dimensions and overwrite a single low bit plane (usually Plane 0 or Plane 1) of one colour channel with those binary values. Lossless formats like PNG are typically used because lossy compression (like JPEG) alters pixel values and destroys the hidden bits.

**Example**
```text
One Pixel's Red Channel (182 -> 183)
Bit Position:  7   6   5   4   3   2   1  [0]
Before (182):  1   0   1   1   0   1   1  [0]
After  (183):  1   0   1   1   0   1   1  [1]
               ^                           ^
               MSB (Plane 7)               LSB (Plane 0)
               Contributes 128             Contributes 1 (overwritten)

Example — Slicing a Channel into 8 Planes (appearance varies by image):
Plane 7 (MSB) -> Often shows clear, high-contrast outlines of the image
Plane 4       -> Often shows rougher shading and mid-level details
Plane 0 (LSB) -> Often looks like static, though patterns can appear even without hidden data
```

## How to Detect It

To check an image for bit-plane steganography, inspect each bit plane individually rather than looking at the composite image:

1. **Split the channels:** Separate the image into its Red, Green, and Blue channels.
2. **Extract all 8 planes per channel:** Render each bit position (0 through 7) as a black-and-white image, where `0` is black and `1` is white.
3. **Look for anomalies:** Scan the lower planes (especially Plane 0, Plane 1, and Plane 2) for readable text, QR codes, sharp geometric shapes, or unnatural straight edges that do not match the original picture.
4. **Use dedicated tools:** Tools like `StegSolve`, `zsteg` (for PNG/BMP), or Python scripts using Pillow/NumPy can quickly cycle through every bit plane.

## Finding It with Tartarus

You can inspect individual RGB bit planes directly using the planned **Tartarus bit-plane viewer**, which will let you toggle through channels and bit positions (0–7) to visually spot hidden flags, text, or patterns without writing custom scripts.

## Sources

- [HackTricks – Stego Tricks]([https://book.hacktricks.wiki/en/crypto-stego/stego-tricks.html](https://github.com/HackTricks-wiki/hacktricks/blob/master/src/stego/images/README.md))
- [CTF101 – Steganography]([https://ctf101.org/forensics/what-is-steganography/](https://github.com/osirislab/ctf101/blob/main/docs/forensics/what-is-stegonagraphy.md))
- [Wikipedia – Bit plane](https://en.wikipedia.org/wiki/Bit_plane) 
