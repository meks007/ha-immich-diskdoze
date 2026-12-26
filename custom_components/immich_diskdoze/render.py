"""Render JPEG slides without mutating global Pillow state."""
from __future__ import annotations
from io import BytesIO
from PIL import Image, ImageOps


def render_slide(first: bytes, second: bytes | None, mode: str, size=(2048, 1536)) -> tuple[bytes, bool]:
    """Combine two portraits, crop, or contain. Decode in the executor."""
    def decode(data):
        with Image.open(BytesIO(data)) as opened:
            return ImageOps.exif_transpose(opened).convert('RGB')
    primary = decode(first)
    combined = False
    if mode == 'combine' and primary.height > primary.width and second:
        other = decode(second)
        if other.height > other.width:
            slide = Image.new('RGB', size, 'black')
            for i, image in enumerate((primary, other)):
                half = ImageOps.contain(image, (size[0] // 2, size[1]), Image.Resampling.LANCZOS)
                slide.paste(half, (i * (size[0] // 2) + (size[0] // 2 - half.width) // 2, (size[1] - half.height) // 2))
            combined = True
        else:
            slide = ImageOps.contain(primary, size, Image.Resampling.LANCZOS)
    elif mode == 'crop':
        slide = ImageOps.fit(primary, size, Image.Resampling.LANCZOS)
    else:
        slide = ImageOps.contain(primary, size, Image.Resampling.LANCZOS)
    with BytesIO() as output:
        slide.save(output, 'JPEG', quality=90, optimize=True)
        return output.getvalue(), combined
