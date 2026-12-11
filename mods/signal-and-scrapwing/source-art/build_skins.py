"""Fit the two original pose sheets to the game's existing animation frames."""

from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import sys
import zipfile

from PIL import Image

ART = Path(__file__).resolve().parent
WORKSPACE = ART.parents[2]
sys.path.insert(0, str(WORKSPACE))

import modding
from character_creation import fit_pose, motion_pose
from sprite_assets import BRAWLER_PACK, SpritePack, read_brawler, write_sprite_pack


RANGER = "rangers/red/"
ENEMY = "putties/tenga/"
POSES = ("idle", "stride_a", "stride_b", "jab", "wide", "air", "guard", "hurt", "down")


def read_poses(path):
    with Image.open(path) as source:
        sheet = source.convert("RGBA")
    poses = {}
    for index, name in enumerate(POSES):
        column, row = index % 3, index // 3
        cell = sheet.crop((column * sheet.width // 3, row * sheet.height // 3,
                           (column + 1) * sheet.width // 3, (row + 1) * sheet.height // 3))
        # Convert the source's soft alpha to a crisp arcade-sprite mask.
        coverage = cell.getchannel("A").point(lambda opacity: 255 if opacity >= 192 else 0)
        bounds = coverage.getbbox()
        if bounds is None:
            raise ValueError(f"Missing {name} pose in {path.name}.")
        cell.putalpha(coverage)
        poses[name] = cell.crop(bounds)
    return poses


def build_skins():
    pack = read_brawler(modding.SOURCE)
    art = {RANGER: read_poses(ART / "signal-ranger-poses.png"),
           ENEMY: read_poses(ART / "scrapwing-poses.png")}
    sprites = defaultdict(set)
    with zipfile.ZipFile(modding.SOURCE) as archive:
        for entry in archive.namelist():
            if not entry.startswith(("anims/rangers/red/", "anims/enemies/tenga/")) or not entry.endswith(".json"):
                continue
            for frame in json.loads(archive.read(entry)).get("sprites", []):
                name = frame.get("sprite", "")
                if not name.startswith((RANGER, ENEMY)):
                    continue
                prefix = RANGER if name.startswith(RANGER) else ENEMY
                frame_name = name.removeprefix(prefix)
                if frame_name.startswith(("teen_", "warp_", "combofx_", "divekick_", "fan_projectile_")):
                    continue
                if pack.get(name) is not None:
                    sprites[prefix].add(name)

    replacements = {}
    for prefix, names in sprites.items():
        for name in sorted(names):
            sprite = pack.get(name)
            key = motion_pose(name.removeprefix(prefix), prefix == RANGER)
            replacements[sprite] = fit_pose(art[prefix][key], sprite)
    result = pack.replace_frames(replacements)
    restored = SpritePack(result)
    for sprite, expected in replacements.items():
        if restored.crop(sprite).tobytes() != expected.tobytes():
            raise ValueError("A packed animation frame did not match its source.")
    destination = ART.parent / "files" / BRAWLER_PACK
    previous = destination.read_bytes() if destination.is_file() else None
    write_sprite_pack(destination, result, previous)
    for prefix in (RANGER, ENEMY):
        print(f"{prefix} {len(sprites[prefix])} animation frames")


if __name__ == "__main__":
    build_skins()

