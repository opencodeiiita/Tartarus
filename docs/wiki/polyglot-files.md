---
title: Polyglot Files
slug: polyglot-files
tags: [steganography, forensics, polyglot, zip, beginner]
---

# Polyglot Files

## What Is a Polyglot File?

A **polyglot file** is a single file that is valid in two or more different file formats. For example, a single `sample.png` or `photo.jpg` can open normally in an image viewer while still letting a ZIP tool extract embedded files. Opening cleanly is not always guaranteed: tolerant readers like `unzip` recover the contents while warning about extra leading bytes before the ZIP header, whereas stricter readers may reject the prefix. Unlike ordinary trailing garbage, a polyglot works because different file parsers read from opposite ends or look for their own magic bytes at different offsets.

## How It Works

Image decoders (such as PNG and JPEG parsers) start at offset `0` and stop reading as soon as they reach their end-of-image marker (`IEND` for PNG, `FF D9` for JPEG). By contrast, a ZIP parser starts at the **end of the file** to locate the End of Central Directory (`PK\x05\x06`) record and resolves entries using offsets.

Because of these two parsing directions, combining an image and a ZIP archive into one file lets both tools succeed without interfering with each other:

```text
Offset 0x0000                                           EOF
+------------------------+------+-----------------------+------+
| PNG/JPEG Header + Data | IEND | ZIP Local Entries ... | EOCD |
+------------------------+------+-----------------------+------+
  └─> Image viewer stops here     <─┘ ZIP reader starts at EOCD
```

In some advanced polyglots, payload bytes can even sit inside legitimate metadata comments or custom chunks so the combined file stays compact and passes strict format checks.

## How to Detect It

1. **Signature scanning (`binwalk`)**: Run `binwalk <file>` to scan the whole file for multiple format signatures. Seeing both `PNG image` (at `0x0`) and `Zip archive data` (at a later offset) is a strong sign of a polyglot.
2. **Archive listing (`unzip`)**: Run `unzip -l <file>` or `7z l <file>`. A normal image fails, while an image-ZIP polyglot lists embedded files such as `flag.txt`.
3. **Format inspection (`pngcheck` / `exiftool`)**: Tools like `pngcheck -v <file>` warn about unexpected bytes after `IEND`, revealing hidden trailing containers.

## Which Tartarus Tool Finds It?

Tartarus currently includes the **`png_chunks`** analyzer (backed by `pngcheck`), which detects trailing data appended after `IEND` in PNG files. Full **Binwalk + Foremost** signature scanning and safe extraction for polyglot archives is upcoming (under development in Issue #193).

## Sources

- [HackTricks – Stego Tricks](https://book.hacktricks.xyz/crypto-and-stego/stego-tricks)
- [CTF101 – Forensics](https://ctf101.org/forensics/overview/)
