"""Read the installed build's brawler sprite pack and render its stage art."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path
import struct
import tempfile
import zipfile

import lz4.block
from PIL import Image


BRAWLER_PACK = "sprites/brawler.sprite"
# Eclipse SPRT layout reference:
# https://github.com/BinarySerializer/BinarySerializer.Bakesale/tree/main/src/Sprite


def sprite_hash(name: str) -> int:
    """MurmurHash3 x86-32 with seed zero, as used by Eclipse sprite names."""
    mask = 0xFFFFFFFF

    def rotate(value, bits):
        return ((value << bits) | (value >> (32 - bits))) & mask

    def mix(value):
        return rotate((value * 0xCC9E2D51) & mask, 15) * 0x1B873593 & mask

    name_bytes = name.encode("utf-8")
    aligned = len(name_bytes) & ~3
    state = 0
    for offset in range(0, aligned, 4):
        word, = struct.unpack_from("<I", name_bytes, offset)
        state = (rotate(state ^ mix(word), 13) * 5 + 0xE6546B64) & mask
    state ^= mix(int.from_bytes(name_bytes[aligned:], "little")) ^ len(name_bytes)
    state = (state ^ (state >> 16)) * 0x85EBCA6B & mask
    state = (state ^ (state >> 13)) * 0xC2B2AE35 & mask
    return state ^ (state >> 16)


def riff_chunks(raw, start, end):
    while start < end:
        tag, size = struct.unpack_from("<4sI", raw, start)
        payload = start + 8
        next_chunk = payload + size + (size & 1)
        if next_chunk > end:
            raise ValueError("Sprite archive has an incomplete RIFF chunk.")
        yield tag, start, payload, payload + size
        start = next_chunk


def riff_chunk(tag, data):
    return struct.pack("<4sI", tag, len(data)) + data + (b"\0" if len(data) & 1 else b"")


@dataclass(frozen=True)
class Sprite:
    x: int
    y: int
    width: int
    height: int
    frame_width: int
    frame_height: int
    left: int
    top: int
    sheet: int

    @property
    def box(self):
        return self.x, self.y, self.x + self.width, self.y + self.height


class SpritePack:
    def __init__(self, raw: bytes):
        self.raw = raw
        if raw[:4] != b"RIFF" or raw[8:12] != b"SPRT":
            raise ValueError("Expected an Eclipse SPRT sprite archive.")
        self.groups = list(riff_chunks(raw, 12, len(raw)))
        self.sheet_list = next(group for group in self.groups if group[0] == b"LIST" and
                               raw[group[2]:group[2]+4] == b"IMGS")
        _, _, table_start, table_end = next(group for group in self.groups if group[0] == b"sprs")
        image_count, table_length, sprite_count = struct.unpack_from("<III", raw, table_start)
        name_table = table_start + 12
        index_table = name_table + table_length * 4
        records = index_table + table_length * 4
        if records + sprite_count * 56 != table_end:
            raise ValueError("Unsupported Eclipse sprite record size.")
        hashes = struct.unpack_from(f"<{table_length}I", raw, name_table)
        indexes = struct.unpack_from(f"<{table_length}I", raw, index_table)
        self.hashes, self.indexes = hashes, indexes
        self.tables = table_length
        self.record_data = raw[records:table_end]
        self.by_hash = {key: index for key, index in zip(hashes, indexes) if key}
        self.sprites = []
        for index in range(sprite_count):
            row = struct.unpack_from("<8i8xH", raw, records + index * 56)
            self.sprites.append(Sprite(*row))
        _, _, payload, end = self.sheet_list
        self.images = list(riff_chunks(raw, payload + 4, end))
        if len(self.images) != image_count:
            raise ValueError("Unexpected number of image sheets in the sprite archive.")

    def get(self, name):
        index = self.by_hash.get(sprite_hash(name))
        return self.sprites[index] if index is not None else None

    def image_chunks(self, index):
        tag, _, payload, end = self.images[index]
        if tag != b"RIFF" or self.raw[payload:payload+4] != b"IMG ":
            raise ValueError("Unsupported sprite sheet container.")
        return list(riff_chunks(self.raw, payload + 4, end))

    @lru_cache(maxsize=8)
    def sheet(self, index):
        chunks = self.image_chunks(index)
        _, _, fmt, _ = next(chunk for chunk in chunks if chunk[0] == b"fmt ")
        _, _, pixels, end = next(chunk for chunk in chunks if chunk[0] == b"data")
        encoding, width, height = struct.unpack_from("<4sHH", self.raw, fmt + 68)
        if encoding != b"lz4 ":
            raise ValueError("Unsupported sprite sheet encoding.")
        size = width * height * 4
        decoded = lz4.block.decompress(self.raw[pixels:end], uncompressed_size=size)
        if len(decoded) != size:
            raise ValueError("Sprite sheet has an unexpected pixel count.")
        return Image.frombytes("RGBA", (width, height), decoded)

    def crop(self, sprite):
        return self.sheet(sprite.sheet).crop(sprite.box)

    def original_chunk(self, chunk):
        _, start, _, end = chunk
        return self.raw[start:end + (end & 1)]

    def add_sprite(self, name, image):
        return self.add_frames([(name, image, (image.width, image.height, 0, 0))])

    def add_frames(self, frames):
        return self.add_keyed_frames([(sprite_hash(name), image, geometry) for name, image, geometry in frames])

    def add_keyed_frames(self, frames):
        if not frames:
            raise ValueError("Add at least one sprite.")
        table_size = self.tables
        if not table_size or table_size & (table_size - 1):
            raise ValueError("This sprite bank uses an unsupported lookup table.")
        if len(self.images) >= 65536:
            raise ValueError("The sprite bank has no free image sheet IDs.")
        width = max(image.width + 2 for _, image, _ in frames)
        if width > 4096:
            raise ValueError("A sprite cannot be wider than 4094 pixels.")
        if len(frames) > 1:
            width = max(width, 2048)
        entries, records, additions = [], bytearray(), {}
        x, y, row_height = 1, 1, 0
        for key, image, geometry in frames:
            if key <= 0 or key > 0xFFFFFFFF or key in self.by_hash or key in additions:
                raise ValueError(f"Sprite key {key:08x} is invalid, already in use, or collides.")
            if image.width < 1 or not 1 <= image.height <= 4094:
                raise ValueError("New sprites must have positive dimensions up to 4094 pixels.")
            if x + image.width >= width:
                x, y, row_height = 1, y + row_height, 0
            entries.append((x, y, image))
            row_height = max(row_height, image.height + 2)
            records.extend(struct.pack("<10iHHIq", x, y, image.width, image.height,
                                       *geometry, 0, 0, len(self.images), 0, 0, 0))
            additions[key] = len(self.sprites) + len(additions)
            x += image.width + 2
        height = max(y + image.height + 1 for _, y, image in entries)
        if height > 4096:
            raise ValueError("The selected sprites do not fit in one 4096-pixel sheet.")
        sheet = Image.new("RGBA", (width, height))
        for x, y, image in entries:
            sheet.paste(image.convert("RGBA"), (x, y))
        _, _, fmt_start, fmt_end = next(chunk for chunk in self.image_chunks(0) if chunk[0] == b"fmt ")
        fmt = bytearray(self.raw[fmt_start:fmt_end])
        fmt[:64] = f"mod{len(self.images):06d}".encode("ascii").ljust(64, b"\0")
        struct.pack_into("<4sHH", fmt, 68, b"lz4 ", width, height)
        pixels = lz4.block.compress(sheet.tobytes(), store_size=False)
        added_sheet = riff_chunk(b"RIFF", b"IMG " + riff_chunk(b"fmt ", fmt)
                                 + riff_chunk(b"data", pixels))
        sheets = b"".join(self.original_chunk(chunk) for chunk in self.images)
        new_sheet_list = riff_chunk(b"LIST", b"IMGS" + sheets + added_sheet)

        new_count = len(self.sprites) + len(additions)
        if new_count * 2 > table_size:
            while new_count * 2 > table_size:
                table_size *= 2
            hashes, indexes = [0] * table_size, [0] * table_size
            index_entries = self.by_hash | additions
        else:
            hashes, indexes = list(self.hashes), list(self.indexes)
            index_entries = additions
        for hashed, sprite_index in index_entries.items():
            slot = hashed & (table_size - 1)
            while hashes[slot]:
                slot = (slot + 1) & (table_size - 1)
            hashes[slot], indexes[slot] = hashed, sprite_index
        table = struct.pack("<3I", len(self.images) + 1, table_size, new_count)
        table += struct.pack(f"<{table_size}I", *hashes)
        table += struct.pack(f"<{table_size}I", *indexes)
        new_table = riff_chunk(b"sprs", table + self.record_data + records)
        groups = [new_sheet_list if group == self.sheet_list else
                  new_table if group[0] == b"sprs" else self.original_chunk(group)
                  for group in self.groups]
        return riff_chunk(b"RIFF", b"SPRT" + b"".join(groups))

    def upsert_frames(self, frames):
        return self.upsert_keyed_frames([(sprite_hash(name), image, geometry) for name, image, geometry in frames])

    def upsert_keyed_frames(self, frames):
        additions, replacements = [], {}
        for key, image, geometry in frames:
            index = self.by_hash.get(key)
            sprite = self.sprites[index] if index is not None else None
            if sprite is None:
                additions.append((key, image, geometry))
            else:
                if (sprite.frame_width, sprite.frame_height, sprite.left, sprite.top) != geometry:
                    raise ValueError(f"Sprite key {key:08x} has different frame geometry.")
                replacements[sprite] = image
        raw = self.replace_frames(replacements) if replacements else self.raw
        return SpritePack(raw).add_keyed_frames(additions) if additions else raw

    def replace_frames(self, images):
        sheets = {}
        for sprite, image in images.items():
            if image.size != (sprite.width, sprite.height):
                raise ValueError("Replacement art must match its template frame dimensions.")
            if sprite.sheet not in sheets:
                sheets[sprite.sheet] = self.sheet(sprite.sheet).copy()
            sheets[sprite.sheet].paste(image, (sprite.x, sprite.y))

        sheets_data = []
        for index, image_chunk in enumerate(self.images):
            if index not in sheets:
                sheets_data.append(self.original_chunk(image_chunk))
                continue
            pixels = lz4.block.compress(sheets[index].tobytes(), store_size=False)
            chunks = self.image_chunks(index)
            contents = [riff_chunk(b"data", pixels) if chunk[0] == b"data" else self.original_chunk(chunk)
                        for chunk in chunks]
            sheets_data.append(riff_chunk(b"RIFF", b"IMG " + b"".join(contents)))
        modified_list = riff_chunk(b"LIST", b"IMGS" + b"".join(sheets_data))
        groups = [modified_list if group == self.sheet_list else self.original_chunk(group) for group in self.groups]
        return riff_chunk(b"RIFF", b"SPRT" + b"".join(groups))


def read_brawler(archive_path, override=None):
    if override is not None and override.is_file():
        return SpritePack(override.read_bytes())
    with zipfile.ZipFile(archive_path) as archive:
        return SpritePack(archive.read(BRAWLER_PACK))


def stage_preview(pack, level, bounds, size):
    """Composite the installed background tiles at a static editor camera position."""
    x_left, z_top, x_right, z_bottom = bounds
    width, height = size
    world_width, world_height = x_right - x_left, z_bottom - z_top
    image = Image.new("RGBA", size, "#172231")
    layers = list(reversed(level.get("background") or []))
    foreground = level.get("foreground")
    if isinstance(foreground, dict):
        layers.append(foreground)
    if not any(pack.get(name) for layer in layers for name in layer.get("sprites", [])
               if isinstance(name, str) and name):
        return None

    # Render around the center of the editor view with a horizontal parallax offset.
    for layer in layers:
        offset = layer.get("offset") or {}
        cursor = (x_left * float(layer.get("parallax", 0))) + float(offset.get("x", 0))
        y = float(offset.get("y", 0)) + float(level.get("background_y", 0) or 0)
        for item in layer.get("sprites", []):
            placed = isinstance(item, dict)
            name = item.get("sprite") if placed else item
            sprite = pack.get(name) if name else None
            if sprite is None:
                continue
            flip = placed and item.get("hflip", False)
            if placed:
                position = item.get("position", {})
                frame_left = float(position.get("x", 0)) - sprite.frame_width / 2
                frame_bottom = float(position.get("y", 270))
                trim_left = sprite.frame_width - sprite.left - sprite.width if flip else sprite.left
                sx, sz = frame_left + trim_left, frame_bottom - sprite.frame_height + sprite.top
            else:
                sx, sz = cursor + sprite.left, y + sprite.top
                cursor += sprite.frame_width or sprite.width
            left, top = max(x_left, sx), max(z_top, sz)
            right, bottom = min(x_right, sx + sprite.width), min(z_bottom, sz + sprite.height)
            if right <= left or bottom <= top:
                continue
            dest = (round((left - x_left) * width / world_width),
                    round((top - z_top) * height / world_height),
                    round((right - x_left) * width / world_width),
                    round((bottom - z_top) * height / world_height))
            pixel_width, pixel_height = dest[2] - dest[0], dest[3] - dest[1]
            if pixel_width < 1 or pixel_height < 1:
                continue
            frame = pack.crop(sprite)
            if flip:
                frame = frame.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            tile = frame.resize((pixel_width, pixel_height), Image.Resampling.NEAREST,
                                box=(left - sx, top - sz, right - sx, bottom - sz))
            image.alpha_composite(tile, dest[:2])
    return image


def write_sprite_pack(path: Path, raw: bytes, previous: bytes | None) -> None:
    if (path.read_bytes() if path.is_file() else None) != previous:
        raise ValueError("The mod's sprite archive changed on disk. Open Characters again.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".sprites-", delete=False) as output:
        temporary = Path(output.name)
        output.write(raw)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)

