"""Editable preview for a cutscene: the current step, its portraits, and its line."""

from __future__ import annotations

import copy
import json
import re
import struct
import zipfile
from pathlib import PurePosixPath

import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageTk

import locale_text
import modding
from sprite_assets import SpritePack


CANVAS_W, CANVAS_H = 680, 280
PLATE_TOP = 176
PRIMARY = ("dialog", "bubble", "episode_title", "title_card", "background",
           "fade_to_black", "fade_from_black")
COLOR_TAG = re.compile(r"</?color(?:\s*=\s*[^>]+)?>", re.IGNORECASE)
LABELS = {
    "dialog": "Dialog",
    "bubble": "Speech bubble",
    "episode_title": "Episode title",
    "title_card": "Title card",
    "background": "Background",
    "fade_to_black": "Fade to black",
    "fade_from_black": "Fade from black",
    "delay": "Wait",
    "music": "Music",
    "script": "Script",
    "camera": "Camera",
    "waves_enabled": "Waves",
    "load_next_level": "Next level",
    "roll_credits": "Credits",
    "collect": "Collect",
    "morph_teens": "Morph",
    "freeze_game": "Freeze",
    "play_sound_id": "Sound",
    "text": "Line",
    "header": "Header",
    "title": "Title",
    "location": "Location",
    "left": "Left",
    "right": "Right",
    "speaker": "Speaker",
    "focused": "Speaking",
}
_CATALOG = None


def repair(text: str) -> str:
    """Fix the comma mistakes in the shipped cutscene files."""
    text = re.sub(r"\}\s*,\s*\}\s*\{", "},{", text)
    text = re.sub(r",(\s*[\]}])", r"\1", text)
    text = re.sub(r"\}(\s*)\{", r"},\1{", text)
    return text


def loads(text: str):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return json.loads(repair(text))


def is_cutscene(data) -> bool:
    return isinstance(data, dict) and isinstance(data.get("steps"), list)


def dump(data, indent: str) -> str:
    return json.dumps(data, ensure_ascii=False, indent=indent, allow_nan=False) + "\n"


def speaker_label(name: str) -> str:
    return name.removeprefix("dialog_").replace("_", " ").title()


def label_for(key: str) -> str:
    return LABELS.get(key, key.replace("_", " ").capitalize())


def primary(step):
    if not isinstance(step, dict):
        return None
    for key in PRIMARY:
        if key in step:
            return key
    return None


def plain_line(text: str) -> str:
    return COLOR_TAG.sub("", text)


def step_title(step, index: int, line=None) -> str:
    def show(text: str) -> str:
        if line is not None:
            text = line(text)
        return plain_line(text)

    number = f"{index + 1}. "
    if not isinstance(step, dict) or not step:
        return number + "Step"
    key = primary(step) or next((name for name in step if name != "delay"), "delay")
    detail = ""
    value = step.get(key)
    if isinstance(value, dict):
        quote = show(str(value["text"])) if isinstance(value.get("text"), str) else ""
        sides = [speaker_label(str(value[name])) for name in ("left", "right") if value.get(name)]
        if sides:
            detail = " / ".join(sides)
        elif value.get("speaker"):
            detail = speaker_label(str(value["speaker"]))
        elif value.get("title"):
            detail = show(str(value["title"]))
        if quote:
            detail = f"{detail}: {quote}" if detail else quote
    elif isinstance(value, str) and value:
        detail = show(value)
    if len(detail) > 32:
        detail = detail[:31] + "…"
    return number + label_for(key) + (f" — {detail}" if detail else "")


def catalog():
    global _CATALOG
    if _CATALOG is not None:
        return _CATALOG
    speakers, pack = {}, None
    try:
        with zipfile.ZipFile(modding.SOURCE) as archive:
            pack = SpritePack(archive.read("sprites/global.sprite"))
            for name in archive.namelist():
                if not (name.startswith("anims/cutscenes/dialog_") and name.endswith(".json")):
                    continue
                try:
                    data = json.loads(archive.read(name))
                except json.JSONDecodeError:
                    continue
                sprite = next((frame.get("sprite") for frame in data.get("sprites", [])
                               if isinstance(frame, dict) and frame.get("sprite")), None)
                speakers[PurePosixPath(name).stem] = sprite
    except (OSError, KeyError, ValueError, struct.error, StopIteration, zipfile.BadZipFile):
        pack = None
    _CATALOG = (speakers, pack)
    return _CATALOG


class CutscenePreview(ttk.Frame):
    def __init__(self, master, on_change, on_status=None, locale_source=None):
        super().__init__(master)
        self.on_change = on_change
        self.on_status = on_status or (lambda _message: None)
        self.locale_source = locale_source
        self.lines = None
        self.data = None
        self.index = 0
        self.changed = False
        self.history = []
        self.suspend = 0
        self._armed = None
        self.photos = {}
        self.speakers, self.sprite_pack = {}, None
        self._catalog_loaded = False
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        side = ttk.Frame(self)
        side.grid(row=0, column=0, rowspan=2, sticky="ns", padx=(0, 10))
        side.rowconfigure(0, weight=1)
        side.columnconfigure(0, weight=1)
        self.steps = tk.Listbox(side, width=32, exportselection=False, activestyle="none",
                                bg="#1a2432", fg="#edf2f9", selectbackground="#31616b",
                                highlightthickness=0, relief="flat", font=("Segoe UI", 10))
        scroll = ttk.Scrollbar(side, command=self.steps.yview)
        self.steps.configure(yscrollcommand=scroll.set)
        self.steps.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.steps.bind("<<ListboxSelect>>", self.choose)
        actions = ttk.Frame(side)
        actions.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        for label, action in (("Add dialog", self.add_dialog), ("Duplicate", self.duplicate),
                              ("Move up", self.move_up), ("Move down", self.move_down),
                              ("Remove", self.remove)):
            ttk.Button(actions, text=label, command=action).pack(fill="x", pady=(0, 4))
        self.canvas = tk.Canvas(self, width=CANVAS_W, height=CANVAS_H, bg="#101620",
                                highlightthickness=0)
        self.canvas.grid(row=0, column=1, sticky="nsew")
        self.form = ttk.Frame(self)
        self.form.grid(row=1, column=1, sticky="ew", pady=(8, 0))
        self.form.columnconfigure(1, weight=1)

    @property
    def active(self) -> bool:
        return self.data is not None

    def load(self, data) -> None:
        self.ensure_catalog()
        self.data = data
        self.index = 0
        self.changed = False
        self.history.clear()
        self._armed = None
        self.fill()
        self.show()

    def clear(self) -> None:
        self.data = None
        self.changed = False
        self.history.clear()
        self._armed = None
        self.steps.delete(0, "end")
        self.canvas.delete("all")
        for child in self.form.winfo_children():
            child.destroy()

    def undo(self) -> None:
        if self._armed is not None and self._armed[0] != self.data:
            self.data, self.index = copy.deepcopy(self._armed[0]), self._armed[1]
            self._armed = None
        elif self.history:
            self.data, self.index = self.history.pop()
        else:
            return
        self.touch()
        self.fill()
        self.show()

    def choose(self, _event=None) -> None:
        if self.suspend:
            return
        selected = self.steps.curselection()
        if not selected or selected[0] == self.index:
            return
        self.disarm()
        self.index = selected[0]
        self.show()

    def add_dialog(self) -> None:
        steps = self._steps()
        if steps is None:
            return
        names = sorted(self.speakers)
        left = "dialog_rita_robo" if "dialog_rita_robo" in self.speakers else (names[0] if names else "dialog_rita_robo")
        right = "dialog_red_ranger" if "dialog_red_ranger" in self.speakers else (names[1] if len(names) > 1 else left)
        self.remember()
        steps.insert(self.index + 1 if steps else 0, {
            "dialog": {"text": "", "left": left, "right": right, "focused": 1},
        })
        self.index = min(self.index + 1, len(steps) - 1)
        self.touch()
        self.fill()
        self.show()

    def duplicate(self) -> None:
        steps = self._steps()
        if not steps:
            return
        self.remember()
        steps.insert(self.index + 1, copy.deepcopy(steps[self.index]))
        self.index += 1
        self.touch()
        self.fill()
        self.show()

    def move_up(self) -> None:
        self._move(-1)

    def move_down(self) -> None:
        self._move(1)

    def remove(self) -> None:
        steps = self._steps()
        if not steps:
            return
        self.remember()
        del steps[self.index]
        self.index = min(self.index, max(0, len(steps) - 1))
        self.touch()
        self.fill()
        self.show()

    def fill(self) -> None:
        steps = self._steps() or []
        self.suspend += 1
        try:
            self.steps.delete(0, "end")
            for index, step in enumerate(steps):
                self.steps.insert("end", step_title(step, index, self.display_text))
            if steps:
                self.index = max(0, min(self.index, len(steps) - 1))
                self.steps.selection_clear(0, "end")
                self.steps.selection_set(self.index)
                self.steps.activate(self.index)
                self.steps.see(self.index)
        finally:
            self.suspend -= 1

    def show(self) -> None:
        self.draw()
        self.suspend += 1
        try:
            self.build_form()
        finally:
            self.suspend -= 1

    def ensure_catalog(self) -> None:
        if self._catalog_loaded:
            return
        self.speakers, self.sprite_pack = catalog()
        self._catalog_loaded = True

    def draw(self) -> None:
        self.canvas.delete("all")
        self.canvas.configure(bg="#101620")
        step = self.current()
        if not isinstance(step, dict):
            self.canvas.create_text(CANVAS_W / 2, CANVAS_H / 2, fill="#a2b3c7",
                                    text="This cutscene has no steps.", font=("Segoe UI", 13))
            return
        key = primary(step)
        value = step.get(key) if key else None
        if key == "dialog" and isinstance(value, dict):
            focus = value.get("focused")
            self.draw_portrait(value.get("left"), 36, focus in (None, 1))
            self.draw_portrait(value.get("right"), CANVAS_W - 36, focus in (None, 2), anchor="e")
            self.draw_plate(value.get("text", ""))
        elif key == "bubble" and isinstance(value, dict):
            self.draw_portrait(value.get("speaker"), 36, True)
            self.draw_plate(value.get("text", ""))
        elif key == "episode_title" and isinstance(value, dict):
            self.draw_card(value.get("header", ""), value.get("title", ""), value.get("location", ""))
        elif key == "title_card":
            self.draw_card("", value if isinstance(value, str) else "", "")
        elif key in {"fade_to_black", "fade_from_black"}:
            self.canvas.configure(bg="#05070b" if key == "fade_to_black" else "#101620")
            self.canvas.create_text(CANVAS_W / 2, CANVAS_H / 2, fill="#edf2f9",
                                    text=label_for(key), font=("Segoe UI", 18))
            return
        else:
            self.canvas.create_text(CANVAS_W / 2, CANVAS_H / 2, fill="#edf2f9",
                                    text=step_title(step, self.index, self.display_text), font=("Segoe UI", 16))

    def draw_portrait(self, name, x, bright, anchor="w") -> None:
        photo = self.portrait(name) if isinstance(name, str) else None
        if photo is None:
            self.canvas.create_text(x, 120, anchor=anchor, fill="#a2b3c7",
                                    text=speaker_label(name) if isinstance(name, str) and name else "No portrait",
                                    font=("Segoe UI", 12))
            return
        self.canvas.create_image(x, 16, image=photo, anchor="nw" if anchor == "w" else "ne")
        if not bright:
            width, height = photo.width(), photo.height()
            left = x if anchor == "w" else x - width
            self.canvas.create_rectangle(left, 16, left + width, 16 + height, fill="#101620", stipple="gray50", outline="")
        caption_x = x if anchor == "w" else x
        self.canvas.create_text(caption_x, 158, anchor=anchor, fill="#f0be75" if bright else "#a2b3c7",
                                text=speaker_label(name) if isinstance(name, str) else "", font=("Segoe UI", 10))

    def draw_plate(self, text) -> None:
        shown = plain_line(self.display_text(text)) or "…"
        self.canvas.create_rectangle(16, PLATE_TOP, CANVAS_W - 16, CANVAS_H - 12, fill="#1a2432", outline="#6edbd3")
        self.canvas.create_text(32, PLATE_TOP + 18, anchor="nw", fill="#edf2f9", text=shown, width=CANVAS_W - 64,
                                font=("Segoe UI", 12))

    def draw_card(self, header, title, location) -> None:
        if header:
            self.canvas.create_text(CANVAS_W / 2, 90, fill="#f0be75",
                                    text=plain_line(self.display_text(header)), font=("Segoe UI", 12))
        self.canvas.create_text(CANVAS_W / 2, 150, fill="#edf2f9",
                                text=plain_line(self.display_text(title)) or "…",
                                width=CANVAS_W - 80, font=("Segoe UI", 22), justify="center")
        if location:
            self.canvas.create_text(CANVAS_W / 2, 220, fill="#a2b3c7",
                                    text=plain_line(self.display_text(location)), font=("Segoe UI", 12))

    def portrait(self, name):
        sprite_name = self.speakers.get(name)
        if not sprite_name or self.sprite_pack is None:
            return None
        cached = self.photos.get(sprite_name)
        if cached is not None:
            return cached
        sprite = self.sprite_pack.get(sprite_name)
        if sprite is None:
            return None
        image = self.sprite_pack.crop(sprite)
        scale = min(1, 140 / max(1, image.height), 200 / max(1, image.width))
        if scale < 1:
            image = image.resize((max(1, int(image.width * scale)), max(1, int(image.height * scale))),
                                 Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(image)
        self.photos[sprite_name] = photo
        return photo

    def build_form(self) -> None:
        for child in self.form.winfo_children():
            child.destroy()
        self._row = 0
        step = self.current()
        if not isinstance(step, dict):
            ttk.Label(self.form, text="Add a dialog step to start this cutscene.", style="Muted.TLabel").grid(
                row=0, column=0, sticky="w")
            return
        key = primary(step)
        if key is not None:
            value = step.get(key)
            if isinstance(value, dict):
                self.add_object(value)
            elif isinstance(value, str):
                self.add_text(step, key, long=True)
            elif isinstance(value, bool):
                self.add_bool(step, key)
            elif isinstance(value, (int, float)):
                self.add_number(step, key, remove=False)
        self.add_number(step, "delay", remove=True)
        extra = [name for name in step if name not in {key, "delay"}]
        if extra:
            ttk.Label(self.form, text="Also in this step: " + ", ".join(extra) + ". Edit those under Fields.",
                      style="Muted.TLabel", wraplength=520).grid(
                row=self._row, column=0, columnspan=2, sticky="w", pady=(4, 0))

    def add_object(self, value: dict) -> None:
        known = set()
        for key in ("text", "header", "title", "location"):
            if isinstance(value.get(key), str):
                self.add_text(value, key, long=key == "text")
                known.add(key)
        for key in ("left", "right", "speaker"):
            if isinstance(value.get(key), str):
                self.add_speaker(value, key)
                known.add(key)
        if isinstance(value.get("focused"), int) and not isinstance(value.get("focused"), bool):
            self.add_focus(value)
            known.add("focused")
        nested = []
        for key, item in value.items():
            if key in known:
                continue
            if isinstance(item, str):
                self.add_text(value, key, long=False)
            elif isinstance(item, bool):
                self.add_bool(value, key)
            elif isinstance(item, (int, float)):
                self.add_number(value, key, remove=False)
            else:
                nested.append(key)
        if nested:
            ttk.Label(self.form, text="Nested values stay under Fields: " + ", ".join(nested) + ".",
                      style="Muted.TLabel", wraplength=520).grid(
                row=self._row, column=0, columnspan=2, sticky="w", pady=(2, 0))
            self._row += 1

    def add_text(self, holder, key, long: bool) -> None:
        current = holder.get(key, "")
        shown = self.display_text(current)
        if long:
            widget = tk.Text(self.form, height=3, wrap="word", undo=True, bg="#1a2432", fg="#edf2f9",
                             insertbackground="#edf2f9", selectbackground="#31616b", font=("Segoe UI", 10),
                             padx=6, pady=4, relief="flat", highlightthickness=0)
            widget.insert("1.0", shown)
            widget.bind("<KeyRelease>", lambda _event, box=widget, holder=holder, key=key: self.write_text(box, holder, key))
            widget.bind("<FocusIn>", self.arm)
            widget.bind("<FocusOut>", self.disarm)
        else:
            variable = tk.StringVar(value=shown)
            widget = ttk.Entry(self.form, textvariable=variable)
            widget.bind("<FocusIn>", self.arm)
            widget.bind("<FocusOut>", lambda _event, var=variable, holder=holder, key=key: self.write_entry(var, holder, key))
        self.place(label_for(key), widget)
        if isinstance(current, str) and current.startswith("str_") and shown != current:
            ttk.Label(self.form, text=f"English text for {current}. Change the sentence to use your own line.",
                      style="Muted.TLabel", wraplength=520).grid(
                row=self._row, column=1, sticky="w", pady=(0, 4))
            self._row += 1

    def add_speaker(self, holder, key) -> None:
        current = holder.get(key, "")
        names = sorted(set(self.speakers) | ({current} if current else set()))
        variable = tk.StringVar(value=current)
        widget = ttk.Combobox(self.form, textvariable=variable, values=names)
        widget.bind("<FocusIn>", self.arm)
        widget.bind("<<ComboboxSelected>>", lambda _event, var=variable, holder=holder, key=key: self.write_entry(var, holder, key))
        widget.bind("<FocusOut>", lambda _event, var=variable, holder=holder, key=key: self.write_entry(var, holder, key))
        self.place(label_for(key), widget)

    def add_focus(self, holder) -> None:
        variable = tk.IntVar(value=int(holder.get("focused", 1)))
        frame = ttk.Frame(self.form)
        ttk.Radiobutton(frame, text="Left", value=1, variable=variable,
                        command=lambda: self.write_focus(holder, variable)).pack(side="left", padx=(0, 10))
        ttk.Radiobutton(frame, text="Right", value=2, variable=variable,
                        command=lambda: self.write_focus(holder, variable)).pack(side="left")
        self.place("Speaking", frame)

    def add_bool(self, holder, key) -> None:
        variable = tk.BooleanVar(value=bool(holder.get(key)))
        widget = ttk.Checkbutton(self.form, variable=variable, command=lambda: self.write_bool(holder, key, variable))
        self.place(label_for(key), widget)

    def add_number(self, holder, key, remove: bool) -> None:
        current = holder.get(key, "")
        variable = tk.StringVar(value="" if current == "" else str(current))
        widget = ttk.Entry(self.form, textvariable=variable, width=12)
        widget.bind("<FocusIn>", self.arm)
        widget.bind("<FocusOut>", lambda _event, var=variable, holder=holder, key=key, remove=remove: self.write_number(var, holder, key, remove))
        widget.bind("<Return>", lambda _event, var=variable, holder=holder, key=key, remove=remove: self.write_number(var, holder, key, remove))
        self.place(label_for(key), widget)

    def place(self, label, widget) -> None:
        ttk.Label(self.form, text=label).grid(row=self._row, column=0, sticky="nw", padx=(0, 8), pady=3)
        widget.grid(row=self._row, column=1, sticky="ew", pady=3)
        self._row += 1

    def write_text(self, box, holder, key) -> None:
        if self.suspend:
            return
        value = self.replacement(holder, key, box.get("1.0", "end-1c"))
        if value is None:
            return
        holder[key] = value
        self.touch()
        self.draw()
        self.retitle()

    def write_entry(self, variable, holder, key) -> None:
        if self.suspend:
            return
        value = self.replacement(holder, key, variable.get())
        if value is None:
            self.disarm()
            return
        self.disarm()
        self.remember()
        holder[key] = value
        self.touch()
        self.draw()
        self.retitle()

    def display_text(self, value) -> str:
        self.ensure_lines()
        if isinstance(value, str) and value.startswith("str_") and self.lines is not None:
            found = self.lines.get(value)
            if found:
                return found
        return value if isinstance(value, str) else ""

    def replacement(self, holder, key, typed: str):
        stored = holder.get(key, "")
        if isinstance(stored, str) and stored.startswith("str_"):
            self.ensure_lines()
            translated = self.lines.get(stored) if self.lines is not None else None
            if typed == stored or (translated is not None and typed == translated):
                return None
        if stored == typed:
            return None
        return typed

    def ensure_lines(self) -> None:
        if self.lines is not None:
            return
        raw = b""
        try:
            if self.locale_source is not None:
                raw = self.locale_source()
            else:
                with zipfile.ZipFile(modding.SOURCE) as archive:
                    raw = archive.read("strings/locale.strings")
        except (OSError, KeyError, ValueError, struct.error, zipfile.BadZipFile):
            raw = b""
        try:
            self.lines = locale_text.EnglishLines(raw)
        except (struct.error, UnicodeDecodeError, ValueError, IndexError):
            self.lines = locale_text.EnglishLines(b"")

    def write_focus(self, holder, variable) -> None:
        if self.suspend:
            return
        value = int(variable.get())
        if holder.get("focused") == value:
            return
        self.remember()
        holder["focused"] = value
        self.touch()
        self.draw()

    def write_bool(self, holder, key, variable) -> None:
        if self.suspend:
            return
        value = bool(variable.get())
        if holder.get(key) is value:
            return
        self.remember()
        holder[key] = value
        self.touch()

    def write_number(self, variable, holder, key, remove: bool) -> None:
        if self.suspend:
            return
        text = variable.get().strip()
        if text == "":
            if not remove or key not in holder:
                self.disarm()
                return
            self.disarm()
            self.remember()
            holder.pop(key, None)
        else:
            try:
                value = float(text) if any(mark in text for mark in ".eE") else int(text)
            except ValueError:
                self.on_status(f"{label_for(key)} needs a number.")
                return
            if holder.get(key) == value:
                self.disarm()
                return
            self.disarm()
            self.remember()
            holder[key] = value
        self.touch()
        self.retitle()

    def retitle(self) -> None:
        steps = self._steps()
        if not steps or not (0 <= self.index < len(steps)):
            return
        self.suspend += 1
        try:
            self.steps.delete(self.index)
            self.steps.insert(self.index, step_title(steps[self.index], self.index, self.display_text))
            self.steps.selection_set(self.index)
            self.steps.activate(self.index)
        finally:
            self.suspend -= 1

    def current(self):
        steps = self._steps()
        if steps and 0 <= self.index < len(steps):
            return steps[self.index]
        return None

    def _steps(self):
        if isinstance(self.data, dict) and isinstance(self.data.get("steps"), list):
            return self.data["steps"]
        return None

    def _move(self, offset: int) -> None:
        steps = self._steps()
        target = self.index + offset
        if not steps or not (0 <= target < len(steps)):
            return
        self.remember()
        steps[self.index], steps[target] = steps[target], steps[self.index]
        self.index = target
        self.touch()
        self.fill()
        self.show()

    def remember(self) -> None:
        self.disarm()
        if self.data is None:
            return
        self.history.append((copy.deepcopy(self.data), self.index))
        del self.history[:-40]

    def arm(self, _event=None) -> None:
        if self.data is None or self._armed is not None or self.suspend:
            return
        self._armed = (copy.deepcopy(self.data), self.index)

    def disarm(self, _event=None) -> None:
        if self._armed is None:
            return
        snapshot, index = self._armed
        self._armed = None
        if snapshot != self.data:
            self.history.append((snapshot, index))
            del self.history[:-40]

    def touch(self) -> None:
        self.changed = True
        self.on_change()
