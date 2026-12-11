"""Add an offline stage browser to the native Bonus Modes menu."""

import struct

from native_roster import Code, relative


_BONUS_INPUT = 0xA3CE0
_BONUS_DRAW = 0xA41F5
_STOCK_ROWS = 0x16CCAA0
_STOCK_CURSOR = 0x16CCAF8
_TRANSITION = 0x114B70
_JOIN_LOCAL_PLAYER = 0x9A6A0
_SET_RANGER = 0xC1530
_CONFIRM_PLAYER = 0xC0E60
_RESTORE_HEALTH = 0x111C70
_BRAWLER_STAGE = 0x9ABCEC
_P1_DEVICE = 0x7A0748
_SPAWN_PLAYERS = 0xF81B0
_STOCK_RANGERS = ("Red Ranger", "Blue Ranger", "Black Ranger", "Pink Ranger", "Yellow Ranger", "Green Ranger")


def _menu_input(patch, count, ranger_count, picker, cursor, active, chosen_ranger, device):
    # Speed Run remains row 1. A third row enters the stage picker.
    patch.replace(0xA4056, b"\x01", b"\x02")
    confirm = Code(patch)
    confirm.emit("83 f8 02")
    confirm.ref("0f 85", "stock")
    confirm.ref("c7 05", picker, struct.pack("<I", 1))
    confirm.ref("c7 05", cursor, bytes(4))
    confirm.ref("e9", _BONUS_DRAW)
    confirm.mark("stock")
    confirm.emit("85 c0")
    confirm.ref("0f 85", 0xA41D2)
    confirm.ref("c7 05", active, bytes(4))
    if patch.ranger_state is not None:
        confirm.ref("c7 05", patch.ranger_state, bytes(4))
    confirm.ref("44 89 2d", 0x9ABCE0)
    confirm.ref("e9", 0xA41C0)
    patch.jump(0xA41B5, bytes.fromhex("85 c0 75 19 44 89 2d 20 7b 90 00"),
               confirm.install(patch, _BONUS_INPUT))

    controls = Code(patch)
    controls.ref("83 3d", picker, b"\x00")
    controls.ref("0f 84", "stock")
    controls.emit("45 84 ff")  # Back edge
    controls.ref("0f 85", "back")
    if count:
        controls.ref("8b 05", cursor)
        controls.emit("40 84 ff")  # Select edge
        controls.ref("0f 85", "select")
        controls.emit("40 84 f6")  # down
        controls.ref("0f 84", "up")
        controls.emit(bytes((0xBA,)) + struct.pack("<I", count - 1))
        controls.ref("83 3d", picker, b"\x02")
        controls.ref("0f 85", "limit")
        controls.emit(bytes((0xBA,)) + struct.pack("<I", ranger_count - 1))
        controls.mark("limit")
        controls.emit("3b c2")
        controls.ref("0f 83", "up")
        controls.emit("ff c0")
        controls.mark("up")
        controls.emit("45 84 f6")
        controls.ref("0f 84", "remember")
        controls.emit("85 c0")
        controls.ref("0f 84", "remember")
        controls.emit("ff c8")
        controls.mark("remember")
        controls.ref("89 05", cursor)
        controls.ref("e9", _BONUS_DRAW)
    else:
        controls.ref("e9", _BONUS_DRAW)
    controls.mark("back")
    if count:
        controls.ref("83 3d", picker, b"\x02")
        controls.ref("0f 85", "exit_picker")
        controls.ref("8b 05", active)
        controls.emit("ff c8")
        controls.ref("89 05", cursor)
        controls.ref("c7 05", active, bytes(4))
        controls.ref("c7 05", picker, struct.pack("<I", 1))
        controls.ref("e9", _BONUS_DRAW)
        controls.mark("exit_picker")
    controls.ref("c7 05", picker, bytes(4))
    controls.ref("c7 05", _STOCK_CURSOR, struct.pack("<I", 2))
    controls.ref("e9", _BONUS_DRAW)
    if count:
        controls.mark("select")
        controls.ref("83 3d", picker, b"\x02")
        controls.ref("0f 84", "launch")
        controls.emit("ff c0")  # zero leaves the training stage path unchanged
        controls.ref("89 05", active)
        controls.ref("c7 05", picker, struct.pack("<I", 2))
        controls.ref("c7 05", cursor, bytes(4))
        controls.ref("e9", _BONUS_DRAW)
        controls.mark("launch")
        controls.ref("89 05", chosen_ranger)
        # The stock input loop uses R8D to distinguish gamepad confirmation
        # from keyboard confirmation. R10 indexes the confirming gamepad slot.
        controls.emit("b9 fe ff ff ff 45 85 c0")
        controls.ref("0f 84", "save_device")
        controls.emit("4a 63 8c 92 54 15 00 00 48 69 c9 88 02 00 00 8b 8c 11 78 03 00 00")
        controls.mark("save_device")
        controls.ref("89 0d", device)
        controls.ref("c7 05", picker, bytes(4))
        controls.ref("c7 05", _STOCK_CURSOR, struct.pack("<I", 2))
        controls.ref("44 89 2d", 0x9ABCE0)
        controls.emit("b9 11 00 00 00 ba 1c 00 00 00 41 b8 08 00 00 00 41 b9 1e 00 00 00")
        controls.ref("e8", _TRANSITION)
        controls.ref("e9", _BONUS_DRAW)
    controls.mark("stock")
    controls.ref("8b 05", _STOCK_CURSOR)
    controls.ref("e9", 0xA404F)
    patch.jump(0xA4049, bytes.fromhex("8b 05 a9 8a 62 01"), controls.install(patch, _BONUS_INPUT))


def _menu_rows(patch, stages, rangers, picker, cursor, rows):
    stage_title = patch.append(b"Custom Stages\0")
    ranger_title = patch.append(b"Select Ranger\0")
    empty = patch.append(b"\0")

    def name_table(names):
        strings = [patch.append(name[:38].encode("ascii", "replace") + b"\0") for name in names]
        table = patch.next_address(4)
        assert patch.append(b"".join(relative(table, value) for value in [*strings, empty, empty]), 4) == table
        return table

    stage_table = name_table([name for name, _ in stages] or ["No custom stages installed"])
    ranger_table = name_table(rangers)

    code = Code(patch)
    # Copy the game's localized rows to the widened table before rendering.
    # Preserve RAX, which the renderer uses immediately after this bridge.
    code.ref("48 8d 1d", rows + 8)
    code.ref("83 3d", picker, b"\x00")
    code.ref("0f 85", "stages")
    code.ref("48 8d 0d", _STOCK_ROWS)
    for offset in (0, 16, 32, 48):
        code.emit(bytes((0x0F, 0x10, 0x41, offset)))
        code.emit(bytes((0x0F, 0x11, 0x43, (offset - 8) & 255)))
    code.ref("48 8d 0d", stage_title)
    code.emit("48 89 4b 40")
    code.ref("e9", "finish")
    code.mark("stages")
    code.ref("44 8b 05", cursor)
    code.emit("41 8d 48 ff 31 d2 85 c9 0f 48 ca")
    code.ref("83 3d", picker, b"\x02")
    code.ref("0f 84", "rangers")
    code.emit(bytes((0xBA,)) + struct.pack("<I", max(len(stages) - 3, 0)))
    code.ref("4c 8d 15", stage_table)
    code.ref("e9", "window")
    code.mark("rangers")
    code.emit(bytes((0xBA,)) + struct.pack("<I", len(rangers) - 3))
    code.ref("4c 8d 15", ranger_table)
    code.mark("window")
    code.emit("3b ca 0f 47 ca 44 2b c1")
    code.ref("44 89 05", _STOCK_CURSOR)
    code.emit("4c 89 d2")
    for index in range(3):
        code.emit(bytes((0x4C, 0x63, 0x4C, 0x8A, index * 4)))
        code.emit("49 01 d1")
        code.emit(bytes((0x4C, 0x89, 0x4B, index * 32)))
        code.emit(bytes((0xC7, 0x43, (index * 32 - 8) & 255, 0, 0, 0, 0)))
        code.emit(bytes((0xC6, 0x43, index * 32 + 16, 0)))
    code.mark("finish")
    code.ref("e9", 0xA4203)
    patch.jump(0xA41FC, bytes.fromhex("48 8d 1d a5 88 62 01"), code.install(patch, _BONUS_INPUT))
    patch.replace(0xA420F, bytes.fromhex("d5 88 62 01"), relative(0xA4213, rows + 104))
    patch.replace(0xA47F7, bytes.fromhex("bd 82 62 01"), relative(0xA47FB, rows + 24))
    patch.replace(0xA5239, b"\x02", b"\x03")
    patch.replace(0xA426A, struct.pack("<f", 99.0), struct.pack("<f", 132.0))
    patch.replace(0xA5308, struct.pack("<f", 73.0), struct.pack("<f", 97.0))
    heading = Code(patch)
    heading.ref("83 3d", picker, b"\x00")
    heading.ref("0f 84", "stock")
    heading.ref("4c 8d 0d", stage_title)
    heading.ref("83 3d", picker, b"\x02")
    heading.ref("0f 85", "font")
    heading.ref("4c 8d 0d", ranger_title)
    heading.ref("e9", "font")
    heading.mark("stock")
    heading.emit("4c 8b cf")
    heading.mark("font")
    heading.ref("4c 8d 05", 0x5553A0)
    heading.ref("e9", 0xA4669)
    patch.jump(0xA465F, bytes.fromhex("4c 8b cf 4c 8d 05 37 0d 4b 00"),
               heading.install(patch, _BONUS_INPUT))


def _route_training(patch, stages, active):
    aliases = [patch.append(stem.encode("ascii") + b"\0") for _, stem in stages]
    table = patch.next_address(4)
    assert patch.append(b"".join(relative(table, stem) for stem in aliases), 4) == table
    code = Code(patch)
    code.ref("8b 05", active)
    code.emit("ff c8")
    code.emit(bytes((0x83, 0xF8, len(stages) - 1)))
    code.ref("0f 87", "stock")
    code.ref("48 8d 15", table)
    code.emit("48 63 04 82 48 01 d0")
    code.ref("e9", 0x123AC3)
    code.mark("stock")
    code.ref("48 8d 05", 0x55E2A8)
    code.ref("e9", 0x123AC3)
    patch.jump(0x123ABC, bytes.fromhex("48 8d 05 e5 a7 43 00"), code.install(patch, 0x123AA0))


def _spawn_selected_ranger(patch, active, chosen_ranger, device, donor_table):
    site = 0x1179D5
    stock = b"\x33\xc9\xe8" + relative(site + 7, _SPAWN_PLAYERS)
    code = Code(patch)
    code.ref("83 3d", _BRAWLER_STAGE, b"\x1c")
    code.ref("0f 85", "spawn")
    code.ref("83 3d", active, b"\x00")
    code.ref("0f 84", "spawn")
    # The transition may clear the player bindings. Join before setting ready,
    # since the engine clears ready when an unbound device joins during play.
    code.ref("83 3d", _P1_DEVICE, b"\xff")
    code.ref("0f 85", "select")
    code.ref("8b 0d", device)
    code.ref("e8", _JOIN_LOCAL_PLAYER)
    code.mark("select")
    code.ref("8b 15", chosen_ranger)
    # Asset loading and stage setup have finished. Set the final selection
    # before the engine reads it to create Player 1.
    if donor_table is not None:
        code.emit("31 c0")
        code.emit(bytes((0x83, 0xFA, len(_STOCK_RANGERS))))
        code.ref("0f 82", "ranger_id")
        code.emit("89 d0")
        code.ref("48 8d 0d", donor_table - len(_STOCK_RANGERS))
        code.emit("0f b6 14 11")  # use the donor's gameplay ID
        code.mark("ranger_id")
        code.ref("89 05", patch.ranger_state)
    code.emit("31 c9")
    code.ref("e8", _SET_RANGER)
    code.emit("31 c9 ba 01 00 00 00")
    code.ref("e8", _CONFIRM_PLAYER)
    code.ref("e8", _RESTORE_HEALTH)
    code.mark("spawn")
    code.emit("31 c9")
    code.ref("e8", _SPAWN_PLAYERS)
    code.ref("e9", site + len(stock))
    patch.jump(site, stock, code.install(patch, 0x116D70))


def add_custom_stages(patch, stages, ranger_names, donor_table):
    picker, cursor, active, chosen_ranger = (patch.stage_state + offset for offset in (0, 4, 8, 12))
    rows = patch.stage_state + 16
    device = rows + 3 * 32
    reset = Code(patch)
    for field in (picker, cursor, active):
        reset.ref("44 89 25", field)
    reset.ref("44 89 25", _STOCK_CURSOR)
    reset.ref("e9", 0xA3B11)
    # The next instruction reads flags from CMP earlier in initialization.
    patch.jump(0xA3B0A, bytes.fromhex("44 89 25 e7 8f 62 01"), reset.install(patch, 0xA393F))
    rangers = (*_STOCK_RANGERS, *ranger_names)
    _menu_input(patch, len(stages), len(rangers), picker, cursor, active, chosen_ranger, device)
    _menu_rows(patch, stages, rangers, picker, cursor, rows)
    if stages:
        _route_training(patch, stages, active)
        _spawn_selected_ranger(patch, active, chosen_ranger, device, donor_table)
