"""Turn a block hash into the exact checks a page will face.

The seed only exists after answers are locked, so neither a miner nor the
validator can know in advance which screens or which controls will be used.
Every validator derives the same probes from the same block.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass

# Together the widths leave no gap, so a page cannot be broken at a size that is never drawn.
SCREENS = (
    # name, width range, height range, pixel densities
    ("phone", (320, 480), (560, 950), (2,)),
    ("tablet", (481, 1000), (700, 1300), (1, 2)),
    ("desktop", (1001, 1920), (640, 1100), (1,)),
)
WORDS = ("Ada", "Tunde", "Wren", "Ines", "Kofi", "Mirela", "Bo", "Saoirse")
VERBS = {"tab": "switch to", "checkbox": "tick", "radio": "choose", "summary": "open"}
MAX_STEPS = 4


@dataclass(frozen=True)
class Control:
    """Something a person can use on the page, named the way a screen reader names it."""

    role: str
    name: str
    nth: int = 0


@dataclass(frozen=True)
class Step:
    control: Control
    text: str | None = None  # typed into text boxes; None means click

    def __str__(self) -> str:
        name = f'"{self.control.name}"'
        if self.text:
            return f"type {self.text} in {name}"
        return f"{VERBS.get(self.control.role, 'press')} {name}"


@dataclass(frozen=True)
class Screen:
    name: str
    width: int
    height: int
    density: int
    walk_seed: int

    def steps(self, controls: list[Control]) -> list[Step]:
        """Choose which controls to use, and in which order."""
        rng = random.Random(self.walk_seed)
        chosen = rng.sample(controls, min(len(controls), MAX_STEPS))
        return [Step(c, rng.choice(WORDS) if c.role == "textbox" else None) for c in chosen]


def draw_seed(block_hash: str, page_id: str) -> int:
    raw = f"paperweight/1|{block_hash.lower()}|{page_id}".encode()
    return int.from_bytes(hashlib.sha256(raw).digest(), "big")


def screens(block_hash: str, page_id: str) -> list[Screen]:
    rng = random.Random(draw_seed(block_hash, page_id))
    return [
        Screen(name, rng.randint(*w), rng.randint(*h), rng.choice(d), rng.getrandbits(64)) for name, w, h, d in SCREENS
    ]
