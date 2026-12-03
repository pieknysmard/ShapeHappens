"""Inspection strip: the last 7.5% followed by the first 7.5% of the depth map."""
import io

from PIL import Image, ImageOps


def seam_strip(data, mirror=False):
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        if mirror:
            periodic = Image.new(image.mode, (image.width * 2, image.height))
            periodic.paste(image, (0, 0))
            periodic.paste(ImageOps.mirror(image), (image.width, 0))
            image = periodic
        side = max(1, round(image.width * .075))
        strip = Image.new(image.mode, (side * 2, image.height))
        strip.paste(image.crop((image.width - side, 0, image.width, image.height)), (0, 0))
        strip.paste(image.crop((0, 0, side, image.height)), (side, 0))
        output = io.BytesIO(); strip.save(output, 'PNG')
        return output.getvalue(), {'strip_size': list(strip.size), 'join_x': side, 'width_fraction': side * 2 / image.width, 'mirror_tiling': mirror}
