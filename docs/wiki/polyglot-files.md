---
title: Polyglot Files
slug: polyglot-files
tags: [steganography, polyglot, file-format, forensics]
---

# Polyglot Files

A **polyglot file** is a single file that is simultaneously valid in two or more different file formats. Depending on which program or parser opens it, the file behaves completely differently—for example, displaying as a normal PNG image in an image viewer while opening as a ZIP archive when passed to an archive extractor.

## How It Works

Different file formats look for their headers (magic bytes) and footers in different places:

- Parsers such as **PNG**, **GIF**, and **PDF** read strictly from the **start** of the file.
- Parsers such as **ZIP** read from the **end** of the file by searching backward for the End of Central Directory (EOCD) record.

By concatenating two compatible formats, each parser reads only its own valid structure and ignores the bytes meant for the other format:

+-----------------------------------+-----------------------------------+
|  PNG Header + Image Data + IEND   |  ZIP Entries + Central Dir + EOCD |
+-----------------------------------+-----------------------------------+
^ Image viewer reads from start     ^ Unzip tool reads from the end


In a classic **PNG + ZIP** polyglot:
1. An image viewer starts at byte `0`, reads the PNG signature, renders the image, and stops at the `IEND` chunk.
2. A ZIP extractor jumps to the end of the file, locates the `EOCD` marker, and extracts the hidden archive.

## How to Detect It

1. **Check trailing data and embedded headers:** Run `binwalk` or `foremost` to spot file signatures appearing after the first file's logical end.
2. **Inspect file structure manually:** Run `file` and `unzip -l` on an image file to check whether an archive is hidden inside it.
3. **Use hex inspection:** Open the file in a hex viewer (`xxd` or `hexdump`) and look for secondary magic bytes (such as `PK\x03\x04` for ZIP) after the `IEND` marker of a PNG or the `%%EOF` marker of a PDF.

## Which Tartarus Tool Finds It

In **Tartarus**, you can detect polyglot files using the **file carving, signature scanning, and trailing-data (EOF) inspection** capabilities—such as checking for embedded magic bytes inside images and inspecting bytes appended after `IEND` or `EOI` markers.

## Sources

- [HackTricks – Stego Tricks](https://book.hacktricks.xyz/crypto-and-stego/stego-tricks)
- [CTF101 – Forensics](https://ctf101.org/forensics/overview/)
