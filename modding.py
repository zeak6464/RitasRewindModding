from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tempfile
import zipfile

from character_slots import (
    EXTRA_BOSSES, EXTRA_ENEMIES, EXTRA_RANGERS, RANGER_DONORS, RANGER_MOVES_FILE,
    contiguous_slots, installed_slots,
    ranger_animation_alias,
)
from stage_catalog import custom_stages, offline_stage

def application_folder() -> Path:
    """Folder that holds mods, the game path, and the unpacked archive."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


ROOT = application_folder()
SOURCE = ROOT / "archive" / "original.zip"
MODS = ROOT / "mods"
PLAYTEST = ROOT / "playtest"
NATIVE_ENEMY_NAME = EXTRA_ENEMIES[0].name
NATIVE_RANGER_NAME = EXTRA_RANGERS[0].name
CUSTOM_RANGER_IDLE = EXTRA_RANGERS[0].idle
CUSTOM_ENEMY_IDLE = EXTRA_ENEMIES[0].idle


def mod_files(name: str | Path) -> Path:
    if isinstance(name, Path):
        return name / "files"
    if name in ("", ".", "..") or "/" in name or "\\" in name:
        raise ValueError("Enter the name of a folder inside mods.")
    return MODS / name / "files"


def installed_mods() -> list[str]:
    if not MODS.is_dir():
        return []
    return sorted((path.name for path in MODS.iterdir()
                   if not path.name.startswith(".") and (path / "files").is_dir()),
                  key=str.casefold)


def character_labels(folder: Path) -> dict[str, str]:
    path = folder.parent / "character-labels.json"
    labels = json.loads(path.read_bytes()) if path.is_file() else {}
    if not isinstance(labels, dict) or not all(isinstance(value, str) for value in labels.values()):
        raise ValueError(f"{path.name} must map names to text.")
    return labels


def ranger_moves(folder: Path) -> dict[str, str]:
    path = folder.parent / RANGER_MOVES_FILE
    moves = json.loads(path.read_bytes()) if path.is_file() else {}
    names = {slot.name for slot in EXTRA_RANGERS}
    if not isinstance(moves, dict) or any(
        name not in names or donor not in RANGER_DONORS for name, donor in moves.items()
    ):
        raise ValueError(f"{path.name} must map custom Ranger slots to stock Rangers.")
    return moves


def extract(name: str, entries: list[str]) -> None:
    folder = mod_files(name)
    with zipfile.ZipFile(SOURCE) as archive:
        for entry in entries:
            member = archive.getinfo(entry)
            relative = PurePosixPath(member.filename)
            if member.is_dir() or relative.is_absolute() or ".." in relative.parts:
                raise ValueError(f"Choose an individual archive file: {entry}")
            destination = folder.joinpath(*relative.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, destination.open("xb") as output:
                shutil.copyfileobj(source, output)
            print(destination.relative_to(ROOT))


def cowabunga() -> Path:
    roots = []
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        roots.append(Path(bundled))
    roots.append(ROOT)
    roots.append(Path(__file__).resolve().parent)
    for folder in roots:
        candidate = folder / "tools" / "cowabunga" / "cowabunga64.exe"
        if candidate.is_file():
            return candidate
    raise ValueError("The game archive tool is missing. Download the app again.")


def tool_command(*args: str) -> list[str]:
    """Run modding.py, or this app's --tool command when packaged."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--tool", *args]
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe":
        python = python.with_name("python.exe")
    return [str(python), str(Path(__file__).resolve()), *args]


def editor_command(name: str) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--editor", "--mod", name]
    return [sys.executable, str(ROOT / "content_editor.py"), "--mod", name]


def game_folder() -> Path | None:
    path = ROOT / "game-path.txt"
    if not path.is_file():
        return None
    install = Path(path.read_text(encoding="utf-8").strip().strip('"'))
    if (install / "MMPR_RR.exe").is_file() and (install / "assets.pie").is_file():
        return install
    return None


def remember_game(install: Path) -> None:
    if not (install / "MMPR_RR.exe").is_file() or not (install / "assets.pie").is_file():
        raise ValueError("Choose the Steam folder that contains MMPR_RR.exe and assets.pie.")
    (ROOT / "game-path.txt").write_text(f"{install}\n", encoding="utf-8")


def require_game() -> Path:
    install = game_folder()
    if install is None:
        raise ValueError("Choose the Steam folder that contains MMPR_RR.exe.")
    for filename in ("MMPR_RR.exe", "steam_api64.dll"):
        if not (install / filename).is_file():
            raise ValueError(f"Couldn't find {filename} in {install}.")
    return install


def ensure_game(parent) -> None:
    """Remember the Steam install and unpack assets.pie once."""
    import tkinter as tk
    from tkinter import filedialog, messagebox

    install = game_folder()
    if install is None:
        messagebox.showinfo(
            "Rita's Rewind",
            "Choose the Steam folder that contains MMPR_RR.exe. Mods are saved next to this program.",
            parent=parent,
        )
        chosen = filedialog.askdirectory(parent=parent, title="Choose the Rita's Rewind game folder")
        if not chosen:
            raise ValueError("Choose the installed game folder to continue.")
        install = Path(chosen)
        remember_game(install)
    if SOURCE.is_file():
        return
    notice = tk.Toplevel(parent)
    notice.title("Rita's Rewind")
    notice.resizable(False, False)
    notice.transient(parent)
    tk.Label(notice, text="Reading the game files. This can take a few minutes.",
             padx=24, pady=20).pack()
    notice.update()
    SOURCE.parent.mkdir(parents=True, exist_ok=True)
    staging = SOURCE.with_name("original.zip.part")
    try:
        result = subprocess.run(
            [str(cowabunga()), "-k", "mighty-morphin", str(install / "assets.pie"), str(staging)],
            check=False, capture_output=True, text=True, errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if result.returncode:
            raise ValueError(result.stderr.strip() or "The game files could not be read.")
        with zipfile.ZipFile(staging) as archive:
            archive.getinfo("levels/level_rooftops.json")
        os.replace(staging, SOURCE)
    finally:
        staging.unlink(missing_ok=True)
        notice.destroy()


def convert(source: Path, output: Path) -> None:
    subprocess.run([str(cowabunga()), "-k", "mighty-morphin", str(source), str(output)], check=True)


def native_enemy_enabled(name: str | Path) -> bool:
    path = mod_files(name).parent / "native-enemy-slot.json"
    return path.is_file() and json.loads(path.read_bytes()) is True


def native_boss_enabled(name: str | Path) -> bool:
    path = mod_files(name).parent / "native-boss-slot.json"
    return path.is_file() and json.loads(path.read_bytes()) is True


def native_ranger_enabled(name: str | Path) -> bool:
    path = mod_files(name).parent / "native-ranger-slot.json"
    return path.is_file() and json.loads(path.read_bytes()) is True


def set_native_enemy(name: str, enabled: bool) -> None:
    path = mod_files(name).parent / "native-enemy-slot.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".native-", delete=False) as output:
        staging = Path(output.name)
        output.write(b"true\n" if enabled else b"false\n")
    try:
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)


def playtest_slots(name):
    folder = mod_files(name)
    ranger_art = installed_slots(folder, EXTRA_RANGERS)
    enemy_art = installed_slots(folder, EXTRA_ENEMIES)
    boss_art = installed_slots(folder, EXTRA_BOSSES)
    rangers = contiguous_slots(ranger_art, EXTRA_RANGERS) if native_ranger_enabled(name) else ()
    enemies = contiguous_slots(enemy_art, EXTRA_ENEMIES, fallback=True) if native_enemy_enabled(name) else ()
    bosses = contiguous_slots(boss_art, EXTRA_BOSSES) if native_boss_enabled(name) else ()
    return rangers, (*enemies, *bosses), (*enemy_art, *boss_art)


def stage_routes(name: str | Path) -> dict[str, str]:
    path = mod_files(name).parent / "stage-routes.json"
    if not path.is_file():
        return {}
    routes = json.loads(path.read_bytes())
    if not isinstance(routes, dict) or any(not isinstance(source, str) for source in routes.values()):
        raise ValueError("stage-routes.json must map each route slot to a level path.")
    return routes


def set_stage_routes(name: str, routes: dict[str, str]) -> None:
    path = mod_files(name).parent / "stage-routes.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".route-", delete=False) as output:
        staging = Path(output.name)
        output.write((json.dumps(routes, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    try:
        os.replace(staging, path)
    finally:
        staging.unlink(missing_ok=True)


def build(name: str | Path) -> Path:
    folder = mod_files(name)
    routes = stage_routes(name)
    files = {path.relative_to(folder).as_posix(): path
             for path in sorted(folder.rglob("*")) if path.is_file()}
    if not files and not routes:
        raise ValueError(f"Add files to {folder} before building.")
    rangers, enemies, _ = playtest_slots(name)
    moves = ranger_moves(folder)
    aliases = {}
    for slot in rangers:
        stem = ranger_animation_alias(slot, moves.get(slot.name, "red"))
        if stem == slot.animation_stem:
            continue
        for entry in (folder / slot.animation_dir).glob(f"{slot.animation_stem}*.json"):
            alias = f"{slot.animation_dir}/{stem}{entry.name[len(slot.animation_stem):]}"
            if alias in files:
                raise ValueError(f"{alias} is reserved for the custom Ranger move set.")
            aliases[alias] = entry
    allowed = {slot.name for slot in enemies}
    unavailable = {slot.name: json.dumps(slot.name).encode("utf-8")
                   for slot in (*EXTRA_ENEMIES, *EXTRA_BOSSES) if slot.name not in allowed}
    for entry, path in files.items():
        if unavailable and entry.startswith("levels/") and entry.endswith(".json"):
            raw = path.read_bytes()
            for slot, token in unavailable.items():
                if token in raw:
                    raise ValueError(f"{entry} uses {slot}. Create that slot or enable it in Characters.")

    PLAYTEST.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="build-", dir=PLAYTEST) as temporary:
        staging = Path(temporary)
        packed = staging / "assets.zip"
        with zipfile.ZipFile(SOURCE) as original, zipfile.ZipFile(packed, "w") as result:
            result.comment = original.comment
            stock_names = original.namelist()
            original_by_case = {entry.casefold(): entry for entry in stock_names}
            seen = set()
            for entry in files:
                if entry.casefold() in seen:
                    raise ValueError(f"Multiple mod files use the same name: {entry}")
                seen.add(entry.casefold())
                expected = original_by_case.get(entry.casefold(), entry)
                if entry != expected:
                    raise ValueError(f"Case mismatch. Use the archive spelling: {expected}")
            for slot, source in routes.items():
                if (not slot.startswith("levels/") or not slot.endswith(".json") or slot not in stock_names
                        or not source.startswith("levels/") or not source.endswith(".json")
                        or source not in stock_names and source not in files or source == slot):
                    raise ValueError(f"Invalid stage route: {slot} <- {source}")
                contents = files[source].open("rb") if source in files else original.open(source)
                with contents:
                    data = json.load(contents)
                if not isinstance(data, dict) or not isinstance(data.get("waves"), list):
                    raise ValueError(f"{source} does not contain a brawler stage.")
            for member in original.infolist():
                asset_name = routes.get(member.filename, member.filename)
                replacement = files.get(asset_name)
                # This game expects the original ZIP headers to have no local extras.
                # Keep the NTFS timestamp metadata in the central directory.
                local = copy.copy(member)
                local.extra = b""
                if member.is_dir():
                    result.writestr(local, b"")
                else:
                    contents = replacement.open("rb") if replacement else original.open(asset_name)
                    with contents, result.open(local, "w") as output:
                        shutil.copyfileobj(contents, output)
                local.extra = member.extra
            for entry in sorted(files.keys() - set(stock_names)):
                result.write(files[entry], entry, compress_type=zipfile.ZIP_STORED)
            for entry, source in aliases.items():
                result.write(source, entry, compress_type=zipfile.ZIP_STORED)
            for _, alias, source in custom_stages(folder):
                entry = f"levels/{alias}.json"
                if entry in files or entry.casefold() in original_by_case:
                    raise ValueError(f"{entry} is reserved for the Custom Stages menu.")
                result.writestr(entry, offline_stage(files[source].read_bytes()))

        with zipfile.ZipFile(packed) as result:
            corrupt = result.testzip()
            if corrupt is not None:
                raise ValueError(f"Archive verification failed for {corrupt}.")
        converted = staging / "assets.pie"
        convert(packed, converted)
        destination = PLAYTEST / "assets.pie"
        os.replace(converted, destination)

    for filename in files:
        print(f"  {filename}")
    for slot, source in routes.items():
        print(f"  {slot} <- {source}")
    print(f"Built {destination}")
    return destination


def play(name: str | Path, *, stage_browser=False) -> None:
    install = require_game()
    executable = "MMPR_RR.exe"

    running = subprocess.check_output(
        ["tasklist.exe", "/FI", f"IMAGENAME eq {executable}", "/FO", "CSV", "/NH"],
        text=True, errors="replace",
    )
    if f'"{executable}"'.lower() in running.lower():
        raise ValueError("Close the game before starting another playtest.")

    executable_path = install / executable
    extended = None
    folder = mod_files(name)
    rangers, enemies, enemy_art = playtest_slots(name)
    stages = [(title, alias) for title, alias, _ in custom_stages(folder)]
    if rangers or enemies or stages or stage_browser:
        try:
            from native_roster import expand_native_slots
            labels = character_labels(folder)
            moves = ranger_moves(folder)
            ranger_names = tuple(labels.get(slot.name, "Signal Ranger" if slot.number == 1 else slot.name)
                                 for slot in rangers)
            extended = expand_native_slots(executable_path.read_bytes(), rangers=rangers, enemies=enemies,
                                           custom_enemy_art=enemy_art, stages=stages, stage_browser=stage_browser,
                                           ranger_names=ranger_names,
                                           ranger_donors=tuple(moves.get(slot.name, "red") for slot in rangers))
        except ModuleNotFoundError as error:
            raise ValueError("The native playtest requires the Python pefile and capstone packages.") from error
    build(name)
    if extended is None:
        shutil.copy2(executable_path, PLAYTEST / executable)
    else:
        with tempfile.NamedTemporaryFile(dir=PLAYTEST, prefix=".native-", delete=False) as output:
            staging = Path(output.name)
            output.write(extended)
        try:
            os.replace(staging, PLAYTEST / executable)
        finally:
            staging.unlink(missing_ok=True)
    shutil.copy2(install / "steam_api64.dll", PLAYTEST / "steam_api64.dll")
    (PLAYTEST / "steam_appid.txt").write_text("2816870\n", encoding="ascii")
    profile = PLAYTEST / "profile"
    environment = os.environ.copy()
    for variable in ("APPDATA", "LOCALAPPDATA"):
        folder = profile / variable
        folder.mkdir(parents=True, exist_ok=True)
        environment[variable] = str(folder)
    process = subprocess.Popen([PLAYTEST / executable], cwd=PLAYTEST, env=environment,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    print(f"Started local playtest (PID {process.pid}).")


def play_enabled(profiles: list[str]) -> None:
    if not profiles:
        raise ValueError("Enable at least one mod to play.")
    installed = set(installed_mods())
    for name in profiles:
        if name not in installed:
            raise ValueError(f"{name} is no longer installed.")
    if len(profiles) == 1:
        play(profiles[0], stage_browser=True)
        return

    from mod_packages import compose_mods
    with tempfile.TemporaryDirectory(prefix=".enabled-", dir=MODS) as work:
        session = Path(work) / "session"
        compose_mods(profiles, session, layer_conflicts=True)
        play(session, stage_browser=True)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description="Rita's Rewind asset modding tools")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list original archive paths").add_argument(
        "contains", nargs="?", default="", help="optional text to match")
    extract_parser = commands.add_parser("extract", help="copy original files into a mod")
    extract_parser.add_argument("mod")
    extract_parser.add_argument("entries", nargs="+")
    commands.add_parser("build", help="build a test archive").add_argument("mod")
    play_parser = commands.add_parser("play", help="build and launch")
    play_parser.add_argument("mod")
    play_parser.add_argument("--stage-browser", action="store_true", help="show Custom Stages even for an empty list")
    commands.add_parser("play-enabled", help="build and launch one session with these mods").add_argument(
        "profiles", nargs="+")
    args = parser.parse_args()
    try:
        if args.command == "list":
            with zipfile.ZipFile(SOURCE) as archive:
                for entry in archive.infolist():
                    if not entry.is_dir() and args.contains.casefold() in entry.filename.casefold():
                        print(entry.filename)
        elif args.command == "extract":
            extract(args.mod, args.entries)
        elif args.command == "build":
            build(args.mod)
        elif args.command == "play-enabled":
            play_enabled(args.profiles)
        else:
            play(args.mod, stage_browser=args.stage_browser)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

