"""Local roster expansion and compatible brawler animation setup."""

from __future__ import annotations

import struct

from character_slots import RANGER_DONORS, ranger_animation_alias
from native_roster import Code, clone_code, relative


_ANIMATION_CASES = (
    (0xF1F40, 0xF2FB6), (0xF2FBF, 0xF4036), (0xF403F, 0xF50C6),
    (0xF50CF, 0xF6156), (0xF615F, 0xF6B31), (0xF6B3A, 0xF6DED),
)
_MENU_PARENT = 0x1487C0
_CURSOR = 0xFCD360
_LOCAL_PLAYERS = 0x7A0F40
_FIRST_EXTRA = 6
# Small positive floats truncate to stock position zero. Their low bits give
# the expanded cursor its own identity without widening the stock UI arrays.
_EXTRA_CURSOR = 0x3A800001


def _decode_cursor(code, count, not_extra):
    code.ref("48 8d 15", _CURSOR)
    code.emit("8b 02 2d")
    code.emit(struct.pack("<I", _EXTRA_CURSOR))
    code.emit(bytes((0x83, 0xF8, count - 1)))
    code.ref("0f 87", not_extra)


def _move_cursor(patch, count, *, right):
    site, after = (0x2E6884, 0x2E6906) if right else (0x2E6447, 0x2E64C9)
    stock = bytes.fromhex("0f b6 84 24 fa 01 00 00")
    code = Code(patch)
    code.ref("83 3d", _LOCAL_PLAYERS, b"\x01")
    code.ref("0f 85", "stock")
    _decode_cursor(code, count, "boundary")
    code.emit(bytes((0x83, 0xF8, count - 1 if right else 0)))
    code.ref("0f 84", "wrap")
    code.emit("ff 02" if right else "ff 0a")  # increment or decrement cursor bits
    code.ref("e9", after)
    code.mark("wrap")
    code.emit("c7 02")
    code.emit(struct.pack("<f", 0.0 if right else 4.0))
    code.ref("e9", after)
    code.mark("boundary")
    code.emit("81 3a")
    code.emit(struct.pack("<f", 4.0 if right else 0.0))
    code.ref("0f 85", "stock")
    code.emit("c7 02")
    code.emit(struct.pack("<I", _EXTRA_CURSOR if right else _EXTRA_CURSOR + count - 1))
    code.ref("e9", after)
    code.mark("stock")
    code.emit(stock)
    code.ref("e9", site + len(stock))
    patch.jump(site, stock, code.install(patch, _MENU_PARENT))


def _confirm(patch, count, donor_table):
    site = 0x2E5D1D
    setter = 0xC1530
    code = Code(patch)
    code.emit("85 c9")  # only player one owns the extra selection
    code.ref("0f 85", "apply")
    code.ref("83 3d", _LOCAL_PLAYERS, b"\x01")
    code.ref("0f 85", "clear")
    # EDX holds the stock selection during confirmation. Read the cursor
    # into EAX so all six original selections still reach the setter.
    code.ref("8b 05", _CURSOR)
    code.emit("2d")
    code.emit(struct.pack("<I", _EXTRA_CURSOR))
    code.emit(bytes((0x83, 0xF8, count - 1)))
    code.ref("0f 87", "clear")
    code.ref("48 8d 15", donor_table)
    code.emit("0f b6 14 02")
    code.emit(bytes((0x83, 0xC0, _FIRST_EXTRA)))
    code.ref("e9", "remember")
    code.mark("clear")
    code.emit("31 c0")
    code.mark("remember")
    code.ref("89 05", patch.ranger_state)
    code.mark("apply")
    code.ref("e8", setter)
    code.ref("e9", site + 5)
    patch.jump(site, b"\xe8" + relative(site + 5, setter), code.install(patch, _MENU_PARENT))


def _draw_lineup(patch, count):
    panel_count = _FIRST_EXTRA + count
    sprites = [patch.append(f"select/lineup_1_{slot}".encode("ascii") + b"\0")
               for slot in range(panel_count)]
    table = patch.next_address(4)
    assert patch.append(b"".join(relative(table, name) for name in sprites), 4) == table
    code = Code(patch)

    # Queue the expanded selector on the local chooser's foreground canvas.
    code.ref("83 3d", _LOCAL_PLAYERS, b"\x01")
    code.ref("0f 85", "finish")
    _decode_cursor(code, count, "stock")
    code.emit(bytes((0x83, 0xC0, _FIRST_EXTRA)))
    code.ref("e9", "panel")
    code.mark("stock")
    code.emit("f3 0f 2c 02")  # stock float position
    code.emit(bytes((0x83, 0xF8, _FIRST_EXTRA - 1)))
    code.ref("0f 87", "finish")
    code.mark("panel")
    code.ref("48 8d 15", table)
    code.emit("48 63 04 82 48 01 c2")
    code.ref("8b 0d", 0x5D0EBC)  # megazord sprite bank
    code.ref("e8", 0x456C20)
    code.emit("85 c0")
    code.ref("0f 88", "finish")
    code.emit("44 8b c0 41 b9 01 00 00 00")
    code.ref("8b 15", 0x5D0EBC)
    code.emit("b9 04 00 00 00")
    for offset, value in (
        (0x20, 0),     # foreground depth
        (0x28, 4.0),   # screen X
        (0x30, 8.0),   # screen Y
        (0x38, 0.0), (0x40, 0.0), (0x48, 0.0),   # origin and rotation
        (0x50, 1.0), (0x58, 1.0),                # scale
        (0x60, 0), (0x68, 0), (0x70, 0xFFFFFFFF),
    ):
        code.emit(bytes((0xC7, 0x44, 0x24, offset)))
        code.emit(struct.pack("<f" if isinstance(value, float) else "<I", value))
    code.ref("e8", 0x1315F0)
    code.mark("finish")
    code.ref("48 8d 15", 0x562610)
    code.ref("e9", 0x2E7A7D)
    patch.jump(0x2E7A76, bytes.fromhex("48 8d 15 93 ab 27 00"), code.install(patch, _MENU_PARENT))


def _setup_art(patch, slots, donors):
    implementations = []
    for slot, donor in zip(slots, donors):
        donor_id = RANGER_DONORS.index(donor)
        start, stop = _ANIMATION_CASES[donor_id]
        prefix = f"{donor}_".encode("ascii")
        alias = ranger_animation_alias(slot, donor).encode("ascii")
        animation, end = clone_code(patch, start, stop, lambda name: (
            alias + name[len(prefix):]
            if name.startswith(prefix) and not name.startswith(prefix + b"combo_fx_") else name
        ))
        if donor == "green":
            # Green falls through to the shared final effect lookup.
            patch.append(b"\xe9" + relative(end + 5, stop))
            end += 5
        patch.chain(animation, end, 0xF1F20)
        implementations.append((donor_id, animation))

    code = Code(patch)
    code.emit("83 bf 38 05 00 00 00")  # only the player actor
    code.ref("0f 85", "stock")
    code.ref("8b 05", patch.ranger_state)
    for index, (donor_id, animation) in enumerate(implementations, _FIRST_EXTRA):
        code.emit(bytes((0x83, 0xF8, index)))
        code.ref("0f 85", f"slot{index}")
        code.emit(bytes((0x83, 0xFA, donor_id)))
        code.ref("0f 84", animation)
        code.ref("e9", "stock")
        code.mark(f"slot{index}")
    code.mark("stock")
    code.emit("85 d2")
    code.ref("0f 85", 0xF2FB6)
    code.ref("e9", 0xF1F40)
    patch.jump(0xF1F38, bytes.fromhex("85 d2 0f 85 76 10 00 00"), code.install(patch, 0xF1F20))


def _unlock_green(patch):
    # Keep the playable roster at six stock Rangers in the mod. The saved
    # progression count and the story's Green unlock event use the original.
    available = patch.append(struct.pack("<I", 6), 4)
    for site, instruction in (
        (0x96A8D, "44 8b 15 64 52 91 00"),     # controller selection limit
        (0xA1BD3, "83 3d 1e a1 90 00 06"),     # gameplay actor setup
        (0xA3AF9, "83 3d f8 81 90 00 06"),     # brawler resource setup
        (0x27063F, "83 3d b2 b6 73 00 06"),    # stock selector pages
        (0x27CAA4, "83 3d 4d f2 72 00 06"),
        (0x291174, "83 3d 7d ab 71 00 06"),
        (0x2B7363, "83 3d 8e 49 6f 00 06"),
        (0x2E4E30, "83 3d c1 6e 6c 00 06"),    # solo lineup and navigation
    ):
        old = bytes.fromhex(instruction)
        offset = 3 if old[0] == 0x44 else 2
        new = old[:offset] + relative(site + len(old), available) + old[offset + 4:]
        patch.replace(site, old, new)


def add_ranger(patch, slots, donors):
    if len(donors) != len(slots) or any(donor not in RANGER_DONORS for donor in donors):
        raise ValueError("Each custom Ranger needs a valid move set.")
    donor_table = patch.append(bytes(RANGER_DONORS.index(donor) for donor in donors))
    _unlock_green(patch)
    for right in (False, True):
        _move_cursor(patch, len(slots), right=right)
    _confirm(patch, len(slots), donor_table)
    _draw_lineup(patch, len(slots))
    _setup_art(patch, slots, donors)
    return donor_table
