"""Orchestration LangGraph. Le client injecte la validation, jamais les outils d'écriture."""

from collections.abc import Callable
from copy import copy
from dataclasses import replace
from pathlib import Path
from time import monotonic

import httpx
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from .config import Settings, known_directories
from .journal import log, new_run, record
from .model import Decide, LMStudio
from .planner import Planner, key, prepare_review
from .progress import Listener, Progress, Tracker
from .report import ACTION, write_progress, write_report
from .state import Item, Options, RunState
from .tools import create_directory, move_item

Approve = Callable[[Item], bool]


def _approve(state: RunState, ask: Approve | None, tracker: Tracker):
    pending = [i for i in state["items"] if i.validation == "pending"]
    if pending:
        tracker.phase("Validation", len(pending), "Vérification des propositions")
    for item in pending:
        tracker.start(item.path, f"{ACTION[item.action]} · réponse attendue dans le terminal")
        if ask is None:
            raise EOFError
        answer = ask(replace(item))
        if answer is True:
            item.validation = "approved"
        elif answer is False:
            item.validation, item.result = "rejected", "rejected"
        else:
            raise EOFError
        log(state, "validation", item)
        tracker.done(item)
    return {"items": state["items"]}


def _execute(state: RunState, tracker: Tracker):
    created: dict[Path, tuple[int, int]] = {}
    actions = [i for i in state["items"] if i.result is None]
    if actions:
        tracker.phase("Exécution", len(actions), "Application des décisions")
    for item in actions:
        tracker.start(item.path, ACTION[item.action])
        if state["options"].execution == "approve" and item.validation != "approved":
            item.result, item.detail = "skipped", "Validation absente."
        elif item.destination is None:
            item.result, item.detail = "error", "Destination manquante."
        else:
            target_id = item.target_id or created.get(item.destination.parent)
            if target_id is None:
                item.result, item.detail = (
                    "skipped",
                    "Création d’un dossier nécessaire refusée ou échouée.",
                )
            else:
                log(state, "attempt", item)
                try:
                    if item.action == "mkdir":
                        created[item.path] = create_directory(item.path, target_id)
                    elif item.action in ("move", "review") and item.stamp is not None:
                        move_item(item.path, item.destination, item.stamp, target_id)
                    else:
                        raise ValueError("Proposition non exécutable.")
                    item.result = "executed"
                except FileExistsError:
                    item.result, item.detail = "error", "Collision de noms, aucun écrasement."
                except (OSError, ValueError) as exc:
                    item.result, item.detail = "error", str(exc)
        log(state, "result", item)
        tracker.done(item)
    return {"items": state["items"]}


def build_graph(
    settings: Settings,
    decide: Decide,
    ask: Approve | None,
    progress: Callable[[Path], None] | None,
    tracker: Tracker,
):
    def prepare(state: RunState):
        options = state["options"]
        if options.mode == "clean":
            review = options.root / settings.review_dir
            tracker.start(review, "Préparation du dossier de vérification")
            prepare_review(state, review)
            if state["items"][-1].result == "error":
                tracker.update(errors=1)
        return {"items": state["items"]}

    def analyze(state: RunState):
        try:
            known = known_directories(settings.conf)
        except (OSError, ValueError) as exc:
            record(
                state,
                Item(
                    state["options"].root,
                    "directory",
                    "skip",
                    "Configuration des répertoires illisible ou invalide.",
                    result="error",
                    detail=str(exc),
                ),
            )
            tracker.update(errors=tracker.event.errors + 1)
        else:
            Planner(state, settings, known, decide, tracker, progress).analyze()
        return {"items": state["items"]}

    graph = StateGraph(RunState)
    graph.add_node("prepare", prepare)
    graph.add_node("analyze", analyze)
    graph.add_node("approve", lambda state: _approve(state, ask, tracker))
    graph.add_node("execute", lambda state: _execute(state, tracker))
    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "analyze")
    graph.add_conditional_edges(
        "analyze",
        lambda state: state["options"].execution,
        {"approve": "approve", "auto": "execute"},
    )
    graph.add_edge("approve", "execute")
    graph.add_edge("execute", END)
    return graph.compile()


def run(
    options: Options,
    settings: Settings | None = None,
    *,
    decide: Decide | None = None,
    approve: Approve | None = None,
    progress: Callable[[Path], None] | None = None,
    on_progress: Listener | None = None,
) -> RunState:
    settings = settings or Settings.load()
    runs = settings.runs_dir
    review = options.root / settings.review_dir
    if key(options.root).is_relative_to(key(runs)) or key(review).name in key(options.root).parts:
        raise ValueError("Impossible de traiter un dossier réservé à VacAgent.")
    if key(review).name in key(runs).parts:
        raise ValueError("Le dossier des rapports ne peut pas être dans le dossier réservé.")
    state = new_run(options, runs)
    log(state, "start")
    last_write = 0.0
    retries = 0

    def publish(event: Progress):
        nonlocal last_write, retries
        if event.retries > retries:
            log(state, "retry", path=event.current, model=event.model, detail=event.activity)
            retries = event.retries
        # Publier avant les appels lents et les questions. Limiter les écritures sur les lots rapides.
        if event.phase not in ("Terminé", "Interrompu") and (
            event.current is None
            or (event.completed == 0 and event.total)
            or event.model
            or event.phase == "Validation"
            or monotonic() - last_write >= 0.2
        ):
            write_progress(state, event)
            last_write = monotonic()
        if on_progress:
            on_progress(event)

    tracker = Tracker(state["report_path"], publish)
    try:
        tracker.update(activity="Initialisation du parcours")
        # Pas de checkpointer, de traçage distant, de proxy ou de redirection HTTP.
        with (
            tracing_context(enabled=False),
            httpx.Client(
                timeout=httpx.Timeout(240, connect=5),
                trust_env=False,
                follow_redirects=False,
            ) as client,
        ):
            if decide is None:
                decide = LMStudio(settings, client, tracker)
            elif isinstance(decide, LMStudio):
                decide = copy(decide)
                decide.unavailable = set()
                decide.tracker = tracker
            graph = build_graph(settings, decide, approve, progress, tracker)
            state = graph.invoke(state)
    except (KeyboardInterrupt, EOFError):
        state["interrupted"] = True
        for item in state["items"]:
            if item.result is None:
                item.result, item.detail = "skipped", "Exécution interrompue."
                log(state, "result", item)
    except Exception:
        state["interrupted"] = True
        raise
    finally:
        if not state["interrupted"]:
            tracker.phase("Rapport", 1, "Enregistrement du rapport HTML")
        write_report(state, retries=retries)
        log(state, "end", retries=retries)
        if state["interrupted"]:
            tracker.update(phase="Interrompu", activity="Rapport partiel enregistré", model="")
        else:
            tracker.update(phase="Terminé", completed=1, activity="Rapport enregistré")
    return state
