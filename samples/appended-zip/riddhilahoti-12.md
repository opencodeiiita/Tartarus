I drew an original geometric PNG image in Python and created a small ZIP archive containing `flag.txt`.
Then I appended the raw ZIP bytes directly after the PNG's `IEND` chunk so image viewers still render the picture normally.
Running `binwalk`, `pngcheck`, or `unzip` on the file reveals the trailing archive and extracts `flag.txt`.
