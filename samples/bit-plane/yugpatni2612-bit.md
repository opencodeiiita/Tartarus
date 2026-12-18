I generated an original 256x128 RGB gradient PNG image using a Python script.
Then I converted the ASCII flag `TARTARUS{yug_bitplane_2026}` into a binary bitstream with a null terminator.
Each bit was embedded sequentially into the least significant bit (bit plane 0) of the red channel pixels.
The image visually looks like a smooth gradient with no noticeable artifacts.
I verified the sample by reading back the red channel LSBs in Python and recovering the exact flag string.
