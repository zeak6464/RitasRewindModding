"""Extend a playtest copy of Steam build 17373349 with native mod slots."""

from __future__ import annotations

import hashlib
import struct
from typing import NamedTuple

import pefile
from capstone import CS_ARCH_X86, CS_GRP_CALL, CS_GRP_JUMP, CS_MODE_64, CS_OP_IMM, CS_OP_MEM, Cs
from capstone.x86_const import X86_REG_RIP

from character_slots import EXTRA_ENEMIES


BUILD_SHA256 = "5ce8dca235491c8787c21cd9975f740cf1111fc59e6394e40360767aa30cc513"
NEW_ENEMY_ID = 27
TEMPLATE_ENEMY_ID = 12
GOLDAR_ENEMY_ID = 14
# (start, stop, call site, name prefix, unwind parent of the call site)
_PUTTY_ART = (0x56BD0, 0x57514, 0xDFD53, b"putty_patroller_green_", 0xDFBA9)
_GOLDAR_ART = (0x32C40, 0x3351A, 0xDFEF3, b"goldar_", 0xDFD92)
_LOOKUP_CALL = 0x5D333
_LOOKUP_LIMIT = 0x5D35F
_LOOKUP = 0x123950
_FACTORY = 0xDF5C0
_FACTORY_REJECT = 0xE0A7E


class EnemyDispatch(NamedTuple):
    limit: int
    operand: int
    table: int


# Index 12 supplies the stock Time Putty implementation. The new actor keeps
# ID 27 after setup; these are the dispatchers that need the corresponding case.
_DISPATCH = (
    EnemyDispatch(0x58C33, 0x58C41, 0x58D64),  # base properties
    EnemyDispatch(0x9AD37, 0x9AD49, 0x9B4A4),  # encounter-specific events
    EnemyDispatch(0xE0B01, 0xE0B12, 0xE0D68),  # update
    EnemyDispatch(0xE5A97, 0xE5AA8, 0xE5C78),  # hit handling
    EnemyDispatch(0x130A16, 0x130A27, 0x130B38),  # attached effect
    EnemyDispatch(0x130BC3, 0x130BD0, 0x130C20),  # effect cleanup
    EnemyDispatch(0x130C99, 0x130CA6, 0x130CD8),  # effect lookup
)


def relative(origin: int, destination: int) -> bytes:
    return struct.pack("<i", destination - origin)


def align(value: int, alignment: int) -> int:
    return ((value + alignment - 1) // alignment) * alignment


class NativePatch:
    def __init__(self, original, *, ranger_state=False, stage_state=False):
        if hashlib.sha256(original).hexdigest() != BUILD_SHA256:
            raise ValueError("Native slots support only the Steam build 17373349 executable.")
        self.pe = pefile.PE(data=original, fast_load=True)
        self.original = original
        self.output = bytearray(original)
        self.payload = bytearray()
        self.section_address = self.pe.OPTIONAL_HEADER.SizeOfImage
        self.state_address = self.section_address if ranger_state or stage_state else None
        self.ranger_state = self.state_address if ranger_state else None
        self.stage_state = self.state_address + 8 if stage_state else None
        if self.state_address is not None:
            self.section_address += self.pe.OPTIONAL_HEADER.SectionAlignment
        self.exception = self.pe.OPTIONAL_HEADER.DATA_DIRECTORY[
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_EXCEPTION"]]
        self.functions = self.pe.get_data(self.exception.VirtualAddress, self.exception.Size)
        self.added_functions = []

    def next_address(self, padding=1):
        return self.section_address + align(len(self.payload), padding)

    def append(self, data, padding=1):
        start = align(len(self.payload), padding)
        self.payload.extend(b"\0" * (start - len(self.payload)))
        self.payload.extend(data)
        return self.section_address + start

    def replace(self, rva, old, new):
        offset = self.pe.get_offset_from_rva(rva)
        if len(old) != len(new) or self.output[offset:offset + len(old)] != old:
            raise ValueError(f"The native roster patch does not match at RVA {rva:#x}.")
        self.output[offset:offset + len(new)] = new

    def jump(self, site, old, target):
        self.replace(site, old, b"\xe9" + relative(site + 5, target) + b"\x90" * (len(old) - 5))

    def chain(self, start, end, original):
        parent = next((row for row in struct.iter_unpack("<III", self.functions) if row[0] == original), None)
        if parent is None:
            raise ValueError(f"Missing Windows unwind record for RVA {original:#x}.")
        unwind = self.append(bytes.fromhex("21 00 00 00") + struct.pack("<III", *parent), 4)
        self.added_functions.append((start, end, unwind))

    def finish(self):
        pe, output, payload = self.pe, self.output, self.payload
        optional = pe.OPTIONAL_HEADER
        functions = self.functions + b"".join(struct.pack("<III", *row)
                                               for row in sorted(self.added_functions))
        table = self.append(functions, 4)
        struct.pack_into("<II", output, self.exception.get_file_offset(), table, len(functions))
        section_header = pe.sections[-1].get_file_offset() + 40
        added_sections = 2 if self.state_address is not None else 1
        if section_header + 40 * added_sections > optional.SizeOfHeaders:
            raise ValueError("The playtest executable has no room for the extension header.")
        data_offset = align(len(output), optional.FileAlignment)
        data_size = align(len(payload), optional.FileAlignment)
        if self.state_address is not None:
            state_size = optional.FileAlignment
            state_header = struct.pack("<8sIIIIIIHHI", b".rrstate", 128 if self.stage_state is not None else 4, self.state_address,
                                       state_size, data_offset, 0, 0, 0, 0, 0xC0000040)
            output[section_header:section_header + 40] = state_header
            output.extend(b"\0" * (data_offset - len(output) + state_size))
            section_header += 40
            data_offset += state_size
            struct.pack_into("<I", output, optional.get_field_absolute_offset("SizeOfInitializedData"),
                             optional.SizeOfInitializedData + state_size)
        new_header = struct.pack("<8sIIIIIIHHI", b".rrextra", len(payload), self.section_address,
                                 data_size, data_offset, 0, 0, 0, 0, 0x60000020)
        output[section_header:section_header + 40] = new_header
        struct.pack_into("<H", output, pe.FILE_HEADER.get_field_absolute_offset("NumberOfSections"),
                         pe.FILE_HEADER.NumberOfSections + added_sections)
        struct.pack_into("<I", output, optional.get_field_absolute_offset("SizeOfImage"),
                         align(self.section_address + len(payload), optional.SectionAlignment))
        struct.pack_into("<I", output, optional.get_field_absolute_offset("SizeOfCode"),
                         optional.SizeOfCode + data_size)
        output.extend(b"\0" * (data_offset - len(output)))
        output.extend(payload)
        output.extend(b"\0" * (data_size - len(payload)))
        return bytes(output)


class Code:
    """Assemble the short injected branches and resolve their relative targets."""

    def __init__(self, patch, alignment=4):
        self.start = patch.next_address(alignment)
        self.alignment = alignment
        self.data = bytearray()
        self.labels = {}
        self.references = []

    def emit(self, data):
        self.data.extend(bytes.fromhex(data) if isinstance(data, str) else data)

    def mark(self, label):
        self.labels[label] = self.start + len(self.data)

    def ref(self, opcode, target, suffix=b""):
        self.emit(opcode)
        self.references.append((len(self.data), target, len(suffix)))
        self.emit(b"\0" * 4 + suffix)

    def install(self, patch, parent=None):
        for offset, target, suffix_size in self.references:
            destination = self.labels[target] if isinstance(target, str) else target
            struct.pack_into("<i", self.data, offset,
                             destination - (self.start + offset + 4 + suffix_size))
        assert patch.append(self.data, self.alignment) == self.start
        if parent is not None:
            patch.chain(self.start, self.start + len(self.data), parent)
        return self.start


def clone_code(patch, start, stop, rename):
    pe = patch.pe
    base = pe.OPTIONAL_HEADER.ImageBase
    source = pe.get_data(start, stop - start)
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    instructions = list(cs.disasm(source, base + start))
    if not instructions or instructions[-1].address + instructions[-1].size != base + stop:
        raise ValueError("Could not decode an animation initialization routine.")
    substitutions = {}
    for i in instructions:
        for op in i.operands:
            if op.type != CS_OP_MEM or op.mem.base != X86_REG_RIP:
                continue
            rva = i.address + i.size - base + op.mem.disp
            text = pe.get_data(rva, 96).split(b"\0")[0]
            after = rename(text)
            if after != text and rva not in substitutions:
                if len(after) != len(text):
                    raise ValueError("The replacement animation name needs the same length.")
                substitutions[rva] = patch.append(after + b"\0")
    destination = patch.next_address(16)
    copy = bytearray(source)

    def mapped(target):
        return destination + target - start if start <= target < stop else substitutions.get(target, target)

    for i in instructions:
        old = i.address - base
        offset = old - start
        end = destination + offset + i.size
        for op in i.operands:
            if op.type == CS_OP_MEM and op.mem.base == X86_REG_RIP:
                expected = mapped(old + i.size + op.mem.disp)
                struct.pack_into("<i", copy, offset + i.disp_offset, expected - end)
        if (i.group(CS_GRP_CALL) or i.group(CS_GRP_JUMP)) and i.operands[0].type == CS_OP_IMM:
            delta = mapped(i.operands[0].imm - base) - end
            if i.imm_size == 4:
                struct.pack_into("<i", copy, offset + i.imm_offset, delta)
            elif i.imm_size == 1 and -128 <= delta <= 127:
                struct.pack_into("<b", copy, offset + i.imm_offset, delta)
            else:
                raise ValueError("A relocated animation branch does not fit its source instruction.")
    assert patch.append(copy, 16) == destination
    return destination, destination + len(copy)


def _add_enemy(patch, slots, custom_art):
    names = [patch.append(slot.name.encode("ascii") + b"\0") for slot in slots]
    lookup = Code(patch)
    for index, name in enumerate(names, NEW_ENEMY_ID):
        lookup.emit(bytes((0x83, 0xF9, index)))  # cmp ecx, type
        lookup.ref("0f 85", f"next{index}")
        lookup.ref("48 8d 05", name)
        lookup.emit("c3")
        lookup.mark(f"next{index}")
    lookup.ref("e9", _LOOKUP)
    lookup_rva = lookup.install(patch)
    patch.replace(_LOOKUP_CALL, b"\xe8" + relative(_LOOKUP_CALL + 5, _LOOKUP),
                  b"\xe8" + relative(_LOOKUP_CALL + 5, lookup_rva))
    limit = NEW_ENEMY_ID + len(slots)
    patch.replace(_LOOKUP_LIMIT, bytes((NEW_ENEMY_ID,)), bytes((limit,)))

    routes = {}
    initialize = {}
    # Each wrapper has the same prologue and a unique return address at the
    # stock factory. That address identifies which animation bank to install.
    unwind = patch.append(bytes.fromhex("01 04 01 00 04 62 00 00"), 4)
    for slot, enemy_id in zip(slots, range(NEW_ENEMY_ID, limit)):
        factory = Code(patch, 16)
        factory.emit("48 83 ec 38 48 89 4c 24 20 ba")
        template = GOLDAR_ENEMY_ID if slot.boss else TEMPLATE_ENEMY_ID
        factory.emit(struct.pack("<I", template))
        factory.ref("e8", _FACTORY)
        if slot in custom_art:
            initialize[factory.start + len(factory.data)] = slot
        factory.emit("48 8b 4c 24 20 c7 41 28")
        factory.emit(struct.pack("<I", enemy_id))
        factory.emit("48 83 c4 38 c3")
        start = factory.install(patch)
        routes[enemy_id] = start
        patch.added_functions.append((start, start + len(factory.data), unwind))

    router = Code(patch)
    for enemy_id, wrapper in routes.items():
        router.emit(bytes((0x83, 0xFA, enemy_id)))  # cmp edx, type
        router.ref("0f 84", wrapper)
    router.ref("e9", _FACTORY_REJECT)
    router_rva = router.install(patch)
    patch.replace(_FACTORY + 3, b"\x0f\x87" + relative(_FACTORY + 9, _FACTORY_REJECT),
                  b"\x0f\x87" + relative(_FACTORY + 9, router_rva))

    for dispatch in _DISPATCH:
        table = patch.pe.get_data(dispatch.table, NEW_ENEMY_ID * 4)
        donors = bytearray()
        for slot in slots:
            template = GOLDAR_ENEMY_ID if slot.boss else TEMPLATE_ENEMY_ID
            donors.extend(table[template * 4:template * 4 + 4])
        expanded = patch.append(table + donors, 4)
        patch.replace(dispatch.limit, b"\x1a", bytes((limit - 1,)))
        patch.replace(dispatch.operand, struct.pack("<I", dispatch.table), struct.pack("<I", expanded))

    grouped = {}
    for caller, slot in initialize.items():
        grouped.setdefault(_GOLDAR_ART if slot.boss else _PUTTY_ART, {})[caller] = slot
    for spec, routes in grouped.items():
        _add_actor_art(patch, routes, *spec)


def _add_actor_art(patch, initialize, start, stop, site, prefix, parent):
    unwind = next(info for begin, _, info in struct.iter_unpack("<III", patch.functions) if begin == start)
    routes = {}
    for caller, slot in initialize.items():
        stem = slot.animation_stem.encode("ascii")
        cloned, end = clone_code(
            patch, start, stop,
            lambda name, stem=stem, prefix=prefix: stem + name[len(prefix):] if name.startswith(prefix) else name,
        )
        # The clone retains the same prologue and unwind record.
        patch.added_functions.append((cloned, end, unwind))
        routes[caller] = cloned

    code = Code(patch)
    for index, (caller, animation) in enumerate(routes.items()):
        code.ref("48 8d 05", caller)
        code.emit("48 39 44 24 48")  # cmp [rsp + 0x48], rax
        code.ref("0f 85", f"next{index}")
        code.ref("e8", animation)
        code.ref("e9", site + 5)
        code.mark(f"next{index}")
    code.ref("e8", start)
    code.ref("e9", site + 5)
    hook = code.install(patch, parent)
    patch.jump(site, b"\xe8" + relative(site + 5, start), hook)


def expand_native_slots(original: bytes, *, enemies=(), rangers=(), custom_enemy_art=(), stages=(),
                        stage_browser=False, ranger_names=(), ranger_donors=()) -> bytes:
    custom_stages = bool(stages) or stage_browser
    patch = NativePatch(original, ranger_state=bool(rangers), stage_state=custom_stages)
    if enemies:
        _add_enemy(patch, enemies, custom_enemy_art)
    donor_table = None
    if rangers:
        from native_ranger import add_ranger
        donor_table = add_ranger(patch, rangers, ranger_donors or ("red",) * len(rangers))
    if custom_stages:
        from native_stages import add_custom_stages
        if stages and not rangers:
            from native_ranger import _unlock_green
            _unlock_green(patch)
        add_custom_stages(patch, stages, ranger_names or tuple(slot.name for slot in rangers), donor_table)
    return patch.finish()


def expand_enemy_slots(original: bytes) -> bytes:
    return expand_native_slots(original, enemies=EXTRA_ENEMIES[:1])
