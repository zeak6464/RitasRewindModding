"""Rebuild the native demo's portrait-strip chooser from its sprite banks."""

import json
from pathlib import Path
import zipfile

from PIL import Image, ImageDraw, ImageFont

from character_slots import EXTRA_RANGERS, installed_slots
from modding import SOURCE, mod_files
from sprite_assets import SpritePack


WIDTH = 472
HEIGHT = 254
STOCK_ART = (2, 3, 1, 5, 4, 6)
NAMES = ("Pink", "Blue", "Red", "Yellow", "Black", "Green")
STOCK_ACCENTS = ("#ff80bb", "#78b8ff", "#ff747b", "#f6ce64", "#cbd8ee", "#79e7a0")
CUSTOM_ACCENTS = ("#75e6de", "#c1a2ff", "#ffad75", "#9fe795", "#bdd4fd", "#eda3c4", "#efe48e", "#9adeff")
HELMETS = ((23, 13), (46, 12), (55, 15), (33, 12), (32, 13), (48, 13), (57, 24))
FONT_DIR = Path("C:/Windows/Fonts")


def rendered_panel(portraits, order, selected, names):
    normal = ImageFont.truetype(FONT_DIR / "segoeuib.ttf", 14)
    title = names[selected]
    display = ImageFont.truetype(FONT_DIR / "segoeuib.ttf", 37)
    while display.getlength(title) > 197 and display.size > 10:
        display = ImageFont.truetype(FONT_DIR / "segoeuib.ttf", display.size - 1)
    while display.getlength(title) > 197:
        title = title[:-2] + "\u2026"
    subtitle = ImageFont.truetype(FONT_DIR / "consolab.ttf", 14)
    small = ImageFont.truetype(FONT_DIR / "consolab.ttf", 9)
    accents = STOCK_ACCENTS + CUSTOM_ACCENTS
    accent = accents[selected]

    panel = Image.new("RGBA", (WIDTH, HEIGHT), "#131b2b")
    d = ImageDraw.Draw(panel)
    d.polygon(((0, 0), (284, 0), (220, 194), (0, 194)), fill="#1b2940")
    d.polygon(((0, 0), (233, 0), (161, 194), (0, 194)), fill="#1c2e46")
    for y in range(37, 194, 11):
        d.line((2, y, 248 - y // 4, y), fill="#243b55")
    for x in range(14, 240, 12):
        d.line((x, 36, x - 36, 194), fill="#22364f")
    d.ellipse((55, 41, 226, 183), outline="#344c64", width=1)
    d.ellipse((72, 54, 210, 168), outline="#426478", width=1)
    d.arc((50, 36, 231, 188), 203, 255, fill=accent, width=2)
    d.arc((50, 36, 231, 188), 22, 47, fill=accent, width=2)
    d.ellipse((85, 175, 206, 189), fill="#111b2a", outline="#334b66")

    portrait = portraits[selected].crop(portraits[selected].getbbox())
    scale = min(154 / portrait.width, 150 / portrait.height)
    size = (round(portrait.width * scale), round(portrait.height * scale))
    portrait = portrait.resize(size, Image.Resampling.NEAREST)
    panel.alpha_composite(portrait, (145 - size[0] // 2, 185 - size[1]))

    d.rectangle((0, 0, WIDTH - 1, 31), fill="#141e2d")
    d.line((0, 31, WIDTH, 31), fill="#415a70")
    d.text((14, 5), "Choose Your Ranger", font=normal, fill="#f6f7fb")
    d.rounded_rectangle((428, 6, 456, 23), radius=3, outline=accent)
    d.text((442, 7), "1P", font=small, fill=accent, anchor="ma")

    d.line((260, 52, 455, 52), fill="#3d566d")
    d.rectangle((260, 52, 294, 53), fill=accent)
    d.text((258, 64), title, font=display, fill="#f6f7fb")
    d.text((261, 112), "RANGER", font=subtitle, fill=accent)
    d.line((260, 140, 455, 140), fill="#364961")
    d.text((260, 151), "LEFT / RIGHT   MOVE", font=small, fill="#c6d8e8")
    d.text((260, 167), "CONFIRM   SELECT", font=small, fill="#c6d8e8")

    d.rectangle((0, 196, WIDTH - 1, HEIGHT - 1), fill="#0e1623")
    d.line((0, 196, WIDTH, 196), fill="#415a70")
    width, gap = 46, 8
    start = max(0, min(order.index(selected) - 3, len(order) - 7))
    strip = order[start:start + 7]
    left = (WIDTH - len(strip) * width - (len(strip) - 1) * gap) // 2
    if start:
        d.polygon(((26, 225), (32, 220), (32, 230)), fill="#a2b8ce")
    if start + len(strip) < len(order):
        d.polygon(((446, 225), (440, 220), (440, 230)), fill="#a2b8ce")
    for position, slot in enumerate(strip):
        x = left + position * (width + gap)
        focused = slot == selected
        color = accents[slot]
        d.rounded_rectangle((x, 201, x + width - 1, 249), radius=4,
                            fill="#24364c" if focused else "#1b273b",
                            outline=color if focused else "#3d536c",
                            width=2 if focused else 1)
        if slot >= len(NAMES):
            left_edge, top_edge, right_edge, bottom_edge = portraits[slot].getbbox()
            center_x = (left_edge + right_edge) // 2
            center_y = top_edge + (bottom_edge - top_edge) // 6
        else:
            center_x, center_y = HELMETS[slot]
        head = portraits[slot].crop((center_x - 15, center_y - 13,
                                     center_x + 15, center_y + 18))
        panel.alpha_composite(head, (x + (width - head.width) // 2, 204))
        d.rectangle((x + 2, 234, x + width - 3, 247), fill="#121b29")
        caption = names[slot].upper()
        while small.getlength(caption) > width - 6:
            caption = caption[:-2] + "\u2026"
        d.text((x + width // 2, 234), caption, font=small, anchor="ma",
               fill=color if focused else "#d4deec")

    d.rectangle((0, 0, WIDTH - 1, HEIGHT - 1), outline="#60768d")
    return panel


def lineup_frames(stock, custom_portraits):
    portraits = [stock.crop(stock.get(f"select/ranger_{number}")) for number in STOCK_ART]
    names = list(NAMES)
    for name, art in custom_portraits:
        portraits.append(art)
        names.append(name[:-7].strip() if name.casefold().endswith(" ranger") else name)
    order = (0, 1, 2, 5, 3, 4, *range(len(NAMES), len(names)))
    return [(f"select/lineup_1_{slot}", rendered_panel(portraits, order, slot, names), (WIDTH, HEIGHT, 0, 0))
            for slot in range(len(names))]


def rebuild():
    folder = mod_files("native-ranger-demo")
    target = folder / "sprites" / "megazord.sprite"
    current = SpritePack(target.read_bytes())
    labels = folder.parent / "character-labels.json"
    names = json.loads(labels.read_bytes()) if labels.is_file() else {}
    slots = installed_slots(folder, EXTRA_RANGERS)
    custom = [(names.get(slot.name, "Signal" if slot.number == 1 else slot.name),
               current.crop(current.get(slot.portrait))) for slot in slots]
    with zipfile.ZipFile(SOURCE) as archive:
        stock = SpritePack(archive.read("sprites/megazord.sprite"))
    target.write_bytes(current.upsert_frames(lineup_frames(stock, custom)))


if __name__ == "__main__":
    rebuild()
