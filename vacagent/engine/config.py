import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

from .tools import directory_fd

PROJECT = Path(__file__).resolve().parents[2]


def absolute(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Chemin absolu requis, sans '..' ({value!r}).")
    # Sur macOS les points d'entrée système /var et /tmp sont des alias de /private.
    if sys.platform == "darwin" and path.parts[1:2] in (("var",), ("tmp",)):
        return Path("/private", *path.parts[1:])
    return path


def application_home() -> Path:
    return absolute(os.environ.get("VACAGENT_HOME") or str(Path.home() / ".vacagent"))


def config_directory() -> Path:
    """Conserver les installations éditables historiques sans chercher dans le dossier courant."""
    if (
        not os.environ.get("VACAGENT_HOME")
        and PROJECT.name not in {"site-packages", "dist-packages"}
        and (PROJECT / "pyproject.toml").is_file()
        and (PROJECT / ".env").is_file()
    ):
        return PROJECT
    return application_home()


def _model_id(value: str) -> str:
    if any(not char.isprintable() for char in value):
        raise ValueError("Identifiant de modèle invalide.")
    return value.strip()


@dataclass(frozen=True)
class Settings:
    model: str
    base_url: str = "http://127.0.0.1:1234/v1"
    api_key: str = field(default="", repr=False)
    review_dir: str = ".vacagent-review"
    conf: Path = field(default_factory=lambda: config_directory() / "conf.json")
    runs_dir: Path = field(default_factory=lambda: application_home() / "runs")
    vision_model: str = ""
    max_tokens: int = 2048
    env_file: Path | None = field(default=None, repr=False)

    def __post_init__(self):
        if not 256 <= self.max_tokens <= 16384:
            raise ValueError("LM_STUDIO_MAX_TOKENS doit être compris entre 256 et 16384.")
        object.__setattr__(self, "model", _model_id(self.model))
        object.__setattr__(self, "vision_model", _model_id(self.vision_model))
        if not self.model:
            raise ValueError(
                "Définis LM_STUDIO_MODEL dans le .env de VacAgent (vacagent init --help)."
            )
        try:
            url = urlsplit(self.base_url)
            port = url.port
        except ValueError:
            raise ValueError("URL ou port LM_STUDIO_BASE_URL invalide.") from None
        if (
            port == 0
            or url.scheme not in ("http", "https")
            or url.hostname not in ("localhost", "127.0.0.1", "::1")
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or url.path.rstrip("/") != "/v1"
        ):
            raise ValueError("LM_STUDIO_BASE_URL doit viser le serveur local, avec le suffixe /v1.")
        if (
            not self.review_dir.strip()
            or self.review_dir in (".", "..")
            or any(c in self.review_dir for c in "/\\\0\n\r")
        ):
            raise ValueError("VACAGENT_REVIEW_DIR doit être un nom de dossier simple.")
        object.__setattr__(self, "conf", absolute(str(self.conf)))
        object.__setattr__(self, "runs_dir", absolute(str(self.runs_dir)))

    @classmethod
    def load(cls) -> "Settings":
        # Ne jamais charger le .env d'un répertoire de téléchargement.
        config = config_directory()
        env_file = config / ".env"
        if env_file.is_symlink() or (env_file.exists() and not env_file.is_file()):
            raise ValueError(f"Fichier de configuration invalide ({env_file}).")
        env = {**dotenv_values(env_file, interpolate=False), **os.environ}
        try:
            budget = int(env.get("LM_STUDIO_MAX_TOKENS") or cls.max_tokens)
        except ValueError:
            raise ValueError("LM_STUDIO_MAX_TOKENS doit être un nombre entier.") from None
        return cls(
            max_tokens=budget,
            model=env.get("LM_STUDIO_MODEL") or "",
            vision_model=(env.get("LM_STUDIO_VISION_MODEL") or "").strip(),
            base_url=env.get("LM_STUDIO_BASE_URL") or cls.base_url,
            api_key=env.get("LM_STUDIO_API_KEY") or "",
            review_dir=env.get("VACAGENT_REVIEW_DIR", cls.review_dir) or "",
            conf=Path(env.get("VACAGENT_CONF") or config / "conf.json"),
            runs_dir=Path(env.get("VACAGENT_RUNS_DIR") or application_home() / "runs"),
            env_file=env_file,
        )


def known_directories(conf: Path) -> dict[Path, str]:
    if conf.is_symlink() or not conf.is_file():
        raise ValueError(
            f"Fichier de configuration absent ou invalide ({conf}). Voir vacagent init."
        )
    data = json.loads(conf.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("conf.json doit associer des chemins absolus à des descriptions.")
    known = {}
    for path, description in data.items():
        if not isinstance(description, str) or not description.strip():
            raise ValueError(f"Description manquante pour {path!r}.")
        known[absolute(path)] = description.strip()
    return known


def initialize(model: str = "", vision_model: str = "") -> dict[Path, bool]:
    """Créer les fichiers privés manquants sans écraser un fichier ou un lien existant."""
    directory = config_directory()
    env = (
        f"LM_STUDIO_BASE_URL={Settings.base_url}\n"
        f"LM_STUDIO_MODEL={json.dumps(_model_id(model), ensure_ascii=False)}\n"
        f"LM_STUDIO_VISION_MODEL={json.dumps(_model_id(vision_model), ensure_ascii=False)}\n"
        "LM_STUDIO_API_KEY=\n"
        f"LM_STUDIO_MAX_TOKENS={Settings.max_tokens}\n"
        f"VACAGENT_REVIEW_DIR={Settings.review_dir}\n"
    )
    created = {}
    with directory_fd(directory, create_parents=True) as parent:
        for name, content in ((".env", env), ("conf.json", "{}\n")):
            path = directory / name
            try:
                fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=parent)
            except FileExistsError:
                if path.is_symlink() or not path.is_file():
                    raise ValueError(f"Fichier de configuration invalide ({path}).") from None
                created[path] = False
            else:
                with os.fdopen(fd, "w", encoding="utf-8") as file:
                    file.write(content)
                created[path] = True
    return created
