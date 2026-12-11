"""Desktop library for importing, combining and launching local mods."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import zipfile

import mod_packages
import modding
from stage_catalog import custom_stages


_ENABLED_SETTINGS = modding.ROOT / "enabled-mods.json"


class ModManager:
    def __init__(self, window, open_editor=None, on_change=None):
        self.window = window
        self.window.title("Rita's Rewind Mod Manager")
        self.window.geometry("880x530")
        self.window.minsize(740, 450)
        self.window.configure(bg="#101620")
        self.open_editor = open_editor or self._open_editor
        self.on_change = on_change
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.job = None
        self.names = []
        self.status = tk.StringVar(master=window)
        self.library_heading = tk.StringVar(master=window)
        self.heading = tk.StringVar(master=window, value="Mod details")
        self.details = tk.StringVar(master=window)
        self.disabled = set()
        if _ENABLED_SETTINGS.exists():
            try:
                disabled = json.loads(_ENABLED_SETTINGS.read_bytes())
                if not isinstance(disabled, list) or not all(isinstance(name, str) for name in disabled):
                    raise ValueError("Expected a list of disabled mods.")
                self.disabled.update(disabled)
            except (OSError, ValueError) as error:
                self.status.set(f"Enabled all mods. Could not read the previous selection. {error}")
        self.buttons = {}
        self.layout()
        self.refresh()
        self.window.protocol("WM_DELETE_WINDOW", self.close)

    def layout(self):
        style = ttk.Style(self.window)
        style.theme_use("clam")
        style.configure("Manager.TFrame", background="#101620")
        style.configure("Manager.TLabel", background="#101620", foreground="#edf2f9", font=("Segoe UI", 10))
        style.configure("ManagerHeading.TLabel", background="#101620", foreground="#edf2f9",
                        font=("Segoe UI", 21, "bold"))
        style.configure("ManagerSection.TLabel", background="#101620", foreground="#6edbd3",
                        font=("Segoe UI", 11, "bold"))
        style.configure("Manager.TButton", padding=(11, 7), background="#1a2432", foreground="#edf2f9")
        style.map("Manager.TButton", background=[("active", "#33465c")],
                  foreground=[("disabled", "#a2b3c7")])
        style.configure("ManagerPlay.TButton", padding=(11, 7), background="#6edbd3", foreground="#101620")
        style.map("ManagerPlay.TButton", background=[("active", "#9de9e3")])
        root = ttk.Frame(self.window, padding=18, style="Manager.TFrame")
        root.pack(fill="both", expand=True)
        ttk.Label(root, text="Mod Manager", style="ManagerHeading.TLabel").pack(anchor="w")
        toolbar = ttk.Frame(root, style="Manager.TFrame")
        toolbar.pack(fill="x", pady=(12, 16))
        for label, command, side in (
            ("Import package...", self.import_mod, "left"),
            ("Export package...", self.export_mod, "left"),
            ("Combine mods...", self.combine, "left"),
            ("Play Enabled Mods", self.play, "right"),
            ("Open in Editor", self.edit, "right"),
        ):
            button = ttk.Button(toolbar, text=label, command=command,
                                style="ManagerPlay.TButton" if label == "Play Enabled Mods" else "Manager.TButton")
            button.pack(side=side, padx=(0, 6))
            self.buttons[label] = button

        body = ttk.Frame(root, style="Manager.TFrame")
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=4, uniform="pane")
        body.columnconfigure(1, weight=5, uniform="pane")
        body.rowconfigure(1, weight=1)
        ttk.Label(body, textvariable=self.library_heading, style="ManagerSection.TLabel").grid(
            row=0, column=0, sticky="w")
        ttk.Label(body, textvariable=self.heading, style="ManagerSection.TLabel").grid(row=0, column=1, sticky="w")
        left = ttk.Frame(body, style="Manager.TFrame")
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 14), pady=(7, 0))
        self.list = tk.Listbox(left, selectmode="extended", exportselection=False, bg="#1a2432",
                               fg="#edf2f9", font=("Segoe UI", 11), selectbackground="#31616b",
                               highlightthickness=1, highlightbackground="#33465c", relief="flat")
        scroll = ttk.Scrollbar(left, command=self.list.yview)
        self.list.configure(yscrollcommand=scroll.set)
        self.list.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.list.bind("<<ListboxSelect>>", lambda _: self.refresh_details())
        self.list.bind("<Button-1>", self.click_checkbox)
        self.list.bind("<Double-Button-1>", lambda _: self.edit())
        self.list.bind("<space>", self.toggle)
        toggle = ttk.Button(body, text="Toggle enabled", command=self.toggle, style="Manager.TButton")
        toggle.grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.buttons["Toggle enabled"] = toggle

        right = ttk.Frame(body, style="Manager.TFrame")
        right.grid(row=1, column=1, sticky="nsew", pady=(7, 0))
        self.detail = tk.Text(right, wrap="word", bg="#1a2432", fg="#edf2f9", padx=12, pady=9,
                              state="disabled", font=("Segoe UI", 10), highlightthickness=1,
                              highlightbackground="#33465c", relief="flat", height=1, width=12)
        scroll = ttk.Scrollbar(right, command=self.detail.yview)
        self.detail.configure(yscrollcommand=scroll.set)
        self.detail.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        ttk.Label(root, textvariable=self.status, style="Manager.TLabel", wraplength=730).pack(
            anchor="w", pady=(12, 0))

    def selected(self):
        return [self.names[index] for index in self.list.curselection()]

    def enabled(self):
        return [name for name in self.names if name not in self.disabled]

    def show_mods(self, indices):
        first, _ = self.list.yview()
        self.list.delete(0, "end")
        for name in self.names:
            checkbox = "☐" if name in self.disabled else "☑"
            self.list.insert("end", f" {checkbox}   {name}")
        for index in indices:
            self.list.selection_set(index)
        self.list.yview_moveto(first)
        self.library_heading.set(f"Installed mods  ·  {len(self.enabled())} enabled")

    def refresh(self, name=None):
        modding.MODS.mkdir(parents=True, exist_ok=True)
        self.names = modding.installed_mods()
        index = self.names.index(name) if name in self.names else 0
        self.show_mods([index] if self.names else [])
        if self.names:
            self.list.see(index)
        self.refresh_details()
        if self.on_change:
            self.on_change()

    def click_checkbox(self, event):
        if event.x > 32 or not self.names:
            return
        index = self.list.nearest(event.y)
        bounds = self.list.bbox(index)
        if bounds and bounds[1] <= event.y < bounds[1] + bounds[3]:
            self.set_enabled([self.names[index]])
        return "break"

    def toggle(self, event=None):
        self.set_enabled(self.selected())
        return "break"

    def set_enabled(self, names):
        if not names or self.job is not None:
            return
        chosen = set(names)
        disabled = self.disabled - chosen if chosen & self.disabled else self.disabled | chosen
        try:
            with tempfile.NamedTemporaryFile(dir=_ENABLED_SETTINGS.parent, prefix=".enabled-",
                                             delete=False) as output:
                pending = Path(output.name)
                output.write((json.dumps(sorted(disabled), indent=2) + "\n").encode("utf-8"))
            try:
                os.replace(pending, _ENABLED_SETTINGS)
            finally:
                pending.unlink(missing_ok=True)
        except OSError as error:
            self.status.set(str(error))
            return
        self.disabled = disabled
        self.show_mods(self.list.curselection())
        self.refresh_details()

    def refresh_details(self):
        chosen = self.selected()
        count = len(chosen)
        self.heading.set(chosen[0] if count == 1 else "Mod details")
        if count == 0:
            details = "Import a shared ZIP package to add it to your library."
        elif count > 1:
            details = "\n".join(chosen) + "\n\nCombine the selected mods into a new playable collection."
        else:
            try:
                folder = modding.mod_files(chosen[0])
                names = modding.character_labels(folder)
                rangers, actors, _ = modding.playtest_slots(chosen[0])
                enemies = [slot for slot in actors if slot.role == "Enemy"]
                bosses = [slot for slot in actors if slot.role == "Boss"]
                entries = [f"RANGERS  ({len(rangers)})", *(names.get(slot.name, "Signal Ranger" if slot.number == 1 else slot.name) for slot in rangers),
                           "", f"ENEMIES  ({len(enemies)})", *(names.get(slot.name, slot.name) for slot in enemies),
                           "", f"BOSSES  ({len(bosses)})", *(names.get(slot.name, slot.name) for slot in bosses),
                           "", "CUSTOM STAGES", *(title for title, _, _ in custom_stages(folder))]
                enabled = chosen[0] not in self.disabled
                details = "\n".join([("Enabled for play" if enabled else "Disabled for play"), "", *entries])
            except (OSError, ValueError, KeyError, AttributeError) as error:
                details = str(error)
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", details)
        self.detail.configure(state="disabled")
        availability = {"Import package...": True, "Export package...": count == 1,
                        "Combine mods...": count >= 2, "Play Enabled Mods": bool(self.enabled()),
                        "Open in Editor": count == 1, "Toggle enabled": count > 0}
        for label, button in self.buttons.items():
            available = availability[label]
            button.state(["!disabled"] if available and self.job is None else ["disabled"])

    def do_work(self, status, action, success):
        if self.job is not None:
            return
        self.status.set(status)
        self.job = (self.executor.submit(action), success)
        self.refresh_details()
        self.window.after(100, self.check_job)

    def check_job(self):
        future, success = self.job
        if not future.done():
            self.window.after(100, self.check_job)
            return
        self.job = None
        try:
            result = future.result()
            self.status.set(success(result))
        except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile, subprocess.SubprocessError) as error:
            self.status.set(str(error))
            messagebox.showerror("Mod Manager", str(error), parent=self.window)
        self.refresh_details()

    def import_mod(self):
        path = filedialog.askopenfilename(parent=self.window, title="Import Rita's Rewind mod",
                                          filetypes=[("Mod package", "*.zip")])
        if path:
            self.do_work("Importing package...", lambda: mod_packages.import_package(path), self.installed)

    def installed(self, name):
        self.refresh(name)
        return f"Added {name} to the mod library."

    def export_mod(self):
        if len(self.selected()) != 1:
            return
        name = self.selected()[0]
        path = filedialog.asksaveasfilename(parent=self.window, initialfile=f"{name}.zip",
                                          defaultextension=".zip", filetypes=[("Mod package", "*.zip")])
        if path:
            self.do_work("Preparing package...", lambda: mod_packages.export_package(name, path),
                         lambda _: f"Saved {Path(path).name}.")

    def combine(self):
        chosen = self.selected()
        if len(chosen) < 2:
            return
        name = simpledialog.askstring("Combine mods", "Name for the new mod",
                                      initialvalue=f"{chosen[0][:41]}-collection", parent=self.window)
        if name:
            self.do_work("Combining characters and stages...", lambda: mod_packages.combine_mods(chosen, name),
                         self.installed)

    def edit(self):
        if self.job is None and len(self.selected()) == 1:
            name = self.selected()[0]
            self.open_editor(name)

    def play(self):
        profiles = self.enabled()
        if not profiles:
            return

        def launch():
            output = subprocess.run(modding.tool_command("play-enabled", "--", *profiles),
                                    cwd=modding.ROOT, capture_output=True, text=True, encoding="utf-8",
                                    errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
            if output.returncode:
                raise ValueError(output.stderr.strip() or "The playtest could not start.")

        count = len(profiles)
        mods = f"{count} enabled {'mod' if count == 1 else 'mods'}"
        self.do_work(f"Building one playtest with {mods}...", launch,
                     lambda _: f"Launched one playtest with {mods}.")

    @staticmethod
    def _open_editor(name):
        subprocess.Popen(modding.editor_command(name), cwd=modding.ROOT)

    def close(self):
        if self.job is not None:
            return
        self.executor.shutdown(wait=False)
        self.window.destroy()


def main():
    root = tk.Tk()
    try:
        modding.ensure_game(root)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        messagebox.showerror("Mod Manager", str(error), parent=root)
        root.destroy()
        return
    ModManager(root)
    root.mainloop()


if __name__ == "__main__":
    main()
