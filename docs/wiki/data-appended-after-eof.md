---
title: Data Appended After EOF
slug: data-appended-after-eof
tags: [steganography, file-format, eof, carving]
---
# Data Appended After EOF

## 1. What is it?

Most file formats know exactly where they end. A PNG finishes at its `IEND` chunk, a JPEG at its `FFD9` marker, a ZIP at its central directory. Anything stored *past* that official end-of-file point is invisible to normal viewers — the image still renders, the archive still opens — but the extra bytes are still sitting right there in the file.

Appending data after EOF is the simplest steganography trick there is: just glue a payload onto the tail of a carrier file. No bit flipping, no pixel maths. The carrier is completely untouched.

## 2. How does it work?

```
carrier.png  =  [ PNG signature ][ IHDR ][ IDAT ... ][ IEND ]
hidden.zip   =  arbitrary bytes (could be a whole ZIP, an EXE, text...)

result.png   =  carrier.png bytes  +  hidden.zip bytes
                ^^^^^^^^^^^^
                image viewers stop reading at IEND and ignore the rest
```

Real-world example: a PNG screenshot with a whole ZIP archive glued on the end. `file` still says "PNG image data", every viewer opens it normally, but `binwalk` or a hex editor shows a `PK\x03\x04` signature sitting right after `IEND`.

Formats love this trick because parsers are lazy — they stop at the terminator and never check whether the file has trailing garbage. ZIP-inside-PNG, EXE-inside-JPEG, text-inside-MP3 are all classic CTF drops.

## 3. How to detect it?

- **`binwalk`** — scans for embedded file signatures anywhere in the file, including past EOF. It will happily report "ZIP archive" inside your PNG.
- **Hex editor** — open the file, jump to the end, look for magic bytes (`PK`, `MZ`, `7z`, `%PDF`) after the format's real terminator.
- **`foremost` / `scalpel`** — file carvers that ignore format boundaries entirely and pull out whatever signatures they find.
- **Size mismatch** — if a "screenshot" is suspiciously large for what it shows, appended data is a prime suspect.
- **`pngcheck` / `jpeginfo`** — stricter parsers complain about trailing data that lenient viewers silently ignore.

## 4. Which Tartarus tool finds it?

Tartarus is building steganalysis tooling for exactly this class of problem — signature scanning past declared file boundaries, plus file-carving passes that extract embedded payloads regardless of what the outer format claims to be. The detection side is straightforward; the interesting part is the extraction: once you find the appended blob, carve it out and identify what it actually is before assuming it's malicious.

## 5. Why it matters

Appending is how a lot of real malware droppers and CTF payloads hide things — it's trivial to create, survives format conversion surprisingly often, and defeats tools that only parse the declared format. Knowing that "the file ends where the format says it ends" is a *convention*, not a guarantee, is the key mindset.

## Sources

- [HackTricks – Stego Tricks](https://book.hacktricks.xyz/crypto-and-stego/stego-tricks)
- [CTF101](https://ctf101.org/)
- [Wikipedia – Steganography](https://en.wikipedia.org/wiki/Steganography)
