"""English lines from the game's locale.strings table."""

from __future__ import annotations

import struct


def murmur3_32(data: bytes, seed: int = 0) -> int:
    """MurmurHash3 x86 32-bit, seed 0. This is how the game names a string id."""
    c1 = 0xCC9E2D51
    c2 = 0x1B873593
    digest = seed & 0xFFFFFFFF
    blocks = len(data) // 4
    for index in range(blocks):
        chunk = int.from_bytes(data[index * 4:index * 4 + 4], "little")
        chunk = (chunk * c1) & 0xFFFFFFFF
        chunk = ((chunk << 15) | (chunk >> 17)) & 0xFFFFFFFF
        chunk = (chunk * c2) & 0xFFFFFFFF
        digest ^= chunk
        digest = ((digest << 13) | (digest >> 19)) & 0xFFFFFFFF
        digest = (digest * 5 + 0xE6546B64) & 0xFFFFFFFF
    tail = data[blocks * 4:]
    chunk = 0
    if len(tail) >= 3:
        chunk ^= tail[2] << 16
    if len(tail) >= 2:
        chunk ^= tail[1] << 8
    if tail:
        chunk ^= tail[0]
        chunk = (chunk * c1) & 0xFFFFFFFF
        chunk = ((chunk << 15) | (chunk >> 17)) & 0xFFFFFFFF
        chunk = (chunk * c2) & 0xFFFFFFFF
        digest ^= chunk
    digest ^= len(data)
    digest ^= digest >> 16
    digest = (digest * 0x85EBCA6B) & 0xFFFFFFFF
    digest ^= digest >> 13
    digest = (digest * 0xC2B2AE35) & 0xFFFFFFFF
    digest ^= digest >> 16
    return digest


class EnglishLines:
    def __init__(self, raw: bytes):
        self.hashes: tuple[int, ...] = ()
        self.indexes: tuple[int, ...] = ()
        self.strings: list[str] = []
        self.mask = 0
        if raw:
            self._parse(raw)

    def get(self, key: str) -> str | None:
        index = self.index(key)
        if index is None:
            return None
        return self.strings[index]

    def index(self, key: str) -> int | None:
        if not self.strings or not key:
            return None
        digest = murmur3_32(key.encode("utf-8"))
        slot = digest & self.mask
        for _ in range(len(self.hashes)):
            found = self.hashes[slot]
            if found == digest:
                index = self.indexes[slot]
                if 0 <= index < len(self.strings):
                    return index
                return None
            if found == 0:
                return None
            slot = (slot + 1) & self.mask
        return None

    def indexes_for(self, keys) -> dict[int, str]:
        labeled = {}
        for key in sorted(keys):
            index = self.index(key)
            if index is not None and index not in labeled:
                labeled[index] = key
        return labeled

    def _parse(self, raw: bytes) -> None:
        hash_at, hash_count = struct.unpack_from("<II", raw, 0)
        index_at, index_count = struct.unpack_from("<II", raw, 8)
        language_at, language_count = struct.unpack_from("<II", raw, 16)
        if hash_count != index_count or hash_count <= 0 or hash_count & (hash_count - 1):
            raise ValueError("This locale file does not use the expected lookup table.")
        self.hashes = struct.unpack_from(f"<{hash_count}I", raw, hash_at)
        self.indexes = struct.unpack_from(f"<{index_count}i", raw, 8 + index_at)
        self.mask = hash_count - 1
        languages = 16 + language_at
        for number in range(language_count):
            record = languages + number * 16
            code_at, code_length, strings_at, count = struct.unpack_from("<4I", raw, record)
            code = raw[record + code_at:record + code_at + code_length]
            if code != b"en-us":
                continue
            base = record + 8 + strings_at
            position = base + struct.unpack_from("<I", raw, base)[0]
            lines = []
            for index in range(count):
                _, length = struct.unpack_from("<II", raw, base + index * 8)
                lines.append(raw[position:position + length].decode("utf-8"))
                position += length + 1
            self.strings = lines
            return
        raise ValueError("The locale file has no English lines.")


def write_english(raw: bytes, strings: list[str]) -> bytes:
    """Replace the English lines and keep the other languages aligned."""
    language_at, language_count = struct.unpack_from("<II", raw, 16)
    languages = 16 + language_at
    english = None
    later = []
    for number in range(language_count):
        record = languages + number * 16
        code_at, stored_length, strings_at, count = struct.unpack_from("<4I", raw, record)
        code = raw[record + code_at:record + code_at + stored_length]
        if code == b"en-us":
            english = record, strings_at, count
            continue
        if english is not None:
            later.append(record)
    if english is None:
        raise ValueError("The locale file has no English lines.")
    record, strings_at, count = english
    if len(strings) != count:
        raise ValueError("The English line count does not match this locale file.")
    base = record + 8 + strings_at
    blob_off = struct.unpack_from("<I", raw, base)[0]
    if blob_off != count * 8:
        raise ValueError("This locale file stores English lines in an unexpected layout.")
    blob = base + blob_off
    pos = blob
    for index in range(count):
        _mystery, length = struct.unpack_from("<II", raw, base + index * 8)
        pos += length + 1
    encoded = []
    for line in strings:
        if not isinstance(line, str):
            raise ValueError("Each English line must be text.")
        data = line.encode("utf-8")
        if b"\0" in data:
            raise ValueError("A line cannot contain a null character.")
        encoded.append(data)
    table = bytearray(raw[base:blob])
    new_blob = bytearray()
    for index, data in enumerate(encoded):
        struct.pack_into("<I", table, index * 8 + 4, len(data))
        new_blob.extend(data)
        new_blob.append(0)
    delta = len(new_blob) - (pos - blob)
    out = bytearray(raw[:base])
    out.extend(table)
    out.extend(new_blob)
    out.extend(raw[pos:])
    for other in later:
        code_at, code_length, other_strings, other_count = struct.unpack_from("<4I", raw, other)
        if other + code_at >= pos:
            code_at += delta
        if other + 8 + other_strings >= pos:
            other_strings += delta
        struct.pack_into("<4I", out, other, code_at, code_length, other_strings, other_count)
    return bytes(out)
