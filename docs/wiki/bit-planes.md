---
title: Bit Plane Steganography
slug: bit-planes
tags: [steganography, images, png, bit-planes, beginner]
---

# Bit Plane Steganography

## What It Is

Bit plane steganography is a technique that allows us to hide data like a flag, some text, or a QR code in one binary layer of an image. In a standard 24-bit image, every pixel is made up of three colour channels(RGB): Red, Green, and Blue. Each colour channel is represented by an 8-bit integer who's value lies from 0 to 255.(2^8-1).

If we extract the exact same bit position from every pixel in one colour channel, we can produce a 1-bit black and white image called a **bit plane**. Because each channel contains 8 bits, every channel splits into 8 separate bit planes (24 total for RGB). Plane 7 is the Most Significant Bit (MSB) which holds the primary data of the image as in holds the most significant image information. Plane 0 is the Least Significant Bit (LSB) it holds almost data which has very little significance over the image and changing it causes negligible change in the image.

## How It Works

Changing bit 0(LSB) of a pixel changes its colour intensity by only 1 out of 255, which is not at all visible. For example, changing a pixel's Red value from `182` (`10110110`) to `183` (`10110111`) only changes the rightmost bit, which makes the colour change negligible.

To hide a message, we create a black and white pattern of our text in the cover image's dimensions and overwrite a single low bit plane (usually Plane 0 or Plane 1) of one colour channel with those binary values.

```text
One Pixel's Red Channel (182 -> 183)
Bit Position:  7   6   5   4   3   2   1  [0]
Before (182):  1   0   1   1   0   1   1  [0]
After  (183):  1   0   1   1   0   1   1  [1]
               ^                           ^
          MSB (Plane 7)               LSB (Plane 0)
     Defines visible image       Overwritten with secret bit

Slicing a Channel into 8 Planes:
  Plane 7 (MSB) -> Clear, high-contrast outlines of the image
  Plane 4       -> Rougher shading and mid-level details
  Plane 0 (LSB) -> Random static (or your hidden message)
```