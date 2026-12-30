"""Parcours descendant. Les données de contexte ne sortent pas de leur dossier."""

from collections.abc import Callable
from pathlib import Path
from unicodedata import normalize

from .config import Settings
from .extract import protected_name, read_file
from .journal import log, record
from .model import Decide, Decision, FileDecision, IncompleteReading, ModelError, RenderingError
from .progress import Tracker
from .state import Item, Kind, RunState, Stamp
from .tools import (
    check_target,
    create_directory,
    directory_id,
    directory_sample,
    inspect_entry,
    list_directory,
)


def key(path: Path) -> Path:
    # Aussi protéger les volumes macOS insensibles à la casse/normalisation Unicode.
    return Path(normalize("NFC", str(path)).casefold())


def prepare_review(state: RunState, review: Path):
    item = Item(
        review,
        "directory",
        "mkdir",
        "Dossier réservé aux propositions de suppression.",
        destination=review,
    )
    try:
        try:
            directory_id(review)
            item.result, item.detail = "skipped", "Dossier réservé déjà présent."
        except FileNotFoundError:
            log(state, "prepare", item)
            create_directory(review, directory_id(review.parent))
            item.result = "executed"
    except (OSError, ValueError) as exc:
        item.result, item.detail = "error", f"Dossier réservé inaccessible ({exc})."
    record(state, item)


class Planner:
    def __init__(
        self,
        state: RunState,
        settings: Settings,
        known: dict[Path, str],
        decide: Decide,
        tracker: Tracker,
        progress: Callable[[Path], None] | None = None,
    ):
        self.state = state
        self.options = state["options"]
        self.root = self.options.root
        self.review = self.root / settings.review_dir
        self.runs = state["log_path"].parent.parent
        self.known = known
        self.decide = decide
        self.progress = progress
        self.tracker = tracker
        self.folders: dict[Path, list[str]] = {}
        self.sizes: dict[Path, int] = {}
        self.failed: dict[Path, str] = {}
        self.validation = "pending" if self.options.execution == "approve" else "not_required"
        self.planned_folders: set[Path] = set()
        self.moving: set[Path] = set()
        self.reserved: set[Path] = set()
        self.config_files = {key(p) for p in (settings.conf, settings.env_file) if p is not None}
        self.pinned: set[Path] = {key(p) for p in self.runs.parents}
        for path in self.config_files:
            self.pinned.update(path.parents)

    def excluded(self, path: Path) -> bool:
        normalized = key(path)
        return (
            normalized in self.config_files
            or ".git" in normalized.parts
            or key(self.review).name in normalized.parts
            or normalized.is_relative_to(key(self.runs))
        )

    def _inventory(self):
        # Un premier passage sur les noms donne un dénominateur sans lire les contenus.
        stack = [(self.root, 0)]
        while stack:
            folder, depth = stack.pop()
            self.tracker.start(folder, "Inventaire des éléments")
            subdirs = set() if self.options.descend(depth) else None
            try:
                names = [
                    name
                    for name in list_directory(folder, subdirs=subdirs)
                    if not self.excluded(folder / name)
                ]
            except (OSError, ValueError) as exc:
                self.failed[folder] = str(exc)
                continue
            self.folders[folder] = names
            self.sizes[folder] = len(names)
            if subdirs:
                stack.extend((folder / name, depth + 1) for name in names if name in subdirs)
        for folder in reversed(self.sizes):
            if folder != self.root:
                self.sizes[folder.parent] += self.sizes[folder]

    def analyze(self):
        self._inventory()
        self.tracker.phase("Analyse", self.sizes.get(self.root, 1), "Examen du contenu")
        if self.root in self.failed:
            item = Item(
                self.root,
                "directory",
                "skip",
                "Parcours impossible.",
                result="error",
                detail=self.failed[self.root],
            )
            record(self.state, item)
            self.tracker.done(item)
            return
        stack = [(self.root, 0)]
        while stack:
            folder, depth = stack.pop()
            children = self._folder(folder, depth, self.folders.pop(folder))
            stack.extend((child, depth + 1) for child in reversed(children))

    def _folder(self, folder: Path, depth: int, names: list[str]) -> list[Path]:
        memory = None
        if depth or self.options.root_memory:
            memory = {
                "role": self.known.get(folder, ""),
                "sample": [n for n in names if not protected_name(n)][:24],
                "recent": [],
            }
        children = []
        try:
            for name in names:
                path = folder / name
                self.tracker.start(path, "Lecture des métadonnées et du contenu")
                if self.progress:
                    self.progress(path)
                item, role = self._item(path, memory, self.options.descend(depth))
                pruned = self.sizes.get(path, 0)
                if item.kind == "directory":
                    if item.result is None:
                        item.analysis += (
                            " · Proposition globale, descendants non traités séparément."
                        )
                    elif self.options.descend(depth):
                        if item.analysis and path in self.folders:
                            children.append(path)
                            pruned = 0
                        else:
                            item.analysis = "Dossier inaccessible, contenu non analysé."
                    else:
                        item.analysis += " · Contenu hors profondeur demandée."
                record(self.state, item)
                self.tracker.done(item, pruned=pruned)
                if memory is not None and not protected_name(name):
                    if role and folder not in self.known:
                        memory["role"] = role
                    memory["recent"].append(
                        {
                            "name": name,
                            "action": item.action,
                            "reason": item.reason,
                            "destination": str(item.destination.parent) if item.destination else "",
                        }
                    )
                    memory["recent"] = memory["recent"][-6:]
        finally:
            if memory is not None:
                memory.clear()
        return children

    def _item(self, path: Path, memory: dict | None, descend: bool) -> tuple[Item, str]:
        kind: Kind = "other"
        analysis = ""
        try:
            kind, signature = inspect_entry(path)
            if kind in ("symlink", "other"):
                reason = (
                    "Lien symbolique non suivi." if kind == "symlink" else "Fichier spécial ignoré."
                )
                return Item(path, kind, "skip", reason, result="skipped", analysis="Non lu"), ""
            excerpt = ""
            visuals = ()
            child_names = None
            if kind == "file":
                reading = read_file(path, signature)
                analysis = reading.status
                if not reading.excerpt and not reading.visuals:
                    if self.options.must_act and reading.error != "access":
                        return self._review_unclassified(path, signature, reading.status), ""
                    return Item(
                        path,
                        kind,
                        "skip",
                        analysis,
                        analysis="Non analysé",
                        result="error" if reading.error else "skipped",
                    ), ""
                excerpt, visuals = reading.excerpt, reading.visuals
            elif path in self.failed:
                return Item(
                    path,
                    kind,
                    "skip",
                    "Parcours impossible.",
                    result="error",
                    detail=self.failed[path],
                ), ""
            elif self.options.files_only:
                return Item(
                    path,
                    kind,
                    "skip",
                    "Analyse fichier par fichier, dossier laissé en place.",
                    analysis="Dossier hors classement global",
                    result="skipped",
                ), ""
            elif self.options.must_act and any(
                key(p).is_relative_to(key(path)) for p in self.known
            ):
                # Ne pas déplacer une destination configurée avec son dossier parent.
                directory_id(path)
                return Item(
                    path,
                    kind,
                    "keep",
                    "Ce dossier est une destination de conf.json ou en contient une.",
                    analysis="Dossier de classement protégé",
                    result="skipped",
                ), ""
            else:
                if descend:
                    child_names = [
                        name
                        for name in directory_sample(path)
                        if not protected_name(name) and not self.excluded(path / name)
                    ]
                    analysis = f"Dossier évalué par contexte et aperçu de {len(child_names)} nom(s)"
                else:
                    directory_id(path)
                    analysis = "Dossier évalué par nom et contexte"
            known = {
                str(p): desc
                for p, desc in self.known.items()
                if (memory is not None or p != self.root)
                and not self.excluded(p)
                and (self.options.mode == "clean" or p.is_relative_to(self.root))
            }
            context = {
                "root": str(self.root),
                "folder": str(path.parent),
                "name": path.name,
                "kind": kind,
                "analysis": analysis,
                "excerpt": excerpt,
                "child_names": child_names,
                "known_directories": known,
                "must_act": self.options.must_act,
                "memory": None if memory is None else {**memory, "recent": memory["recent"].copy()},
            }
            if visuals:
                context["visuals"] = visuals
            decision = self.decide(self.options.mode, context)
            uncertain = isinstance(decision, FileDecision) and decision.certainty == "uncertain"
            if uncertain:
                if not self.options.must_act:
                    return Item(
                        path,
                        kind,
                        "skip",
                        "Classement incertain, fichier laissé en place.",
                        analysis=analysis,
                        result="skipped",
                        detail=decision.reason,
                    ), ""
                analysis += " · Classement incertain"
            elif isinstance(decision, FileDecision):
                analysis += f" · Contenu reconnu — {decision.nature}"
            original = decision
            if self.options.must_act:
                decision = self._must_act(path, decision, known, uncertain)
            item = self._proposal(path, kind, signature, decision)
            item.analysis = analysis
            if decision.action == "review" and original.action != "review" and not item.detail:
                item.detail = f"Avis initial du modèle ({original.action}) — {original.reason}"
            return item, "" if uncertain else decision.role
        except IncompleteReading as exc:
            analysis = f"{analysis} · Lecture incomplète"
            if self.options.must_act and kind == "file":
                return self._review_unclassified(path, signature, str(exc), analysis), ""
            return Item(
                path,
                kind,
                "skip",
                str(exc),
                result="error" if isinstance(exc, RenderingError) else "skipped",
                analysis=analysis,
            ), ""
        except (OSError, ValueError, ModelError) as exc:
            return Item(
                path,
                kind,
                "skip",
                "Analyse impossible, élément laissé en place.",
                result="error",
                analysis=analysis,
                detail=str(exc),
            ), ""

    def _review_unclassified(
        self, path: Path, signature: Stamp, cause: str, analysis: str = "Non analysé"
    ) -> Item:
        """Applique --must-act sans attribuer une compréhension du contenu au modèle."""
        decision = Decision(
            action="review",
            destination="",
            reason=f"{cause[:200].rstrip('.')}. Mise de côté pour vérification selon --must-act.",
            role="",
        )
        item = self._proposal(path, "file", signature, decision)
        item.analysis = analysis
        return item

    @staticmethod
    def _must_act(
        path: Path, decision: Decision, known: dict[str, str], uncertain: bool
    ) -> Decision:
        """Applique la règle même si le modèle renvoie encore keep, skip ou un classement incertain."""
        if decision.action == "review":
            return decision
        if not uncertain:
            if decision.action == "move" and str(Path(decision.destination)) in known:
                if key(Path(decision.destination)) != key(path.parent):
                    return decision
                return Decision(
                    action="keep",
                    destination="",
                    role=decision.role,
                    reason="Élément déjà classé dans le dossier retenu de conf.json.",
                )
            if decision.action == "keep" and str(path.parent) in known:
                return decision
        if not known:
            reason = "Aucun dossier de conf.json disponible pour cet élément."
        elif uncertain:
            reason = "Classement incertain dans les dossiers de conf.json."
        elif decision.action == "move":
            reason = "La destination proposée ne figure pas dans conf.json."
        else:
            reason = "Aucune destination de conf.json retenue par le modèle."
        return Decision(
            action="review",
            destination="",
            role=decision.role,
            reason=f"{reason} Mise de côté pour vérification selon --must-act.",
        )

    def _proposal(self, path: Path, kind: Kind, signature: Stamp, decision: Decision) -> Item:
        action = decision.action
        if (
            action == "keep"
            and self.options.mode == "clean"
            and path.parent == self.root
            and not self.options.root_memory
        ):
            return Item(
                path,
                kind,
                "skip",
                decision.reason,
                result="skipped",
                detail="Aucune destination suffisamment justifiée.",
            )
        if action in ("keep", "skip"):
            return Item(path, kind, action, decision.reason, result="skipped")
        item = Item(path, kind, action, decision.reason, stamp=signature)
        try:
            folder = self._destination(decision)
            target = folder / path.name
            item.destination = target
            if key(folder) == key(path.parent):
                raise ValueError("Élément déjà dans le dossier demandé.")
            if kind == "directory" and (
                key(folder).is_relative_to(key(path)) or key(path) in self.pinned
            ):
                raise ValueError("Le dossier contient la cible ou une destination réservée.")
            if any(parent in self.moving for parent in (key(folder), *key(folder).parents)):
                raise ValueError("La destination est elle-même en cours de déplacement.")
            missing = self._missing_folders(folder) if self.options.mode == "organize" else []
            if self.options.must_act and action == "review":
                target, item.target_id = self._review_target(target)
                if target != item.destination:
                    item.destination = target
                    item.detail = (
                        "Collision de noms. Destination numérotée pour éviter tout écrasement."
                    )
            else:
                if key(target) in self.reserved or target in self.planned_folders:
                    raise FileExistsError("Collision de noms, aucun écrasement.")
                if not missing:
                    item.target_id = check_target(target)
            for new in missing:
                if new in self.planned_folders:
                    continue
                parent_id = None if new.parent in self.planned_folders else directory_id(new.parent)
                record(
                    self.state,
                    Item(
                        new,
                        "directory",
                        "mkdir",
                        f"Classement de {path.name} — {decision.reason}",
                        destination=new,
                        validation=self.validation,
                        target_id=parent_id,
                    ),
                )
                self.planned_folders.add(new)
            self.reserved.add(key(target))
            self.pinned.update((key(folder), *key(folder).parents))
            if kind == "directory":
                self.moving.add(key(path))
            item.validation = self.validation
        except (OSError, ValueError) as exc:
            item.result, item.detail = "error", str(exc)
        return item

    def _review_target(self, target: Path) -> tuple[Path, tuple[int, int]]:
        """Fixer le nom avant validation, y compris si plusieurs sources ont le même nom."""
        candidate = target
        number = 1
        while True:
            if key(candidate) not in self.reserved:
                try:
                    return candidate, check_target(candidate)
                except FileExistsError:
                    pass
            number += 1
            candidate = target.with_name(f"{target.stem} ({number}){target.suffix}")

    def _destination(self, decision: Decision) -> Path:
        if decision.action == "review":
            if self.options.mode != "clean" or decision.destination:
                raise ValueError("Mise à l’écart non autorisée.")
            return self.review
        raw = decision.destination
        folder = Path(raw)
        if not raw or ".." in folder.parts or "\\" in raw or any(ord(c) < 32 for c in raw):
            raise ValueError("Destination invalide.")
        if self.options.mode == "clean":
            if folder not in self.known:
                raise ValueError("Destination absente de conf.json.")
        else:
            if folder.is_absolute():
                raise ValueError("En organize, chemin relatif à la racine requis.")
            folder = self.root / folder
        if self.excluded(folder):
            raise ValueError("Dossier réservé interdit comme destination.")
        return folder

    def _missing_folders(self, folder: Path) -> list[Path]:
        missing = []
        current = self.root
        for part in folder.relative_to(self.root).parts:
            current /= part
            if key(current) in self.reserved:
                raise ValueError("Destination déjà réservée à un déplacement.")
            try:
                directory_id(current)
            except FileNotFoundError:
                missing.append(current)
        return missing
