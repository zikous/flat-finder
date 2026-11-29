"""Downloading a listing's photos and shrinking them, so the assistant can look at them without a huge upload."""

import asyncio
import os
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

from providers.fetch import PoliteClient, SourceBlocked, SourceBroken

MAX_PHOTOS = int(os.environ.get("FLAT_FINDER_MAX_PHOTOS", "20"))  # sent to the assistant per listing; 0 turns it off
MAX_PHOTO_BYTES = 15_000_000  # refuse to even decode anything bigger than this
ANALYSIS_SIZE = 1024  # longest side, in pixels: plenty to judge a room, small enough to stay cheap
ANALYSIS_QUALITY = 80


def shrink(data: bytes) -> bytes | None:
    """A JPEG of at most ANALYSIS_SIZE pixels on its longest side, or None if the bytes are not an image."""
    try:
        with Image.open(BytesIO(data)) as image:
            image = ImageOps.exif_transpose(image).convert("RGB")
            image.thumbnail((ANALYSIS_SIZE, ANALYSIS_SIZE))
            out = BytesIO()
            image.save(out, "JPEG", quality=ANALYSIS_QUALITY, optimize=True)
            return out.getvalue()
    except (UnidentifiedImageError, OSError):
        return None


async def fetch_photos(urls: list[str], http: PoliteClient) -> list[bytes]:
    """Download up to MAX_PHOTOS photos and shrink each. One that fails is skipped; the rest still count."""

    async def fetch(url: str) -> bytes | None:
        try:
            response = await http.get(url)
        except (SourceBlocked, SourceBroken):
            return None
        is_image = response.headers.get("content-type", "").startswith("image/")
        if not is_image or len(response.content) > MAX_PHOTO_BYTES:
            return None
        return await asyncio.to_thread(shrink, response.content)

    photos = await asyncio.gather(*(fetch(url) for url in urls[:MAX_PHOTOS]))
    return [photo for photo in photos if photo]
