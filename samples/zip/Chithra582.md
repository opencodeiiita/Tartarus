My original image was a colorful cartoon-style PNG illustration of an orange kitten sitting in front of a cottage with flowers and mountains.
I wrote the flag (`TARTARUS{k1tt3n_h1dd3n_z1p_tr34sur3}`) into a plain text file called `flag.txt` and compressed it into a ZIP archive.
I appended the ZIP archive bytes directly after the original PNG data using Python byte concatenation.
The image still opens normally in an image viewer because PNG decoders stop reading at the IEND chunk.
I verified the hidden flag using Python's `zipfile` module, which successfully extracted and printed the exact flag.