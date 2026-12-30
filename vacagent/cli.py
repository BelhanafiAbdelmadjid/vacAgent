"""Client terminal de VacAgent."""

import argparse
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from .engine import Item, Options, run
from .engine.config import initialize
from .terminal import Terminal, display

LABELS = {
    "mkdir": "Créer le répertoire",
    "move": "Déplacer",
    "review": "Mettre de côté pour vérification avant suppression",
}


def ask(item: Item) -> bool:
    kind = "dossier" if item.kind == "directory" else "fichier"
    print(f"\n{LABELS[item.action]} · {kind} · {display(item.path)}")
    if item.action != "mkdir":
        print(f"  Vers      {display(item.destination)}")
    if item.analysis:
        print(f"  Lecture   {display(item.analysis)}")
    print(f"  Motif     {display(item.reason)}")
    if item.detail:
        print(f"  Détail    {display(item.detail)}")
    if item.kind == "directory" and item.action != "mkdir":
        print("  Le dossier entier sera déplacé avec son contenu.")
    while True:
        try:
            reply = input("Approuver cette action ? [o/N] ").strip().casefold()
        except OSError as exc:
            raise EOFError from exc
        if reply in {"oui", "o", "yes", "y"}:
            return True
        if reply in {"non", "n", "no", ""}:
            return False
        print("Réponds par oui ou non.")


def init_command(argv: list[str]) -> int:
    cli = argparse.ArgumentParser(
        prog="vacagent init",
        description="Créer .env et conf.json dans ~/.vacagent (ou VACAGENT_HOME), sans écrasement.",
        allow_abbrev=False,
    )
    cli.add_argument("--model", default="", help="identifiant du modèle texte de LM Studio")
    cli.add_argument(
        "--vision-model", default="", help="identifiant du modèle de vision facultatif"
    )
    args = cli.parse_args(argv)
    try:
        files = initialize(args.model, args.vision_model)
    except (OSError, ValueError) as exc:
        print(f"VacAgent — {display(exc)}", file=sys.stderr)
        return 1
    for path, created in files.items():
        print(f"{'Créé' if created else 'Existant, inchangé'} · {display(path)}")
    if not args.model or not all(files.values()):
        print("Vérifie LM_STUDIO_MODEL dans .env avant le premier tri.")
    return 0


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(
        prog="vacagent",
        description="Trier ses fichiers avec un modèle local via LM Studio.",
        epilog="Première utilisation · vacagent init --help",
        allow_abbrev=False,
    )
    try:
        release = version("vacagent")
    except PackageNotFoundError:
        release = "source"
    cli.add_argument("--version", action="version", version=f"%(prog)s {release}")
    cli.add_argument("mode", choices=["clean", "organize"])
    cli.add_argument(
        "root",
        nargs="?",
        type=Path,
        default=Path.cwd(),
        metavar="RACINE",
        help="chemin absolu du dossier (par défaut, dossier courant)",
    )
    cli.add_argument(
        "--execution",
        choices=["approve", "auto"],
        default="approve",
        help="validation par proposition (par défaut) ou exécution automatique",
    )
    cli.add_argument("--subdirs", action="store_true", help="parcourir les sous-répertoires")
    cli.add_argument("--max-depth", type=int, help="niveau maximal des dossiers ouverts (racine 0)")
    cli.add_argument(
        "--no-root-memory",
        dest="root_memory",
        action="store_false",
        help="désactiver la mémoire de la racine uniquement",
    )
    cli.add_argument(
        "--files-only",
        action="store_true",
        help="traiter les fichiers individuellement, sans déplacer de dossier entier",
    )
    cli.add_argument(
        "--must-act",
        action="store_true",
        help="en clean, mettre de côté tout élément sans destination fiable, même de format inconnu",
    )
    cli.add_argument("--ui", action="store_true", help="ouvrir le suivi local dans le navigateur")
    return cli


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["init"]:
        return init_command(argv[1:])
    cli = parser()
    args = cli.parse_intermixed_args(argv)
    open_report = vars(args).pop("ui")
    try:
        options = Options(**vars(args))
    except (ValueError, OSError) as exc:
        cli.error(str(exc))
    print(f"VacAgent · {options.mode} · {options.execution} · {display(options.root)}")
    if options.must_act:
        print(
            "--must-act · Mise de côté des éléments sans destination fiable dans conf.json, "
            "y compris les fichiers non analysés ou sensibles."
        )
    terminal = Terminal(options.root, open_report=open_report)
    started_review = False

    def review(item: Item) -> bool:
        nonlocal started_review
        if not started_review:
            print(
                "\nAnalyse terminée. Les actions acceptées seront lancées après la dernière réponse."
            )
            started_review = True
        terminal.show_validation()
        return ask(item)

    try:
        state = run(options, approve=review, on_progress=terminal)
    except (ValueError, OSError) as exc:
        print(f"VacAgent — {display(exc)}", file=sys.stderr)
        return 1
    finally:
        terminal.close()
    items = state["items"]
    errors = [item for item in items if item.result == "error"]
    if state["interrupted"]:
        print("Interruption. Les actions restantes sont annulées.")
    for item in errors[:5]:
        print(
            f"Erreur · {display(item.path)} — {display(item.detail or item.reason)}",
            file=sys.stderr,
        )
    completed = [i for i in items if i.result == "executed"]
    print(
        f"\nDéplacements {sum(i.action in ('move', 'review') for i in completed)} · "
        f"Dossiers créés {sum(i.action == 'mkdir' for i in completed)} · "
        f"Sans modification {sum(i.result == 'skipped' and i.action != 'mkdir' for i in items)} · "
        f"Refus {sum(i.result == 'rejected' for i in items)} · Erreurs {len(errors)}"
    )
    print(f"Journal   {display(state['log_path'])}\nRapport   {display(state['report_path'])}")
    return 130 if state["interrupted"] else int(bool(errors))
