"""Stable names and asset paths for the playtest's extra character slots."""

from dataclasses import dataclass


MAX_EXTRA_SLOTS = 8
RANGER_DONORS = ("red", "blue", "black", "pink", "yellow", "green")
RANGER_MOVES_FILE = "ranger-moves.json"


@dataclass(frozen=True)
class ExtraSlot:
    role: str
    number: int

    @property
    def name(self):
        suffix = f" {self.number}" if self.number > 1 else ""
        return f"Custom {self.role}{suffix}"

    @property
    def ranger(self):
        return self.role == "Ranger"

    @property
    def boss(self):
        return self.role == "Boss"

    @property
    def animation_stem(self):
        if self.ranger:
            return "sig_" if self.number == 1 else f"s{self.number:02d}_"
        if self.boss:
            # Goldar's animation names all start with the 7-character "goldar_".
            return f"boss{self.number:02d}_"
        variant = "extra" if self.number == 1 else f"ex{self.number:03d}"
        return f"putty_patroller_{variant}_"

    @property
    def animation_dir(self):
        if self.ranger:
            return "anims/rangers/red"
        if self.boss:
            return "anims/bosses/goldar"
        return "anims/enemies/patroller/green"

    @property
    def idle(self):
        return f"{self.animation_dir}/{self.animation_stem}idle.json"

    @property
    def sprite_prefix(self):
        if self.boss:
            return f"bosses/boss{self.number:02d}/"
        base = "rangers/signal" if self.ranger else "putties/patroller_extra"
        suffix = f"_{self.number}" if self.number > 1 else ""
        return f"{base}{suffix}/"

    @property
    def portrait(self):
        return f"select/ranger_{6 + self.number}"

    @property
    def flag(self):
        if self.ranger:
            return "native-ranger-slot.json"
        if self.boss:
            return "native-boss-slot.json"
        return "native-enemy-slot.json"


EXTRA_RANGERS = tuple(ExtraSlot("Ranger", n) for n in range(1, MAX_EXTRA_SLOTS + 1))
EXTRA_ENEMIES = tuple(ExtraSlot("Enemy", n) for n in range(1, MAX_EXTRA_SLOTS + 1))
EXTRA_BOSSES = tuple(ExtraSlot("Boss", n) for n in range(1, MAX_EXTRA_SLOTS + 1))
EXTRA_SLOTS = {slot.name: slot for slot in (*EXTRA_RANGERS, *EXTRA_ENEMIES, *EXTRA_BOSSES)}


def ranger_animation_alias(slot, donor):
    # The native lookup for some Rangers hashes a fixed-length animation name.
    return slot.animation_stem[:-1].ljust(len(donor), "x") + "_"


def installed_slots(folder, slots):
    return tuple(slot for slot in slots if (folder / slot.idle).is_file())


def contiguous_slots(installed, slots, *, fallback=False):
    if not installed:
        return slots[:1] if fallback else ()
    if installed != slots[:len(installed)]:
        raise ValueError(f"The custom {slots[0].role.lower()} slots have a gap. Recreate the missing slot in Characters.")
    return installed
