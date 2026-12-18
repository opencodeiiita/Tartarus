I drew a small original dusk-cityscape PNG procedurally (gradient sky, sun, skyline, ground) so there is no copyrighted image involved.
I converted the flag string to bits and wrote them into the least significant bit of the R, G and B channels, walking pixels left-to-right, top-to-bottom, most-significant bit first, with a null byte at the end.
To verify, I wrote a small decoder that reads the same channel order and it recovered the exact flag. zsteg with the b1,rgb,msb,xy order should extract the same data.
