"""Previews for animation frames, English lines, font sheets, and credits."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path, PurePosixPath
import array
import re
import struct
import zipfile
import zlib

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from PIL import Image, ImageTk

import locale_text
import modding


PANEL = "#1a2432"
LINE = "#33465c"
TEXT = "#edf2f9"
MUTED = "#a2b3c7"
KEY_PATTERN = re.compile(rb"str_[A-Za-z0-9_]+")


def is_animation(data) -> bool:
    sprites = data.get("sprites") if isinstance(data, dict) else None
    return (isinstance(sprites, list) and bool(sprites) and
            all(isinstance(frame, dict) and isinstance(frame.get("sprite"), str) for frame in sprites))


def font_pages(raw: bytes) -> list[str]:
    if not raw.startswith(b"BMF\x03"):
        raise ValueError("This font is not a BMFont sheet.")
    pages = []
    offset = 4
    while offset + 5 <= len(raw):
        block = raw[offset]
        size = struct.unpack_from("<I", raw, offset + 1)[0]
        data = raw[offset + 5:offset + 5 + size]
        if len(data) != size:
            raise ValueError("This font file is incomplete.")
        if block == 3:
            pages.extend(name.decode("utf-8") for name in data.split(b"\0") if name)
        offset += 5 + size
    if not pages:
        raise ValueError("This font has no image sheet.")
    return pages


def wave_clips(raw: bytes) -> list[tuple[int, int]]:
    """Compressed sound ranges inside a WBNK wave bank."""
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WBNK":
        raise ValueError("This is not a wave bank.")
    clips = []
    for tag, payload, size in _riff_chunks(raw, 12, len(raw)):
        if tag != b"LIST" or raw[payload:payload + 4] != b"WAVS":
            continue
        for inner, start, inner_size in _riff_chunks(raw, payload + 4, payload + size):
            if inner == b"wdta":
                clips.append((start, inner_size))
    if not clips:
        raise ValueError("This wave bank has no sounds.")
    return clips


def read_wave_clip(raw: bytes, clip: tuple[int, int]) -> bytes:
    start, size = clip
    try:
        wav = zlib.decompress(raw[start:start + size])
    except zlib.error as error:
        raise ValueError("This sound could not be opened.") from error
    if not wav.startswith(b"RIFF") or wav[8:12] != b"WAVE":
        raise ValueError("This sound is not a WAV clip.")
    return wav


def wave_details(wav: bytes):
    fmt = data = None
    for tag, payload, size in _riff_chunks(wav, 12, len(wav)):
        chunk = wav[payload:payload + size]
        if tag == b"fmt " and len(chunk) >= 16:
            fmt = chunk
        elif tag == b"data":
            data = chunk
    if fmt is None or data is None:
        raise ValueError("This sound has no audio data.")
    audio_format, channels, rate, byte_rate, _align, bits = struct.unpack_from("<HHIIHH", fmt)
    duration = len(data) / byte_rate if byte_rate else 0
    peaks = []
    if audio_format == 1 and bits == 16 and channels:
        samples = array.array("h")
        usable = len(data) - (len(data) % (2 * channels))
        samples.frombytes(data[:usable])
        frames = len(samples) // channels
        buckets = 360
        step = max(1, frames // buckets)
        for start in range(0, frames, step):
            window = samples[start * channels:(start + step) * channels]
            if window:
                peaks.append((min(window), max(window)))
    return {"channels": channels, "rate": rate, "bits": bits, "duration": duration, "peaks": peaks}


def _riff_chunks(data: bytes, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        tag = data[pos:pos + 4]
        size = struct.unpack_from("<I", data, pos + 4)[0]
        yield tag, pos + 8, size
        pos += 8 + size + (size & 1)


def collect_keys(mod_folder: Path) -> set[str]:
    found = set()
    with zipfile.ZipFile(modding.SOURCE) as archive:
        for name in archive.namelist():
            if name.endswith((".json", ".lua")):
                found.update(KEY_PATTERN.findall(archive.read(name)))
    if mod_folder.is_dir():
        for path in mod_folder.rglob("*"):
            if path.is_file() and path.suffix.lower() in {".json", ".lua"}:
                found.update(KEY_PATTERN.findall(path.read_bytes()))
    listing = modding.ROOT / "game-path.txt"
    if listing.is_file():
        executable = Path(listing.read_text(encoding="utf-8").strip()) / "MMPR_RR.exe"
        if executable.is_file():
            found.update(KEY_PATTERN.findall(executable.read_bytes()))
    return {item.decode("ascii") for item in found}


def _listbox(parent):
    box = tk.Listbox(parent, width=28, exportselection=False, bg=PANEL, fg=TEXT,
                     selectbackground="#315e69", highlightthickness=1, highlightbackground=LINE,
                     relief="flat", font=("Segoe UI", 10))
    scroll = ttk.Scrollbar(parent, command=box.yview)
    box.configure(yscrollcommand=scroll.set)
    box.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")
    return box


class FramePreview(ttk.Frame):
    """Show one animation's frames and replace a PNG at its original size."""

    def __init__(self, master, on_change, on_status):
        super().__init__(master)
        self.on_change = on_change
        self.on_status = on_status
        self.names = []
        self.banks = {}
        self.located = {}
        self.pending = {}
        self.changed = False
        self.photo = None
        listing = ttk.Frame(self)
        listing.pack(side="left", fill="y", padx=(0, 8))
        self.frames = _listbox(listing)
        self.frames.bind("<<ListboxSelect>>", lambda _: self.show())
        body = ttk.Frame(self)
        body.pack(side="left", fill="both", expand=True)
        self.canvas = tk.Canvas(body, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _: self.show())
        self.caption = tk.StringVar()
        ttk.Label(body, textvariable=self.caption, style="Muted.TLabel").pack(anchor="w", pady=(6, 4))
        buttons = ttk.Frame(body)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Export PNG...", command=self.export_frame).pack(side="left")
        ttk.Button(buttons, text="Replace PNG...", command=self.replace_frame).pack(side="left", padx=(8, 0))
        ttk.Label(body, text="The new PNG must match this frame's size. Saving it updates the sprite bank, so every animation that uses this sprite name gets the new picture.",
                  wraplength=460, style="Muted.TLabel").pack(anchor="w", pady=(8, 0))

    def clear(self):
        self.names = []
        self.located = {}
        self.pending = {}
        self.changed = False
        self.frames.delete(0, "end")
        self.canvas.delete("all")
        self.caption.set("")

    def load(self, names, banks, located):
        self.names = list(names)
        self.banks = banks
        self.located = located
        self.pending = {}
        self.changed = False
        self.frames.delete(0, "end")
        for name in self.names:
            self.frames.insert("end", self.label(name))
        if self.names:
            self.frames.selection_set(0)
        self.show()
        missing = len({name for name in self.names if name not in located})
        if missing:
            self.on_status(f"{len(self.names)} frames. {missing} are not in a sprite bank.")
        else:
            self.on_status(f"{len(self.names)} frames.")

    def label(self, name):
        stem = PurePosixPath(name).name
        return stem if name in self.located or name in self.pending else f"{stem}  (missing)"

    def selected(self):
        picked = self.frames.curselection()
        if not picked:
            return None
        return self.names[picked[0]]

    def image_for(self, name):
        if name in self.pending:
            return self.pending[name]
        located = self.located.get(name)
        if located is None:
            return None
        bank, sprite = located
        return self.banks[bank].crop(sprite)

    def show(self):
        self.canvas.delete("all")
        name = self.selected()
        if name is None:
            self.caption.set("")
            return
        image = self.image_for(name)
        if image is None:
            self.caption.set(f"{name} is not in a sprite bank.")
            return
        width, height = max(40, self.canvas.winfo_width()), max(40, self.canvas.winfo_height())
        scale = min((width - 24) / image.width, (height - 24) / image.height, 4)
        art = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                           Image.Resampling.NEAREST)
        self.photo = ImageTk.PhotoImage(art, master=self)
        self.canvas.create_image(width / 2, height / 2, image=self.photo)
        self.caption.set(f"{name}    {image.width} × {image.height}")

    def guard(self, action):
        try:
            action()
        except (OSError, ValueError) as error:
            messagebox.showerror("Game assets", str(error), parent=self.winfo_toplevel())

    def export_frame(self):
        def export():
            name = self.selected()
            image = self.image_for(name) if name else None
            if image is None:
                return
            destination = filedialog.asksaveasfilename(
                parent=self.winfo_toplevel(), title="Export frame", defaultextension=".png",
                initialfile=PurePosixPath(name).name + ".png", filetypes=[("PNG image", "*.png")])
            if not destination:
                return
            image.save(destination, "PNG")
            self.on_status(f"Exported {Path(destination).name}.")
        self.guard(export)

    def replace_frame(self):
        def replace():
            name = self.selected()
            current = self.image_for(name) if name else None
            if current is None:
                return
            source = filedialog.askopenfilename(
                parent=self.winfo_toplevel(), title="Choose a replacement PNG",
                filetypes=[("PNG image", "*.png")])
            if not source:
                return
            with Image.open(source) as art:
                if art.format != "PNG":
                    raise ValueError("Choose a PNG image.")
                image = art.convert("RGBA")
            if image.size != current.size:
                raise ValueError(f"{Path(source).name} must be {current.width} × {current.height} pixels.")
            self.pending[name] = image
            self.changed = True
            self.on_change()
            self.show()
            self.on_status(f"Replaced {PurePosixPath(name).name}. Save to write the sprite bank.")
        self.guard(replace)

    def banks_to_write(self):
        grouped = {}
        for name, image in self.pending.items():
            bank, sprite = self.located[name]
            grouped.setdefault(bank, {})[sprite] = image
        written = {}
        for bank, images in grouped.items():
            written[bank] = self.banks[bank].replace_frames(images)
        return written


class StringPreview(ttk.Frame):
    """Edit the English lines stored in locale.strings."""

    def __init__(self, master, on_change, on_status):
        super().__init__(master)
        self.on_change = on_change
        self.on_status = on_status
        self.lines = []
        self.original = []
        self.keys = {}
        self.visible = []
        self.current = None
        self.changed = False
        self._filling = False
        self.query = tk.StringVar()
        search = ttk.Entry(self, textvariable=self.query)
        search.pack(fill="x", pady=(0, 6))
        self.query.trace_add("write", lambda *_: self.fill())
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        listing = ttk.Frame(body)
        listing.pack(side="left", fill="both", expand=True, padx=(0, 8))
        self.listing = _listbox(listing)
        self.listing.bind("<<ListboxSelect>>", lambda _: self.pick())
        editor = ttk.Frame(body)
        editor.pack(side="left", fill="both", expand=True)
        self.line = tk.Text(editor, height=8, wrap="word", undo=True, bg=PANEL, fg=TEXT,
                            insertbackground=TEXT, selectbackground="#31616b", font=("Segoe UI", 11),
                            padx=8, pady=8, relief="flat", highlightthickness=1, highlightbackground=LINE)
        self.line.pack(fill="both", expand=True)
        self.line.bind("<<Modified>>", self.commit)
        ttk.Label(editor, text="This is the English line. Other languages keep their own text. Save writes strings/locale.strings.",
                  wraplength=360, style="Muted.TLabel").pack(anchor="w", pady=(8, 0))

    def clear(self):
        self.lines = []
        self.original = []
        self.keys = {}
        self.visible = []
        self.current = None
        self.changed = False
        self.listing.delete(0, "end")
        self._set_line("")

    def load(self, lines, keys):
        self.lines = list(lines)
        self.original = list(lines)
        self.keys = dict(keys)
        self.current = None
        self.changed = False
        self.query.set("")
        self.fill()
        if self.visible:
            self.listing.selection_set(0)
            self.pick()
        named = len(keys)
        self.on_status(f"{len(self.lines)} English lines. {named} have a str_ name.")

    def title(self, index):
        key = self.keys.get(index, f"#{index + 1}")
        line = self.lines[index].replace("\n", " ")
        return f"{key}   {line}"[:160]

    def fill(self):
        if self._filling:
            return
        query = self.query.get().casefold()
        self.listing.delete(0, "end")
        self.visible = []
        for index in range(len(self.lines)):
            label = self.title(index)
            if query and query not in label.casefold():
                continue
            self.visible.append(index)
            self.listing.insert("end", label)
        if self.current in self.visible:
            self.listing.selection_set(self.visible.index(self.current))

    def pick(self):
        selected = self.listing.curselection()
        if not selected:
            return
        index = self.visible[selected[0]]
        if index == self.current:
            return
        self.store()
        self.current = index
        self._set_line(self.lines[index])

    def _set_line(self, text):
        self._filling = True
        try:
            self.line.delete("1.0", "end")
            self.line.insert("1.0", text)
            self.line.edit_reset()
            self.line.edit_modified(False)
        finally:
            self._filling = False

    def store(self):
        if self.current is None:
            return
        typed = self.line.get("1.0", "end-1c")
        if typed == self.lines[self.current]:
            return
        self.lines[self.current] = typed
        self.changed = self.lines != self.original
        row = self.visible.index(self.current) if self.current in self.visible else None
        if row is not None:
            self.listing.delete(row)
            self.listing.insert(row, self.title(self.current))
            self.listing.selection_set(row)

    def commit(self, _event=None):
        if self._filling or not self.line.edit_modified():
            return
        self.line.edit_modified(False)
        before = self.changed
        self.store()
        if self.changed and not before:
            self.on_change()
        elif self.changed:
            self.on_change()

    def text_lines(self):
        self.store()
        return self.lines


class FontPreview(ttk.Frame):
    """Show a font's PNG sheet and replace it at the same size."""

    def __init__(self, master, on_change, on_status):
        super().__init__(master)
        self.on_change = on_change
        self.on_status = on_status
        self.pages = []
        self.current = 0
        self.changed = False
        self.photo = None
        self.page = tk.StringVar()
        row = ttk.Frame(self)
        row.pack(fill="x", pady=(0, 6))
        self.chooser = ttk.Combobox(row, textvariable=self.page, state="readonly", width=36)
        self.chooser.pack(side="left")
        self.chooser.bind("<<ComboboxSelected>>", lambda _: self.show())
        ttk.Button(row, text="Replace PNG...", command=self.replace_page).pack(side="left", padx=(8, 0))
        self.canvas = tk.Canvas(self, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _: self.draw())
        ttk.Label(self, text="The sheet must stay the same size. Glyph positions live in the font file.",
                  style="Muted.TLabel").pack(anchor="w", pady=(6, 0))

    def clear(self):
        self.pages = []
        self.current = 0
        self.changed = False
        self.chooser.configure(values=())
        self.page.set("")
        self.canvas.delete("all")

    def load(self, pages):
        opened = []
        for path, raw in pages:
            with Image.open(BytesIO(raw)) as art:
                opened.append((path, art.convert("RGBA"), False))
        self.pages = opened
        self.current = 0
        self.changed = False
        self.chooser.configure(values=[path for path, _, _ in self.pages])
        if self.pages:
            self.page.set(self.pages[0][0])
        self.show()
        self.on_status(f"{len(self.pages)} font sheet{'s' if len(self.pages) != 1 else ''}.")

    def show(self):
        selected = self.page.get()
        self.current = next((index for index, (path, _, _) in enumerate(self.pages) if path == selected), 0)
        self.draw()

    def draw(self):
        self.canvas.delete("all")
        if not self.pages:
            return
        _path, image, _pending = self.pages[self.current]
        width, height = max(40, self.canvas.winfo_width()), max(40, self.canvas.winfo_height())
        scale = min((width - 24) / image.width, (height - 24) / image.height, 2)
        art = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                           Image.Resampling.NEAREST)
        self.photo = ImageTk.PhotoImage(art, master=self)
        self.canvas.create_image(width / 2, height / 2, image=self.photo)

    def replace_page(self):
        if not self.pages:
            return

        def replace():
            path, current, _pending = self.pages[self.current]
            source = filedialog.askopenfilename(
                parent=self.winfo_toplevel(), title="Choose a replacement font sheet",
                filetypes=[("PNG image", "*.png")])
            if not source:
                return
            with Image.open(source) as art:
                if art.format != "PNG":
                    raise ValueError("Choose a PNG image.")
                image = art.convert("RGBA")
            if image.size != current.size:
                raise ValueError(f"The sheet must stay {current.width} × {current.height} pixels.")
            self.pages[self.current] = path, image, True
            self.changed = True
            self.on_change()
            self.draw()
            self.on_status(f"Replaced {PurePosixPath(path).name}. Save to write it into the mod.")

        try:
            replace()
        except (OSError, ValueError) as error:
            messagebox.showerror("Game assets", str(error), parent=self.winfo_toplevel())

    def pages_to_write(self):
        written = {}
        for path, image, pending in self.pages:
            if not pending:
                continue
            output = BytesIO()
            image.save(output, "PNG")
            written[path] = output.getvalue()
        return written


class TextPreview(ttk.Frame):
    """Edit a plain text file such as the credits."""

    def __init__(self, master, on_change):
        super().__init__(master)
        self.on_change = on_change
        self.newline = "\n"
        self.changed = False
        self._filling = False
        self.text = tk.Text(self, wrap="word", undo=True, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                            selectbackground="#31616b", font=("Segoe UI", 11), padx=10, pady=8,
                            relief="flat", highlightthickness=0)
        scroll = ttk.Scrollbar(self, command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        self.text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.text.bind("<<Modified>>", self.note)

    def clear(self):
        self.changed = False
        self._set("")

    def load(self, raw: bytes):
        self.newline = "\r\n" if b"\r\n" in raw else "\n"
        self.changed = False
        self._set(raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n"))

    def _set(self, text):
        self._filling = True
        try:
            self.text.delete("1.0", "end")
            self.text.insert("1.0", text)
            self.text.edit_reset()
            self.text.edit_modified(False)
        finally:
            self._filling = False

    def note(self, _event=None):
        if self._filling or not self.text.edit_modified():
            return
        self.text.edit_modified(False)
        self.changed = True
        self.on_change()

    def dump(self) -> bytes:
        return self.text.get("1.0", "end-1c").replace("\n", self.newline).encode("utf-8")


class WavePreview(ttk.Frame):
    """List the sounds in a wave bank, draw one, and play it."""

    def __init__(self, master, on_status):
        super().__init__(master)
        self.on_status = on_status
        self.raw = b""
        self.clips = []
        self.wav = b""
        self.peaks = []
        self._showing = False
        listing = ttk.Frame(self)
        listing.pack(side="left", fill="y", padx=(0, 8))
        self.sounds = _listbox(listing)
        self.sounds.bind("<<ListboxSelect>>", lambda _: self.show())
        body = ttk.Frame(self)
        body.pack(side="left", fill="both", expand=True)
        self.canvas = tk.Canvas(body, height=160, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        self.canvas.pack(fill="x")
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.caption = tk.StringVar()
        ttk.Label(body, textvariable=self.caption, style="Muted.TLabel").pack(anchor="w", pady=(6, 4))
        buttons = ttk.Frame(body)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Play", command=self.play).pack(side="left")
        ttk.Button(buttons, text="Stop", command=self.stop).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Export WAV...", command=self.export_wav).pack(side="left", padx=(8, 0))

    def clear(self):
        self.stop()
        self.raw = b""
        self.clips = []
        self.wav = b""
        self.peaks = []
        self.sounds.delete(0, "end")
        self.canvas.delete("all")
        self.caption.set("")

    def load(self, raw: bytes):
        self.stop()
        self.raw = raw
        self.clips = wave_clips(raw)
        self.wav = b""
        self.peaks = []
        self.sounds.delete(0, "end")
        for index, (_start, size) in enumerate(self.clips, 1):
            self.sounds.insert("end", f"{index:03d}    {max(1, size // 1024)} KB")
        if self.clips:
            self.sounds.selection_set(0)
            self.sounds.see(0)
        self.show()
        self.on_status(f"{len(self.clips)} sounds.")

    def selected(self):
        picked = self.sounds.curselection()
        return picked[0] if picked else None

    def show(self):
        if self._showing:
            return
        self.stop()
        index = self.selected()
        self.canvas.delete("all")
        self.peaks = []
        self.wav = b""
        if index is None:
            self.caption.set("")
            return
        self._showing = True
        try:
            self.wav = read_wave_clip(self.raw, self.clips[index])
            details = wave_details(self.wav)
        except (OSError, ValueError) as error:
            self.caption.set(str(error))
            return
        finally:
            self._showing = False
        self.peaks = details["peaks"]
        voices = "mono" if details["channels"] == 1 else "stereo" if details["channels"] == 2 else f"{details['channels']} channels"
        self.caption.set(
            f"Sound {index + 1}    {details['duration']:.2f} s    {details['rate']} Hz    {voices}")
        self.draw()

    def draw(self):
        self.canvas.delete("all")
        if not self.peaks:
            return
        width = max(40, self.canvas.winfo_width())
        height = max(40, self.canvas.winfo_height())
        mid = height / 2
        self.canvas.create_line(8, mid, width - 8, mid, fill=LINE)
        span = max(1, len(self.peaks) - 1)
        for index, (low, high) in enumerate(self.peaks):
            x = 8 + (width - 16) * index / span
            y0 = mid - high / 32768 * (mid - 8)
            y1 = mid - low / 32768 * (mid - 8)
            self.canvas.create_line(x, y0, x, y1, fill="#6edbd3")

    def play(self):
        if not self.wav:
            return
        try:
            import winsound
            winsound.PlaySound(self.wav, winsound.SND_MEMORY | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except (OSError, RuntimeError, ValueError) as error:
            messagebox.showerror("Game assets", str(error), parent=self.winfo_toplevel())

    def stop(self):
        try:
            import winsound
            winsound.PlaySound(None, winsound.SND_PURGE)
        except (OSError, RuntimeError, ValueError):
            return

    def export_wav(self):
        if not self.wav:
            return
        index = self.selected()
        number = 1 if index is None else index + 1
        destination = filedialog.asksaveasfilename(
            parent=self.winfo_toplevel(), title="Export sound", defaultextension=".wav",
            initialfile=f"sound-{number:03d}.wav", filetypes=[("WAV audio", "*.wav")])
        if not destination:
            return
        Path(destination).write_bytes(self.wav)
        self.on_status(f"Exported {Path(destination).name}.")
