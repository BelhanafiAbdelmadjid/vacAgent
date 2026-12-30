"""Affichage du suivi. Le lecteur de réponses garde la maîtrise du terminal."""

import unicodedata
import webbrowser
from pathlib import Path
from time import monotonic

from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.progress_bar import ProgressBar
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

from .engine import Progress

COLORS = {
    "Préparation": "bright_blue",
    "Analyse": "bright_cyan",
    "Validation": "bright_yellow",
    "Exécution": "bright_magenta",
    "Rapport": "bright_blue",
    "Terminé": "bright_green",
    "Interrompu": "bright_red",
}


def display(value: object) -> str:
    """Neutralise notamment les séquences de contrôle des noms de fichiers."""
    return "".join(
        c if c.isprintable() and unicodedata.category(c) != "Cf" else ascii(c)[1:-1]
        for c in str(value)
    )


class Terminal:
    def __init__(self, root: Path, console: Console | None = None, *, open_report: bool = False):
        self.open_report = open_report
        self.root = root
        self.console = console or Console()
        self.start = monotonic()
        self.event: Progress | None = None
        self.live = Live(
            console=self.console,
            get_renderable=self.panel,
            transient=True,
            redirect_stdout=False,
            redirect_stderr=False,
            refresh_per_second=8,
        )

    def panel(self):
        e = self.event
        if not e:
            return Text()
        color = "yellow" if e.phase == "Terminé" and e.errors else COLORS[e.phase]
        elapsed = int(monotonic() - self.start)
        heading = Table.grid(expand=True, padding=(0, 1))
        heading.add_column()
        heading.add_column(ratio=1)
        heading.add_column()
        heading.add_column()
        finished = e.phase in ("Terminé", "Interrompu")
        symbol = (
            Text("●", color)
            if finished or e.phase == "Validation"
            else Spinner("dots", style=color)
        )
        heading.add_row(
            symbol,
            Text(e.phase, style=f"bold {color}"),
            Text(f"{e.completed}/{e.total}" if e.total and not finished else ""),
            Text(f"{elapsed // 60:02d}:{elapsed % 60:02d}", style="dim"),
        )
        bar = Table.grid(expand=True, padding=(0, 1))
        bar.add_column(ratio=1)
        bar.add_column()
        busy = not e.total and not finished
        bar.add_row(
            ProgressBar(
                completed=e.percent,
                pulse=busy,
                style="grey37",
                complete_style=color,
                finished_style=color,
                pulse_style=color,
            ),
            Text("…" if busy else f"{e.percent:3} %", style=f"bold {color}"),
        )
        lines = [heading, bar, Text(display(e.activity), style="bold")]
        if e.current:
            lines.append(
                Text(
                    display(e.current.relative_to(self.root)),
                    style="bright_white",
                    no_wrap=True,
                    overflow="ellipsis",
                )
            )
        if e.model:
            lines.append(
                Text(
                    f"LM Studio · {display(e.model)}",
                    style="dim",
                    no_wrap=True,
                    overflow="ellipsis",
                )
            )
        totals = Text()
        for value, label, style in (
            (e.decisions, "décisions", "green"),
            (e.skipped, "ignorés", "yellow"),
            (e.moved, "déplacés", "cyan"),
            (e.errors, "erreurs", "bright_red" if e.errors else "dim"),
            (e.retries, "reprises", "yellow" if e.retries else "dim"),
        ):
            if totals:
                totals.append("  ·  ", style="dim")
            totals.append(f"{label.capitalize()} {value}", style=style)
        lines.append(totals)
        return Panel(
            Group(*lines), title="VacAgent", title_align="left", border_style=color, padding=(0, 1)
        )

    def __call__(self, event: Progress):
        previous = self.event
        if previous is None:
            link = Text("Suivi en direct   ", style="bold cyan")
            link.append(
                display(event.report_path), style=f"underline link {event.report_path.as_uri()}"
            )
            self.console.print(link, soft_wrap=True)
            if self.open_report:
                try:
                    opened = webbrowser.open(event.report_path.as_uri(), new=2)
                except (OSError, webbrowser.Error):
                    opened = False
                if not opened:
                    self.console.print(
                        "Ouverture impossible. Le suivi reste disponible au chemin indiqué.",
                        style="yellow",
                    )
        self.event = event
        if not self.console.is_interactive:
            # Sortie redirigée : jamais de déplacement de curseur.
            if (
                not previous
                or event.phase != previous.phase
                or event.model
                or event.current != previous.current
            ):
                path = f" · {display(event.current)}" if event.current else ""
                pct = f" {event.percent} %" if event.total or event.phase == "Terminé" else ""
                model = f" · {display(event.model)}" if event.model else ""
                self.console.print(
                    Text(f"{event.phase}{pct} · {display(event.activity)}{path}{model}"),
                    soft_wrap=True,
                )
            return
        if event.phase in ("Validation", "Terminé", "Interrompu"):
            self.close()
            if event.phase != "Validation":
                self.console.print(self.panel())
        elif not self.live.is_started:
            self.live.start(refresh=True)
        elif event.model or not previous or event.phase != previous.phase:
            self.live.refresh()

    def show_validation(self):
        if self.console.is_interactive:
            self.console.print(self.panel())

    def close(self):
        if self.live.is_started:
            self.live.stop()
