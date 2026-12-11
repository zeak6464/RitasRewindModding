"""Browse and author archive entries for one local mod."""

from __future__ import annotations

from io import BytesIO
import copy
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import struct
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import zipfile

from PIL import Image

import cutscene_preview
import json_fields
import locale_text
import media_preview
import modding
from sprite_assets import SpritePack


TEXT_EXTENSIONS = {".json", ".lua", ".txt", ".shader", ".fnt", ".xml", ".md", ".csv"}
TEXT_LIMIT = 4 * 1024 * 1024
FILTERS = {
    "All assets": lambda path: True,
    "Stages and scripts": lambda path: path.startswith("levels/"),
    "Rangers": lambda path: path.startswith("anims/rangers/") or "ranger" in path,
    "Enemies": lambda path: path.startswith("anims/enemies/"),
    "Bosses": lambda path: path.startswith("anims/bosses/") or "boss" in path,
    "Zords and models": lambda path: path.startswith("gltf/") or "zord" in path,
    "Sprites": lambda path: path.startswith("sprites/"),
    "Props and effects": lambda path: path.startswith(("props/", "particles/")),
    "Text and fonts": lambda path: path.startswith(("strings/", "fonts/", "properties/credits/")),
    "Audio and video": lambda path: path.startswith(("audio/", "stream/", "video/")),
}
SPRITE_NAME = re.compile(r"[a-z0-9_-]+(?:/[a-z0-9_-]+)+")
ASSET_ERRORS = (OSError, ValueError, KeyError, struct.error, StopIteration, zipfile.BadZipFile)


class Assets:
    def __init__(self, name):
        self.mod = name
        self.directory = modding.mod_files(name)
        with zipfile.ZipFile(modding.SOURCE) as archive:
            self.base = {entry.filename: entry.file_size for entry in archive.infolist()
                         if not entry.is_dir()}
        self.base_case = {path.casefold(): path for path in self.base}

    def path(self, name):
        path = PurePosixPath(name)
        if (not path.parts or path.is_absolute() or path.as_posix() != name or
                any(part in (".", "..") or os.path.isreserved(part) for part in path.parts) or
                any(character in '<>:"\\|?*' or ord(character) < 32 for character in name)):
            raise ValueError("Enter a relative archive path such as levels/my_stage.json.")
        existing = self.base_case.get(name.casefold())
        if existing is not None and name != existing:
            raise ValueError(f"Use the archive spelling: {existing}")
        destination = self.directory.joinpath(*path.parts)
        if not destination.resolve().is_relative_to(self.directory.resolve()):
            raise ValueError("The asset path must stay inside the mod folder.")
        return destination

    def names(self):
        overrides = {path.relative_to(self.directory).as_posix() for path in self.directory.rglob("*")
                     if path.is_file()}
        return [(name, "Modified" if name in self.base else "Added") if name in overrides
                else (name, "Stock") for name in sorted(self.base.keys() | overrides)]

    def signature(self, name):
        path = self.path(name)
        if not path.exists():
            return None
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size

    def size(self, name):
        path = self.path(name)
        return path.stat().st_size if path.is_file() else self.base[name]

    def copy_to(self, name, output):
        path = self.path(name)
        if path.is_file():
            with path.open("rb") as source:
                shutil.copyfileobj(source, output)
        else:
            with zipfile.ZipFile(modding.SOURCE) as archive, archive.open(name) as source:
                shutil.copyfileobj(source, output)

    def read(self, name):
        output = BytesIO()
        self.copy_to(name, output)
        return output.getvalue()

    def update(self, name, expected, write, *, create=False):
        destination = self.path(name)
        if create and (name in self.base or destination.exists()):
            raise FileExistsError(f"An asset already uses {name}.")
        if self.signature(name) != expected:
            raise ValueError(f"{name} changed on disk. Reload it first.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=destination.parent.parent,
                                         prefix=".asset-", delete=False) as staging:
            temporary = Path(staging.name)
        try:
            with temporary.open("wb") as output:
                write(output)
            if self.signature(name) != expected:
                raise ValueError(f"{name} changed on disk. Reload it first.")
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

    def new_sprite(self, bank, name, png):
        if not SPRITE_NAME.fullmatch(name):
            raise ValueError("Use a name like backgrounds/my_stage or mod/my_sprite.")
        expected = self.signature(bank)
        original = self.read(bank)
        pack = SpritePack(original)
        with Image.open(png) as art:
            if art.format != "PNG":
                raise ValueError("Choose a PNG image.")
            raw = pack.add_sprite(name, art)
            checked = SpritePack(raw)
            if checked.crop(checked.get(name)).tobytes() != art.convert("RGBA").tobytes():
                raise ValueError("The new sprite did not pass the pixel check.")
        self.update(bank, expected, lambda output: output.write(raw))

    def stage_to_slot(self, source, slot):
        if not (source.startswith("levels/") and slot.startswith("levels/") and slot in self.base):
            raise ValueError("Choose a level file and an existing route slot.")
        data = self.read(source)
        level = json.loads(data)
        if not isinstance(level, dict) or not isinstance(level.get("waves"), list):
            raise ValueError("The selected file is not a brawler stage.")
        routes = modding.stage_routes(self.mod)
        routes[slot] = source
        modding.set_stage_routes(self.mod, routes)

    def clear_slot(self, slot):
        routes = modding.stage_routes(self.mod)
        if slot in routes:
            del routes[slot]
            modding.set_stage_routes(self.mod, routes)


class AssetEditor:
    def __init__(self, editor, select=None):
        self.editor = editor
        self.assets = Assets(editor.mod)
        self.window = tk.Toplevel(editor.root)
        self.window.transient(editor.root)
        self.window.title(f"Game assets • {editor.mod}")
        self.window.geometry("1180x760")
        self.window.minsize(960, 620)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.name = None
        self.dirty = False
        self.expected = None
        self.encoding = "utf-8"
        self.document_indent = "\t"
        self._switching = 0
        self.shown = "Source"
        self.preview_ready = False
        self.preview_kind = None
        self.edit_source = None
        self._banks = {}
        self._bank_sig = {}
        self._string_keys = None
        self.status = tk.StringVar(value="Select an archive file.")
        self.group = tk.StringVar(value="All assets")
        self.query = tk.StringVar()
        self.current = tk.StringVar(value="Asset contents")
        self.opened_stage = None
        self.make_ui()
        self.refresh()
        if select:
            self.focus_asset(select)
        self.window.grab_set()

    def make_ui(self):
        content = ttk.Frame(self.window, padding=14)
        content.pack(fill="both", expand=True)
        header = ttk.Frame(content)
        header.pack(fill="x", pady=(0, 11))
        ttk.Label(header, text="Game assets", style="Title.TLabel").pack(side="left")
        for label, action in (("Add PNG sprite", self.add_sprite), ("New stage", self.new_stage),
                              ("Import file", self.import_file), ("New text file", self.new_text)):
            ttk.Button(header, text=label, command=action).pack(side="right", padx=(6, 0))
        body = ttk.Panedwindow(content, orient="horizontal")
        body.pack(fill="both", expand=True)
        browser, detail = ttk.Frame(body, padding=(0, 0, 8, 0)), ttk.Frame(body, padding=(8, 0, 0, 0))
        body.add(browser, weight=2)
        body.add(detail, weight=3)
        filter_row = ttk.Frame(browser)
        filter_row.pack(fill="x", pady=(0, 6))
        group = ttk.Combobox(filter_row, values=list(FILTERS), textvariable=self.group,
                             width=20, state="readonly")
        group.pack(side="left", padx=(0, 5))
        group.bind("<<ComboboxSelected>>", lambda _: self.refresh())
        search = ttk.Entry(filter_row, textvariable=self.query)
        search.pack(side="left", fill="x", expand=True)
        self.query.trace_add("write", lambda *_: self.refresh())

        list_area = ttk.Frame(browser)
        list_area.pack(fill="both", expand=True)
        self.listing = ttk.Treeview(list_area, columns=("state",), selectmode="browse")
        self.listing.heading("#0", text="Archive path")
        self.listing.heading("state", text="Source")
        self.listing.column("#0", width=285, minwidth=180)
        self.listing.column("state", width=85, stretch=False)
        scroll = ttk.Scrollbar(list_area, command=self.listing.yview)
        self.listing.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.listing.pack(side="left", fill="both", expand=True)
        self.listing.bind("<<TreeviewSelect>>", self.pick)

        ttk.Label(detail, textvariable=self.current, style="Section.TLabel").pack(anchor="w", pady=(0, 7))
        self.view = tk.StringVar(value="Source")
        view_row = ttk.Frame(detail)
        view_row.pack(fill="x", pady=(0, 6))
        self.preview_choice = ttk.Radiobutton(
            view_row, text="Preview", value="Preview", variable=self.view, command=self.switch_view)
        self.preview_choice.pack(side="left", padx=(0, 12))
        self.preview_choice.state(["disabled"])
        self.fields_choice = ttk.Radiobutton(
            view_row, text="Fields", value="Fields", variable=self.view, command=self.switch_view)
        self.fields_choice.pack(side="left", padx=(0, 12))
        ttk.Radiobutton(view_row, text="Source", value="Source", variable=self.view,
                        command=self.switch_view).pack(side="left")
        self.editor_host = ttk.Frame(detail)
        self.editor_host.pack(fill="both", expand=True)
        self.fields_host = ttk.Frame(self.editor_host)
        self.fields = json_fields.JsonFields(self.fields_host, on_change=self.note_fields,
                                             on_status=self.status.set)
        self.fields.pack(fill="both", expand=True)
        self.preview_host = ttk.Frame(self.editor_host)
        self.preview = cutscene_preview.CutscenePreview(
            self.preview_host, on_change=self.note_preview, on_status=self.status.set,
            locale_source=lambda: self.assets.read("strings/locale.strings"))
        self.frames = media_preview.FramePreview(self.preview_host, self.note_preview, self.status.set)
        self.string_view = media_preview.StringPreview(self.preview_host, self.note_preview, self.status.set)
        self.font_view = media_preview.FontPreview(self.preview_host, self.note_preview, self.status.set)
        self.credits_view = media_preview.TextPreview(self.preview_host, self.note_preview)
        self.wave_view = media_preview.WavePreview(self.preview_host, self.status.set)
        self.preview.pack(fill="both", expand=True)
        text_area = ttk.Frame(self.editor_host)
        self.text_area = text_area
        text_area.pack(fill="both", expand=True)
        self.text = tk.Text(text_area, wrap="none", undo=True, bg="#1a2432", fg="#edf2f9",
                            insertbackground="#edf2f9", selectbackground="#31616b", font=("Consolas", 10),
                            padx=9, pady=8, relief="flat", highlightthickness=0, width=30)
        vertical = ttk.Scrollbar(text_area, command=self.text.yview)
        horizontal = ttk.Scrollbar(text_area, command=self.text.xview, orient="horizontal")
        self.text.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        text_area.columnconfigure(0, weight=1)
        text_area.rowconfigure(0, weight=1)
        self.text.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.text.bind("<<Modified>>", self.note_edit)
        self.window.bind("<Control-z>", self.undo_shortcut)
        footer = ttk.Frame(detail)
        footer.pack(fill="x", pady=(8, 0))
        for label, action in (("Save", self.save), ("Duplicate", self.duplicate),
                              ("Export file", self.export), ("Use stage in slot", self.use_stage),
                              ("Open stage layout", self.open_stage), ("Clear stage slot", self.clear_route)):
            index = len(footer.winfo_children())
            ttk.Button(footer, text=label, command=action).grid(row=index // 3, column=index % 3,
                                                               padx=(0, 6), pady=(0, 5), sticky="ew")
            footer.columnconfigure(index % 3, weight=1)
        ttk.Label(content, textvariable=self.status, style="Muted.TLabel").pack(anchor="w", pady=(7, 0))
        self.window.bind("<Control-s>", lambda _: self.save())

    def refresh(self):
        query, include = self.query.get().casefold(), FILTERS[self.group.get()]
        self.listing.delete(*self.listing.get_children())
        routes = modding.stage_routes(self.editor.mod)
        for name, state in self.assets.names():
            if include(name.casefold()) and query in name.casefold():
                self.listing.insert("", "end", iid=name, text=name, values=("Route" if name in routes else state,))
        if self.name and self.listing.exists(self.name):
            self.listing.selection_set(self.name)
            self.listing.see(self.name)

    def focus_asset(self, name):
        self.group.set("All assets")
        if self.query.get():
            self.query.set("")
        else:
            self.refresh()
        if not self.listing.exists(name):
            self.status.set(f"{name} is not in this mod's archive view.")
            return
        self.listing.selection_set(name)
        self.listing.see(name)
        if self.name != name:
            self.load(name)

    def pick(self, _=None):
        selected = self.listing.selection()
        if not selected or selected[0] == self.name:
            return
        if self.can_leave():
            self.guard(lambda: self.load(selected[0]))
        if self.name and self.listing.exists(self.name):
            self.listing.selection_set(self.name)

    def load(self, name, content=None):
        signature = self.assets.signature(name)
        size = self.assets.size(name)
        suffix = PurePosixPath(name).suffix.lower()
        kind = self.preview_kind_for(name, suffix)
        editable = suffix in TEXT_EXTENSIONS and size <= TEXT_LIMIT and kind not in {"strings", "font"}
        enc = "utf-8"
        raw = self.assets.read(name) if kind in {"strings", "font", "credits", "waves"} or (editable and content is None) else None
        if editable and content is None:
            enc = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else enc
            try:
                content = raw.decode(enc)
            except UnicodeDecodeError:
                editable = False
        self._switching += 1
        try:
            self.name, self.expected, self.encoding = name, signature, enc
            self.current.set(name)
            message = f"{size:,} bytes"
            if kind in {"strings", "font", "waves"}:
                message += " • Use Preview."
            elif not editable:
                message += " • Import or export this asset to work with its compiled format."
            self.replace_text(content if editable else message, editable)
            parsed = None
            repaired = False
            json_file = editable and suffix == ".json" and content is not None
            if json_file:
                try:
                    parsed = json.loads(content)
                except json.JSONDecodeError:
                    try:
                        parsed = cutscene_preview.loads(content)
                        repaired = True
                    except json.JSONDecodeError as error:
                        message += f" • Fix this JSON in Source before Fields can open it: {error}"
            if kind is None and cutscene_preview.is_cutscene(parsed):
                kind = "cutscene"
            elif kind is None and media_preview.is_animation(parsed):
                kind = "frames"
            self.preview_kind = kind
            self.preview_ready = kind is not None
            self.fields_choice.state(["!disabled"] if json_file else ["disabled"])
            self.preview_choice.state(["!disabled"] if kind else ["disabled"])
            if parsed is not None:
                self.document_indent = json_fields.detect_indent(content)
                self.fields.load(copy.deepcopy(parsed))
            else:
                self.fields.clear()
            self.preview.clear()
            self.frames.clear()
            self.string_view.clear()
            self.font_view.clear()
            self.credits_view.clear()
            self.wave_view.clear()
            if kind == "cutscene":
                self.preview.load(parsed)
                message += " • Preview shows this cutscene. Edit the line, speakers, and delay, then Save."
                if repaired:
                    message += " Commas in this file were repaired. Save after an edit to write valid JSON."
            elif kind == "frames":
                self.prepare_frames(parsed)
                message += " • Preview shows the frames. Replace a PNG at the same size, then Save."
            elif kind == "strings":
                self.prepare_strings(raw)
                message += " • Preview lists the English lines. Edit one and Save."
            elif kind == "font":
                self.prepare_font(name, raw)
                message += " • Preview shows the font sheet. Replace the PNG at the same size, then Save."
            elif kind == "credits":
                self.credits_view.load(raw)
                message += " • Preview shows the credits text. Edit it and Save."
            elif kind == "waves":
                self.wave_view.load(raw)
                message += f" • {len(self.wave_view.clips)} sounds. Select one and press Play."
            if kind:
                self.view.set("Preview")
                self.shown = "Preview"
                self.show_host(self.preview_host)
                self.show_preview()
            elif parsed is not None:
                self.view.set("Fields")
                self.shown = "Fields"
                self.show_host(self.fields_host)
                message += " • Edit any value under Fields, or switch to Source for the file text."
            else:
                self.view.set("Source")
                self.shown = "Source"
                self.show_host(self.text_area)
            self.dirty = False
            if repaired and kind == "cutscene":
                self.preview.changed = True
                self.edit_source = "preview"
            elif repaired and parsed is not None:
                self.replace_text(json.dumps(parsed, ensure_ascii=False, indent=self.document_indent,
                                             allow_nan=False) + "\n")
                self.edit_source = None
            else:
                self.edit_source = None
            source = modding.stage_routes(self.editor.mod).get(name)
            self.status.set(f"Build route for {name}: {source}" if source else message)
        finally:
            self._switching -= 1

    def preview_kind_for(self, name, suffix):
        if name == "strings/locale.strings":
            return "strings"
        if suffix == ".fnt":
            return "font"
        if name.startswith("properties/credits/") and suffix == ".txt":
            return "credits"
        if suffix == ".waves":
            return "waves"
        return None

    def show_preview(self):
        chosen = {"cutscene": self.preview, "frames": self.frames, "strings": self.string_view,
                  "font": self.font_view, "credits": self.credits_view,
                  "waves": self.wave_view}.get(self.preview_kind)
        for child in (self.preview, self.frames, self.string_view, self.font_view, self.credits_view,
                      self.wave_view):
            if child is not chosen:
                child.pack_forget()
        if chosen is not None and not chosen.winfo_ismapped():
            chosen.pack(fill="both", expand=True)

    def bank_order(self):
        preferred = ("sprites/global.sprite", "sprites/menus.sprite", "sprites/brawler.sprite",
                     "sprites/scroller.sprite", "sprites/wrap.sprite", "sprites/arcade_drive.sprite",
                     "sprites/arcade_karate.sprite", "sprites/arcade_space.sprite",
                     "sprites/particle.sprite", "sprites/rawdata.sprite", "sprites/megazord.sprite")
        have = [entry for entry, _state in self.assets.names() if entry.endswith(".sprite")]
        return [entry for entry in preferred if entry in have] + [entry for entry in have if entry not in preferred]

    def bank(self, name):
        signature = self.assets.signature(name)
        if self._bank_sig.get(name) != signature or name not in self._banks:
            self._banks[name] = SpritePack(self.assets.read(name))
            self._bank_sig[name] = signature
        return self._banks[name]

    def prepare_frames(self, data):
        names = [frame["sprite"] for frame in data["sprites"]]
        located = {}
        missing = set(names)
        for bank_name in self.bank_order():
            if not missing:
                break
            pack = self.bank(bank_name)
            for sprite_name in list(missing):
                sprite = pack.get(sprite_name)
                if sprite is not None:
                    located[sprite_name] = (bank_name, sprite)
                    missing.discard(sprite_name)
        self.frames.load(names, self._banks, located)

    def refresh_frame_art(self):
        located = {}
        missing = set(self.frames.names)
        for bank_name in self.bank_order():
            if not missing:
                break
            pack = self.bank(bank_name)
            for sprite_name in list(missing):
                sprite = pack.get(sprite_name)
                if sprite is not None:
                    located[sprite_name] = (bank_name, sprite)
                    missing.discard(sprite_name)
        self.frames.banks = self._banks
        self.frames.located = located
        self.frames.show()

    def prepare_strings(self, raw):
        if self._string_keys is None:
            self._string_keys = media_preview.collect_keys(self.assets.directory)
        lines = locale_text.EnglishLines(raw)
        self.string_view.load(lines.strings, lines.indexes_for(self._string_keys))

    def prepare_font(self, name, raw):
        pages = []
        for page in media_preview.font_pages(raw):
            path = PurePosixPath(name).with_name(page).as_posix()
            pages.append((path, self.assets.read(path)))
        self.font_view.load(pages)

    def replace_text(self, content, editable=True):
        self._switching += 1
        try:
            self.text.configure(state="normal")
            self.text.delete("1.0", "end")
            self.text.insert("1.0", content)
            self.text.edit_reset()
            self.text.edit_modified(False)
            self.text.configure(state="normal" if editable else "disabled")
        finally:
            self._switching -= 1

    def switch_view(self):
        if self._switching:
            return
        target = self.view.get()
        if target == self.shown:
            return
        opened = {"Fields": self.activate_fields, "Preview": self.activate_preview,
                  "Source": self.activate_source}[target]()
        if not opened:
            self._switching += 1
            self.view.set(self.shown)
            self._switching -= 1
            return
        self.shown = target

    def show_host(self, host):
        for other in (self.fields_host, self.text_area, self.preview_host):
            if other is not host:
                other.pack_forget()
        if not host.winfo_ismapped():
            host.pack(fill="both", expand=True)

    def activate_fields(self):
        json_file = bool(self.name and self.name.lower().endswith(".json")
                         and str(self.text.cget("state")) == "normal")
        if not json_file:
            return False
        if self.edit_source == "preview" and self.preview.changed:
            self.fields.load(copy.deepcopy(self.preview.data))
        elif self.edit_source == "source" and self.text.edit_modified():
            content = self.text.get("1.0", "end-1c")
            try:
                data = json.loads(content)
            except json.JSONDecodeError as error:
                messagebox.showerror("Game assets", f"This JSON could not be read.\n{error}",
                                     parent=self.window)
                return False
            self.document_indent = json_fields.detect_indent(content)
            self.fields.load(data)
            self.text.edit_modified(False)
        elif not self.fields.active:
            return False
        self.show_host(self.fields_host)
        return True

    def activate_preview(self):
        if not self.preview_ready:
            return False
        if self.preview_kind != "cutscene":
            if self.preview_kind == "credits" and self.edit_source == "source" and self.text.edit_modified():
                self.credits_view.load(self.text.get("1.0", "end-1c").encode(self.encoding))
                self.text.edit_modified(False)
            self.show_host(self.preview_host)
            self.show_preview()
            return True
        if self.edit_source == "fields" and self.fields.active:
            try:
                data = json.loads(self.fields.dump(self.document_indent))
            except (ValueError, json.JSONDecodeError) as error:
                messagebox.showerror("Game assets", str(error), parent=self.window)
                return False
            if not cutscene_preview.is_cutscene(data):
                messagebox.showerror("Game assets", "Preview needs a cutscene with a steps list.",
                                     parent=self.window)
                return False
            self.preview.load(data)
        elif self.edit_source == "source" or not self.preview.active:
            try:
                data = cutscene_preview.loads(self.text.get("1.0", "end-1c"))
            except json.JSONDecodeError as error:
                messagebox.showerror("Game assets", f"This JSON could not be read.\n{error}",
                                     parent=self.window)
                return False
            if not cutscene_preview.is_cutscene(data):
                messagebox.showerror("Game assets", "Preview needs a cutscene with a steps list.",
                                     parent=self.window)
                return False
            self.preview.load(data)
            self.text.edit_modified(False)
        self.show_host(self.preview_host)
        self.show_preview()
        return True

    def activate_source(self):
        if self.edit_source == "preview" and self.preview_kind == "cutscene" and self.preview.changed:
            self.replace_text(self.preview.dump(self.document_indent))
        elif self.edit_source == "preview" and self.preview_kind == "credits" and self.credits_view.changed:
            self.replace_text(self.credits_view.dump().decode(self.encoding))
        elif self.edit_source == "fields" and self.fields.active:
            try:
                content = self.fields.dump(self.document_indent)
            except ValueError as error:
                messagebox.showerror("Game assets", str(error), parent=self.window)
                return False
            self.replace_text(content)
        self.show_host(self.text_area)
        return True

    def note_fields(self):
        if self._switching:
            return
        self.dirty = True
        self.edit_source = "fields"
        self.status.set("Unsaved field changes.")

    def note_preview(self):
        if self._switching:
            return
        self.dirty = True
        self.edit_source = "preview"
        labels = {"cutscene": "Unsaved cutscene changes.", "frames": "Unsaved frame art.",
                  "strings": "Unsaved English lines.", "font": "Unsaved font sheet.",
                  "credits": "Unsaved text changes."}
        self.status.set(labels.get(self.preview_kind, "Unsaved preview changes."))

    def undo_shortcut(self, _event=None):
        if self.view.get() == "Preview":
            widget = self.window.focus_get()
            if widget is not None and widget.winfo_class() in {"Text", "TEntry", "Entry", "TCombobox"}:
                return
            if self.preview_kind == "cutscene":
                self.preview.undo()
            return "break"
        if self.view.get() != "Fields":
            return
        widget = self.window.focus_get()
        if widget is not None and widget.winfo_class() in {"Text", "TEntry", "Entry", "TCombobox"}:
            return
        self.fields.undo()
        return "break"

    def note_edit(self, _=None):
        if self._switching or not self.text.edit_modified():
            return
        self.dirty = True
        self.edit_source = "source"
        self.status.set("Unsaved text changes.")

    def can_leave(self):
        if not self.dirty:
            return True
        answer = messagebox.askyesnocancel("Unsaved changes", "Save this asset before leaving?",
                                            parent=self.window)
        return answer is False or (answer is True and self.save())

    def guard(self, action):
        try:
            return action()
        except ASSET_ERRORS as error:
            messagebox.showerror("Game assets", str(error), parent=self.window)
            return False

    def save(self):
        if self.name is None:
            return False
        if self.frames.changed and not self.guard(self.write_frames):
            return False
        if self.font_view.changed and not self.guard(self.write_font):
            return False
        if self.view.get() == "Preview" or self.edit_source == "preview":
            if not self.dirty:
                return True
            return self.guard(self.write_preview)
        if self.view.get() == "Fields" and self.fields.active:
            if not self.dirty and not self.fields.pending:
                return True
            return self.guard(self.write_fields)
        if self.text.cget("state") != "normal":
            return False
        if not self.dirty and not self.text.edit_modified():
            return True

        def write_text():
            content = self.text.get("1.0", "end-1c")
            if self.name.lower().endswith(".json"):
                json.loads(content)
            self.write_bytes(content.encode(self.encoding))
            self.text.edit_modified(False)
            return True

        return self.guard(write_text)

    def write_preview(self):
        if self.preview_kind == "strings":
            raw = locale_text.write_english(self.assets.read(self.name), self.string_view.text_lines())
            self.write_bytes(raw)
            self.string_view.original = list(self.string_view.lines)
            self.string_view.changed = False
            return True
        if self.preview_kind == "credits":
            raw = self.credits_view.dump()
            self.write_bytes(raw)
            self.credits_view.changed = False
            self.replace_text(raw.decode(self.encoding))
            return True
        if self.preview_kind != "cutscene":
            self.dirty = False
            self.edit_source = None
            return True
        content = self.preview.dump(self.document_indent)
        json.loads(content)
        self.write_bytes(content.encode(self.encoding))
        self.replace_text(content)
        self.preview.changed = False
        self.fields.load(copy.deepcopy(self.preview.data))
        return True

    def write_frames(self):
        written = self.frames.banks_to_write()
        for bank, raw in written.items():
            self.assets.update(bank, self.assets.signature(bank), lambda output, payload=raw: output.write(payload))
            self._banks[bank] = SpritePack(raw)
            self._bank_sig[bank] = self.assets.signature(bank)
        self.frames.pending.clear()
        self.frames.changed = False
        self.refresh_frame_art()
        if self.edit_source == "preview" and self.preview_kind == "frames":
            self.dirty = False
            self.edit_source = None
        self.refresh()
        names = ", ".join(written) if written else "the sprite bank"
        self.status.set(f"Saved frame art into {names}.")
        return True

    def write_font(self):
        written = self.font_view.pages_to_write()
        for path, raw in written.items():
            self.assets.update(path, self.assets.signature(path), lambda output, payload=raw: output.write(payload))
        for index, (path, image, _pending) in enumerate(self.font_view.pages):
            if path in written:
                self.font_view.pages[index] = path, image, False
        self.font_view.changed = False
        if self.edit_source == "preview" and self.preview_kind == "font":
            self.dirty = False
            self.edit_source = None
        self.refresh()
        self.status.set("Saved the font sheet.")
        return True

    def write_fields(self):
        content = self.fields.dump(self.document_indent)
        if not self.dirty:
            return True
        json.loads(content)
        self.write_bytes(content.encode(self.encoding))
        self.replace_text(content)
        return True

    def write_bytes(self, raw):
        self.assets.update(self.name, self.expected, lambda out: out.write(raw))
        self.expected = self.assets.signature(self.name)
        self.dirty = False
        self.edit_source = None
        self.refresh()
        self.status.set(f"Saved {self.name}.")

    def import_file(self):
        if not self.can_leave():
            return
        source = filedialog.askopenfilename(parent=self.window, title="Choose a local asset to import")
        if not source:
            return
        proposed = self.name if self.name else f"mod/{Path(source).name}"
        name = self.ask_path("Import file", "Destination archive path", proposed)
        if not name:
            return

        def copy():
            signature = self.assets.signature(name)
            if name in self.assets.base or signature is not None:
                if not messagebox.askyesno("Replace asset in this mod", f"Replace {name} with this file?",
                                           parent=self.window):
                    return
            with Path(source).open("rb") as contents:
                self.assets.update(name, signature, lambda out: shutil.copyfileobj(contents, out))
            self.load(name)
            self.refresh()

        self.guard(copy)

    def ask_path(self, title, question, initial):
        return simpledialog.askstring(title, question, initialvalue=initial, parent=self.window)

    def new_text(self):
        if not self.can_leave():
            return
        name = self.ask_path("New text asset", "Archive path", "mod/new_asset.json")
        if not name:
            return

        def create():
            extension = PurePosixPath(name).suffix.lower()
            if extension not in TEXT_EXTENSIONS:
                raise ValueError("Choose an editable type such as .json, .lua or .txt.")
            text = b"{}\n" if extension == ".json" else b"\n"
            self.assets.update(name, None, lambda out: out.write(text), create=True)
            self.load(name)
            self.refresh()

        self.guard(create)

    def duplicate(self):
        if self.name and self.can_leave():
            destination = self.ask_path("Duplicate asset", "New archive path", self.name)
            if destination:
                self.guard(lambda: self.copy_asset(self.name, destination))

    def copy_asset(self, source, destination):
        self.assets.update(destination, None, lambda out: self.assets.copy_to(source, out), create=True)
        self.load(destination)
        self.refresh()

    def export(self):
        if not self.name:
            return
        destination = filedialog.asksaveasfilename(parent=self.window, title="Export asset",
                                                    initialfile=PurePosixPath(self.name).name)
        if not destination:
            return

        def copy():
            target = Path(destination)
            if target.resolve() == self.assets.path(self.name).resolve():
                raise ValueError("Choose a destination outside this asset's current mod path.")
            with target.open("wb") as out:
                self.assets.copy_to(self.name, out)
            self.status.set(f"Exported {self.name}.")

        self.guard(copy)

    def new_stage(self):
        if not self.can_leave():
            return
        template = self.name if self.name in self.editor.stock else self.editor.level
        if template not in self.editor.stock:
            template = next(iter(self.editor.stock))
        name = self.ask_path("New stage", f"New stage JSON path. Layout template: {template}",
                             "levels/level_my_stage.json")
        if not name:
            return

        def create():
            if not name.startswith("levels/") or not name.endswith(".json"):
                raise ValueError("A stage needs a .json path inside levels/.")
            self.copy_asset(template, name)
            self.opened_stage = name
            self.close()

        self.guard(create)

    def open_stage(self):
        if self.name and self.name.startswith("levels/") and self.name.endswith(".json") and self.can_leave():
            self.opened_stage = modding.stage_routes(self.editor.mod).get(self.name, self.name)
            self.close()

    def clear_route(self):
        if self.name is None or not self.can_leave():
            return
        if self.name not in modding.stage_routes(self.editor.mod):
            self.status.set("Select a level marked Route to clear its binding.")
            return
        if messagebox.askyesno("Clear stage route", f"Clear the mod's binding for {self.name}?",
                               parent=self.window):
            self.guard(lambda: self.assets.clear_slot(self.name))
            self.load(self.name)
            self.refresh()

    def use_stage(self):
        source = self.name
        if not source or not self.can_leave():
            return
        if not source.startswith("levels/") or not source.endswith(".json"):
            messagebox.showinfo("Use stage in slot", "Select a brawler stage JSON first.", parent=self.window)
            return
        slot = self.choose("Use stage in an existing route slot",
                           "Choose the story or gameplay slot to replace in this mod.",
                           sorted(self.editor.stock))
        if slot is None or slot == source:
            return
        if not messagebox.askyesno("Use stage in slot", f"Use {source} in {slot} for this mod?",
                                   parent=self.window):
            return

        def replace():
            self.assets.stage_to_slot(source, slot)
            self.load(slot)
            self.refresh()
            self.status.set(f"Build will use the latest {source} in {slot}.")

        self.guard(replace)

    def add_sprite(self):
        if not self.can_leave():
            return
        banks = [name for name, _ in self.assets.names() if name.startswith("sprites/") and name.endswith(".sprite")]
        if not banks:
            return
        bank = self.choose("Sprite bank", "Choose the bank used by the sprite's level or animation.", banks,
                           self.name if self.name in banks else "sprites/brawler.sprite")
        if not bank:
            return
        png = filedialog.askopenfilename(parent=self.window, title="Select your sprite PNG",
                                         filetypes=[("PNG image", "*.png")])
        if not png:
            return
        proposed = re.sub(r"[^a-z0-9_-]+", "_", Path(png).stem.lower()).strip("_") or "new_sprite"
        name = self.ask_path("Sprite name", "Name used in a level, prop, or animation JSON", f"mod/{proposed}")
        if not name:
            return

        def add():
            self.assets.new_sprite(bank, name, Path(png))
            self.load(bank)
            self.refresh()
            self.window.clipboard_clear()
            self.window.clipboard_append(name)
            self.status.set(f"Added {name} to {bank}. Reference name copied.")

        self.guard(add)

    def choose(self, title, prompt, values, initial=None):
        popup = tk.Toplevel(self.window)
        popup.transient(self.window)
        popup.title(title)
        popup.resizable(False, False)
        area = ttk.Frame(popup, padding=16)
        area.pack(fill="both", expand=True)
        ttk.Label(area, text=prompt).pack(anchor="w", pady=(0, 8))
        value = tk.StringVar(value=initial if initial in values else values[0])
        select = ttk.Combobox(area, values=values, textvariable=value, state="readonly", width=58)
        select.pack(fill="x", pady=(0, 9))
        answer = None

        def accept():
            nonlocal answer
            answer = value.get()
            popup.destroy()

        ttk.Button(area, text="Select", command=accept, style="Accent.TButton").pack(side="right")
        ttk.Button(area, text="Cancel", command=popup.destroy).pack(side="right", padx=(0, 6))
        popup.protocol("WM_DELETE_WINDOW", popup.destroy)
        popup.bind("<Return>", lambda _: accept())
        popup.grab_set()
        select.focus_set()
        self.window.wait_window(popup)
        self.window.grab_set()
        return answer

    def close(self):
        if self.can_leave():
            self.wave_view.stop()
            self.window.destroy()
            self.editor.reload_from_assets(self.opened_stage)

