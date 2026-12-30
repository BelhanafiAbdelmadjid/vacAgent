"""Instantanés sans extraits de fichiers, partagés entre les deux affichages."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from .state import Item

Phase = Literal[
    "Préparation", "Analyse", "Validation", "Exécution", "Rapport", "Terminé", "Interrompu"
]


@dataclass(frozen=True)
class Progress:
    report_path: Path
    phase: Phase = "Préparation"
    activity: str = "Inventaire des éléments"
    current: Path | None = None
    model: str = ""
    completed: int = 0
    total: int = 0
    part: int = 0
    parts: int = 0
    decisions: int = 0
    skipped: int = 0
    errors: int = 0
    moved: int = 0
    retries: int = 0

    @property
    def percent(self) -> int:
        if self.phase == "Terminé":
            return 100
        if not self.total:
            return 0
        # Une partie commencée ne compte pas encore comme terminée.
        fraction = (self.part - 1) / self.parts if self.parts and self.part else 0
        return min(100, int(100 * (self.completed + fraction) / self.total))


Listener = Callable[[Progress], None]


class Tracker:
    def __init__(self, path: Path, listener: Listener):
        self.event = Progress(path)
        self.listener = listener

    def update(self, **fields):
        self.event = replace(self.event, **fields)
        self.listener(self.event)

    def phase(self, phase: Phase, total: int, activity: str):
        self.update(
            phase=phase,
            total=total,
            completed=0,
            activity=activity,
            current=None,
            model="",
            part=0,
            parts=0,
        )

    def start(self, path: Path, activity: str):
        self.update(current=path, activity=activity, model="", part=0, parts=0)

    def step(self, activity: str, model: str, part: int, parts: int):
        self.update(activity=activity, model=model, part=part, parts=parts)

    def retry(self, diagnostic: str):
        self.update(activity=diagnostic, retries=self.event.retries + 1)

    def done(self, item: Item, *, pruned: int = 0):
        e = self.event
        fields = {}
        if e.phase == "Analyse":
            if item.result == "error":
                fields["errors"] = e.errors + 1
            elif item.action == "skip":
                fields["skipped"] = e.skipped + 1
            else:
                fields["decisions"] = e.decisions + 1
        elif e.phase == "Exécution":
            if item.result == "executed" and item.action in ("move", "review"):
                fields["moved"] = e.moved + 1
            elif item.result == "error":
                fields["errors"] = e.errors + 1
        self.update(
            completed=e.completed + 1,
            total=e.total - pruned,
            current=item.path,
            model="",
            part=0,
            parts=0,
            activity="Erreur" if item.result == "error" else "Étape terminée",
            **fields,
        )
