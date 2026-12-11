"""Fit character artwork to the gameplay frames of an existing slot."""

from __future__ import annotations

import json
from pathlib import Path
import re
import zipfile

from PIL import Image

import modding
from character_slots import (
    EXTRA_BOSSES, EXTRA_ENEMIES, EXTRA_RANGERS, EXTRA_SLOTS, RANGER_DONORS, RANGER_MOVES_FILE,
    contiguous_slots, installed_slots,
)
from character_skins import ENEMY_SLOTS, RANGER_SLOTS, slot_frames
from ranger_lineup_art import lineup_frames
from sprite_assets import BRAWLER_PACK, SpritePack, write_sprite_pack


POSES = {
    "idle": "Idle",
    "stride_a": "Step 1",
    "stride_b": "Step 2",
    "jab": "Quick attack",
    "wide": "Wide attack",
    "air": "Airborne",
    "guard": "Guard",
    "hurt": "Hit reaction",
    "down": "Knocked down",
}
BODY_EXCLUSIONS = ("teen_", "warp_", "combofx_", "divekick_", "fan_projectile_")
SLOTS = RANGER_SLOTS | ENEMY_SLOTS


def read_png(path: Path) -> Image.Image:
    with Image.open(path) as source:
        if source.format != "PNG":
            raise ValueError("Choose a PNG sprite.")
        image = source.convert("RGBA")
    if image.getchannel("A").getextrema() == (255, 255):
        raise ValueError("This PNG has a solid background. Export it with transparency first.")
    return image


def trim_art(image: Image.Image) -> Image.Image:
    bounds = image.getchannel("A").getbbox()
    if not bounds:
        raise ValueError("This image has no visible artwork.")
    return image.crop(bounds)


def read_sheet(path: Path) -> dict[str, Image.Image]:
    sheet = read_png(path)
    if sheet.width < 3 or sheet.height < 3:
        raise ValueError("A pose sheet needs three columns and three rows.")
    poses = {}
    for index, name in enumerate(POSES):
        column, row = index % 3, index // 3
        part = sheet.crop((column * sheet.width // 3, row * sheet.height // 3,
                           (column + 1) * sheet.width // 3, (row + 1) * sheet.height // 3))
        if part.getchannel("A").getbbox():
            poses[name] = trim_art(part)
    if "idle" not in poses:
        raise ValueError("Put the Idle pose in the top-left cell of the sheet.")
    return poses


def motion_pose(name: str, is_ranger: bool) -> str:
    number = re.search(r"([0-9]+)$", name)
    frame = int(number.group()) if number else 1
    # Some enemy banks prefix otherwise shared motion names by their body type.
    for prefix in ("putty_", "patroller_", "bigfist_", "blade_", "clown_", "mega_", "tenga_", "football_"):
        name = name.removeprefix(prefix)
    if name.startswith(("walk_", "run_", "carry_walk_")):
        return ("stride_a", "idle", "stride_b", "idle")[(frame - 1) // 2 % 4]
    if name.startswith(("knockdown_", "death_")):
        return "hurt" if frame < 3 else "down"
    if name.startswith("getup_"):
        return "down" if frame == 1 else "guard" if frame < 4 else "idle"
    if name.startswith(("hit_", "held_", "stun_", "frozen_")):
        return "hurt"
    if name.startswith(("fan_", "slash_", "smash_")):
        return "guard" if frame <= 2 else "wide" if frame <= 6 else "idle"
    if name.startswith(("jump_", "fall_", "fly_", "backflip_", "dive_attack_")):
        return "air"
    if name.startswith(("land_", "slide_", "downsmash_", "spawn_perch_")):
        return "guard"
    if name.startswith(("runningkick_", "grab_punch_")):
        return "wide" if name.startswith("runningkick_") or frame >= 7 else "jab"
    if name.startswith(("combo_", "grab_", "throw_", "super_", "desperation_", "attack_",
                        "attack1_", "attack2_", "quickcombo_", "charge_")):
        if frame == 1:
            return "guard"
        return "wide" if is_ranger and (name.startswith(("combo_3_", "combo_5_")) or frame % 5 == 0) else "jab"
    if name.startswith(("taunt_", "spawn_dance_")):
        return ("idle", "guard", "jab")[(frame // 3) % 3]
    return "idle"


def fit_pose(art, sprite):
    # The stock trim boxes keep the replacement attached to each animation frame.
    scale = min(sprite.width / art.width, sprite.height / art.height)
    width = max(1, min(sprite.width, round(art.width * scale)))
    height = max(1, min(sprite.height, round(art.height * scale)))
    frame = Image.new("RGBA", (sprite.width, sprite.height))
    frame.paste(art.resize((width, height), Image.Resampling.NEAREST),
                ((sprite.width - width) // 2, sprite.height - height))
    return frame


def body_frames(pack, character_index, slot):
    names = character_index.get(SLOTS[slot], ())
    return {name: sprite for name, sprite in slot_frames(pack, names).items()
            if not name.startswith(BODY_EXCLUSIONS) and sprite.width > 0 and sprite.height > 0}


def make_frames(pack, character_index, slot, poses):
    idle = poses.get("idle")
    if idle is None:
        raise ValueError("Choose an Idle PNG or import a complete pose sheet.")
    fit = {}
    for name, sprite in body_frames(pack, character_index, slot).items():
        pose = motion_pose(Path(name).stem, slot in RANGER_SLOTS)
        fit[sprite] = fit_pose(poses.get(pose, idle), sprite)
    if not fit:
        raise ValueError(f"No compatible gameplay frames were found for the {slot} slot.")
    return fit


def install_skin(destination, previous, pack, frames, slot, name, labels_path):
    if not name.strip() or not name.isprintable():
        raise ValueError("Enter a display name for the character.")
    before_labels = labels_path.read_bytes() if labels_path.is_file() else None
    labels = json.loads(before_labels) if before_labels is not None else {}
    if not isinstance(labels, dict) or not all(isinstance(label, str) for label in labels.values()):
        raise ValueError("The mod's character-labels.json is invalid.")
    labels[slot] = name.strip()
    label_bytes = (json.dumps(labels, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    raw = pack.replace_frames(frames)
    checked = SpritePack(raw)
    for sprite, expected in frames.items():
        if checked.crop(sprite).tobytes() != expected.tobytes():
            raise ValueError("The packed sprite did not match its art.")
    write_sprite_pack(destination, raw, previous)
    try:
        write_sprite_pack(labels_path, label_bytes, before_labels)
    except (OSError, ValueError):
        if previous is not None:
            write_sprite_pack(destination, previous, raw)
        elif destination.is_file() and destination.read_bytes() == raw:
            destination.unlink()
        raise
    return checked, labels


def write_character_assets(changes):
    applied = []
    try:
        for path, raw, previous in changes:
            write_sprite_pack(path, raw, previous)
            applied.append((path, raw, previous))
    except (OSError, ValueError):
        for path, raw, previous in reversed(applied):
            if previous is None:
                if path.is_file() and path.read_bytes() == raw:
                    path.unlink()
            else:
                write_sprite_pack(path, previous, raw)
        raise


def _extra_source(slot, donor):
    if slot.ranger:
        return f"anims/rangers/{donor}/{donor}_", f"rangers/{donor}/"
    if slot.boss:
        return "anims/bosses/goldar/goldar_", "bosses/goldar/"
    return "anims/enemies/patroller/green/putty_patroller_green_", "putties/patroller_green/"


def _extra_animations(archive, folder, pack, slot, donor):
    source_anim, source_art = _extra_source(slot, donor)
    target_anim = f"{slot.animation_dir}/{slot.animation_stem}"
    for entry in archive.namelist():
        if not entry.startswith(source_anim) or not entry.endswith(".json"):
            continue
        target = folder / (target_anim + entry[len(source_anim):])
        existing = target.read_bytes() if target.is_file() else None
        animation = json.loads(existing if existing is not None else archive.read(entry))
        renamed = False
        for frame in animation.get("sprites", ()):
            sprite_name = frame.get("sprite", "")
            if sprite_name.startswith(source_art) and pack.get(sprite_name) is not None:
                frame["sprite"] = slot.sprite_prefix + sprite_name[len(source_art):]
                renamed = True
        yield target, animation, existing, renamed


def _extra_frame(pack, name, slot, donor):
    _, source_art = _extra_source(slot, donor)
    sprite = pack.get(name) or pack.get(source_art + name[len(slot.sprite_prefix):])
    if sprite is None or sprite.width <= 0 or sprite.height <= 0:
        raise ValueError(f"Missing animation frame {name}.")
    return sprite


def extra_ranger_templates(folder, pack, slot_name, donor):
    slot = EXTRA_SLOTS[slot_name]
    frames = {}
    with zipfile.ZipFile(modding.SOURCE) as archive:
        for _, animation, _, _ in _extra_animations(archive, folder, pack, slot, donor):
            for frame in animation.get("sprites", ()):
                name = frame.get("sprite", "")
                if name.startswith(slot.sprite_prefix):
                    sprite = _extra_frame(pack, name, slot, donor)
                    key = Path(name).name + ".png"
                    if key in frames and frames[key] != sprite:
                        raise ValueError(f"Two different frames use the template name {key}.")
                    frames[key] = sprite
    return dict(sorted(frames.items()))


def install_extra(folder, pack, previous, slot, name, poses=None, *, donor="red", frame_images=None):
    """Create assets for the independent Ranger or enemy in the native playtest."""
    name = name.strip()
    if not name or not name.isprintable():
        raise ValueError("Enter a display name for the character.")
    slot = EXTRA_SLOTS.get(slot)
    if slot is None:
        raise ValueError("Choose a custom slot.")
    idle = (poses or {}).get("idle")
    if idle is None and not frame_images:
        raise ValueError("Import PNG frames, an Idle PNG, or a pose sheet.")

    if slot.ranger:
        all_slots = EXTRA_RANGERS
    elif slot.boss:
        all_slots = EXTRA_BOSSES
    else:
        all_slots = EXTRA_ENEMIES
    active = set(installed_slots(folder, all_slots)) | {slot}
    roster = contiguous_slots(tuple(item for item in all_slots if item in active), all_slots)

    moves = modding.ranger_moves(folder) if slot.ranger else {}
    if slot.ranger and (donor not in RANGER_DONORS or (
        (folder / slot.idle).is_file() and donor != moves.get(slot.name, "red")
    )):
        raise ValueError("Choose the move set when creating a new Ranger slot.")
    target_art = slot.sprite_prefix
    labels_path = folder.parent / "character-labels.json"
    before_labels = labels_path.read_bytes() if labels_path.is_file() else None
    labels = json.loads(before_labels) if before_labels is not None else {}
    if not isinstance(labels, dict) or not all(isinstance(label, str) for label in labels.values()):
        raise ValueError("The mod's character-labels.json is invalid.")
    labels[slot.name] = name

    changes, built_frames = [], {}

    def stage(path, raw):
        changes.append((path, raw, path.read_bytes() if path.is_file() else None))

    with zipfile.ZipFile(modding.SOURCE) as archive:
        for target, animation, existing, renamed in _extra_animations(archive, folder, pack, slot, donor):
            for frame in animation.get("sprites", ()):
                sprite_name = frame.get("sprite", "")
                if not sprite_name.startswith(target_art) or sprite_name in built_frames:
                    continue
                sprite = _extra_frame(pack, sprite_name, slot, donor)
                filename = Path(sprite_name).name
                if frame_images is None:
                    motion = motion_pose(filename, slot.ranger)
                    image = fit_pose(poses.get(motion, idle), sprite)
                else:
                    image = frame_images.get(filename + ".png")
                    if image is None:
                        image = pack.crop(sprite)
                    elif image.size != (sprite.width, sprite.height):
                        raise ValueError(f"{filename}.png must be {sprite.width} × {sprite.height} pixels.")
                geometry = (sprite.frame_width, sprite.frame_height, sprite.left, sprite.top)
                built_frames[sprite_name] = (sprite_name, image, geometry)
                if target.name == f"{slot.animation_stem}idle.json" and idle is None and image.getbbox():
                    idle = trim_art(image)
            if existing is None or renamed:
                changes.append((target, (json.dumps(animation, indent="\t") + "\n").encode(), existing))

        if slot.ranger:
            select = folder / "sprites/megazord.sprite"
            previous_select = select.read_bytes() if select.is_file() else None
            stock = SpritePack(archive.read("sprites/megazord.sprite"))
            current = SpritePack(previous_select) if previous_select is not None else stock
            template = stock.get("select/ranger_1")
            geometry = (template.frame_width, template.frame_height, template.left, template.top)
            if idle is None:
                raise ValueError("Include visible artwork in at least one idle frame for the portrait.")
            art = fit_pose(idle, template)
            custom = []
            for item in roster:
                if item == slot:
                    custom.append((name, art))
                else:
                    previous_art = current.get(item.portrait)
                    if previous_art is None:
                        raise ValueError(f"Missing the portrait for {item.name}.")
                    default = "Signal" if item.number == 1 else item.name
                    custom.append((labels.get(item.name, default), current.crop(previous_art)))
            panels = lineup_frames(stock, custom)
            changes.append((select, current.upsert_frames([(slot.portrait, art, geometry), *panels]),
                            previous_select))

    if not built_frames:
        raise ValueError("No compatible animation frames were found for this slot.")
    checked = SpritePack(pack.upsert_frames(list(built_frames.values())))
    for sprite_name, image, _ in built_frames.values():
        if checked.crop(checked.get(sprite_name)).tobytes() != image.tobytes():
            raise ValueError(f"The packed sprite {sprite_name} did not match its art.")
    changes.insert(0, (folder / BRAWLER_PACK, checked.raw, previous))

    label_bytes = (json.dumps(labels, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    changes.append((labels_path, label_bytes, before_labels))
    if slot.ranger and donor != "red":
        moves[slot.name] = donor
        stage(folder.parent / RANGER_MOVES_FILE, (json.dumps(moves, indent=2) + "\n").encode("utf-8"))
    stage(folder.parent / slot.flag, b"true\n")
    write_character_assets(changes)
    return checked, labels, len(built_frames)
