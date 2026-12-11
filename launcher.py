"""Open the content editor or the mod manager."""

import subprocess
import sys
import tkinter as tk
from tkinter import messagebox, ttk

import modding

BG = "#101620"
TEXT = "#edf2f9"
MUTED = "#a2b3c7"
ACCENT = "#6edbd3"
PANEL = "#1a2432"


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--tool":
        sys.argv = [sys.argv[0], *sys.argv[2:]]
        modding.main()
        return
    if "--editor" in sys.argv:
        sys.argv = [sys.argv[0], *[arg for arg in sys.argv[1:] if arg != "--editor"]]
        from content_editor import main as editor_main
        editor_main()
        return
    if "--manager" in sys.argv:
        from mod_manager import main as manager_main
        manager_main()
        return
    if not getattr(sys, "frozen", False):
        from content_editor import main as editor_main
        editor_main()
        return
    open_home()


def open_home():
    root = tk.Tk()
    root.title("Rita's Rewind")
    root.configure(bg=BG)
    root.resizable(False, False)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("Home.TFrame", background=BG)
    style.configure("Home.TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 11))
    style.configure("HomeTitle.TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 22, "bold"))
    style.configure("HomeMuted.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 10))
    style.configure("Home.TButton", padding=(14, 10), background=PANEL, foreground=TEXT)
    style.map("Home.TButton", background=[("active", "#33465c")])
    style.configure("HomeAccent.TButton", padding=(14, 10), background=ACCENT, foreground=BG)
    style.map("HomeAccent.TButton", background=[("active", "#9de9e3")])
    page = ttk.Frame(root, padding=28, style="Home.TFrame")
    page.pack()
    ttk.Label(page, text="Rita's Rewind", style="HomeTitle.TLabel").pack(anchor="w")
    ttk.Label(page, text="Edit the game, or add mods and play them.",
              style="HomeMuted.TLabel").pack(anchor="w", pady=(6, 18))
    try:
        modding.ensure_game(root)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        messagebox.showerror("Rita's Rewind", str(error), parent=root)
        root.destroy()
        return

    def start(kind):
        root.destroy()
        if kind == "editor":
            from content_editor import main as editor_main
            editor_main()
        else:
            from mod_manager import main as manager_main
            manager_main()

    ttk.Button(page, text="Content Editor", style="HomeAccent.TButton",
               command=lambda: start("editor")).pack(fill="x")
    ttk.Button(page, text="Mod Manager", style="Home.TButton",
               command=lambda: start("manager")).pack(fill="x", pady=(8, 0))
    ttk.Label(page, text="The first launch reads your installed game. Mods stay in a folder next to this program.",
              style="HomeMuted.TLabel", wraplength=360).pack(anchor="w", pady=(16, 0))
    root.mainloop()


if __name__ == "__main__":
    main()
