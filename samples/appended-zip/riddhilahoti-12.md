I drew an original 512×512 geometric PNG image in Python and created a ZIP archive containing `flag.txt`.
Then I appended the ZIP bytes directly after the PNG `IEND` chunk so image viewers still display the picture normally.
Running `pngcheck -v samples/appended-zip/riddhilahoti-12.png` (or `binwalk`) detects the trailing data after `IEND`, while `unzip samples/appended-zip/riddhilahoti-12.png` extracts `flag.txt` to recover the flag (`unzip -p samples/appended-zip/riddhilahoti-12.png flag.txt` prints it directly).
