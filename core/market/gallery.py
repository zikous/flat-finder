"""A listing's photos, made ready for the assistant: downloaded, shrunk, and without near-duplicates.

The web app always shows the portal's full-size originals. What we keep (in data/photos/, named by content)
are small JPEGs: 1024 px on the longest side is plenty to judge a room, and cheap to send and to store.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
from io import BytesIO
from pathlib import Path

import imagehash
from PIL import Image, ImageOps, UnidentifiedImageError

from core.market.listing import Listing, Photo
from infra.http import Blocked, Broken, Gone, SmartClient

MAX_PHOTOS = int(os.environ.get("FLAT_FINDER_MAX_PHOTOS", "20"))  # per listing; 0 turns photo reading off
LONGEST_SIDE = 1024
QUALITY = 80
MAX_DOWNLOAD_BYTES = 15_000_000
SAME_PHOTO_DISTANCE = 4  # perceptual-hash distance under which two photos are the same shot


class Prepared:
    """A photo ready to send: its position in the listing's gallery (1-based) and the small JPEG."""

    def __init__(self, number: int, photo: Photo, jpeg: bytes, fingerprint: imagehash.ImageHash):
        self.number = number
        self.photo = photo
        self.jpeg = jpeg
        self.fingerprint = fingerprint


class Gallery:
    def __init__(self, http: SmartClient, folder: Path):
        self.http = http
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)

    async def prepare(self, listing: Listing) -> list[Prepared]:
        """Up to MAX_PHOTOS photos, floorplans first, shrunk and de-duplicated, numbered as in the gallery."""
        numbered = list(enumerate(listing.photos, start=1))
        numbered.sort(key=lambda item: item[1].kind != "floorplan")
        chosen = numbered[:MAX_PHOTOS]
        ready = await asyncio.gather(*(self._prepare_one(number, photo) for number, photo in chosen))

        kept: list[Prepared] = []
        for item in ready:
            if item and all(item.fingerprint - other.fingerprint > SAME_PHOTO_DISTANCE for other in kept):
                kept.append(item)
        return kept

    async def _prepare_one(self, number: int, photo: Photo) -> Prepared | None:
        name = hashlib.sha256(photo.url.encode()).hexdigest()[:24]
        path = self.folder / f"{name}.jpg"
        if path.exists():
            jpeg = path.read_bytes()
        else:
            try:
                response = await self.http.get(photo.url, limit="photo")
            except (Blocked, Broken, Gone):
                return None
            is_image = response.headers.get("content-type", "").startswith("image/")
            if not is_image or len(response.content) > MAX_DOWNLOAD_BYTES:
                return None
            jpeg = await asyncio.to_thread(shrink, response.content)
            if jpeg is None:
                return None
            path.write_bytes(jpeg)
        fingerprint = await asyncio.to_thread(lambda: imagehash.phash(Image.open(BytesIO(jpeg))))
        return Prepared(number, photo, jpeg, fingerprint)


def shrink(data: bytes) -> bytes | None:
    """A JPEG at most LONGEST_SIDE pixels on its longest side, or None if the bytes are not an image."""
    try:
        with Image.open(BytesIO(data)) as image:
            image = ImageOps.exif_transpose(image).convert("RGB")
            image.thumbnail((LONGEST_SIDE, LONGEST_SIDE))
            out = BytesIO()
            image.save(out, "JPEG", quality=QUALITY, optimize=True)
            return out.getvalue()
    except (UnidentifiedImageError, OSError):
        return None
