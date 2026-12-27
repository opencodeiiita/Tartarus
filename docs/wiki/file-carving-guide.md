---
title: File Carving for Hidden Payloads
slug: file-carving-guide
tags: [steganography, forensics, file-carving, binwalk, foremost, beginner]
---

# File Carving for Hidden Payloads

## What Is File Carving?

File carving is a forensic technique that extracts hidden or deleted files from a raw stream of bytes without needing a filesystem table or directory entry. In image steganography and CTF challenges, an attacker often hides a secret archive, text file, or second image inside a normal-looking PNG or JPEG. Because standard image viewers stop reading once the main image ends (for example, at a PNG `IEND` chunk or JPEG `EOI` marker), the picture displays normally while the hidden payload sits unnoticed in the same file.

## How It Works

Every common file format begins with a short, predictable sequence of bytes called a **magic number** (or file signature), and many formats also have a footer marker at the end:

- **PNG**: starts with `89 50 4E 47 0D 0A 1A 0A` and ends with `IEND`
- **JPEG**: starts with `FF D8 FF` and ends with `FF D9`
- **ZIP**: starts with `50 4B 03 04` (`PK..`)

A file carver scans the entire binary byte by byte, ignoring the outer container's boundaries. Whenever it spots a known header signature, it slices out the bytes from that offset up to the matching footer (or calculated length) and writes the recovered artifact to disk:

```text
Raw File Bytes (e.g., cover.png)
+-------------------------+------+------------------------+
| PNG Header + Pixel Data | IEND | PK.. hidden flag.zip   |
+-------------------------+------+------------------------+
0x0000                           0x0A10 (Carved offset!)
                                 └──> Carved out as flag.zip
```

## How to Detect It

1. **Signature scanning**: Run `binwalk <image>` to list every embedded file signature and its exact decimal/hex byte offset. A clean image normally shows only its own header at offset `0x0` (plus its compressed stream). Extra signatures at later offsets—such as `Zip archive data`—strongly indicate an embedded payload.
2. **Header-footer carving**: Run `foremost -i <image> -o out_dir` to scan for known headers and footers and automatically carve matching files into type-organized folders alongside an `audit.txt` summary.
3. **Inspection**: Always check carved archives safely for path traversal (`../`) or oversized decompression before opening them.

## Which Tartarus Tool Finds It?

Tartarus detects and extracts carved payloads using **Binwalk** and **Foremost** (`binwalk` and `foremost`, installed in the backend container and integrated via the `carving` analyzer). When you upload an image, Tartarus scans for embedded signatures, carves out hidden files inside an isolated temporary directory with zip-slip and size limits, deduplicates identical artifacts by SHA-256, and lists every recovered file for inspection.

## Sources

- [HackTricks – Stego Tricks](https://book.hacktricks.xyz/crypto-and-stego/stego-tricks)
- [CTF101 – Forensics](https://ctf101.org/forensics/overview/)
