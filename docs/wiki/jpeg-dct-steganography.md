---
title: JPEG DCT-Based Steganography
slug: jpeg-dct-steganography
tags: [steganography, jpeg, dct, forensics]
---

# JPEG DCT-Based Steganography

## What It Is

Normal pixel-level LSB steganography works well on lossless formats like PNG, but it breaks right away in JPEG images. Because JPEG uses lossy compression, saving a JPEG re-encodes the image and alters exact pixel RGB values, wiping out raw LSBs.

JPEG DCT-based steganography solves this by hiding secret bits **inside the frequency domain** instead of raw pixels. Before writing the final compressed file, JPEG converts each 8x8 block of pixels into frequency numbers called **Discrete Cosine Transform (DCT) coefficients** and rounds them down. Hiding bits inside those quantized integer coefficients lets the message survive JPEG storage without changing how the picture looks.

## How It Works

During JPEG compression, an image passes through color conversion, 8x8 blocking, DCT transformation, quantization, and lossless Huffman coding. Tools like **JSteg**, **OutGuess**, and **F5** step in right after quantization and tweak the least significant bits of non-zero AC coefficients before Huffman encoding:

```text
8x8 Pixel Block ---> Forward DCT ---> Quantization ---> Modify Non-Zero AC LSBs ---> Huffman JPEG File
                                                                ^
                                                       Secret message bits
                                                  (0/1 coefficients skipped)
```

- **DC vs. AC coefficients:** The top-left value of each 8x8 block (the DC term) holds overall brightness, so changing it causes visible block flicker. Most tools only embed inside **AC coefficients** (the detail frequencies) and skip `0` or `1` values so they do not turn zeros into non-zeros and bloat file size.
- **Matrix encoding (F5):** Older tools like JSteg overwrite coefficient LSBs sequentially, which leaves a mathematical fingerprint. Newer schemes like F5 decrement coefficients or use matrix encoding to flip fewer coefficients per hidden byte.

## How to Detect It

1. **Histogram / Chi-Square checks:** Sequential embedding pairs adjacent coefficient values (such as `2` and `3`, or `-2` and `-3`), making their counts unusually close. Plotting quantized DCT histograms with Python (`jpegio`) exposes this balancing pattern.
2. **Dictionary and signature scans:** Many CTF JPEG challenges use `steghide` or `outguess` under the hood. Testing common rockyou wordlists with `stegseek` or `steghide info` often identifies or extracts the hidden payload quickly.
3. **Double-compression artifacts:** Re-saving an image after embedding leaves mismatched quantization tables or abnormal non-zero AC counts that stand out against clean camera JPEGs.

## Which Tartarus Tool Finds It

In the current codebase, `backend/app/analyzers/` provides the plugin `AnalyzerRegistry` (`registry.py`) and `file_size.py`, so dedicated JPEG DCT inspection is not wired up yet. A planned `BaseAnalyzer` plugin targeting `image/jpeg` can combine `steghide` / `stegseek` checks (using the submission passphrase when provided) with quantized DCT coefficient histogram stats to flag suspicious frequency-domain pairs.

## Sources

- [HackTricks – Stego Tricks](https://book.hacktricks.xyz/crypto-and-stego/stego-tricks)
- [CTF101 – Forensics](https://ctf101.org/)
- [ITU-T Recommendation T.81 (JPEG Compression Standard)](https://www.w3.org/Graphics/JPEG/itu-t81.pdf)
