---
title: Data Appended After EOF
slug: data-appended-after-eof
tags: [steganography, file-format, jpeg, png, beginner, forensics]
---

# Data Appended After EOF

## What it is

Most image formats have a marker meaning "the image ends here". Programs
stop reading at that marker and ignore whatever follows. Hiding data after
the marker is one of the simplest steganography tricks: the picture opens
normally, but extra bytes (a text note, a ZIP, another image) sit at the end
of the file.

## How it works

| Format | End marker                                    |
|--------|-----------------------------------------------|
| JPEG   | `FF D9` (EOI, "End Of Image")                 |
| PNG    | `IEND` chunk, bytes `49 45 4E 44 AE 42 60 82` |

A viewer draws the image up to the marker and stops. The rest is never
displayed, but it is still stored in the file.

```
Normal file:       [ header | image data | END ]

With hidden data:  [ header | image data | END | hidden bytes... ]
                                           ^
                        viewers stop reading here
```

On Linux, a CTF author can build this in two lines:

    echo "TARTARUS{example}" > note.txt
    cat photo.jpg note.txt > combined.jpg

`combined.jpg` still opens as a normal photo, but the note is inside it.

## How to detect it

1. **Check the file size.** An image that is much larger than its
   dimensions suggest is suspicious.
2. **Look at the end of the file.** Run `xxd combined.jpg | tail` and look
   for readable text or a known signature (for example `PK` for ZIP) after
   the end marker.
3. **Count bytes after the marker.** Find the last `FF D9` (JPEG) or the
   `IEND` chunk (PNG). A clean file has nothing after it, apart from the
   4-byte CRC that closes a PNG.
4. **Use forensic tools.** `binwalk` scans for embedded file signatures,
   and `exiftool` can warn about trailer data.

Watch out: a JPEG can contain an embedded thumbnail with its own `FF D9`,
so the first marker you find may not be the real end. Use the last one.

## Which Tartarus tool finds it

Tartarus inspects the structure of each uploaded image in its analyzers
(`backend/app/analyzers/`). The [analyzer name] check reports whether bytes
exist after the end marker, plus their offset and size.

## Extracting the hidden data

If the extra data starts at byte 52341, cut the file there:

    tail -c +52342 combined.jpg > hidden.bin
    file hidden.bin

The `file` command usually tells you what the hidden data is.

## Sources

- HackTricks, "Stego Tricks": https://book.hacktricks.xyz/crypto-and-stego/stego-tricks
- CTF101: https://ctf101.org/
- JPEG and PNG format specifications (end markers)