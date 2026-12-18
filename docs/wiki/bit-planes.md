\---

title: Bit Planes in Steganography

slug: bit-planes

tags: \[steganography, images, png, bit-plane, beginner]

\---



\## What It Is

In a standard 8-bit RGB image, every pixel has three color channels: Red, Green, and Blue. Each channel stores an integer from `0` to `255`, which is an 8-bit binary number. A \*\*bit plane\*\* is a single slice across the entire image that holds only the bit at one specific position (from bit 7, the most significant bit, down to bit 0, the least significant bit).



Hidden messages or simple black-and-white drawings are often placed inside \*\*bit plane 0\*\* (or bit plane 1) of a single color channel because flipping the lowest bit only changes a pixel's brightness by 1 out of 255—practically invisible to the human eye.



\## How It Works

Suppose a single red pixel has the value `142` (`10001110` in binary). To hide a `1` in its bit plane 0, we overwrite the rightmost bit so it becomes `143` (`10001111`). If we extract only that same bit position from every pixel in the image, a hidden binary message or text shape pops out.



```text

Pixel (R = 142):

Bit position:  7   6   5   4   3   2   1   0

Binary value: \[1] \[0] \[0] \[0] \[1] \[1] \[1] \[0]

&#x20;              ^                           ^

&#x20;     Most Significant Bit        Least Significant Bit

&#x20;     (big visual impact)          (tiny change: +/- 1)

If we stack only bit 0 across all pixels:



Plaintext

Original image (looks normal)     Red channel, bit plane 0

+----------------------------+    +----------------------------+

|  smooth gradient / photo   | -> |  01010100 01000001 ...     |

|                            |    |  ("TARTARUS{...}" or text) |

+----------------------------+    +----------------------------+

Because lossy formats like JPEG recompress pixel values and scramble the lowest bits, bit-plane hiding is usually done on lossless formats such as PNG or BMP.



How to Detect It

Visual inspection: Tools like StegSolve or zsteg let you flip through each channel's bit planes (R0–R7, G0–G7, B0–B7) to spot crisp text, QR codes, or blocky noise patterns that don't match the rest of the image.



Statistical checks: If a smooth gradient suddenly looks noisy in bit plane 0, or if a flat region has alternating 0s and 1s, something may be embedded there.



Extraction scripts: In Python, you can read the raw pixel bytes, mask each channel with \& 1 (or >> k \& 1 for bit plane k), and group the resulting bits into 8-bit ASCII characters.



Which Tartarus Tool Finds It

Tartarus includes bit-plane analysis and LSB extraction helpers in its image analyzer pipeline. You can test a sample against the corpus using the repository's bit-plane analyzer / custom Python bit-plane extractor (as documented in samples/bit-plane/).



Sources

HackTricks — Steganography Tricks



CTF101 — Forensics \& Steganography



PNG Specification — Image Layout \& Filtering (W3C)

