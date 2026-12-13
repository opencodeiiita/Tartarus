I generated an original 256x256 procedural geometric RGB PNG image from scratch using Python's `struct` and `zlib` modules.
Right after the `IDAT` image data chunk and before `IEND`, I injected a standard ancillary `tEXt` chunk with the keyword `flag` and a null-separated value containing the flag.
The chunk length and CRC-32 checksum were computed over the chunk type and payload so standard PNG decoders render the image normally while chunk analyzers extract the hidden text.
