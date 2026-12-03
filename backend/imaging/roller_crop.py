"""Centre-crop prepared maps and fit them with a small, bounded aspect adjustment."""
import io
import math

from PIL import Image, UnidentifiedImageError

from ..library import PRESETS
from .segment import InputError
from .grayscale import grayscale_image

MAX_ASPECT_STRETCH = .05
EASY_RATIOS = {'standard': '5:2 (2.5:1)', 'mini': '9:4 (2.25:1)', 'extended': '5:4 (1.25:1)'}


def prepare_artwork(data, preset, enabled, crop_position=.5):
    if not math.isfinite(crop_position) or not 0 <= crop_position <= 1:
        raise InputError('Crop position must be between 0 (left) and 1 (right).')
    _, _, width, height = PRESETS[preset]
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != 'PNG':
                raise InputError('Please upload a PNG image.')
            if min(image.size) < 8 or image.width * image.height > 40_000_000:
                raise InputError('Use artwork at least 8 px per axis and no more than 40 million pixels.')
            normalized, conversion = grayscale_image(image)
            if not enabled:
                if not conversion:
                    return data, {'center_crop': False}
                output = io.BytesIO()
                normalized.save(output, format='PNG')
                return output.getvalue(), {'center_crop': False, **conversion}
            crop_width = image.width // 2
            target_ratio = width / height
            source_ratio = crop_width / image.height
            stretch = max(target_ratio / source_ratio, source_ratio / target_ratio) - 1
            if stretch > MAX_ASPECT_STRETCH + 1e-9:
                raise InputError(f'{preset.title()} double-width artwork should be about {EASY_RATIOS[preset]} wide:high, at any resolution. This image needs {stretch:.1%} aspect-ratio adjustment; the limit is {MAX_ASPECT_STRETCH:.0%}. Use the suggested ratio, or turn off Crop double-width artwork for a finished single-width PNG.')
            left = math.floor((image.width - crop_width) * crop_position)
            box = (left, 0, left + crop_width, image.height)
            cropped = normalized.crop(box)
            resized = cropped.size != (width, height)
            if resized:
                if cropped.mode == 'P':
                    cropped = cropped.convert('RGBA' if 'transparency' in cropped.info else 'RGB')
                cropped = cropped.resize((width, height), Image.Resampling.LANCZOS)
            output = io.BytesIO()
            cropped.save(output, format='PNG')
            return output.getvalue(), {'center_crop': True, 'crop_position': crop_position, 'input_size': list(image.size), 'output_size': [width, height], 'crop_box': list(box), 'resized': resized, 'aspect_stretch_percent': stretch * 100, 'resampling': 'lanczos' if resized else 'none', **conversion}
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise InputError('Unable to read this roller PNG.') from exc
