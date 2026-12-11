"""Collect community brawler stages and prepare their offline entry points."""

import json
from pathlib import PurePosixPath


MAX_CUSTOM_STAGES = 32


def is_brawler_stage(data):
    return (isinstance(data, dict) and isinstance(data.get("waves"), list)
            and isinstance(data.get("players"), dict)
            and isinstance(data.get("background"), list))


def custom_stages(folder):
    labels_path = folder.parent / "custom-stages.json"
    labels = json.loads(labels_path.read_bytes()) if labels_path.is_file() else {}
    if not isinstance(labels, dict) or not all(isinstance(value, str) for value in labels.values()):
        raise ValueError("custom-stages.json must map level paths to display names.")
    stages = []
    for file in sorted((folder / "levels").rglob("*.json")):
        raw = json.loads(file.read_bytes())
        if not is_brawler_stage(raw):
            continue
        relative = file.relative_to(folder).as_posix()
        default = PurePosixPath(relative).stem.removeprefix("level_").replace("_", " ").replace("-", " ").title()
        title = labels.get(relative, default).strip()[:38] or default[:38]
        alias = f"rr_custom_stage_{len(stages) + 1:02d}"
        stages.append((title, alias, relative))
    if len(stages) > MAX_CUSTOM_STAGES:
        raise ValueError(f"Custom Stages supports up to {MAX_CUSTOM_STAGES} stages in one mod.")
    return stages


def offline_stage(raw):
    data = json.loads(raw)
    data.pop("cutscene", None)
    data["spawn_teens"] = False
    data["restore_player_health"] = True
    players = data["players"]
    if not players.get("positions"):
        points = data.get("respawns", {}).get("positions", [])
        start = points[0] if points else {"x": 140.0, "y": 0.0, "z": 215.0}
        players["positions"] = [start.copy() for _ in range(6)]
    players["enabled"] = True
    # Standalone stages spawn the chosen Ranger during brawler initialization.
    # Type 1 waits for the story's entrance sequence.
    players["spawn_type"] = 0.0
    return (json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")
