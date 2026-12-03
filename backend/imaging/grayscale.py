"""Normalize roller artwork to 8-bit luminance before geometric processing."""
import numpy as np
from PIL import Image


def grayscale_image(source):
    if source.mode == 'L' and 'transparency' not in source.info:
        return source.copy(), {}
    rgba = np.asarray(source.convert('RGBA'))
    visible = rgba[:, :, 3] >= 128
    rgb = rgba[:, :, :3]
    coloured = np.any(rgb != rgb[:, :, :1], axis=2) & visible
    # Pillow L conversion uses ITU-R 601 luminance. Neutral gray values stay exact.
    gray = np.array(source.convert('RGB').convert('L'))
    gray[~visible] = 255
    return Image.fromarray(gray), {
        'grayscale_converted': True,
        'original_mode': source.mode,
        'colored_pixels_converted': int(np.count_nonzero(coloured)),
        'grayscale_method': '8-bit ITU-R 601 luminance (0.299 R + 0.587 G + 0.114 B)',
        'transparent_pixels': 'alpha below 128 becomes white (no recess)',
    }
