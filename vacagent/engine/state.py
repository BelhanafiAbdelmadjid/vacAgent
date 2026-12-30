from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypedDict

Mode = Literal["clean", "organize"]
Execution = Literal["approve", "auto"]
Kind = Literal["file", "directory", "symlink", "other"]
Action = Literal["keep", "skip", "mkdir", "move", "review"]
Validation = Literal["pending", "approved", "rejected", "not_required"]
Result = Literal["executed", "rejected", "skipped", "error"]
Stamp = tuple[int, int, int, int, int]


@dataclass(frozen=True)
class Options:
    root: Path
    mode: Mode
    execution: Execution = "approve"
    subdirs: bool = False
    max_depth: int | None = None
    root_memory: bool = True
    files_only: bool = False
    must_act: bool = False

    def __post_init__(self):
        if self.mode not in ("clean", "organize") or self.execution not in ("approve", "auto"):
            raise ValueError("Mode inconnu.")
        if self.must_act and self.mode != "clean":
            raise ValueError("--must-act est réservé au mode clean.")
        if self.max_depth is not None:
            if not self.subdirs:
                raise ValueError("--max-depth nécessite --subdirs.")
            if self.max_depth < 0:
                raise ValueError("--max-depth doit être positif ou nul.")
        if not self.root.is_absolute() or self.root.is_symlink() or not self.root.is_dir():
            raise ValueError(
                "La racine doit être un répertoire absolu existant, hors lien symbolique."
            )
        object.__setattr__(self, "root", self.root.resolve(strict=True))

    def descend(self, depth: int) -> bool:
        return self.subdirs and (self.max_depth is None or depth < self.max_depth)


@dataclass
class Item:
    path: Path
    kind: Kind
    action: Action
    reason: str
    destination: Path | None = None
    validation: Validation = "not_required"
    result: Result | None = None
    analysis: str = ""
    detail: str = ""
    # Empreintes techniques de la source et du répertoire cible, sans contenu.
    stamp: Stamp | None = None
    target_id: tuple[int, int] | None = None


class RunState(TypedDict):
    options: Options
    run_id: str
    started_at: str
    log_path: Path
    report_path: Path
    items: list[Item]
    interrupted: bool
