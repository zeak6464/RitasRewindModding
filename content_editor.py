from __future__ import annotations

import argparse

import copy
import json
import math
import os
import struct
from pathlib import Path, PurePosixPath
import subprocess
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import zipfile

from PIL import Image, ImageEnhance, ImageTk

import asset_editor
import character_creation
import character_skins
from character_slots import (
    EXTRA_BOSSES, EXTRA_ENEMIES, EXTRA_RANGERS, EXTRA_SLOTS, RANGER_DONORS, installed_slots,
)
import modding
from mod_manager import ModManager
import sprite_assets

BG = "#101620"
PANEL = "#1a2432"
LINE = "#33465c"
TEXT = "#edf2f9"
MUTED = "#a2b3c7"
ACCENT = "#6edbd3"
HIGHLIGHT = "#f0be75"
DEFAULT_LEVEL = "levels/level_rooftops.json"
DEFAULT_MOD = "rooftop-remix"
DATA_ERRORS = (OSError, ValueError, KeyError, TypeError, struct.error, StopIteration, zipfile.BadZipFile)


def level_catalog() -> tuple[dict[str, bytes], list[str]]:
    levels = {}
    types = set()
    with zipfile.ZipFile(modding.SOURCE) as archive:
        for entry in archive.namelist():
            if not entry.startswith("levels/") or not entry.endswith(".json"):
                continue
            raw = archive.read(entry)
            try:
                data = parse_level(raw)
            except ValueError:
                continue
            levels[entry] = raw
            for wave in data["waves"]:
                for phase in wave["phases"]:
                    types.update(enemy["enemy_type"] for enemy in phase["enemies"]
                                 if isinstance(enemy.get("enemy_type"), str))
    return levels, sorted(types)


def parse_level(raw: bytes) -> dict:
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("waves"), list):
        raise ValueError("This level does not define editable enemy waves.")
    for wave in data["waves"]:
        if not isinstance(wave, dict) or not isinstance(wave.get("phases"), list):
            raise ValueError("A wave is missing its phases.")
        for phase in wave["phases"]:
            if not isinstance(phase, dict) or not isinstance(phase.get("enemies"), list):
                raise ValueError("A phase is missing its enemies.")
            if any(not isinstance(enemy, dict) for enemy in phase["enemies"]):
                raise ValueError("An enemy entry must be an object.")
    return data


def save_level(path: Path, data: dict, previous: bytes | None) -> bytes:
    current = path.read_bytes() if path.is_file() else None
    if current != previous:
        raise ValueError("This file changed on disk. Reload it before saving.")
    raw = (json.dumps(data, ensure_ascii=False, indent="\t", allow_nan=False) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".level-", delete=False) as output:
        temporary = Path(output.name)
        output.write(raw)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return raw


def mod_name(value: str) -> str:
    name = value.strip()
    if not name or not name.isascii() or any(not (c.isalnum() or c in "_-") for c in name):
        raise ValueError("Use letters, numbers, hyphens, or underscores for a new mod name.")
    if os.path.isreserved(name):
        raise ValueError("Choose a name that Windows can use as a folder.")
    return name


def number(value: str, label: str) -> float:
    try:
        result = float(value)
    except ValueError:
        raise ValueError(f"{label} must be a number.") from None
    if not math.isfinite(result):
        raise ValueError(f"{label} must be a finite number.")
    return result


CORNERS = ("p1", "p2", "p3", "p4")


def parse_stage_id(iid):
    parts = iid.split("/")
    if len(parts) == 3 and parts[0] == "prop" and parts[2].isdigit():
        return ("prop", parts[1], int(parts[2]))
    if len(parts) == 2 and parts[0] == "group":
        return ("group", parts[1])
    if len(parts) == 2 and parts[0] == "point" and parts[1].isdigit():
        return ("point", int(parts[1]))
    if len(parts) == 2 and parts[0] == "hole" and parts[1].isdigit():
        return ("hole", int(parts[1]))
    if len(parts) == 3 and parts[0] == "hole" and parts[1].isdigit() and parts[2] in CORNERS:
        return ("hole", int(parts[1]), parts[2])
    return None


def prop_footprint(prop, info):
    surface = info.get("surface") if isinstance(info, dict) else None
    position = prop.get("position") if isinstance(prop, dict) else None
    if not isinstance(surface, dict) or not isinstance(position, dict):
        return []
    origin_x = float(position.get("x", 0) or 0)
    origin_z = float(position.get("z", 0) or 0)
    sign = -1 if prop.get("hflip") else 1
    points = []
    for key in CORNERS:
        corner = surface.get(key)
        if not isinstance(corner, dict):
            return []
        points.append((origin_x + sign * float(corner.get("x", 0) or 0),
                       origin_z + float(corner.get("y", 0) or 0)))
    return points


def shape_center(record):
    points = [record.get(key) for key in CORNERS]
    if not all(isinstance(point, dict) and "x" in point and "y" in point for point in points):
        return None
    return (sum(float(point["x"]) for point in points) / 4,
            sum(float(point["y"]) for point in points) / 4)


class LevelEditor:
    def __init__(self, root: tk.Tk, initial_mod=None):
        self.root = root
        self.stock, self.enemy_types = level_catalog()
        self.native_enemy = False
        self.native_boss = False
        self.mod = initial_mod or DEFAULT_MOD
        self.level = DEFAULT_LEVEL if DEFAULT_LEVEL in self.stock else next(iter(self.stock))
        if initial_mod:
            stages = modding.custom_stages(modding.mod_files(initial_mod))
            if stages:
                self.level = stages[0][2]
        self.data: dict = {}
        self.disk: bytes | None = None
        self.history: list[tuple[dict, tuple[int, ...]]] = []
        self.dirty = False
        self.form_dirty = False
        self.selection: tuple[int, ...] = ()
        self.placed = ()
        self.edit_mode = tk.StringVar(value="Enemies")
        self.active_edit = "Enemies"
        self.list_title = tk.StringVar(value="Waves and phases")
        self.prop_catalog = None
        self.prop_poses = {}
        self.job = None
        self.placement = False
        self.markers = []
        self.map_to_world = None
        self.stage_pack = sprite_assets.read_brawler(modding.SOURCE)
        self.character_pack = self.stage_pack
        self.character_pack_key = None
        self.stock_enemy_poses, self.player_poses, self.teen_poses = character_skins.preview_poses(
            modding.SOURCE, self.stage_pack)
        self.preview_key = self.preview_image = None
        self.sprite_images = {}
        self.sprite_hits = []
        self.preview_mode = tk.StringVar(value="Wave view")
        self.stage_left = None
        self.stage_scroll_range = None
        self.stage_focus = None
        self.show_sprites = tk.BooleanVar(value=True)
        self.character_index = None
        self.character_labels = {}
        self.query = tk.StringVar()
        self.facing = None
        self.drag = None
        self.drag_moved = False
        self.suspend_form = False
        self.filling = False
        self.mod_var = tk.StringVar(value=self.mod)
        self.level_var = tk.StringVar(value=self.level)
        self.status = tk.StringVar()
        self.source_label = tk.StringVar()
        self.detail = tk.StringVar()
        self.map_label = tk.StringVar()
        self.fields: dict[str, tk.StringVar] = {}
        self.root.title("Rita’s Rewind Content Editor")
        self.root.geometry("1180x760")
        self.root.minsize(1020, 650)
        self.root.configure(bg=BG)
        self.styles()
        self.layout()
        self.load(self.mod, self.level)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<Control-s>", lambda _: self.save())
        self.root.bind("<Control-z>", lambda _: self.undo())
        self.root.bind("<Control-f>", lambda _: self.find_entry.focus_set())
        for key in ("Left", "Right", "Up", "Down"):
            self.root.bind(f"<{key}>", self.nudge)
            self.root.bind(f"<Shift-{key}>", self.nudge)

    def styles(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", foreground=MUTED)
        style.configure("Title.TLabel", foreground=TEXT, font=("Segoe UI", 22, "bold"))
        style.configure("Section.TLabel", foreground=ACCENT, font=("Segoe UI", 11, "bold"))
        style.configure("TButton", padding=(11, 6), background=PANEL, bordercolor=LINE)
        style.map("TButton", background=[("active", LINE)], foreground=[("disabled", MUTED)])
        style.configure("TRadiobutton", background=BG, foreground=TEXT)
        style.map("TRadiobutton", background=[("active", BG)], foreground=[("disabled", MUTED)])
        style.configure("Accent.TButton", background=ACCENT, foreground=BG)
        style.map("Accent.TButton", background=[("active", "#9de9e3")])
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL, rowheight=27,
                        bordercolor=LINE, foreground=TEXT)
        style.map("Treeview", background=[("selected", "#31616b")], foreground=[("selected", TEXT)])
        style.configure("Treeview.Heading", background=BG, foreground=MUTED, padding=(5, 6))
        for widget in ("TEntry", "TCombobox"):
            style.configure(widget, fieldbackground=PANEL, foreground=TEXT, insertcolor=TEXT,
                            background=PANEL, arrowcolor=ACCENT, bordercolor=LINE, padding=4)
            style.map(widget, fieldbackground=[("readonly", PANEL), ("disabled", BG)],
                      foreground=[("disabled", MUTED)])
        self.root.option_add("*TCombobox*Listbox.background", PANEL)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", "#31616b")

    def layout(self):
        page = ttk.Frame(self.root, padding=(20, 15))
        page.pack(fill="both", expand=True)
        header = ttk.Frame(page)
        header.pack(fill="x", pady=(0, 14))
        ttk.Label(header, text="Rita’s Rewind Content Editor", style="Title.TLabel").pack(side="left")
        self.action_buttons = []
        for text, callback, style in (
            ("Build & Play", lambda: self.run("play"), "Accent.TButton"),
            ("Build", lambda: self.run("build"), "TButton"),
            ("Save", self.save, "TButton"),
            ("Characters", self.open_characters, "TButton"),
            ("Mods", self.open_mod_manager, "TButton"),
            ("Game assets", self.open_assets, "TButton"),
        ):
            button = ttk.Button(header, text=text, command=callback, style=style)
            button.pack(side="right", padx=(7, 0))
            self.action_buttons.append(button)
        toolbar = ttk.Frame(page)
        toolbar.pack(fill="x", pady=(0, 13))
        ttk.Label(toolbar, text="Mod").pack(side="left", padx=(0, 6))
        self.mod_box = ttk.Combobox(toolbar, textvariable=self.mod_var, state="readonly",
                                    width=19, values=self.mods())
        self.mod_box.pack(side="left", padx=(0, 7))
        self.mod_box.bind("<<ComboboxSelected>>", lambda _: self.switch())
        ttk.Button(toolbar, text="New mod", command=self.new_mod).pack(side="left", padx=(0, 19))
        ttk.Label(toolbar, text="Level").pack(side="left", padx=(0, 6))
        self.level_box = ttk.Combobox(toolbar, textvariable=self.level_var, state="readonly",
                                      width=34, values=self.levels_for(self.mod))
        self.level_box.pack(side="left")
        self.level_box.bind("<<ComboboxSelected>>", lambda _: self.switch())
        ttk.Button(toolbar, text="Level JSON", command=self.open_level_json).pack(side="left", padx=(7, 0))
        ttk.Button(toolbar, text="Cutscene", command=self.open_cutscene).pack(side="left", padx=(7, 0))
        ttk.Label(toolbar, textvariable=self.source_label, style="Muted.TLabel").pack(side="right")

        body = ttk.Panedwindow(page, orient="horizontal")
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body, padding=(0, 0, 10, 0))
        right = ttk.Frame(body, padding=(10, 0, 0, 0))
        body.add(left, weight=2)
        body.add(right, weight=3)

        heading = ttk.Frame(left)
        heading.pack(fill="x", pady=(0, 7))
        ttk.Label(heading, textvariable=self.list_title, style="Section.TLabel").pack(side="left")
        self.find_entry = ttk.Entry(heading, width=18, textvariable=self.query)
        self.find_entry.pack(side="right")
        ttk.Label(heading, text="Find", style="Muted.TLabel").pack(side="right", padx=(0, 6))
        self.query.trace_add("write", lambda *_: self.fill_tree(self.selection))
        tree_area = ttk.Frame(left)
        tree_area.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(tree_area, columns=("location",), selectmode="browse")
        self.tree.heading("#0", text="Encounter")
        self.tree.heading("location", text="Position")
        self.tree.column("#0", width=190, minwidth=145)
        self.tree.column("location", width=100, minwidth=75, stretch=False)
        scroll = ttk.Scrollbar(tree_area, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.choose_node)
        edit = ttk.Frame(left)
        edit.pack(fill="x", pady=(8, 0))
        self.edit_buttons = []
        for column in range(3):
            edit.columnconfigure(column, weight=1)
        for _ in range(8):
            button = ttk.Button(edit)
            self.edit_buttons.append(button)
        self.apply_actions()

        map_header = ttk.Frame(right)
        map_header.pack(fill="x", pady=(0, 7))
        ttk.Label(map_header, text="Stage preview", style="Section.TLabel").pack(side="left")
        ttk.Label(map_header, text="Edit").pack(side="left", padx=(14, 6))
        self.mode_box = ttk.Combobox(map_header, width=12, state="readonly", textvariable=self.edit_mode,
                                     values=("Enemies", "Props", "Collision"))
        self.mode_box.pack(side="left")
        self.mode_box.bind("<<ComboboxSelected>>", lambda _: self.change_edit_mode())
        preview_menu = ttk.Combobox(map_header, width=16, state="readonly", textvariable=self.preview_mode,
                                    values=("Wave view", "Whole stage", "Coordinates only"))
        preview_menu.pack(side="right")
        preview_menu.bind("<<ComboboxSelected>>", lambda _: self.draw_map())
        ttk.Checkbutton(map_header, text="Sprites", variable=self.show_sprites,
                        command=self.draw_map).pack(side="right", padx=(0, 12))
        map_area = ttk.Frame(right)
        map_area.pack(fill="both", expand=True)
        map_area.columnconfigure(0, weight=1)
        map_area.rowconfigure(0, weight=1)
        self.map = tk.Canvas(map_area, bg=PANEL, height=230, highlightthickness=1, highlightbackground=LINE)
        self.map.grid(row=0, column=0, sticky="nsew")
        self.stage_scrollbar = ttk.Scrollbar(map_area, orient="horizontal", command=self.scroll_stage)
        self.stage_scrollbar.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.stage_scrollbar.grid_remove()
        self.map.bind("<Configure>", lambda _: self.draw_map())
        self.map.bind("<ButtonPress-1>", self.map_press)
        self.map.bind("<B1-Motion>", self.map_drag)
        self.map.bind("<ButtonRelease-1>", self.map_release)
        self.map.bind("<MouseWheel>", self.stage_wheel)
        self.map.bind("<Shift-MouseWheel>", self.stage_wheel)
        ttk.Label(right, textvariable=self.map_label, style="Muted.TLabel").pack(anchor="w", pady=(5, 11))
        self.inspector = ttk.Frame(right)
        self.inspector.pack(fill="x")
        ttk.Label(right, textvariable=self.detail, style="Muted.TLabel").pack(anchor="w", pady=(7, 0))
        ttk.Separator(page).pack(fill="x", pady=(10, 6))
        ttk.Label(page, textvariable=self.status, style="Muted.TLabel").pack(anchor="w")

    def mods(self):
        names = {path.name for path in modding.MODS.glob("*") if path.is_dir()}
        return sorted(names | {DEFAULT_MOD, self.mod}, key=str.casefold)

    def path(self, mod=None, level=None):
        return modding.mod_files(mod or self.mod).joinpath(*PurePosixPath(level or self.level).parts)

    def levels_for(self, mod):
        directory = modding.mod_files(mod)
        levels = set(self.stock)
        for file in (directory / "levels").rglob("*.json"):
            name = file.relative_to(directory).as_posix()
            if name not in self.stock:
                try:
                    parse_level(file.read_bytes())
                except DATA_ERRORS:
                    continue
                levels.add(name)
        return sorted(levels)

    def load(self, mod, level):
        path = self.path(mod, level)
        source = path.read_bytes() if path.is_file() else None
        data = parse_level(source if source is not None else self.stock[level])
        labels_path = modding.mod_files(mod).parent / "character-labels.json"
        labels = json.loads(labels_path.read_bytes()) if labels_path.is_file() else {}
        if not isinstance(labels, dict) or not all(isinstance(label, str) for label in labels.values()):
            raise ValueError("character-labels.json must map gameplay names to display names.")
        self.load_character_pack(mod)
        self.character_labels = labels
        self.native_enemy = modding.native_enemy_enabled(mod)
        self.native_boss = modding.native_boss_enabled(mod)
        self.mod, self.level, self.disk, self.data = mod, level, source, data
        self.preview_key = None
        self.sprite_images.clear()
        self.stage_left = self.stage_focus = None
        self.mod_var.set(mod)
        self.level_box.configure(values=self.levels_for(mod))
        self.level_var.set(level)
        self.history.clear()
        self.dirty = self.form_dirty = False
        self.placed = ()
        selection = (0,) if self.waves else ()
        if mod == DEFAULT_MOD and level == DEFAULT_LEVEL and self.waves:
            if len(self.waves[0]["phases"]) >= 3:
                selection = (0, 2)
        self.selection = selection
        self.show_current()
        self.status.set(f"{len(self.waves)} waves • {path.name}")

    def load_character_pack(self, mod):
        path = modding.mod_files(mod) / sprite_assets.BRAWLER_PACK
        if path.is_file():
            stat = path.stat()
            signature = (path, stat.st_mtime_ns, stat.st_size)
            if signature != self.character_pack_key:
                self.character_pack = sprite_assets.SpritePack(path.read_bytes())
                self.character_pack_key = signature
        else:
            self.character_pack = self.stage_pack
            self.character_pack_key = None
        self.enemy_poses = self.stock_enemy_poses.copy()
        folder = modding.mod_files(mod)
        for slot in installed_slots(folder, EXTRA_ENEMIES + EXTRA_BOSSES):
            pose = character_skins.read_preview_pose((folder / slot.idle).read_bytes(), self.character_pack)
            if pose:
                self.enemy_poses[slot.name] = pose

    def custom_enemy_names(self):
        folder = modding.mod_files(self.mod)
        names = []
        if self.native_enemy:
            names.extend(slot.name for slot in installed_slots(folder, EXTRA_ENEMIES))
            if not names:
                names.append(modding.NATIVE_ENEMY_NAME)
        if self.native_boss:
            names.extend(slot.name for slot in installed_slots(folder, EXTRA_BOSSES))
        return tuple(names)

    @property
    def waves(self):
        return self.data.get("waves", [])

    def switch(self, mod=None):
        try:
            if self.can_leave():
                target = mod or self.mod_var.get()
                level = self.level_var.get()
                if level not in self.levels_for(target):
                    level = DEFAULT_LEVEL
                self.load(target, level)
        except DATA_ERRORS as error:
            self.show_error(error)
        self.mod_var.set(self.mod)
        self.level_var.set(self.level)

    def new_mod(self):
        answer = simpledialog.askstring("New mod", "Mod folder name", parent=self.root)
        if answer is None:
            return
        try:
            name = mod_name(answer)
            if name.casefold() in {existing.casefold() for existing in self.mods()}:
                raise ValueError("A mod already uses that name.")
            if self.can_leave():
                modding.mod_files(name).mkdir(parents=True)
                self.load(name, self.level if self.level in self.stock else DEFAULT_LEVEL)
                self.mod_box.configure(values=self.mods())
        except DATA_ERRORS as error:
            self.show_error(error)

    def can_leave(self):
        if not (self.dirty or self.form_dirty):
            return True
        answer = messagebox.askyesnocancel("Unsaved changes", "Save this level before leaving it?",
                                            parent=self.root)
        return answer is False or (answer is True and self.save())

    def close(self):
        if self.job:
            self.status.set("Let the current build finish before closing the editor.")
        elif self.can_leave():
            self.root.destroy()

    def update_source(self):
        text = "Mod copy" if self.disk is not None else "Stock source"
        self.source_label.set(f"{text} • Unsaved changes" if self.dirty or self.form_dirty else text)

    @staticmethod
    def node(path):
        return "/".join(map(str, path))

    def matches_query(self, query, *parts):
        if not query:
            return True
        return query in " ".join(str(part) for part in parts).casefold()

    def refresh(self, selection):
        self.fill_tree(selection)
        self.select(selection)
        self.update_source()

    def fill_tree(self, selection=None):
        self.filling = True
        try:
            if self.active_edit == "Props":
                self._fill_prop_tree()
            elif self.active_edit == "Collision":
                self._fill_collision_tree()
            else:
                self._fill_tree(self.selection if selection is None else selection)
        finally:
            self.filling = False

    def _fill_tree(self, selection):
        query = self.query.get().strip().casefold()
        expanded = {item for item in self.tree.get_children() if self.tree.item(item, "open")}
        for item in tuple(expanded):
            expanded.update(child for child in self.tree.get_children(item)
                            if self.tree.item(child, "open"))
        self.tree.delete(*self.tree.get_children())
        for wi, wave in enumerate(self.waves):
            trigger = wave.get("trigger", {})
            wave_match = self.matches_query(query, f"wave {wi + 1}", trigger.get("x", ""))
            visible_phases = []
            for pi, phase in enumerate(wave["phases"]):
                phase_match = wave_match or self.matches_query(
                    query, f"phase {pi + 1}", phase.get("script") or "")
                visible_enemies = []
                for ei, enemy in enumerate(phase["enemies"]):
                    kind = enemy.get("enemy_type") or ""
                    label = self.character_labels.get(kind, kind) or "Inherit previous type"
                    if phase_match or self.matches_query(query, label, kind, enemy.get("x", ""), enemy.get("z", "")):
                        visible_enemies.append((ei, enemy, label))
                if phase_match or visible_enemies:
                    visible_phases.append((pi, phase, visible_enemies))
            if not (wave_match or visible_phases):
                continue
            wave_id = self.node((wi,))
            self.tree.insert("", "end", iid=wave_id,
                             text=f"Wave {wi + 1}", values=(f"X {trigger.get('x', '—')}",),
                             open=wave_id in expanded or selection[:1] == (wi,))
            for pi, phase, visible_enemies in visible_phases:
                phase_id = self.node((wi, pi))
                suffix = " • Script" if phase.get("script") else ""
                self.tree.insert(wave_id, "end", iid=phase_id, text=f"Phase {pi + 1}{suffix}",
                                 values=(f"{len(phase['enemies'])} enemies",),
                                 open=phase_id in expanded or selection[:2] == (wi, pi))
                for ei, enemy, label in visible_enemies:
                    self.tree.insert(phase_id, "end", iid=self.node((wi, pi, ei)), text=label,
                                     values=(f"{enemy.get('x', '—')}, {enemy.get('z', '—')}",))
        if query and not self.tree.get_children():
            self.tree.insert("", "end", iid="none", text="No matches")
        item = self.node(selection) if selection else ""
        if item and self.tree.exists(item):
            self.tree.selection_set(item)
            self.tree.see(item)

    def open_nodes(self):
        expanded = {item for item in self.tree.get_children() if self.tree.item(item, "open")}
        for item in tuple(expanded):
            expanded.update(child for child in self.tree.get_children(item)
                            if self.tree.item(child, "open"))
        return expanded

    def reveal(self, iid):
        if iid and self.tree.exists(iid):
            self.tree.selection_set(iid)
            self.tree.see(iid)

    def _fill_prop_tree(self):
        query = self.query.get().strip().casefold()
        expanded = self.open_nodes()
        self.tree.delete(*self.tree.get_children())
        selected = self.placed[1] if self.placed[:1] in {("prop",), ("group",)} else None
        for name in sorted(self.prop_buckets(), key=str.casefold):
            bucket = self.prop_buckets()[name]
            if not isinstance(bucket, list):
                continue
            rows = []
            for index, prop in enumerate(bucket):
                if not isinstance(prop, dict):
                    continue
                position = prop.get("position") if isinstance(prop.get("position"), dict) else {}
                label = f"{name} {index + 1}"
                spot = f"{position.get('x', '—')}, {position.get('z', '—')}"
                if self.matches_query(query, name, label, spot):
                    rows.append((index, label, spot))
            if not rows and not self.matches_query(query, name):
                continue
            group_id = f"group/{name}"
            self.tree.insert("", "end", iid=group_id, text=name, values=(f"{len(bucket)} placed",),
                             open=group_id in expanded or name == selected)
            for index, label, spot in rows:
                self.tree.insert(group_id, "end", iid=f"prop/{name}/{index}", text=label, values=(spot,))
        if query and not self.tree.get_children():
            self.tree.insert("", "end", iid="none", text="No matches")
        self.reveal(self.stage_iid(self.placed))

    def _fill_collision_tree(self):
        query = self.query.get().strip().casefold()
        expanded = self.open_nodes()
        self.tree.delete(*self.tree.get_children())
        points = [(index, point) for index, point in enumerate(self.collision_points()) if isinstance(point, dict)]
        visible_points = [(index, point) for index, point in points
                          if self.matches_query(query, f"point {index + 1}", point.get("x", ""), point.get("y", ""))]
        if visible_points or not query:
            self.tree.insert("", "end", iid="edge", text="Walkable edge", values=(f"{len(points)} points",),
                             open="edge" in expanded or self.placed[:1] == ("point",))
            for index, point in visible_points:
                self.tree.insert("edge", "end", iid=f"point/{index}", text=f"Point {index + 1}",
                                 values=(f"{point.get('x', '—')}, {point.get('y', '—')}",))
        holes = [(index, hole) for index, hole in enumerate(self.hole_list()) if isinstance(hole, dict)]
        visible_holes = []
        for index, hole in holes:
            corners = []
            for key in CORNERS:
                corner = hole.get(key)
                if not isinstance(corner, dict):
                    continue
                label = f"hole {index + 1} {key}"
                if self.matches_query(query, label, corner.get("x", ""), corner.get("y", "")):
                    corners.append((key, corner))
            if corners or not query:
                visible_holes.append((index, corners if query else [
                    (key, hole[key]) for key in CORNERS if isinstance(hole.get(key), dict)]))
        if visible_holes or not query:
            self.tree.insert("", "end", iid="holes", text="Holes", values=(f"{len(holes)} holes",),
                             open="holes" in expanded or self.placed[:1] == ("hole",))
            for index, corners in visible_holes:
                hole_id = f"hole/{index}"
                self.tree.insert("holes", "end", iid=hole_id, text=f"Hole {index + 1}",
                                 open=hole_id in expanded or self.placed[:2] == ("hole", index))
                for key, corner in corners:
                    self.tree.insert(hole_id, "end", iid=f"hole/{index}/{key}", text=key.upper(),
                                     values=(f"{corner.get('x', '—')}, {corner.get('y', '—')}",))
        if query and not self.tree.get_children():
            self.tree.insert("", "end", iid="none", text="No matches")
        self.reveal(self.stage_iid(self.placed))

    def select(self, path):
        self.selection = path
        item = self.node(path) if path else ""
        if item and self.tree.exists(item):
            self.tree.selection_set(item)
            self.tree.see(item)
        elif self.tree.selection():
            self.tree.selection_remove(*self.tree.selection())
        self.populate()

    def choose_node(self, _=None):
        if self.filling:
            return
        items = self.tree.selection()
        if not items:
            return
        if self.active_edit != "Enemies":
            self.choose_placed(items[0])
            return
        if not items[0][:1].isdigit():
            return
        selection = tuple(map(int, items[0].split("/")))
        if selection == self.selection:
            return
        if not self.commit():
            if self.selection:
                self.tree.selection_set(self.node(self.selection))
            return
        self.select(selection)
        self.refresh(selection)

    def selected(self):
        path = self.selection
        if not path:
            return None
        wave = self.waves[path[0]]
        if len(path) == 1:
            return wave
        phase = wave["phases"][path[1]]
        return phase if len(path) == 2 else phase["enemies"][path[2]]

    def populate(self):
        if self.active_edit == "Props":
            self.populate_prop()
            return
        if self.active_edit == "Collision":
            self.populate_collision()
            return
        for child in self.inspector.winfo_children():
            child.destroy()
        self.fields.clear()
        self.facing = None
        self.form_dirty = False
        self.placement = False
        item = self.selected()
        depth = len(self.selection)
        section = {0: "Encounter details", 1: "Wave trigger", 2: "Phase details", 3: "Enemy details"}
        ttk.Label(self.inspector, text=section[depth], style="Section.TLabel").grid(
            row=0, column=0, columnspan=7, sticky="w", pady=(0, 6))
        if depth == 1:
            trigger = item.get("trigger", {})
            for index, axis in enumerate(("x", "y")):
                self.field(index * 2, axis.upper(), axis, trigger.get(axis, 0))
            self.detail.set("The trigger line is shown on the map.")
        elif depth == 2:
            script = item.get("script") or "None"
            self.detail.set(f"Script: {script}")
        elif depth == 3:
            current = item.get("enemy_type", "")
            types = set(self.enemy_types)
            types.update(self.custom_enemy_names())
            if current:
                types.add(current)
            self.enemy_choices = {self.enemy_display(slot): slot for slot in types}
            display = next((name for name, slot in self.enemy_choices.items() if slot == current), "")
            self.field(0, "Type", "enemy_type", display, self.enemy_choices)
            for index, axis in enumerate(("x", "y", "z")):
                self.field(2 + index * 2, axis.upper(), axis, item.get(axis, 0))
            self.facing = tk.BooleanVar(value=bool(item.get("hflip")))
            ttk.Checkbutton(self.inspector, text="Face left", variable=self.facing,
                            command=self.form_changed).grid(row=2, column=0, columnspan=2, sticky="w", pady=(7, 0))
            self.field(2, "Spawn", "spawn_method", item.get("spawn_method", ""), row=2)
            ttk.Button(self.inspector, text="Place on map", command=self.place).grid(
                row=2, column=4, columnspan=2, sticky="w", pady=(7, 0))
            self.detail.set("X is horizontal, Y is height, Z is ground depth. Drag the enemy or use the arrow keys.")
        else:
            self.detail.set("Select a wave, phase, or enemy.")
        if self.fields:
            ttk.Button(self.inspector, text="Apply", command=self.apply).grid(
                row=3 if depth == 3 else 2, column=6, columnspan=2, sticky="e", pady=(7, 0))
        self.form_dirty = False
        self.update_source()
        self.draw_map()

    def field(self, column, label, key, value, types=None, row=1):
        ttk.Label(self.inspector, text=label).grid(row=row, column=column, padx=(0, 4), sticky="w",
                                                   pady=(7, 0) if row > 1 else 0)
        variable = tk.StringVar(value="" if value == "" else value)
        self.fields[key] = variable
        if types:
            current = str(value)
            values = sorted(set(types) | ({current} if current else set()), key=str.casefold)
            widget = ttk.Combobox(self.inspector, width=20, values=["", *values],
                                  textvariable=variable, state="readonly")
        else:
            widget = ttk.Entry(self.inspector, width=7, textvariable=variable)
        widget.grid(row=row, column=column + 1, padx=(0, 6), sticky="ew", pady=(7, 0) if row > 1 else 0)
        if not types:
            widget.bind("<Return>", lambda _: self.apply())
        variable.trace_add("write", lambda *_: self.form_changed())

    def form_changed(self):
        if self.suspend_form:
            return
        self.form_dirty = True
        self.update_source()

    def remember(self):
        self.history.append((copy.deepcopy(self.data), self.selection, self.placed))
        self.history = self.history[-30:]
        self.dirty = True

    def commit(self):
        if not self.form_dirty:
            return True
        if self.active_edit == "Props":
            return self.commit_prop()
        if self.active_edit == "Collision":
            return self.commit_collision()
        item = self.selected()
        depth = len(self.selection)
        try:
            axes = ("x", "z", "y") if depth == 3 else ("x", "y")
            values = {axis: number(self.fields[axis].get(), axis.upper()) for axis in axes}
            spawn = None
            if depth == 3 and self.fields["spawn_method"].get().strip():
                spawn = number(self.fields["spawn_method"].get(), "Spawn")
        except ValueError as error:
            self.show_error(error)
            return False
        self.remember()
        if depth == 1:
            item.setdefault("trigger", {}).update(values)
        else:
            item.update(values)
            display = self.fields["enemy_type"].get()
            if display:
                item["enemy_type"] = self.enemy_choices.get(display, display)
            else:
                item.pop("enemy_type", None)
            if spawn is None:
                item.pop("spawn_method", None)
            else:
                item["spawn_method"] = spawn
            if self.facing is not None:
                if self.facing.get():
                    item["hflip"] = True
                else:
                    item.pop("hflip", None)
        self.form_dirty = False
        return True

    def apply(self):
        if self.commit():
            self.show_current()

    def add_wave(self):
        if not self.commit():
            return
        self.remember()
        prior = self.waves[-1].get("trigger", {}) if self.waves else {}
        trigger = {"x": float(prior.get("x", 140)) + 100, "y": prior.get("y", 135)}
        self.waves.append({"trigger": trigger, "phases": [{"enemies": []}]})
        wi = len(self.waves) - 1
        self.refresh((wi, 0))
        self.status.set("Wave added at the end. Set its trigger before playtesting.")

    def add_phase(self):
        if not self.selection:
            self.status.set("Select a wave first.")
            return
        if not self.commit():
            return
        wi = self.selection[0]
        self.remember()
        phases = self.waves[wi]["phases"]
        phases.append({"enemies": []})
        self.refresh((wi, len(phases) - 1))

    def phase_choices(self):
        return {f"Wave {wi + 1}, Phase {pi + 1}": (wi, pi)
                for wi, wave in enumerate(self.waves)
                for pi, _ in enumerate(wave["phases"])}

    def suggested_phase(self, choices):
        return next((label for label, path in choices.items() if path == self.selection[:2]),
                    next((label for label, path in choices.items() if path[:1] == self.selection[:1]),
                         next(iter(choices), "")))

    def open_enemy_picker(self):
        phases = self.phase_choices()
        if not phases:
            self.status.set("Add a wave and phase before placing an enemy.")
            return
        if not self.commit():
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("Add enemy to stage")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        content = ttk.Frame(dialog, padding=18)
        content.pack(fill="both", expand=True)
        ttk.Label(content, text="Add enemy to stage", style="Title.TLabel").pack(anchor="w")
        types = set(self.enemy_types)
        custom = self.custom_enemy_names()
        types.update(custom)
        choices = {self.enemy_display(slot): slot for slot in sorted(types)}
        preferred = custom[-1] if custom else "Putty (Patroller)"
        enemy = tk.StringVar(value=self.enemy_display(preferred))
        phase = tk.StringVar(value=self.suggested_phase(phases))
        for label, value, options in (("Enemy", enemy, choices), ("Wave and phase", phase, phases)):
            ttk.Label(content, text=label).pack(anchor="w", pady=(12, 2))
            ttk.Combobox(content, values=list(options), textvariable=value, state="readonly", width=36).pack(fill="x")

        def add():
            if self.add_enemy(enemy_type=choices[enemy.get()], phase=phases[phase.get()]):
                dialog.destroy()

        actions = ttk.Frame(content)
        actions.pack(fill="x", pady=(14, 0))
        ttk.Button(actions, text="Cancel", command=dialog.destroy).pack(side="left")
        button = ttk.Button(actions, text="Add to stage", command=add, style="Accent.TButton")
        button.pack(side="right")
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.grab_set()
        button.focus_set()

    def enemy_display(self, slot):
        return f"{self.character_labels[slot]} [{slot}]" if slot in self.character_labels else slot

    def add_enemy(self, duplicate=False, enemy_type="Putty (Patroller)", *, phase=None):
        path = phase if phase is not None else self.selection
        if len(path) < 2 or duplicate and len(path) != 3:
            self.status.set("Select an enemy to duplicate." if duplicate else "Select a phase or enemy first.")
            return
        if not self.commit():
            return
        wi, pi = path[:2]
        wave = self.waves[wi]
        enemies = wave["phases"][pi]["enemies"]
        self.remember()
        if duplicate:
            enemy = copy.deepcopy(enemies[path[2]])
            enemy["x"] = float(enemy.get("x", 0)) + 28
            index = path[2] + 1
            enemies.insert(index, enemy)
        else:
            trigger = wave.get("trigger", {})
            enemy = {"enemy_type": enemy_type, "spawn_method": 1.0,
                     "x": float(trigger.get("x", 240)) + 100, "y": 0.0, "z": 215.0,
                     "action_sequence": []}
            if enemy_type == "Tenga":
                enemy.update(spawn_method=3.0, spawn_state=10.0, activation_behavior=0.0)
            index = len(enemies)
            enemies.append(enemy)
        self.refresh((wi, pi, index))
        self.status.set("Enemy duplicated." if duplicate else "Enemy added.")
        return True

    def duplicate(self):
        path = self.selection
        if len(path) == 3:
            self.add_enemy(True)
            return
        if not path:
            self.status.set("Select a wave, phase, or enemy to duplicate.")
            return
        if not self.commit():
            return
        self.remember()
        shift = 120 if len(path) == 1 else 36
        if len(path) == 1:
            copy_wave = copy.deepcopy(self.waves[path[0]])
            trigger = copy_wave.setdefault("trigger", {})
            trigger["x"] = float(trigger.get("x", 0)) + shift
            for phase in copy_wave["phases"]:
                for enemy in phase["enemies"]:
                    if "x" in enemy:
                        enemy["x"] = float(enemy["x"]) + shift
            self.waves.insert(path[0] + 1, copy_wave)
            self.refresh((path[0] + 1,))
            self.status.set("Wave duplicated.")
            return
        phases = self.waves[path[0]]["phases"]
        copy_phase = copy.deepcopy(phases[path[1]])
        for enemy in copy_phase["enemies"]:
            if "x" in enemy:
                enemy["x"] = float(enemy["x"]) + shift
        phases.insert(path[1] + 1, copy_phase)
        self.refresh((path[0], path[1] + 1))
        self.status.set("Phase duplicated.")

    def move_selected(self, step):
        path = self.selection
        if not path:
            self.status.set("Select a wave, phase, or enemy to move.")
            return
        if not self.commit():
            return
        if len(path) == 1:
            container = self.waves
        elif len(path) == 2:
            container = self.waves[path[0]]["phases"]
        else:
            container = self.waves[path[0]]["phases"][path[1]]["enemies"]
        index = path[-1]
        target = index + step
        if not 0 <= target < len(container):
            return
        self.remember()
        container[index], container[target] = container[target], container[index]
        self.refresh((*path[:-1], target))

    def remove(self):
        path = self.selection
        if not path:
            return
        if len(path) < 3 and not messagebox.askyesno("Remove encounter data",
                "Remove the selected wave or phase and all of its contents?", parent=self.root):
            return
        if not self.commit():
            return
        self.remember()
        wi = path[0]
        if len(path) == 1:
            self.waves.pop(wi)
            next_path = (min(wi, len(self.waves) - 1),) if self.waves else ()
        else:
            pi = path[1]
            phases = self.waves[wi]["phases"]
            if len(path) == 2:
                phases.pop(pi)
                next_path = (wi,)
            else:
                enemies = phases[pi]["enemies"]
                index = path[2]
                removed_type = enemies.pop(index).get("enemy_type")
                if removed_type and index < len(enemies) and not enemies[index].get("enemy_type"):
                    enemies[index]["enemy_type"] = removed_type
                next_path = (wi, pi)
        self.refresh(next_path)

    def undo(self):
        if self.form_dirty:
            self.populate()
        elif self.history:
            entry = self.history.pop()
            self.data, self.selection = entry[0], entry[1]
            self.placed = entry[2] if len(entry) > 2 else ()
            baseline = parse_level(self.disk if self.disk is not None else self.stock[self.level])
            self.dirty = self.data != baseline
            self.show_current()

    def stage_bounds(self, collision, player_starts):
        xs = [0.0, *(x for x, _ in collision)]
        depths = [0.0, 280.0]
        for wave in self.waves:
            xs.append(float(wave.get("trigger", {}).get("x", 0)))
            for phase in wave["phases"]:
                for enemy in phase["enemies"]:
                    x, y, z = (float(enemy.get(axis, 0)) for axis in ("x", "y", "z"))
                    if all(math.isfinite(value) for value in (x, y, z)):
                        xs.extend((x - 25, x + 25))
                        depths.extend((min(z, z - y) - 15, max(z, z - y) + 15))
        xs.extend(float(start["x"]) for start in player_starts)
        for bucket in self.prop_buckets().values():
            if not isinstance(bucket, list):
                continue
            for prop in bucket:
                position = prop.get("position") if isinstance(prop, dict) else None
                if isinstance(position, dict) and "x" in position and "z" in position:
                    xs.append(float(position["x"]))
                    depths.append(float(position["z"]))
        for hole in self.hole_list():
            center = shape_center(hole) if isinstance(hole, dict) else None
            if center is not None:
                xs.append(center[0])
                depths.append(center[1])
        for layer in self.data.get("background") or []:
            if layer.get("parallax", 0) != 0:
                continue
            offset_x = float((layer.get("offset") or {}).get("x", 0))
            cursor = offset_x
            for name in layer.get("sprites", []):
                sprite = self.character_pack.get(name) if name else None
                if sprite is not None:
                    cursor += sprite.frame_width or sprite.width
            xs.extend((offset_x, cursor))
        start = min(xs)
        return start, min(depths), max(start + 1, max(xs)), max(depths)

    def stage_viewport(self, bounds, pixel_width, pixel_height, focus, focus_id=None):
        left, top, right, bottom = bounds
        world_width = right - left
        scale = pixel_height / (bottom - top)
        if world_width * scale <= pixel_width:
            span = world_width
            pixel_width = max(1, round(world_width * scale))
        else:
            span = pixel_width / scale

        if focus_id is None:
            focus_id = self.selection
        current = self.stage_left
        if current is None:
            current = focus - span / 2 if focus is not None else left
        elif self.stage_focus != focus_id and focus is not None:
            if not current <= focus <= current + span:
                current = focus - span / 2
        self.stage_focus = focus_id
        self.stage_left = max(left, min(current, right - span))
        self.stage_scroll_range = left, right, span
        self.stage_scrollbar.set((self.stage_left - left) / world_width,
                                 (self.stage_left + span - left) / world_width)
        return self.stage_left, top, self.stage_left + span, bottom, pixel_width

    def scroll_stage(self, action, amount, step=None):
        if self.stage_scroll_range is None:
            return
        left, right, span = self.stage_scroll_range
        if action == "moveto":
            self.stage_left = left + float(amount) * (right - left)
        elif action == "scroll":
            self.stage_left += float(amount) * span * (0.9 if step == "pages" else 0.12)
        self.draw_map()

    def stage_wheel(self, event):
        if self.preview_mode.get() == "Whole stage" or self.active_edit != "Enemies":
            self.scroll_stage("scroll", -event.delta / 120, "units")
            return "break"
        return None

    def draw_map(self):
        self.map.delete("all")
        self.markers.clear()
        self.sprite_hits.clear()
        self.map_to_world = None
        whole_stage = self.preview_mode.get() == "Whole stage" or self.active_edit != "Enemies"
        if whole_stage:
            if not self.stage_scrollbar.winfo_manager():
                self.stage_scrollbar.grid()
        else:
            self.stage_scrollbar.grid_remove()
            self.stage_scroll_range = None
        if self.active_edit == "Enemies" and not self.selection and not whole_stage:
            self.map_label.set("Select a wave to see positions.")
            return
        enemy_wave = self.selection[0] if self.selection and isinstance(self.selection[0], int) else None
        wave = self.waves[enemy_wave] if enemy_wave is not None else {}
        trigger = wave.get("trigger", {})
        trigger_x = float(trigger.get("x", 240))
        min_x, max_x = trigger_x - 250, trigger_x + 400
        min_z, max_z = 0.0, 280.0
        collision = [(float(point["x"]), float(point["y"]))
                     for point in self.data.get("world_collision", []) if isinstance(point, dict)
                     and "x" in point and "y" in point]
        spawns = []
        for pi, phase in enumerate(wave.get("phases", [])):
            enemy_type = "Putty (Patroller)"
            for ei, enemy in enumerate(phase["enemies"]):
                enemy_type = enemy.get("enemy_type") or enemy_type
                x, y, z = (float(enemy.get(axis, 0)) for axis in ("x", "y", "z"))
                if all(math.isfinite(value) for value in (x, y, z)):
                    path = (enemy_wave, pi, ei)
                    spawns.append((x, y, z, path, enemy_type, bool(enemy.get("hflip"))))
                    min_x, max_x = min(min_x, x - 25), max(max_x, x + 25)
                    min_z, max_z = min(min_z, z - y - 15, z - 15), max(max_z, z + 15, z - y + 15)
        players = self.data.get("players") or {}
        player_starts = players.get("positions", []) if players.get("enabled", True) else []
        width, height = max(80, self.map.winfo_width()), max(80, self.map.winfo_height())
        left, top, right, bottom = 31, 17, width - 16, height - 27
        if whole_stage:
            bounds = self.stage_bounds(collision, player_starts)
            focus = trigger_x if enemy_wave is not None else None
            focus_id = self.selection
            if self.active_edit == "Props":
                focus_id = self.placed
                prop = self.stage_target(self.placed)
                position = prop.get("position") if isinstance(prop, dict) else None
                if isinstance(position, dict) and "x" in position:
                    focus = float(position["x"])
            elif self.active_edit == "Collision":
                focus_id = self.placed
                if self.placed[:1] == ("point",):
                    point = self.stage_target(self.placed)
                    if isinstance(point, dict) and "x" in point:
                        focus = float(point["x"])
                elif self.placed[:1] == ("hole",):
                    hole = self.hole_list()[self.placed[1]] if self.placed[1] < len(self.hole_list()) else None
                    center = shape_center(hole) if isinstance(hole, dict) else None
                    if center is not None:
                        focus = center[0]
            min_x, min_z, max_x, max_z, view_width = self.stage_viewport(
                bounds, right - left, bottom - top, focus, focus_id)
            right = left + view_width
        scale_x, scale_z = (right - left) / (max_x - min_x), (bottom - top) / (max_z - min_z)

        def project(x, z):
            return left + (x - min_x) * scale_x, top + (z - min_z) * scale_z

        self.map_to_world = lambda px, pz: (
            min_x + (px - left) / scale_x, min_z + (pz - top) / scale_z)
        preview = self.preview_mode.get() != "Coordinates only"
        if preview:
            bounds = min_x, min_z, max_x, max_z
            key = (self.level, bounds, right - left, bottom - top)
            if key != self.preview_key:
                self.preview_key = key
                art = sprite_assets.stage_preview(self.character_pack, self.data, bounds,
                                                  (right - left, bottom - top))
                self.preview_image = ImageTk.PhotoImage(ImageEnhance.Brightness(art).enhance(0.82),
                                                        master=self.root) if art is not None else None
            if self.preview_image is not None:
                self.map.create_image(left, top, image=self.preview_image, anchor="nw")
        grid = "#536875" if preview and self.preview_image is not None else LINE
        for fraction in (0, 0.25, 0.5, 0.75, 1):
            gx, gz = min_x + (max_x - min_x) * fraction, min_z + (max_z - min_z) * fraction
            x, z = project(gx, gz)
            self.map.create_line(x, top, x, bottom, fill=grid, dash=(1, 5))
            self.map.create_line(left, z, right, z, fill=grid, dash=(1, 5))
            self.map.create_text(x, bottom + 12, text=f"{gx:.0f}", fill=MUTED, font=("Segoe UI", 8))
            self.map.create_text(left - 5, z, text=f"{gz:.0f}", anchor="e",
                                 fill=MUTED, font=("Segoe UI", 8))
        if len(collision) >= 3:
            coords = [value for pos in collision for value in project(*pos)]
            self.map.create_polygon(*coords, outline="#5c8c9e", fill="", width=1, dash=(3, 4))
        if self.active_edit == "Enemies" and enemy_wave is not None and min_x <= trigger_x <= max_x:
            tx, _ = project(trigger_x, 0)
            self.map.create_line(tx, top, tx, bottom, fill=HIGHLIGHT, dash=(5, 4))
        show_characters = preview and self.show_sprites.get()
        clip = (left, top, right, bottom)
        sprite_scale = min(scale_x, scale_z, 2.5)
        if show_characters:
            poses = self.teen_poses if self.data.get("spawn_teens") else self.player_poses
            for index, (position, pose) in enumerate(zip(player_starts, poses.values()), start=1):
                x, z = float(position["x"]), float(position["z"])
                py = z - float(position.get("y", 0))
                if min_x <= x <= max_x and min_z <= py <= max_z:
                    anchor = project(x, py)
                    self.draw_character(pose, False, anchor, sprite_scale, clip, tag="player-sprite")
                    self.map.create_text(anchor[0], anchor[1] + 9, text=f"P{index}", fill=TEXT,
                                         font=("Segoe UI", 8, "bold"), tags="player-start")
        for x, y, z, path, kind, flip in sorted(
                spawns, key=lambda spawn: (spawn[3] == self.selection, spawn[2])):
            if not min_x <= x <= max_x:
                continue
            px, pz = project(x, z)
            _, altitude = project(x, z - y)
            selected = self.active_edit == "Enemies" and path == self.selection
            same_phase = self.active_edit == "Enemies" and (len(self.selection) == 1 or path[:2] == self.selection[:2])
            color = HIGHLIGHT if selected else ACCENT if same_phase else MUTED
            radius = 8 if selected else 6
            if y:
                self.map.create_line(px, pz, px, altitude, fill=color, width=2, dash=(2, 3))
                self.map.create_oval(px-4, pz-4, px+4, pz+4, outline=color, width=2)
                if self.active_edit == "Enemies":
                    self.markers.append((px, pz, path))
            hit = None
            if show_characters and same_phase:
                hit = self.draw_character(self.enemy_poses.get(kind), flip, (px, altitude),
                                          sprite_scale, clip, tag="enemy-sprite")
            if hit is not None and self.active_edit == "Enemies":
                self.sprite_hits.append((*hit, path))
                radius = 5 if selected else 4
            if self.active_edit == "Enemies":
                self.map.create_oval(px-radius, altitude-radius, px+radius, altitude+radius,
                                     fill=color, outline=BG, width=2)
                self.markers.append((px, altitude, path))
        self.draw_stage_objects(project, sprite_scale, clip, show_characters)
        if self.active_edit == "Props":
            label = "Drag a prop to move it. The outline is its ground footprint."
        elif self.active_edit == "Collision":
            label = "Drag a point, a hole corner, or a hole’s center. Z on the form is stored as Y."
        else:
            label = ("Click a sprite or spawn marker to select it"
                     if show_characters else "Click a spawn marker to select it")
            label += " • Drag a selected enemy to move it • Arrow keys nudge • Gold line marks the wave trigger"
        if preview and self.preview_image is None:
            if self.active_edit == "Enemies":
                label = "Stage art unavailable • Showing spawn coordinates"
            else:
                label += " • Stage art unavailable"
        if whole_stage:
            label += " • Scroll horizontally to pan"
        if self.placement:
            label = "Click the map to set this enemy’s X and Z."
        self.map_label.set(label)

    def draw_stage_objects(self, project, scale, clip, show_sprites):
        if self.active_edit == "Collision":
            self.draw_collision_handles(project)
        elif self.active_edit == "Props":
            if self.prop_catalog is None:
                self.ensure_prop_catalog()
            self.draw_props(project, scale, clip, show_sprites)

    def draw_handle(self, project, x, z, path):
        if not all(math.isfinite(value) for value in (x, z)):
            return
        px, pz = project(x, z)
        selected = path == self.placed or (len(path) == 2 and self.placed[:2] == path)
        color = HIGHLIGHT if selected else ACCENT
        radius = 7 if selected else 5
        self.map.create_oval(px - radius, pz - radius, px + radius, pz + radius,
                             fill=color, outline=BG, width=2)
        self.markers.append((px, pz, path))

    def draw_collision_handles(self, project):
        for index, hole in enumerate(self.hole_list()):
            if not isinstance(hole, dict):
                continue
            corners = []
            for key in CORNERS:
                corner = hole.get(key)
                if isinstance(corner, dict) and "x" in corner and "y" in corner:
                    corners.append((key, float(corner["x"]), float(corner["y"])))
            if len(corners) >= 3:
                try:
                    coords = [value for _, x, z in corners for value in project(x, z)]
                except (TypeError, ValueError):
                    coords = []
                if coords:
                    selected = self.placed[:2] == ("hole", index)
                    self.map.create_polygon(*coords, outline=HIGHLIGHT if selected else "#d38b8b",
                                            fill="", width=2)
            for key, x, z in corners:
                self.draw_handle(project, x, z, ("hole", index, key))
            try:
                center = shape_center(hole)
            except (TypeError, ValueError):
                center = None
            if center is not None:
                self.draw_handle(project, center[0], center[1], ("hole", index))
        for index, point in enumerate(self.collision_points()):
            if isinstance(point, dict) and "x" in point and "y" in point:
                try:
                    self.draw_handle(project, float(point["x"]), float(point["y"]), ("point", index))
                except (TypeError, ValueError):
                    continue

    def draw_props(self, project, scale, clip, show_sprites):
        catalog = self.prop_catalog or {}
        items = []
        for name, bucket in self.prop_buckets().items():
            if not isinstance(bucket, list):
                continue
            for index, prop in enumerate(bucket):
                position = prop.get("position") if isinstance(prop, dict) else None
                if not isinstance(position, dict):
                    continue
                try:
                    x, y, z = (float(position.get(axis, 0) or 0) for axis in ("x", "y", "z"))
                except (TypeError, ValueError):
                    continue
                if all(math.isfinite(value) for value in (x, y, z)):
                    items.append((name, index, prop, x, y, z))
        selected_prop = self.placed[1:] if self.placed[:1] == ("prop",) else None
        for name, index, prop, x, y, z in sorted(items, key=lambda item: (item[0], item[1]) == selected_prop):
            path = ("prop", name, index)
            outline = prop_footprint(prop, catalog.get(name))
            if len(outline) >= 3:
                coords = [value for point in outline for value in project(*point)]
                self.map.create_polygon(*coords, outline=HIGHLIGHT if path == self.placed else "#c7b27a",
                                        fill="", width=2)
            px, ground = project(x, z)
            _, altitude = project(x, z - y)
            if y:
                self.map.create_line(px, ground, px, altitude, fill=HIGHLIGHT if path == self.placed else ACCENT,
                                     width=2, dash=(2, 3))
            if show_sprites:
                hit = self.draw_character(self.prop_poses.get(name), bool(prop.get("hflip")), (px, altitude),
                                          scale, clip, tag="prop-sprite")
                if hit is not None:
                    self.sprite_hits.append((*hit, path))
            self.draw_handle(project, x, z - y, path)

    def draw_character(self, pose, flip, anchor, scale, clip, tag):
        if pose is None:
            return None
        artwork = pose.artwork(self.character_pack, flip)
        if artwork is None:
            return None
        image, offset_x, offset_y = artwork
        # Keep characters legible in Whole stage view while leaving their origins fixed.
        scale = max(scale, 23 / max(image.width, image.height))
        x = round(anchor[0] + offset_x * scale)
        y = round(anchor[1] + offset_y * scale)
        width, height = max(1, round(image.width * scale)), max(1, round(image.height * scale))
        left, top = max(x, clip[0]), max(y, clip[1])
        right, bottom = min(x + width, clip[2]), min(y + height, clip[3])
        if right <= left or bottom <= top:
            return None
        crop = (left - x, top - y, right - x, bottom - y)
        key = (pose, flip, width, height, crop)
        if key not in self.sprite_images:
            rendered = image.resize((width, height), Image.Resampling.NEAREST).crop(crop)
            self.sprite_images[key] = ImageTk.PhotoImage(rendered, master=self.root)
        self.map.create_image(left, top, anchor="nw", image=self.sprite_images[key], tags=tag)
        return left, top, right, bottom

    def open_mod_manager(self):
        if self.job or not self.can_leave():
            return
        window = tk.Toplevel(self.root)
        window.transient(self.root)

        def open_selected(name):
            manager.close()
            self.mod_var.set(name)
            self.switch()

        def refresh_mods():
            self.mod_box.configure(values=self.mods())

        manager = ModManager(window, open_editor=open_selected, on_change=refresh_mods)
        manager.refresh(self.mod)
        window.grab_set()

    def open_level_json(self):
        self.open_assets(self.level)

    def open_cutscene(self):
        name = self.data.get("cutscene") if isinstance(self.data, dict) else None
        if not isinstance(name, str) or not name.strip():
            self.status.set("This level has no cutscene. Open a file under cutscenes/ in Game assets.")
            return
        name = name.strip()
        if "/" not in name:
            name = f"cutscenes/{name}"
        if not name.endswith(".json"):
            name += ".json"
        self.open_assets(name)

    def open_assets(self, select=None):
        if self.job or not self.can_leave():
            return
        try:
            asset_editor.AssetEditor(self, select=select)
        except DATA_ERRORS as error:
            self.show_error(error)

    def reload_from_assets(self, requested):
        available = self.levels_for(self.mod)
        level = requested or self.level
        if level not in available:
            if requested:
                self.status.set("That file is available in Game assets as raw text.")
            return
        try:
            self.load(self.mod, level)
        except DATA_ERRORS as error:
            self.show_error(error)

    def open_characters(self):
        if self.job:
            return
        try:
            if self.character_index is None:
                self.character_index = character_skins.character_frames(modding.SOURCE)
            CharacterEditor(self)
        except (OSError, ValueError, struct.error, StopIteration) as error:
            self.show_error(error)

    def show_current(self):
        if self.active_edit == "Enemies":
            self.refresh(self.selection)
        else:
            self.refresh_placed(self.placed)

    def refresh_placed(self, path):
        if path and path[0] != "group" and self.stage_target(path) is None:
            path = ()
        self.placed = path or ()
        self.fill_tree()
        self.populate()
        self.update_source()

    def stage_iid(self, path):
        if not path:
            return ""
        if path[0] == "group":
            return f"group/{path[1]}"
        if path[0] == "prop":
            return f"prop/{path[1]}/{path[2]}"
        if path[0] == "point":
            return f"point/{path[1]}"
        if path[0] == "hole" and len(path) == 2:
            return f"hole/{path[1]}"
        if path[0] == "hole":
            return f"hole/{path[1]}/{path[2]}"
        return ""

    def prop_buckets(self):
        props = self.data.get("props")
        return props if isinstance(props, dict) else {}

    def collision_points(self):
        points = self.data.get("world_collision")
        return points if isinstance(points, list) else []

    def hole_list(self):
        holes = self.data.get("world_holes")
        return holes if isinstance(holes, list) else []

    def stage_target(self, path):
        if not path:
            return None
        if path[0] == "prop" and len(path) == 3:
            bucket = self.prop_buckets().get(path[1])
            index = path[2]
            if isinstance(bucket, list) and isinstance(index, int) and 0 <= index < len(bucket):
                prop = bucket[index]
                return prop if isinstance(prop, dict) else None
        if path[0] == "point" and len(path) == 2:
            points = self.collision_points()
            index = path[1]
            if isinstance(index, int) and 0 <= index < len(points) and isinstance(points[index], dict):
                return points[index]
        if path[0] == "hole" and len(path) >= 2:
            holes = self.hole_list()
            index = path[1]
            if not (isinstance(index, int) and 0 <= index < len(holes) and isinstance(holes[index], dict)):
                return None
            if len(path) == 2:
                return holes[index]
            corner = holes[index].get(path[2])
            return corner if isinstance(corner, dict) else None
        return None

    def apply_actions(self):
        if self.active_edit == "Props":
            actions = (("Add prop...", self.add_prop), ("Duplicate", self.duplicate_prop),
                       ("Move up", lambda: self.move_prop(-1)), ("Move down", lambda: self.move_prop(1)),
                       ("Remove", self.remove_prop), ("Undo", self.undo))
            self.list_title.set("Props")
            self.tree.heading("#0", text="Prop")
        elif self.active_edit == "Collision":
            actions = (("Add point", self.add_collision_point), ("Add hole", self.add_hole),
                       ("Duplicate", self.duplicate_collision),
                       ("Move up", lambda: self.move_collision(-1)), ("Move down", lambda: self.move_collision(1)),
                       ("Remove", self.remove_collision), ("Undo", self.undo))
            self.list_title.set("Collision")
            self.tree.heading("#0", text="Collision")
        else:
            actions = (("Add wave", self.add_wave), ("Add phase", self.add_phase),
                       ("Add enemy...", self.open_enemy_picker), ("Duplicate", self.duplicate),
                       ("Move up", lambda: self.move_selected(-1)), ("Move down", lambda: self.move_selected(1)),
                       ("Remove", self.remove), ("Undo", self.undo))
            self.list_title.set("Waves and phases")
            self.tree.heading("#0", text="Encounter")
        for index, button in enumerate(self.edit_buttons):
            if index < len(actions):
                text, command = actions[index]
                button.configure(text=text, command=command)
                button.grid(row=index // 3, column=index % 3, padx=(0, 5), pady=(0, 5), sticky="ew")
            else:
                button.grid_remove()

    def change_edit_mode(self):
        chosen = self.edit_mode.get()
        if chosen == self.active_edit:
            return
        if not self.commit():
            self.edit_mode.set(self.active_edit)
            return
        if chosen == "Props":
            try:
                self.ensure_prop_catalog()
            except DATA_ERRORS as error:
                self.edit_mode.set(self.active_edit)
                self.show_error(error)
                return
        self.active_edit = chosen
        self.stage_left = None
        self.apply_actions()
        self.placed = ()
        self.show_current()

    def ensure_prop_catalog(self):
        if self.prop_catalog is not None:
            return
        self.status.set("Loading prop artwork…")
        self.root.update_idletasks()
        catalog, poses = {}, {}
        with zipfile.ZipFile(modding.SOURCE) as archive:
            names = set(archive.namelist())
            for entry in sorted(names):
                if not entry.startswith("props/") or not entry.endswith(".json") or entry.count("/") != 1:
                    continue
                try:
                    data = json.loads(archive.read(entry))
                except (UnicodeError, json.JSONDecodeError, ValueError):
                    continue
                if not isinstance(data, dict):
                    continue
                name = PurePosixPath(entry).stem
                catalog[name] = data
                animation = data.get("animation")
                anim_path = f"anims/props/{animation}.json" if isinstance(animation, str) else ""
                if anim_path not in names:
                    continue
                try:
                    pose = character_skins.read_preview_pose(archive.read(anim_path), self.character_pack)
                except (UnicodeError, json.JSONDecodeError, ValueError):
                    pose = None
                if pose is not None:
                    poses[name] = pose
        self.prop_catalog = catalog
        self.prop_poses = poses

    def choose_placed(self, iid):
        path = parse_stage_id(iid)
        if path and path[0] == "group":
            bucket = self.prop_buckets().get(path[1])
            if isinstance(bucket, list) and any(isinstance(item, dict) for item in bucket):
                path = ("prop", path[1], next(index for index, item in enumerate(bucket) if isinstance(item, dict)))
        if path == self.placed:
            return
        if path is None:
            self.filling = True
            try:
                self.reveal(self.stage_iid(self.placed))
            finally:
                self.filling = False
            return
        if not self.commit():
            self.filling = True
            try:
                self.reveal(self.stage_iid(self.placed))
            finally:
                self.filling = False
            return
        self.refresh_placed(path)

    def clear_inspector(self):
        for child in self.inspector.winfo_children():
            child.destroy()
        self.fields.clear()
        self.facing = None
        self.form_dirty = False
        self.placement = False

    def finish_inspector(self):
        self.form_dirty = False
        self.update_source()
        self.draw_map()

    def populate_prop(self):
        self.clear_inspector()
        prop = self.stage_target(self.placed)
        ttk.Label(self.inspector, text="Prop", style="Section.TLabel").grid(
            row=0, column=0, columnspan=7, sticky="w", pady=(0, 6))
        if not isinstance(prop, dict):
            self.detail.set("Select a prop, or add one. Drag it on the map to move it.")
            self.finish_inspector()
            return
        position = prop.get("position") if isinstance(prop.get("position"), dict) else {}
        self.field(0, "X", "x", position.get("x", 0))
        self.field(2, "Y", "y", position.get("y", 0))
        self.field(4, "Z", "z", position.get("z", 0))
        self.facing = tk.BooleanVar(value=bool(prop.get("hflip")))
        ttk.Checkbutton(self.inspector, text="Face left", variable=self.facing,
                        command=self.form_changed).grid(row=2, column=0, columnspan=2, sticky="w", pady=(7, 0))
        ttk.Button(self.inspector, text="Apply", command=self.apply).grid(
            row=2, column=4, columnspan=2, sticky="e", pady=(7, 0))
        self.detail.set(f"{self.placed[1]}. X is horizontal, Y is height, and Z is ground depth.")
        self.finish_inspector()

    def populate_collision(self):
        self.clear_inspector()
        target = self.stage_target(self.placed)
        title = "Hole" if self.placed[:1] == ("hole",) and len(self.placed) == 2 else "Collision"
        ttk.Label(self.inspector, text=title, style="Section.TLabel").grid(
            row=0, column=0, columnspan=7, sticky="w", pady=(0, 6))
        if self.placed[:1] == ("hole",) and len(self.placed) == 2 and isinstance(target, dict):
            self.detail.set("Drag the hole’s center to move it, or select a corner to reshape it.")
        elif isinstance(target, dict) and "x" in target:
            self.field(0, "X", "x", target.get("x", 0))
            self.field(2, "Z", "z", target.get("y", 0))
            ttk.Button(self.inspector, text="Apply", command=self.apply).grid(
                row=2, column=4, columnspan=2, sticky="e", pady=(7, 0))
            self.detail.set("Drag a point to move it. Z is the depth on the map and is stored as Y.")
        else:
            self.detail.set("Select a collision point or hole. Drag a point, a corner, or a hole’s center.")
        self.finish_inspector()

    def commit_prop(self):
        prop = self.stage_target(self.placed)
        if not isinstance(prop, dict):
            self.form_dirty = False
            return True
        try:
            values = {axis: number(self.fields[axis].get(), axis.upper()) for axis in ("x", "y", "z")}
        except ValueError as error:
            self.show_error(error)
            return False
        self.remember()
        position = prop.setdefault("position", {})
        position.update(values)
        if self.facing is not None and self.facing.get():
            prop["hflip"] = True
        else:
            prop.pop("hflip", None)
        self.form_dirty = False
        return True

    def commit_collision(self):
        target = self.stage_target(self.placed)
        if not isinstance(target, dict) or "x" not in self.fields:
            self.form_dirty = False
            return True
        try:
            x = number(self.fields["x"].get(), "X")
            depth = number(self.fields["z"].get(), "Z")
        except ValueError as error:
            self.show_error(error)
            return False
        self.remember()
        target["x"], target["y"] = x, depth
        self.form_dirty = False
        return True

    def map_center(self):
        if self.map_to_world is None:
            return 400.0, 180.0
        return self.map_to_world(max(self.map.winfo_width(), 80) / 2, max(self.map.winfo_height(), 80) / 2)

    def add_prop(self):
        if not self.commit():
            return
        self.ensure_prop_catalog()
        names = sorted(set(self.prop_catalog) | set(self.prop_buckets()), key=str.casefold)
        if not names:
            self.status.set("No prop types were found in the game archive.")
            return
        current = self.placed[1] if self.placed[:1] in {("prop",), ("group",)} and self.placed[1] in names else names[0]
        dialog = tk.Toplevel(self.root)
        dialog.title("Add prop")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        content = ttk.Frame(dialog, padding=18)
        content.pack(fill="both", expand=True)
        ttk.Label(content, text="Add prop", style="Title.TLabel").pack(anchor="w")
        ttk.Label(content, text="Prop type").pack(anchor="w", pady=(12, 2))
        choice = tk.StringVar(value=current)
        ttk.Combobox(content, textvariable=choice, values=names, state="readonly", width=36).pack(fill="x")

        def add():
            name = choice.get()
            if name not in names:
                return
            x, z = self.map_center()
            if not self.commit():
                return
            self.remember()
            props = self.data.setdefault("props", {})
            bucket = props.setdefault(name, [])
            if not isinstance(bucket, list):
                self.status.set(f"{name} is not a list of placed props.")
                self.undo()
                return
            bucket.append({"name": name, "position": {"x": float(f"{x:.1f}"), "y": 0.0, "z": float(f"{z:.1f}")}})
            dialog.destroy()
            self.refresh_placed(("prop", name, len(bucket) - 1))
            self.status.set(f"Added {name}.")

        actions = ttk.Frame(content)
        actions.pack(fill="x", pady=(14, 0))
        ttk.Button(actions, text="Cancel", command=dialog.destroy).pack(side="left")
        button = ttk.Button(actions, text="Add to stage", command=add, style="Accent.TButton")
        button.pack(side="right")
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.grab_set()
        button.focus_set()

    def duplicate_prop(self):
        prop = self.stage_target(self.placed)
        if not isinstance(prop, dict) or self.placed[:1] != ("prop",):
            self.status.set("Select a placed prop to duplicate.")
            return
        if not self.commit():
            return
        name, index = self.placed[1], self.placed[2]
        self.remember()
        copy_prop = copy.deepcopy(self.prop_buckets()[name][index])
        position = copy_prop.setdefault("position", {})
        position["x"] = float(position.get("x", 0) or 0) + 28
        bucket = self.prop_buckets()[name]
        bucket.insert(index + 1, copy_prop)
        self.refresh_placed(("prop", name, index + 1))
        self.status.set(f"Duplicated {name}.")

    def move_prop(self, step):
        if self.placed[:1] != ("prop",):
            self.status.set("Select a placed prop to move.")
            return
        if not self.commit():
            return
        name, index = self.placed[1], self.placed[2]
        bucket = self.prop_buckets().get(name)
        target = index + step
        if not isinstance(bucket, list) or not 0 <= target < len(bucket):
            return
        self.remember()
        bucket[index], bucket[target] = bucket[target], bucket[index]
        self.refresh_placed(("prop", name, target))

    def remove_prop(self):
        if self.placed[:1] != ("prop",):
            self.status.set("Select a placed prop to remove.")
            return
        if not self.commit():
            return
        name, index = self.placed[1], self.placed[2]
        bucket = self.prop_buckets().get(name)
        if not isinstance(bucket, list) or not 0 <= index < len(bucket):
            return
        self.remember()
        bucket.pop(index)
        next_index = min(index, len(bucket) - 1)
        self.refresh_placed(("prop", name, next_index) if next_index >= 0 else ("group", name))
        self.status.set(f"Removed {name}.")

    def add_collision_point(self):
        if not self.commit():
            return
        points = self.data.setdefault("world_collision", [])
        if not isinstance(points, list):
            self.status.set("This level's collision entry is not a list.")
            return
        self.remember()
        if self.placed[:1] == ("point",) and 0 <= self.placed[1] < len(points):
            index = self.placed[1]
            current = points[index]
            nxt = points[(index + 1) % len(points)]
            point = {"x": (float(current.get("x", 0)) + float(nxt.get("x", 0))) / 2,
                     "y": (float(current.get("y", 0)) + float(nxt.get("y", 0))) / 2}
            points.insert(index + 1, point)
            path = ("point", index + 1)
        else:
            x, z = self.map_center()
            points.append({"x": float(f"{x:.1f}"), "y": float(f"{z:.1f}")})
            path = ("point", len(points) - 1)
        self.refresh_placed(path)
        self.status.set("Collision point added.")

    def add_hole(self):
        if not self.commit():
            return
        holes = self.data.setdefault("world_holes", [])
        if not isinstance(holes, list):
            self.status.set("This level's holes entry is not a list.")
            return
        x, z = self.map_center()
        self.remember()
        holes.append({key: {"x": float(f"{x + dx:.1f}"), "y": float(f"{z + dz:.1f}")}
                      for key, dx, dz in zip(CORNERS, (0, 90, 90, 0), (0, 0, 50, 50))})
        self.refresh_placed(("hole", len(holes) - 1))
        self.status.set("Hole added.")

    def duplicate_collision(self):
        if not self.commit():
            return
        if self.placed[:1] == ("point",):
            points = self.collision_points()
            index = self.placed[1]
            if not 0 <= index < len(points):
                return
            self.remember()
            point = copy.deepcopy(points[index])
            point["x"] = float(point.get("x", 0)) + 16
            points.insert(index + 1, point)
            self.refresh_placed(("point", index + 1))
            self.status.set("Collision point duplicated.")
            return
        if self.placed[:1] == ("hole",):
            holes = self.hole_list()
            index = self.placed[1]
            if not 0 <= index < len(holes):
                return
            self.remember()
            hole = copy.deepcopy(holes[index])
            for key in CORNERS:
                corner = hole.get(key)
                if isinstance(corner, dict) and "x" in corner:
                    corner["x"] = float(corner["x"]) + 40
            holes.insert(index + 1, hole)
            self.refresh_placed(("hole", index + 1, *self.placed[2:]))
            self.status.set("Hole duplicated.")
            return
        self.status.set("Select a collision point or hole to duplicate.")

    def move_collision(self, step):
        if not self.commit():
            return
        if self.placed[:1] == ("point",):
            container = self.collision_points()
            index = self.placed[1]
            kind = "point"
        elif self.placed[:1] == ("hole",):
            container = self.hole_list()
            index = self.placed[1]
            kind = "hole"
        else:
            self.status.set("Select a collision point or hole to move.")
            return
        target = index + step
        if not 0 <= target < len(container):
            return
        self.remember()
        container[index], container[target] = container[target], container[index]
        tail = self.placed[2:] if kind == "hole" else ()
        self.refresh_placed((kind, target, *tail))

    def remove_collision(self):
        if not self.commit():
            return
        if self.placed[:1] == ("point",):
            points = self.collision_points()
            if len(points) <= 3:
                self.status.set("The walkable edge needs at least 3 points.")
                return
            index = self.placed[1]
            if not 0 <= index < len(points):
                return
            self.remember()
            points.pop(index)
            self.refresh_placed(("point", min(index, len(points) - 1)))
            self.status.set("Collision point removed.")
            return
        if self.placed[:1] == ("hole",):
            holes = self.hole_list()
            index = self.placed[1]
            if not 0 <= index < len(holes):
                return
            self.remember()
            holes.pop(index)
            self.refresh_placed(("hole", min(index, len(holes) - 1)) if holes else ())
            self.status.set("Hole removed.")
            return
        self.status.set("Select a collision point or hole to remove.")

    def place(self):
        self.placement = True
        self.map_label.set("Click the map to set this enemy’s X and Z.")

    def nudge(self, event):
        focused = self.root.focus_get()
        if focused is not None and focused.winfo_class() in {
            "Treeview", "TEntry", "Entry", "TCombobox", "Text", "Listbox",
        }:
            return
        step = 10 if event.state & 0x0001 else 1
        if self.active_edit != "Enemies" and self.placed[:1] == ("hole",) and len(self.placed) == 2:
            hole = self.stage_target(self.placed)
            if not isinstance(hole, dict):
                return "break"
            dx = -step if event.keysym == "Left" else step if event.keysym == "Right" else 0
            dy = -step if event.keysym == "Up" else step if event.keysym == "Down" else 0
            self.remember()
            for key in CORNERS:
                corner = hole.get(key)
                if isinstance(corner, dict):
                    corner["x"] = float(corner.get("x", 0) or 0) + dx
                    corner["y"] = float(corner.get("y", 0) or 0) + dy
            self.refresh_placed(self.placed)
            return "break"
        if "x" not in self.fields or self.active_edit == "Enemies" and len(self.selection) != 3:
            return
        axis, sign = {"Left": ("x", -1), "Right": ("x", 1), "Up": ("z", -1), "Down": ("z", 1)}[event.keysym]
        try:
            value = number(self.fields[axis].get(), axis.upper())
        except ValueError:
            return "break"
        self.fields[axis].set(f"{value + sign * step:.1f}")
        self.apply()
        return "break"

    def map_press(self, event):
        self.drag = None
        self.drag_moved = False
        self.drag_sample = None
        if self.placement or self.map_to_world is None:
            return
        path = self.marker_at(event.x, event.y)
        expected = self.selection if self.active_edit == "Enemies" else self.placed
        if self.active_edit == "Enemies" and len(self.selection) != 3:
            return
        if path != expected:
            return
        if self.active_edit == "Collision" and path[:1] == ("hole",) and len(path) == 2:
            self.drag = ("body", *self.map_to_world(event.x, event.y))
            return
        for px, pz, candidate in reversed(self.markers):
            if candidate == path:
                self.drag = ("offset", event.x - px, event.y - pz)
                return

    def remember_drag(self):
        if self.drag_moved:
            return True
        if not self.commit():
            self.drag = None
            return False
        self.remember()
        self.drag_moved = True
        if self.drag is not None and self.drag[0] == "body":
            self.drag_sample = copy.deepcopy(self.stage_target(self.placed))
        return True

    def set_drag_fields(self, **values):
        self.suspend_form = True
        try:
            for key, value in values.items():
                if key in self.fields:
                    self.fields[key].set(f"{value:.1f}")
        finally:
            self.suspend_form = False

    def map_drag(self, event):
        if self.drag is None or self.map_to_world is None or not self.remember_drag():
            return
        if self.drag[0] == "body":
            x, z = self.map_to_world(event.x, event.y)
            dx = float(f"{x - self.drag[1]:.1f}")
            dy = float(f"{z - self.drag[2]:.1f}")
            hole = self.stage_target(self.placed)
            for key in CORNERS:
                source = self.drag_sample.get(key) if isinstance(self.drag_sample, dict) else None
                dest = hole.get(key) if isinstance(hole, dict) else None
                if isinstance(source, dict) and isinstance(dest, dict):
                    dest["x"] = float(source.get("x", 0) or 0) + dx
                    dest["y"] = float(source.get("y", 0) or 0) + dy
        else:
            x, visual_z = self.map_to_world(event.x - self.drag[1], event.y - self.drag[2])
            x = float(f"{x:.1f}")
            if self.active_edit == "Enemies":
                enemy = self.selected()
                y = float(enemy.get("y", 0) or 0)
                z = float(f"{visual_z + y:.1f}")
                enemy["x"], enemy["z"] = x, z
                self.set_drag_fields(x=x, z=z)
            else:
                target = self.stage_target(self.placed)
                if self.placed[:1] == ("prop",) and isinstance(target, dict):
                    position = target.setdefault("position", {})
                    y = float(position.get("y", 0) or 0)
                    z = float(f"{visual_z + y:.1f}")
                    position["x"], position["z"] = x, z
                    self.set_drag_fields(x=x, z=z)
                elif isinstance(target, dict):
                    depth = float(f"{visual_z:.1f}")
                    target["x"], target["y"] = x, depth
                    self.set_drag_fields(x=x, z=depth)
        self.draw_map()

    def map_release(self, event):
        moved = self.drag_moved
        self.drag = None
        self.drag_moved = False
        self.drag_sample = None
        if moved:
            self.form_dirty = False
            self.show_current()
            return
        self.map_click(event)

    def marker_at(self, x, y):
        if not self.markers:
            return None
        px, pz, path = min(reversed(self.markers),
                           key=lambda point: (x - point[0]) ** 2 + (y - point[1]) ** 2)
        if math.hypot(px - x, pz - y) <= 12:
            return path
        return next((candidate for left, top, right, bottom, candidate in reversed(self.sprite_hits)
                     if left <= x < right and top <= y < bottom), None)

    def map_click(self, event):
        if self.placement and self.active_edit == "Enemies" and self.map_to_world is not None:
            x, z = self.map_to_world(event.x, event.y)
            self.fields["x"].set(f"{x:.1f}")
            self.fields["z"].set(f"{z:.1f}")
            self.apply()
            return
        path = self.marker_at(event.x, event.y)
        if path is not None and self.commit():
            if self.active_edit == "Enemies":
                self.refresh(path)
            else:
                self.refresh_placed(path)

    def save(self):
        if self.job:
            self.status.set("Let the current build finish before saving again.")
            return False
        if not self.commit():
            return False
        try:
            if self.dirty or self.disk is None:
                self.disk = save_level(self.path(), self.data, self.disk)
        except DATA_ERRORS as error:
            self.show_error(error)
            return False
        self.dirty = False
        self.show_current()
        self.status.set(f"Saved {self.level} to {self.mod}.")
        return True

    def run(self, command):
        if self.job or (self.dirty or self.form_dirty) and not self.save():
            return
        output = tempfile.TemporaryFile()
        try:
            # Use the console interpreter even when the editor was opened with pythonw.
            process = subprocess.Popen(modding.tool_command(command, self.mod),
                                       cwd=modding.ROOT, stdout=output, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as error:
            output.close()
            self.show_error(error)
            return
        self.job = (process, output, command)
        for button in self.action_buttons:
            button.state(["disabled"])
        self.status.set(f"Building {self.mod}…")
        self.root.after(125, self.poll)

    def poll(self):
        process, output, command = self.job
        result = process.poll()
        if result is None:
            self.root.after(125, self.poll)
            return
        output.seek(0)
        message = output.read().decode(errors="replace").strip()
        output.close()
        self.job = None
        for button in self.action_buttons:
            button.state(["!disabled"])
        if result:
            self.show_error(message or f"Build exited with code {result}.")
        else:
            self.status.set("Playtest launched." if command == "play" else "Built playtest/assets.pie.")

    def show_error(self, error):
        messagebox.showerror("Rita’s Rewind Content Editor", str(error), parent=self.root)


class CharacterEditor:
    def __init__(self, editor):
        self.editor = editor
        self.destination = modding.mod_files(editor.mod) / sprite_assets.BRAWLER_PACK
        self.previous = self.destination.read_bytes() if self.destination.is_file() else None
        self.pack = sprite_assets.SpritePack(self.previous) if self.previous is not None else editor.stage_pack
        self.window = tk.Toplevel(editor.root)
        self.window.title("Characters")
        self.window.transient(editor.root)
        self.window.configure(bg=BG)
        self.window.resizable(False, False)
        self.slot = tk.StringVar()
        self.info = tk.StringVar()
        content = ttk.Frame(self.window, padding=18)
        content.pack(fill="both", expand=True)
        ttk.Label(content, text="Characters", style="Title.TLabel").pack(anchor="w")
        ttk.Label(content, text=f"Create characters for {editor.mod}", style="Muted.TLabel").pack(
            anchor="w", pady=(4, 12))
        quick = ttk.Frame(content)
        quick.pack(fill="x", pady=(0, 13))
        roles = ("Ranger", "Enemy", "Boss")
        for column, role in enumerate(roles):
            quick.columnconfigure(column, weight=1)
            ttk.Button(quick, text=f"New {role}", style="Accent.TButton",
                       command=lambda kind=role: CharacterCreator(self, kind)).grid(
                           row=0, column=column, sticky="ew", padx=(0, 0 if column == len(roles) - 1 else 8))
        ttk.Separator(content).pack(fill="x", pady=(2, 11))
        ttk.Label(content, text="Frame-by-frame editing", style="Section.TLabel").pack(anchor="w", pady=(0, 6))
        self.choice = ttk.Combobox(content, width=30, textvariable=self.slot, state="readonly")
        self.choice.pack(anchor="w")
        self.choice.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        self.configure_slots("Red Ranger")
        self.native_enemy = tk.BooleanVar(value=editor.native_enemy)
        ttk.Checkbutton(content, text="Enable extra enemy slot",
                        variable=self.native_enemy, command=self.set_native_enemy).pack(
                            anchor="w", pady=(9, 0))
        self.sample = tk.Canvas(content, width=280, height=145, highlightthickness=1,
                                bg=PANEL, highlightbackground=LINE)
        self.sample.pack(fill="x", pady=12)
        ttk.Label(content, textvariable=self.info, style="Muted.TLabel").pack(anchor="w")
        ttk.Label(content, text="Export templates, then import edited PNGs with the same names and sizes.",
                  wraplength=385, style="Muted.TLabel").pack(anchor="w", pady=(5, 12))
        actions = ttk.Frame(content)
        actions.pack(fill="x")
        ttk.Button(actions, text="Export templates", command=self.export).pack(side="left")
        ttk.Button(actions, text="Import PNG frames", command=self.import_art).pack(side="right")
        self.refresh()
        self.window.grab_set()

    def set_native_enemy(self):
        enabled = self.native_enemy.get()
        try:
            modding.set_native_enemy(self.editor.mod, enabled)
        except OSError as error:
            self.native_enemy.set(self.editor.native_enemy)
            self.error(error)
            return
        self.editor.native_enemy = enabled
        if self.editor.commit():
            self.editor.refresh(self.editor.selection)
        self.info.set("Custom Enemy is available in the enemy picker." if enabled else
                      "Extra enemy slot disabled for this mod.")

    def configure_slots(self, selected):
        slots = character_skins.RANGER_SLOTS | character_skins.ENEMY_SLOTS
        labels = self.editor.character_labels
        self.slot_names = {
            (f"{labels[name]} ({name})" if name in labels else name): name for name in slots
        }
        folder = modding.mod_files(self.editor.mod)
        for slot in installed_slots(folder, EXTRA_RANGERS + EXTRA_ENEMIES + EXTRA_BOSSES):
            default = "Signal Ranger" if slot == EXTRA_RANGERS[0] else slot.name
            self.slot_names[f"{labels.get(slot.name, default)} [{slot.role} slot {slot.number}]"] = slot.name
        self.choice.configure(values=list(self.slot_names))
        self.slot.set(next((display for display, name in self.slot_names.items() if name == selected),
                           next(iter(self.slot_names))))

    def refresh(self):
        slot = self.slot_names[self.slot.get()]
        stock = character_creation.SLOTS
        if slot in stock:
            self.prefix = stock[slot]
            names = self.editor.character_index.get(self.prefix, [])
        else:
            self.prefix = slot.lower().replace(" ", "-")
            names = character_skins.extra_frames(modding.mod_files(self.editor.mod), slot)
        self.frames = character_skins.slot_frames(self.pack, names)
        self.sample.delete("all")
        self.info.set(f"{len(self.frames)} animation frames")
        if self.frames:
            sprite = self.frames.get("idle_01.png", next(iter(self.frames.values())))
            frame = self.pack.crop(sprite)
            frame.thumbnail((280, 125), Image.Resampling.NEAREST)
            factor = max(1, min(3, 280 // frame.width, 125 // frame.height))
            art = frame.resize((frame.width * factor, frame.height * factor), Image.Resampling.NEAREST)
            self.image = ImageTk.PhotoImage(art, master=self.window)
            self.sample.create_image(140, 72, image=self.image)

    def export(self):
        folder = filedialog.askdirectory(parent=self.window, title="Choose where to export sprite templates")
        if not folder:
            return
        path = Path(folder) / self.prefix.split("/")[-1]
        try:
            if any((path / name).exists() for name in self.frames):
                raise ValueError("That folder already contains templates. Choose another destination.")
            count = character_skins.export_templates(self.pack, self.frames, path)
            self.info.set(f"Exported {count} templates to {path.name}.")
        except (OSError, ValueError) as error:
            self.error(error)

    def import_art(self):
        folder = filedialog.askdirectory(parent=self.window, title="Choose a folder of edited PNG frames")
        if not folder:
            return
        self.window.configure(cursor="watch")
        self.window.update_idletasks()
        try:
            images = character_skins.replacement_images(self.pack, self.frames, Path(folder))
            if not images:
                self.info.set("These frames already match the mod.")
                return
            raw = self.pack.replace_frames(images)
            checked = sprite_assets.SpritePack(raw)
            for sprite, image in images.items():
                if checked.crop(sprite).tobytes() != image.tobytes():
                    raise ValueError("The packed sprite failed its image check.")
            sprite_assets.write_sprite_pack(self.destination, raw, self.previous)
            self.pack, self.previous = checked, raw
            self.editor.load_character_pack(self.editor.mod)
            self.editor.preview_key = None
            self.editor.draw_map()
            self.refresh()
            self.info.set(f"Imported {len(images)} frames into {self.editor.mod}.")
            self.editor.status.set(f"Saved {self.slot.get()} skin. Build to include it in the playtest.")
        except (OSError, ValueError, struct.error, StopIteration) as error:
            self.error(error)
        finally:
            self.window.configure(cursor="")

    def error(self, error):
        messagebox.showerror("Character skins", str(error), parent=self.window)


class CharacterCreator:
    def __init__(self, owner, role):
        self.owner = owner
        self.editor = owner.editor
        self.window = tk.Toplevel(owner.window)
        self.window.title(f"New {role}")
        self.window.transient(owner.window)
        self.window.geometry("850x650")
        self.window.minsize(760, 600)
        self.role = role
        self.folder = modding.mod_files(self.editor.mod)
        slots = {"Ranger": EXTRA_RANGERS, "Enemy": EXTRA_ENEMIES, "Boss": EXTRA_BOSSES}[role]
        used = installed_slots(self.folder, slots)
        self.existing_rangers = {slot.name for slot in used} if role == "Ranger" else set()
        self.moves = modding.ranger_moves(self.folder) if role == "Ranger" else {}
        self.new_donor = "Red Ranger"
        self.donor = tk.StringVar(value=self.new_donor)
        available = next((slot for slot in slots if slot not in used), None)
        add_label = f"Add to slot {available.number}" if available is not None else ""
        self.extra_choices = {add_label: available.name} if available else {}
        labels = self.editor.character_labels
        for slot in used:
            default = "Signal Ranger" if slot == EXTRA_RANGERS[0] else slot.name
            self.extra_choices[f"Edit {labels.get(slot.name, default)} [Slot {slot.number}]"] = slot.name
        self.extra_choice = tk.StringVar(value=add_label)
        self.stock_slots = character_skins.RANGER_SLOTS if role == "Ranger" else character_skins.ENEMY_SLOTS
        current = owner.slot_names[owner.slot.get()]
        self.slot = tk.StringVar(value=current if current in self.stock_slots else next(iter(self.stock_slots)))
        self.use_stock_slot = tk.BooleanVar(value=False)
        self.name = tk.StringVar()
        self.note = tk.StringVar()
        self.status = tk.StringVar()
        self.phases = self.editor.phase_choices() if role in ("Enemy", "Boss") else {}
        self.no_spawn = "Create without a spawn"
        self.spawn_at = tk.StringVar(value=self.editor.suggested_phase(self.phases) or self.no_spawn)
        self.active_pose = "idle"
        self.art = {}
        self.frame_images = {}
        self.frame_templates = {}
        self.frame_names = []
        self.frame_template_key = None
        self.thumbnails = {}
        self.cards = {}
        self.layout()
        self.set_slot()
        self.render()
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _: self.close())
        self.name.trace_add("write", lambda *_: self.update_button())
        self.window.grab_set()

    def layout(self):
        page = ttk.Frame(self.window, padding=18)
        page.pack(fill="both", expand=True)
        ttk.Label(page, text=f"New {self.role}", style="Title.TLabel").pack(anchor="w")
        ttk.Label(page, text=f"Adding artwork to {self.editor.mod}", style="Muted.TLabel").pack(
            anchor="w", pady=(3, 13))
        body = ttk.Frame(page)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        inputs = ttk.Frame(body, padding=(0, 0, 19, 0))
        inputs.grid(row=0, column=0, sticky="ns")
        ttk.Label(inputs, text="Character", style="Section.TLabel").pack(anchor="w", pady=(0, 7))
        ttk.Label(inputs, text="Display name").pack(anchor="w")
        self.name_entry = ttk.Entry(inputs, width=28, textvariable=self.name)
        self.name_entry.pack(fill="x", pady=(3, 9))
        if self.role != "Boss":
            ttk.Checkbutton(inputs, text="Use an existing slot", variable=self.use_stock_slot,
                            command=self.set_slot).pack(anchor="w", pady=(0, 6))
        self.extra_box = ttk.Combobox(inputs, textvariable=self.extra_choice, state="readonly", width=26,
                                      values=list(self.extra_choices))
        self.extra_box.bind("<<ComboboxSelected>>", lambda _: self.set_slot())
        self.slot_box = ttk.Combobox(inputs, textvariable=self.slot, state="readonly", width=26,
                                     values=list(self.stock_slots))
        self.slot_box.bind("<<ComboboxSelected>>", lambda _: self.set_slot())
        self.slot_note = ttk.Label(inputs, textvariable=self.note, wraplength=255, style="Muted.TLabel")
        self.slot_note.pack(anchor="w", pady=(0, 10))
        if self.role == "Ranger":
            self.move_picker = ttk.Frame(inputs)
            ttk.Label(self.move_picker, text="Copy moves from").pack(anchor="w")
            self.donor_box = ttk.Combobox(self.move_picker, textvariable=self.donor,
                                          values=[f"{color.title()} Ranger" for color in RANGER_DONORS],
                                          state="readonly", width=26)
            self.donor_box.pack(fill="x", pady=(3, 9))
            self.donor_box.bind("<<ComboboxSelected>>", self.change_donor)
        if self.phases:
            ttk.Label(inputs, text="Add to stage").pack(anchor="w")
            ttk.Combobox(inputs, textvariable=self.spawn_at, values=[self.no_spawn, *self.phases],
                         width=26, state="readonly").pack(fill="x", pady=(3, 10))
        preview = ttk.Frame(body)
        preview.grid(row=0, column=1, sticky="nsew")
        self.art_tabs = ttk.Notebook(preview)
        self.art_tabs.pack(fill="both", expand=True)
        self.frame_page = ttk.Frame(self.art_tabs, padding=10)
        self.art_tabs.add(self.frame_page, text="Frame-by-frame")
        preview = ttk.Frame(self.art_tabs, padding=10)
        self.art_tabs.add(preview, text="Quick poses")
        self.art_tabs.bind("<<NotebookTabChanged>>", lambda _: self.update_button())
        self.layout_frames()
        actions = ttk.Frame(preview)
        actions.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 7))
        self.layout_pose_controls(actions, horizontal=True)
        for column in range(3):
            preview.columnconfigure(column, weight=1)
        for index, pose in enumerate(character_creation.POSES):
            card = tk.Canvas(preview, width=135, height=100, bg=PANEL, highlightthickness=2,
                             highlightbackground=LINE, cursor="hand2", takefocus=True)
            card.grid(row=1 + index // 3, column=index % 3, sticky="nsew", padx=(0, 6), pady=(0, 6))
            card.bind("<Button-1>", lambda _, key=pose: self.select_pose(key))
            card.bind("<Return>", lambda _, key=pose: self.select_pose(key))
            card.bind("<Configure>", lambda event: self.render_card(event.widget))
            self.cards[pose] = card
        for row in range(1, 4):
            preview.rowconfigure(row, weight=1)

        footer = ttk.Frame(page)
        footer.pack(fill="x", pady=(12, 0))
        ttk.Label(footer, textvariable=self.status, wraplength=530, style="Muted.TLabel").pack(
            side="left", anchor="w")
        self.create_button = ttk.Button(footer, text=f"Create {self.role}", command=self.create,
                                        style="Accent.TButton")
        self.create_button.pack(side="right")
        ttk.Button(footer, text="Cancel", command=self.close).pack(side="right", padx=8)
        self.name_entry.focus_set()

    def layout_pose_controls(self, parent, *, horizontal):
        buttons = ttk.Frame(parent)
        buttons.pack(fill="x")
        for label, command in (("Import Idle PNG...", self.choose_idle),
                               ("Import 3 × 3 pose sheet...", self.choose_sheet)):
            ttk.Button(buttons, text=label, command=command).pack(
                side="left" if horizontal else "top", fill="x", pady=(0, 5),
                padx=(0, 6 if horizontal else 0))
        ttk.Label(parent, text="Use right-facing art. Click a tile to add a pose. Empty tiles use Idle.",
                  wraplength=385 if horizontal else 255, style="Muted.TLabel").pack(anchor="w")

    def layout_frames(self):
        actions = ttk.Frame(self.frame_page)
        actions.pack(fill="x", pady=(0, 8))
        ttk.Button(actions, text="Export PNG templates...", command=self.export_ranger_frames).pack(side="left")
        ttk.Button(actions, text="Import PNG frames...", command=self.import_ranger_frames).pack(
            side="left", padx=(7, 0))
        ttk.Label(self.frame_page, text="Edit the exported PNGs at their original size and keep the filenames.",
                  style="Muted.TLabel", wraplength=400).pack(anchor="w", pady=(0, 8))
        area = ttk.Frame(self.frame_page)
        area.pack(fill="both", expand=True)
        area.columnconfigure(1, weight=1)
        area.rowconfigure(0, weight=1)
        listing = ttk.Frame(area)
        listing.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        self.frame_list = tk.Listbox(listing, width=21, height=12, exportselection=False, bg=PANEL,
                                    fg=TEXT, selectbackground="#315e69", highlightthickness=1,
                                    highlightbackground=LINE, relief="flat", font=("Segoe UI", 10))
        scroll = ttk.Scrollbar(listing, command=self.frame_list.yview)
        self.frame_list.configure(yscrollcommand=scroll.set)
        self.frame_list.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.frame_list.bind("<<ListboxSelect>>", lambda _: self.preview_frame())
        self.frame_preview = tk.Canvas(area, width=180, height=150, bg=PANEL, highlightthickness=1,
                                       highlightbackground=LINE)
        self.frame_preview.grid(row=0, column=1, sticky="nsew")
        self.frame_preview.bind("<Configure>", lambda _: self.preview_frame())
        self.replace_frame_button = ttk.Button(area, text="Replace selected PNG...",
                                               command=self.replace_selected_frame)
        self.replace_frame_button.grid(row=1, column=1, sticky="ew", pady=(6, 0))

    def frame_mode(self):
        return self.art_tabs.select() == str(self.frame_page)

    def donor_color(self):
        return self.donor.get().split()[0].lower()

    def change_donor(self, _):
        self.new_donor = self.donor.get()
        self.refresh_templates()
        self.update_button()

    def set_slot(self):
        if self.use_stock_slot.get():
            self.extra_box.pack_forget()
            self.slot_box.pack(fill="x", pady=(0, 6), before=self.slot_note)
            self.note.set(f"Replaces the gameplay artwork for {self.slot.get()}.")
        else:
            self.slot_box.pack_forget()
            self.extra_box.pack(fill="x", pady=(0, 6), before=self.slot_note)
            if not self.extra_choice.get():
                self.note.set("All eight slots are in use. Select a character to edit.")
            else:
                notes = {"Ranger": "", "Enemy": "Uses Time Putty AI.", "Boss": "Uses Goldar's fight."}
                self.note.set(notes[self.role])
        if self.role == "Ranger":
            stock = self.use_stock_slot.get()
            target = self.extra_choices.get(self.extra_choice.get())
            self.move_picker.pack_forget()
            if stock:
                self.donor.set(self.slot.get())
            elif target:
                self.move_picker.pack(fill="x")
                existing = target in self.existing_rangers
                self.donor.set(f"{self.moves.get(target, 'red').title()} Ranger" if existing else self.new_donor)
                self.donor_box.configure(state="disabled" if existing else "readonly")
                if existing and not self.name.get().strip():
                    default = "Signal Ranger" if target == EXTRA_RANGERS[0].name else target
                    self.name.set(self.editor.character_labels.get(target, default))
        self.refresh_templates()
        self.update_button()

    def refresh_templates(self):
        stock = self.use_stock_slot.get()
        target = self.slot.get() if stock else self.extra_choices.get(self.extra_choice.get())
        donor = self.donor_color() if self.role == "Ranger" else ""
        key = stock, target, donor
        if key == self.frame_template_key:
            return
        self.frame_images = {}
        self.frame_templates = {}
        self.frame_template_key = key
        try:
            if stock:
                prefix = f"rangers/{donor}" if self.role == "Ranger" else self.stock_slots[target]
                names = self.editor.character_index.get(prefix, ())
                self.frame_templates = character_skins.slot_frames(self.owner.pack, names)
            elif target:
                self.frame_templates = character_creation.extra_ranger_templates(
                    self.folder, self.owner.pack, target, donor or "red")
        except DATA_ERRORS as error:
            self.error(error)
        self.show_frame_list()
        if self.frame_templates:
            if self.role == "Ranger":
                source = self.donor.get()
            elif self.role == "Boss":
                source = "Goldar"
            else:
                source = "Time Putty" if not stock else target
            self.status.set(f"{len(self.frame_templates)} PNG templates for {source}.")

    def show_frame_list(self, selected="idle_01.png"):
        self.frame_names = list(self.frame_templates)
        self.frame_list.delete(0, "end")
        for name in self.frame_names:
            self.frame_list.insert("end", ("✓ " if name in self.frame_images else "") + name)
        if self.frame_names:
            index = self.frame_names.index(selected) if selected in self.frame_templates else 0
            self.frame_list.selection_set(index)
            self.frame_list.see(index)
        self.preview_frame()

    def preview_frame(self):
        canvas = self.frame_preview
        canvas.delete("all")
        selected = self.frame_list.curselection()
        self.replace_frame_button.configure(state="normal" if selected else "disabled")
        if not selected:
            return
        name = self.frame_names[selected[0]]
        sprite = self.frame_templates[name]
        image = self.frame_images.get(name) or self.owner.pack.crop(sprite)
        width, height = max(40, canvas.winfo_width()), max(60, canvas.winfo_height())
        scale = min((width - 20) / image.width, (height - 36) / image.height, 4)
        art = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                           Image.Resampling.NEAREST)
        self.frame_photo = ImageTk.PhotoImage(art, master=self.window)
        canvas.create_image(width / 2, (height - 20) / 2, image=self.frame_photo)
        canvas.create_text(width / 2, height - 13, text=f"{image.width} × {image.height} px", fill=MUTED)

    def export_ranger_frames(self):
        if not self.frame_templates:
            return
        destination = filedialog.askdirectory(parent=self.window, title="Choose where to export PNG templates")
        if not destination:
            return
        if self.role == "Ranger":
            label = self.donor_color() + "-ranger"
        elif self.role == "Boss":
            label = "goldar"
        else:
            label = self.slot.get() if self.use_stock_slot.get() else "time-putty"
        folder = Path(destination) / f"{label.lower().replace(' ', '-').replace('(', '').replace(')', '')}-frames"
        try:
            if any((folder / name).exists() for name in self.frame_templates):
                raise ValueError("That folder already contains templates. Choose another destination.")
            count = character_skins.export_templates(self.owner.pack, self.frame_templates, folder)
            self.status.set(f"Exported {count} frames to {folder.name}.")
        except DATA_ERRORS as error:
            self.error(error)

    def import_ranger_frames(self):
        if not self.frame_templates:
            return
        directory = filedialog.askdirectory(parent=self.window, title="Choose the folder of edited PNG frames")
        if not directory:
            return
        try:
            legacy_names = set()
            if self.role == "Ranger":
                names = self.editor.character_index.get(f"rangers/{self.donor_color()}", ())
                legacy_names = {PurePosixPath(name).name + ".png" for name in names}
            self.frame_images = character_skins.read_png_frames(self.frame_templates, Path(directory),
                                                               ignore=legacy_names)
            self.name_from_file(directory)
            self.show_frame_list()
            self.status.set(f"Loaded {len(self.frame_images)} frames. Other frames keep their current art.")
            self.update_button()
        except DATA_ERRORS as error:
            self.error(error)

    def replace_selected_frame(self):
        selected = self.frame_list.curselection()
        if not selected:
            return
        name = self.frame_names[selected[0]]
        path = filedialog.askopenfilename(parent=self.window, title=f"Select artwork for {name}",
                                          filetypes=[("PNG image", "*.png")])
        if not path:
            return
        try:
            self.frame_images[name] = character_skins.read_frame_png(Path(path), self.frame_templates[name])
            self.show_frame_list(name)
            self.status.set(f"Loaded {name}.")
            self.update_button()
        except DATA_ERRORS as error:
            self.error(error)

    def choose_idle(self):
        self.select_pose("idle")

    def select_pose(self, key):
        self.active_pose = key
        self.render()
        self.choose_pose()

    def render(self):
        for card in self.cards.values():
            self.render_card(card)
        self.update_button()

    def render_card(self, card):
        key = next((key for key, widget in self.cards.items() if widget is card), None)
        if key is None:
            return
        card.delete("all")
        card.configure(highlightbackground=ACCENT if key == self.active_pose else LINE,
                       highlightcolor=ACCENT)
        width, height = max(60, card.winfo_width()), max(65, card.winfo_height())
        image = self.art.get(key)
        if image is not None:
            factor = min((width - 22) / image.width, (height - 29) / image.height)
            pixels = image.resize((max(1, round(image.width * factor)), max(1, round(image.height * factor))),
                                  Image.Resampling.NEAREST)
            self.thumbnails[key] = ImageTk.PhotoImage(pixels, master=self.window)
            card.create_image(width / 2, (height - 21) / 2, image=self.thumbnails[key])
        else:
            text = "Uses Idle" if key != "idle" and "idle" in self.art else "+"
            card.create_text(width / 2, (height - 20) / 2, text=text, fill=MUTED, font=("Segoe UI", 10))
        card.create_text(width / 2, height - 12, text=character_creation.POSES[key],
                         fill=ACCENT if key == self.active_pose else TEXT, font=("Segoe UI", 9))

    def update_button(self):
        target = self.use_stock_slot.get() or self.extra_choice.get() in self.extra_choices
        has_art = bool(self.frame_images) if self.frame_mode() else "idle" in self.art
        ready = target and bool(self.name.get().strip()) and has_art
        self.create_button.state(["!disabled"] if ready else ["disabled"])

    def choose_pose(self):
        file = filedialog.askopenfilename(parent=self.window, title="Choose a transparent PNG",
                                          filetypes=[("PNG image", "*.png")])
        if not file:
            return
        try:
            self.art[self.active_pose] = character_creation.trim_art(character_creation.read_png(Path(file)))
            if self.active_pose == "idle":
                self.name_from_file(file)
            self.status.set(f"Loaded {character_creation.POSES[self.active_pose]} artwork.")
            self.render()
        except (OSError, ValueError) as error:
            self.error(error)

    def choose_sheet(self):
        file = filedialog.askopenfilename(parent=self.window, title="Choose a PNG with a 3 × 3 pose grid",
                                          filetypes=[("PNG image", "*.png")])
        if not file:
            return
        try:
            self.art = character_creation.read_sheet(Path(file))
            self.name_from_file(file)
            self.status.set(f"Loaded {len(self.art)} poses.")
            self.render()
        except (OSError, ValueError) as error:
            self.error(error)

    def name_from_file(self, file):
        if not self.name.get().strip():
            self.name.set(Path(file).stem.replace("_", " ").replace("-", " ").strip())

    def create(self):
        name = self.name.get().strip()
        stock = self.use_stock_slot.get()
        slot = self.slot.get() if stock else self.extra_choices.get(self.extra_choice.get())
        if slot is None:
            return
        phase = self.phases.get(self.spawn_at.get())
        if phase is not None and not self.editor.commit():
            return
        folder = modding.mod_files(self.editor.mod)
        occupied = slot in self.editor.character_labels or not stock and (folder / EXTRA_SLOTS[slot].idle).is_file()
        if occupied and not messagebox.askyesno(
                "Replace character artwork", f"Replace the current design in the {slot} slot?",
                parent=self.window):
            return
        self.window.configure(cursor="watch")
        self.window.update_idletasks()
        try:
            if stock:
                if self.frame_mode():
                    frames = {self.frame_templates[key]: image for key, image in self.frame_images.items()}
                else:
                    frames = character_creation.make_frames(self.owner.pack, self.editor.character_index,
                                                            slot, self.art)
                checked, labels = character_creation.install_skin(
                    self.owner.destination, self.owner.previous, self.owner.pack, frames, slot, name,
                    folder.parent / "character-labels.json")
                count = len(frames)
            else:
                checked, labels, count = character_creation.install_extra(
                    folder, self.owner.pack, self.owner.previous, slot, name, self.art,
                    donor=self.donor_color(), frame_images=self.frame_images if self.frame_mode() else None)
            self.editor.load_character_pack(self.editor.mod)
        except DATA_ERRORS as error:
            self.error(error)
            return
        finally:
            self.window.configure(cursor="")
        self.owner.pack, self.owner.previous = checked, checked.raw
        self.editor.character_labels = labels
        self.editor.native_enemy = modding.native_enemy_enabled(self.editor.mod)
        self.editor.native_boss = modding.native_boss_enabled(self.editor.mod)
        self.owner.native_enemy.set(self.editor.native_enemy)
        self.editor.preview_key = None
        placed = phase is not None and self.editor.add_enemy(enemy_type=slot, phase=phase)
        if not placed:
            self.editor.refresh(self.editor.selection)
        self.close()
        feedback = f"Created {name} with {count} animation frames."
        if placed:
            self.owner.window.destroy()
            feedback += " Spawn added. Select Place on map to move it."
        else:
            self.owner.configure_slots(slot)
            self.owner.refresh()
            self.owner.info.set(feedback)
        self.editor.status.set(feedback)

    def close(self):
        self.window.destroy()
        self.owner.window.grab_set()

    def error(self, error):
        messagebox.showerror("Create a character", str(error), parent=self.window)



def main():
    parser = argparse.ArgumentParser(description="Rita's Rewind Content Editor")
    parser.add_argument("--mod", type=mod_name, help="mod to open")
    args = parser.parse_args()
    root = tk.Tk()
    root.withdraw()
    try:
        modding.ensure_game(root)
        LevelEditor(root, args.mod)
    except DATA_ERRORS as error:
        messagebox.showerror("Could not open editor", str(error), parent=root)
        root.destroy()
        return
    root.deiconify()
    root.mainloop()


if __name__ == "__main__":
    main()

