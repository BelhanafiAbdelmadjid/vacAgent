"""Opérations locales. Aucun chemin fourni par le modèle n'est une commande."""

import ctypes
import os
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .state import Kind, Stamp


@contextmanager
def directory_fd(path: Path, *, create_parents: bool = False) -> Iterator[int]:
    """Ouvre chaque composant sans suivre de lien, même après une validation CLI."""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Chemin de dossier interdit ({path}).")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:]:
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create_parents:
                    raise
                os.mkdir(part, mode=0o700, dir_fd=fd)
                child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def list_directory(path: Path, *, subdirs: set[str] | None = None) -> list[str]:
    """Inventaire des noms et, sur demande, des dossiers réels. Aucun fichier ouvert."""
    names = []
    with directory_fd(path) as fd, os.scandir(fd) as entries:
        for entry in entries:
            names.append(entry.name)
            if subdirs is not None:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        subdirs.add(entry.name)
                except OSError:
                    # L'analyse vérifiera cet élément individuellement.
                    continue
    return sorted(names, key=lambda name: (name.casefold(), name))


def directory_sample(path: Path, limit: int = 12) -> list[str]:
    """Aperçu de noms seulement, sans ouvrir de descendant."""
    from itertools import islice

    with directory_fd(path) as fd, os.scandir(fd) as entries:
        return [entry.name for entry in islice(entries, limit)]


def check_target(path: Path) -> tuple[int, int]:
    """Vérifie le parent avant tout accès au nom final, même pour une simple collision."""
    with directory_fd(path.parent) as fd:
        try:
            os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            return identity(fd)
        raise FileExistsError("Collision de noms, aucun écrasement.")


def identity(fd: int) -> tuple[int, int]:
    info = os.fstat(fd)
    return info.st_dev, info.st_ino


def directory_id(path: Path) -> tuple[int, int]:
    with directory_fd(path) as fd:
        return identity(fd)


def stamp(info: os.stat_result) -> Stamp:
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns


def inspect_entry(path: Path) -> tuple[Kind, Stamp]:
    with directory_fd(path.parent) as fd:
        info = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
    if stat.S_ISLNK(info.st_mode):
        return "symlink", stamp(info)
    if stat.S_ISDIR(info.st_mode):
        return "directory", stamp(info)
    if stat.S_ISREG(info.st_mode):
        return "file", stamp(info)
    return "other", stamp(info)


def read_bytes(path: Path, expected: Stamp, limit: int) -> bytes:
    with directory_fd(path.parent) as parent:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            if stamp(os.fstat(fd)) != expected or not stat.S_ISREG(expected[2]):
                raise ValueError("Le fichier a changé avant lecture.")
            data = stream.read(limit + 1)
            if stamp(os.fstat(fd)) != expected or len(data) != expected[3]:
                raise ValueError("Le fichier a changé pendant la lecture.")
            return data


def create_directory(path: Path, parent_id: tuple[int, int]) -> tuple[int, int]:
    with directory_fd(path.parent) as fd:
        if identity(fd) != parent_id:
            raise ValueError("Le dossier parent a changé depuis l’analyse.")
        os.mkdir(path.name, mode=0o700, dir_fd=fd)
        info = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("Dossier remplacé pendant la création.")
        return info.st_dev, info.st_ino


def move_item(source: Path, destination: Path, expected: Stamp, target_id: tuple[int, int]):
    """Renommage atomique exclusif, y compris pour un dossier vide déjà présent."""
    with directory_fd(source.parent) as src, directory_fd(destination.parent) as dst:
        info = os.stat(source.name, dir_fd=src, follow_symlinks=False)
        if stamp(info) != expected or not (
            stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)
        ):
            raise ValueError("La source a changé depuis l’analyse.")
        if identity(dst) != target_id:
            raise ValueError("Le dossier de destination a changé depuis l’analyse.")
        libc = ctypes.CDLL(None, use_errno=True)
        if sys.platform == "darwin" and hasattr(libc, "renameatx_np"):
            rename, exclusive = libc.renameatx_np, 0x00000004  # RENAME_EXCL
        elif sys.platform == "linux" and hasattr(libc, "renameat2"):
            rename, exclusive = libc.renameat2, 1  # RENAME_NOREPLACE
        else:
            raise OSError("Déplacement exclusif indisponible sur ce système.")
        if rename(src, os.fsencode(source.name), dst, os.fsencode(destination.name), exclusive):
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(destination))
