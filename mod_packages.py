"""Portable ZIP packages and independent collections of community mods."""

from __future__ import annotations

from dataclasses import dataclass
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
import zipfile

from PIL import Image

from character_slots import EXTRA_BOSSES, EXTRA_ENEMIES, EXTRA_RANGERS, RANGER_MOVES_FILE
import modding
from ranger_lineup_art import lineup_frames
from sprite_assets import SpritePack, sprite_hash
from stage_catalog import custom_stages, is_brawler_stage


_METADATA = {
    "character-labels.json", "native-ranger-slot.json", "native-enemy-slot.json", "native-boss-slot.json",
    "stage-routes.json", "custom-stages.json", RANGER_MOVES_FILE,
}
_ASSETS = {
    ".json", ".lua", ".sprite", ".strings", ".xbd", ".bin", ".ogg", ".png",
    ".shader", ".fnt", ".waves", ".webm", ".txt",
}
_FORMAT = "ritas-rewind-mod"
_MAX_PACKAGE_SIZE = 512 * 1024 * 1024
_SELECTOR = "sprites/megazord.sprite"
_SLOT_BANK = "sprites/brawler.sprite"


@dataclass(frozen=True)
class Art:
    key: int
    geometry: tuple
    image: Image.Image

    def matches(self, other):
        return (self.geometry == other.geometry and self.image.size == other.image.size
                and self.image.tobytes() == other.image.tobytes())


def _json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _safe_path(name):
    if not isinstance(name, str) or "\\" in name:
        raise ValueError("The package contains an invalid path.")
    path = PurePosixPath(name)
    if (name != path.as_posix() or path.is_absolute() or not path.parts
            or any(part in (".", "..") or os.path.isreserved(part) or
                   part.endswith((" ", ".")) or not part.isprintable() for part in path.parts)):
        raise ValueError(f"The package contains an invalid path: {name}")
    return path


def _asset_path(name):
    path = _safe_path(name)
    if path.suffix.lower() not in _ASSETS:
        raise ValueError(f"Unsupported package asset: {name}")
    return path


def _mod_id(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) or os.path.isreserved(name):
        raise ValueError("Use letters, numbers, hyphens, or underscores for the mod name.")
    return name


def _geometry(sprite):
    return (sprite.frame_width, sprite.frame_height, sprite.left, sprite.top)


def _art_changes(stock, changed):
    if not stock.by_hash.keys() <= changed.by_hash.keys():
        raise ValueError("This sprite bank removes stock frames. It cannot be shared as a sprite patch.")
    unchanged_sheets = {
        index for index, chunk in enumerate(stock.images[:len(changed.images)])
        if stock.original_chunk(chunk) == changed.original_chunk(changed.images[index])
    }
    for key, index in changed.by_hash.items():
        sprite = changed.sprites[index]
        if key in stock.by_hash:
            original = stock.sprites[stock.by_hash[key]]
            if sprite == original and sprite.sheet in unchanged_sheets:
                continue
            # The asset editor retains geometry when replacing a stock sprite.
            if _geometry(sprite) != _geometry(original) or (sprite.width, sprite.height) != (original.width, original.height):
                raise ValueError(f"Changed stock sprite geometry for key {key:08x}.")
            art = changed.crop(sprite)
            if art.tobytes() == stock.crop(original).tobytes():
                continue
        else:
            art = changed.crop(sprite)
        yield Art(key, _geometry(sprite), art)


def _apply_art(stock, artwork):
    # Limit each generated image sheet to 4096 pixels without limiting a mod
    # to a single sheet worth of imported scenery and character art.
    batch, width, height, x, row = [], 2048, 1, 1, 0
    raw = stock.raw
    for sprite in artwork:
        iw, ih = sprite.image.size
        if iw > 4094 or ih > 4094 or iw <= 0 or ih <= 0:
            raise ValueError("A packaged sprite exceeds the engine's sheet dimensions.")
        next_x = x if x + iw < width else 1
        next_height = height if next_x == x else height + row
        if batch and (iw >= width - 1 or next_height + ih + 1 > 4096):
            raw = SpritePack(raw).upsert_keyed_frames(batch)
            batch, height, x, row = [], 1, 1, 0
        if x + iw >= width:
            if not batch and iw >= width - 1:
                raw = SpritePack(raw).upsert_keyed_frames([(sprite.key, sprite.image, sprite.geometry)])
                continue
            x, height, row = 1, height + row, 0
        batch.append((sprite.key, sprite.image, sprite.geometry))
        x += iw + 2
        row = max(row, ih + 2)
    return SpritePack(raw).upsert_keyed_frames(batch) if batch else raw


def export_package(name, destination):
    folder = modding.mod_files(_mod_id(name))
    metadata = folder.parent
    manifest = {"format": _FORMAT, "version": 1, "name": name, "sprite_banks": {}}
    destination = Path(destination)
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".mod-package-", delete=False) as temp:
        staged = Path(temp.name)
    try:
        with zipfile.ZipFile(modding.SOURCE) as original, zipfile.ZipFile(
                staged, "w", zipfile.ZIP_DEFLATED) as package:
            stock_names = set(original.namelist())
            for config in sorted(_METADATA):
                if (metadata / config).is_file():
                    package.write(metadata / config, config)
            for path in sorted(folder.rglob("*")):
                if not path.is_file():
                    continue
                entry = path.relative_to(folder).as_posix()
                _asset_path(entry)
                raw = path.read_bytes()
                if entry not in stock_names:
                    package.writestr(f"files/{entry}", raw)
                    continue
                before = original.read(entry)
                if before == raw:
                    continue
                if path.suffix.lower() != ".sprite":
                    package.writestr(f"files/{entry}", raw)
                    continue
                bank = len(manifest["sprite_banks"])
                frames = []
                for sprite in _art_changes(SpritePack(before), SpritePack(raw)):
                    image_path = f"art/{bank}/{sprite.key:08x}.png"
                    image = io.BytesIO()
                    sprite.image.save(image, format="PNG")
                    package.writestr(image_path, image.getvalue(), zipfile.ZIP_STORED)
                    frames.append([sprite.key, list(sprite.geometry), image_path])
                if frames:
                    manifest["sprite_banks"][entry] = frames
            package.writestr("manifest.json", _json_bytes(manifest))
        os.replace(staged, destination)
    finally:
        staged.unlink(missing_ok=True)


def _unique_name(name):
    taken = {path.name.casefold() for path in modding.MODS.iterdir()}
    if name.casefold() not in taken:
        return name
    index = 2
    while f"{name[:58]}-{index}".casefold() in taken:
        index += 1
    return f"{name[:58]}-{index}"


def import_package(package_path):
    with zipfile.ZipFile(package_path) as package:
        members = {}
        total = 0
        for member in package.infolist():
            if member.is_dir():
                _safe_path(member.filename.rstrip("/"))
                continue
            path = _safe_path(member.filename)
            key = path.as_posix().casefold()
            if key in members or stat.S_ISLNK(member.external_attr >> 16):
                raise ValueError("The package contains overlapping paths or a symbolic link.")
            total += member.file_size
            if total > _MAX_PACKAGE_SIZE:
                raise ValueError("The package exceeds the 512 MiB unpacked size limit.")
            members[key] = member
        if "manifest.json" not in package.namelist():
            raise ValueError("This ZIP does not contain a Rita's Rewind mod manifest.")
        manifest = json.loads(package.read("manifest.json"))
        if (not isinstance(manifest, dict) or manifest.get("format") != _FORMAT
                or manifest.get("version") != 1 or not isinstance(manifest.get("sprite_banks"), dict)):
            raise ValueError("This is not a supported Rita's Rewind mod package.")
        name = _unique_name(_mod_id(manifest.get("name")))
        with tempfile.TemporaryDirectory(prefix=".import-", dir=modding.MODS) as work:
            target = Path(work) / "mod"
            folder = target / "files"
            folder.mkdir(parents=True)
            for member in members.values():
                entry = member.filename
                if entry in _METADATA:
                    raw = package.read(member)
                    json.loads(raw)
                    (target / entry).write_bytes(raw)
                elif entry.startswith("files/"):
                    relative = _asset_path(entry.removeprefix("files/"))
                    dest = folder.joinpath(*relative.parts)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with package.open(member) as handle, dest.open("xb") as output:
                        while block := handle.read(1024 * 1024):
                            output.write(block)
                elif entry != "manifest.json" and not entry.startswith("art/"):
                    raise ValueError(f"Unexpected package path: {entry}")
            with zipfile.ZipFile(modding.SOURCE) as stock:
                imported = set()
                for bank, frames in manifest["sprite_banks"].items():
                    relative = _asset_path(bank)
                    path = folder.joinpath(*relative.parts)
                    if relative.suffix != ".sprite" or path.exists() or bank not in stock.namelist():
                        raise ValueError(f"Invalid sprite patch target: {bank}")
                    if bank.casefold() in imported:
                        raise ValueError(f"Duplicate sprite patch: {bank}")
                    imported.add(bank.casefold())
                    artwork = []
                    keys = set()
                    if not isinstance(frames, list):
                        raise ValueError("Invalid frame list in the sprite patch.")
                    for key, geometry, png in frames:
                        source = _safe_path(png)
                        if (not isinstance(key, int) or not 0 < key <= 0xFFFFFFFF or key in keys
                                or not isinstance(geometry, list) or len(geometry) != 4
                                or not all(isinstance(value, int) for value in geometry)
                                or source.parts[0] != "art" or source.suffix != ".png"):
                            raise ValueError("Invalid sprite frame in the package.")
                        keys.add(key)
                        with Image.open(io.BytesIO(package.read(png))) as image:
                            if image.format != "PNG" or not all(0 < v <= 4094 for v in image.size):
                                raise ValueError("A packaged sprite is not a supported PNG.")
                            artwork.append(Art(key, tuple(geometry), image.convert("RGBA")))
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(_apply_art(SpritePack(stock.read(bank)), artwork))
            if not any(path.is_file() for path in folder.rglob("*")):
                raise ValueError("The package contains no game assets.")
            custom_stages(folder)
            modding.ranger_moves(folder)
            target.rename(modding.MODS / name)
        return name


def _slot_routes(slots, folder, counts, labels, moves, layer_conflicts, template):
    rangers, actors, enemy_art = slots
    source_labels = modding.character_labels(folder)
    source_moves = modding.ranger_moves(folder)
    enemies_with_art = set(enemy_art)
    aliases, art_keys, enemy_types = {}, {}, {}
    original_slots = set()
    options_for = {"Ranger": EXTRA_RANGERS, "Enemy": EXTRA_ENEMIES, "Boss": EXTRA_BOSSES}
    for slot in (*rangers, *actors):
        original_slots.add(slot.name)
        options = options_for[slot.role]
        if not slot.ranger and slot not in enemies_with_art:
            # Armor and behavior are identical for the unpainted donor.
            enemy_types[slot.name] = template
            continue
        number = counts[slot.role]
        if number >= len(options):
            raise ValueError(f"A collection supports up to {len(options)} custom {slot.role.lower()}s.")
        target = options[number]
        counts[slot.role] += 1
        default = "Signal Ranger" if slot == EXTRA_RANGERS[0] else slot.name
        labels[target.name] = source_labels.get(slot.name, default)
        if slot.ranger:
            art_keys[sprite_hash(slot.portrait)] = sprite_hash(target.portrait)
            if slot.name in source_moves:
                moves[target.name] = source_moves[slot.name]
        else:
            enemy_types[slot.name] = target.name
        for entry in sorted((folder / slot.animation_dir).glob(f"{slot.animation_stem}*.json")):
            data = json.loads(entry.read_bytes())
            for frame in data.get("sprites", ()):
                name = frame.get("sprite", "")
                if name.startswith(slot.sprite_prefix):
                    replacement = target.sprite_prefix + name[len(slot.sprite_prefix):]
                    art_keys[sprite_hash(name)] = sprite_hash(replacement)
                    frame["sprite"] = replacement
            target_path = f"{target.animation_dir}/{target.animation_stem}{entry.name[len(slot.animation_stem):]}"
            aliases[entry.relative_to(folder).as_posix()] = (target_path, _json_bytes(data))

    for key, name in source_labels.items():
        if key in original_slots:
            continue
        if not layer_conflicts and key in labels and name != labels[key]:
            raise ValueError(f"Two mods customize {key}. Use separate extra slots to combine them.")
        labels[key] = name
    return aliases, art_keys, enemy_types, bool(rangers)


def _merge_stage(raw, enemy_types):
    data = json.loads(raw)
    if not is_brawler_stage(data):
        return raw, False
    changed = False
    for wave in data["waves"]:
        for phase in wave.get("phases", ()):
            for enemy in phase.get("enemies", ()):
                old = enemy.get("enemy_type")
                new = enemy_types.get(old, old)
                if new != old:
                    enemy["enemy_type"] = new
                    changed = True
    return (_json_bytes(data) if changed else raw), True


def _collection_path(files, entry, raw, level, profile, layer_conflicts):
    folded = {name.casefold(): name for name in files}
    before = folded.get(entry.casefold())
    if before is None or files[before] == raw:
        return before or entry
    if not level:
        if layer_conflicts:
            return before
        raise ValueError(f"{profile} conflicts with another mod at {entry}.")
    path = PurePosixPath(entry)
    index = 1
    while True:
        suffix = f"_{index}" if index > 1 else ""
        unique = path.with_name(f"{profile}_{path.stem}{suffix}.json").as_posix()
        if unique.casefold() not in folded:
            return unique
        index += 1


def combine_mods(profiles, name):
    _mod_id(name)
    if len(profiles) < 2:
        raise ValueError("Select at least two mods for a collection.")
    if name.casefold() in {item.name.casefold() for item in modding.MODS.iterdir()}:
        raise ValueError("Choose a new name for the collection.")
    with tempfile.TemporaryDirectory(prefix=".collection-", dir=modding.MODS) as work:
        target = Path(work) / "mod"
        compose_mods(profiles, target)
        target.rename(modding.MODS / name)
    return name


def compose_mods(profiles, target, *, layer_conflicts=False):
    """Compose profiles in load order into a new profile directory."""
    files, banks, labels, routes, stage_labels = {}, {}, {}, {}, {}
    moves = {}
    counts = {"Ranger": 0, "Enemy": 0, "Boss": 0}
    profiles = {name: modding.playtest_slots(_mod_id(name)) for name in profiles}

    def enemy_slots(slots):
        return tuple(slot for slot in slots[1] if slot.role == "Enemy")

    preserve_template = (any(enemy_slots(slots) for slots in profiles.values())
                         and not any(set(enemy_slots(slots)) & set(slots[2]) for slots in profiles.values()))
    template = EXTRA_ENEMIES[0].name if preserve_template else "Putty (Time)"
    old_panels = {sprite_hash(f"select/lineup_{unlocked}_{number}")
                  for unlocked in (0, 1) for number in range(6 + len(EXTRA_RANGERS))}
    with zipfile.ZipFile(modding.SOURCE) as original:
        stock_names = set(original.namelist())
        for profile, slots in profiles.items():
            folder = modding.mod_files(profile)
            aliases, art_keys, enemy_types, expanded = _slot_routes(
                slots, folder, counts, labels, moves, layer_conflicts, template,
            )
            staged_paths = {}
            for file in sorted(folder.rglob("*")):
                if not file.is_file():
                    continue
                entry = file.relative_to(folder).as_posix()
                path = _asset_path(entry)
                if entry in aliases:
                    animation_path, raw = aliases[entry]
                    files[animation_path] = raw
                    continue
                raw = file.read_bytes()
                if path.suffix == ".sprite" and entry in stock_names:
                    bank = banks.setdefault(entry, {})
                    stock = SpritePack(original.read(entry))
                    for sprite in _art_changes(stock, SpritePack(raw)):
                        if expanded and entry == _SELECTOR and sprite.key in old_panels:
                            continue
                        key = art_keys.get(sprite.key, sprite.key) if entry in (_SELECTOR, _SLOT_BANK) else sprite.key
                        if not layer_conflicts and key in bank and not bank[key].matches(sprite):
                            raise ValueError(f"{profile} changes the same sprite as another mod in {entry}.")
                        bank[key] = Art(key, sprite.geometry, sprite.image)
                    continue
                stage = False
                if entry.startswith("levels/") and path.suffix == ".json":
                    raw, stage = _merge_stage(raw, enemy_types)
                path_in_session = _collection_path(files, entry, raw, stage, profile, layer_conflicts)
                files[path_in_session] = raw
                if stage:
                    staged_paths[entry] = path_in_session
            for title, _, level in custom_stages(folder):
                path_in_session = staged_paths[level]
                if path_in_session not in stage_labels:
                    stage_labels[path_in_session] = (
                        f"{title[:24]} ({profile[:10]})" if title in stage_labels.values() else title
                    )
            for key, source in modding.stage_routes(profile).items():
                path_in_session = staged_paths.get(source, source)
                if not layer_conflicts and key in routes and routes[key] != path_in_session:
                    raise ValueError(f"Two mods override the same story route, {key}.")
                routes[key] = path_in_session

        for path, bank in banks.items():
            stock = SpritePack(original.read(path))
            files[path] = _apply_art(stock, bank.values())
        if counts["Ranger"]:
            stock = SpritePack(original.read(_SELECTOR))
            chooser = SpritePack(files[_SELECTOR])
            portraits = []
            for slot in EXTRA_RANGERS[:counts["Ranger"]]:
                frame = chooser.get(slot.portrait)
                if frame is None:
                    raise ValueError(f"Missing the portrait for {slot.name}.")
                portraits.append((labels[slot.name], chooser.crop(frame)))
            files[_SELECTOR] = chooser.upsert_frames(lineup_frames(stock, portraits))

    folder = target / "files"
    folder.mkdir(parents=True)
    for entry, raw in files.items():
        path = folder.joinpath(*_asset_path(entry).parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    for config, data in (
        ("character-labels.json", labels),
        ("native-ranger-slot.json", bool(counts["Ranger"])),
        ("native-enemy-slot.json", bool(counts["Enemy"]) or preserve_template),
        ("native-boss-slot.json", bool(counts["Boss"])),
        ("stage-routes.json", routes),
        ("custom-stages.json", stage_labels),
        (RANGER_MOVES_FILE, moves),
    ):
        if data:
            (target / config).write_bytes(_json_bytes(data))
    custom_stages(folder)
