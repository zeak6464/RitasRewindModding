"""Find and replace the animation frames used by existing 2D gameplay slots."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath
import zipfile

from PIL import Image

from character_slots import EXTRA_SLOTS
from modding import NATIVE_ENEMY_NAME
from sprite_assets import SpritePack


RANGER_SLOTS = {f"{color.title()} Ranger": f"rangers/{color}"
                for color in ("red", "blue", "yellow", "black", "pink", "green")}
ENEMY_SLOTS = {
    "Tenga": "putties/tenga",
    "Putty (Patroller)": "putties/patroller",
    "Putty (Patroller Punk)": "putties/patroller_punk",
    "Putty (Big Fist)": "putties/bigfist",
    "Putty (Blade)": "putties/blade",
    "Putty (Clown)": "putties/clown",
    "Putty (Mega)": "putties/mega",
    "Putty (Football)": "putties/football",
}


def character_frames(archive_path):
    names = defaultdict(set)
    prefixes = set(RANGER_SLOTS.values()) | set(ENEMY_SLOTS.values())
    with zipfile.ZipFile(archive_path) as archive:
        for entry in archive.namelist():
            if not entry.startswith(("anims/rangers/", "anims/enemies/")) or not entry.endswith(".json"):
                continue
            for frame in json.loads(archive.read(entry)).get("sprites", []):
                name = frame.get("sprite", "")
                path = PurePosixPath(name)
                if len(path.parts) == 3 and str(path.parent) in prefixes:
                    names[str(path.parent)].add(name)
    return {slot: sorted(frames) for slot, frames in names.items()}


def extra_frames(folder, slot):
    target = EXTRA_SLOTS[slot]
    idle = Path(target.idle)
    prefix = target.animation_stem
    base = target.sprite_prefix
    names = set()
    for entry in (folder / idle.parent).glob(f"{prefix}*.json"):
        for frame in json.loads(entry.read_bytes()).get("sprites", ()):
            name = frame.get("sprite", "")
            if name.startswith(base):
                names.add(name)
    return sorted(names)


def slot_frames(pack: SpritePack, names):
    return {PurePosixPath(name).name + ".png": sprite
            for name in names if (sprite := pack.get(name)) is not None}


def export_templates(pack, frames, folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name, sprite in frames.items():
        with (folder / name).open("xb") as target:
            pack.crop(sprite).save(target, "PNG")
    return len(frames)


def read_frame_png(path: Path, sprite):
    with Image.open(path) as art:
        if art.format != "PNG":
            raise ValueError(f"{path.name} must be a PNG image.")
        expected = sprite.width, sprite.height
        if art.size != expected:
            raise ValueError(f"{path.name} must be {expected[0]} × {expected[1]} pixels.")
        return art.convert("RGBA")


def read_png_frames(frames, folder: Path, *, ignore=()):
    files = {path.name: path for path in folder.iterdir()
             if path.is_file() and path.suffix.lower() == ".png"}
    if not files:
        raise ValueError("Choose a folder with your replacement PNG frames.")
    unknown = sorted(files.keys() - frames.keys() - set(ignore))
    if unknown:
        raise ValueError(f"Frame {unknown[0]} does not belong to this slot. Use its exported filenames.")

    images = {name: read_frame_png(files[name], frames[name])
              for name in sorted(files.keys() & frames.keys())}
    if not images:
        raise ValueError("This folder contains no gameplay frames for the selected character.")
    return images


def replacement_images(pack, frames, folder: Path):
    return {frames[name]: art for name, art in read_png_frames(frames, folder).items()
            if art.tobytes() != pack.crop(frames[name]).tobytes()}


# The encounter table names the enemy type while the preview uses a representative
# frame from the corresponding shipped animation.
ENEMY_PREVIEWS = {
    "Tenga": "enemies/tenga/tenga_idle",
    NATIVE_ENEMY_NAME: "enemies/patroller/green/putty_patroller_green_idle",
    "Putty (Patroller)": "enemies/patroller/putty_patroller_idle",
    "Putty (Patroller Punk)": "enemies/patroller/punk/putty_patroller_punk_idle",
    "Putty (Patroller w/Axe)": "enemies/patroller/blue/putty_patroller_blue_carry_idle",
    "Putty (Patroller w/Bomb)": "enemies/patroller/putty_patroller_carry_idle",
    "Putty (Patroller w/Kick)": "enemies/patroller/putty_patroller_idle",
    "Putty (Big Fist)": "enemies/bigfist/putty_bigfist_idle",
    "Putty (Blade)": "enemies/blade/putty_blade_idle",
    "Putty (Clown)": "enemies/clown/putty_clown_idle",
    "Putty (Football)": "enemies/football_run",
    "Putty (Mega)": "enemies/mega/common/putty_mega_idle",
    "Putty (Mega Tweedle Dee)": "enemies/mega/tweedle_dee/putty_mega_dee_idle",
    "Putty (Mega Tweedle Dum)": "enemies/mega/tweedle_dum/putty_mega_dum_idle",
    "Boss (Bones Phase 1)": "bosses/bones/bones_idle",
    "Boss (Bones Phase 2)": "bosses/bones/bones_idle_no_body",
    "Boss (Bones Phase 3)": "bosses/bones/bones_idle_no_hands",
    "Boss (Chunky Chicken)": "bosses/chunky/chunky_idle",
    "Boss (Goldar)": "bosses/goldar/goldar_idle",
    "Boss (Green Ranger)": "rangers/green/green_idle",
    "Boss (Robo Rita)": "bosses/robo_rita/robo_rita_idle",
    "Boss (Woe)": "bosses/woe/woe_idle",
    "Boss (Turkey Jerk)": "bosses/turkey/turkey_idle",
    "Boss (Eyeguy)": "bosses/eyeguy/eyeguy_idle",
}


@dataclass(frozen=True)
class PreviewPose:
    sprite: str
    origin_x: float
    origin_y: float

    def artwork(self, pack, flip):
        sprite = pack.get(self.sprite)
        if sprite is None:
            return None
        image = pack.crop(sprite)
        left = sprite.left - self.origin_x
        if flip:
            image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            left = -(left + sprite.width)
        return image, left, sprite.top - self.origin_y


def read_preview_pose(raw, pack):
    data = json.loads(raw)
    origin = data.get("meta", {}).get("origin", {})
    for frame in data.get("sprites", []):
        name = frame.get("sprite")
        if name and (sprite := pack.get(name)) is not None:
            return PreviewPose(name, origin.get("x", sprite.frame_width / 2),
                               origin.get("y", sprite.top + sprite.height))
    return None


def preview_poses(archive_path, pack):
    enemies, players, teens = {}, {}, {}
    with zipfile.ZipFile(archive_path) as archive:
        def read(animation):
            try:
                return read_preview_pose(archive.read(f"anims/{animation}.json"), pack)
            except KeyError:
                return None

        for enemy, animation in ENEMY_PREVIEWS.items():
            pose = read(animation)
            if pose is not None:
                enemies[enemy] = pose
        for player, prefix in RANGER_SLOTS.items():
            color = PurePosixPath(prefix).name
            players[player] = read(f"{prefix}/{color}_idle")
            teens[player] = read(f"{prefix}/teen_{color}_idle") or players[player]
    return enemies, players, teens

