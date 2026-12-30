"""Rapport autonome, sans dépendance distante ni script."""

from collections import Counter
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile

from .progress import Progress
from .state import Item, Options, RunState

ACTION = {
    "mkdir": "Créer le dossier",
    "move": "Déplacer",
    "review": "Mettre de côté",
    "keep": "Conserver",
    "skip": "Ignorer",
}
VALIDATION = {
    "not_required": "Sans validation",
    "pending": "En attente",
    "approved": "Approuvée",
    "rejected": "Refusée",
}
RESULT = {
    "executed": "Exécutée",
    "rejected": "Refusée",
    "skipped": "Sans modification",
    "error": "Erreur",
    None: "Résultat inconnu",
}
KIND = {"directory": "Dossier", "file": "Fichier", "symlink": "Lien", "other": "Autre"}

CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f3f5f6;color:#162d38;font:15px/1.5 system-ui,sans-serif}
main{width:min(1080px,93%);margin:38px auto 60px}
header{border-top:4px solid #00776b;padding:24px 0 16px}
.brand,small,dt,footer{font-size:.8rem;color:#53656f}
.brand{text-transform:uppercase;letter-spacing:.13em;font-weight:700;color:#00665e}
h1{font-size:clamp(1.7rem,5vw,2.4rem);margin:.4rem 0;letter-spacing:-.04em}
h2{font-size:1.2rem;margin:32px 0 12px}
code,.path{font: .9rem/1.55 ui-monospace,monospace;overflow-wrap:anywhere;white-space:pre-wrap}
dl{display:grid;grid-template-columns:repeat(4,1fr);margin:10px 0 25px;gap:12px}
dl>div,.tree{border:1px solid #d6dfe3;background:white;border-radius:12px;padding:16px}
dd{font-size:1.6rem;font-weight:650;margin:0;font-variant-numeric:tabular-nums}
dl>div:first-child dd{color:#00665e}
dl>div:last-child dd{color:#b43e23}
details{border-left:2px solid #dce5e9;padding-left:clamp(6px,1.3vw,16px);margin-left:4px}
summary{cursor:pointer;list-style-position:outside;margin-left:10px}
summary::marker{color:#00776b}
article{padding:14px 6px;border-bottom:1px solid #e6ecef;overflow-wrap:anywhere}
article:last-child{border-bottom:0}
summary article{display:inline-block;width:calc(100% - 6px);vertical-align:top}
.line,.meta{display:flex;align-items:baseline;gap:6px 12px;flex-wrap:wrap}
.line b{font-size:1rem;margin-right:auto}
.meta{margin:.5rem 0;color:#526773;font-size:.86rem}
.meta strong{color:#163d52}
.tag{border-radius:6px;font-size:.78rem;padding:3px 8px;font-weight:600;background:#eef2f5;color:#465b65}
.executed{background:#d9f4ed;color:#006253}
.error,.notice{background:#fff0eb;color:#9e3013}
.rejected{background:#fff2cf;color:#815008}
p{margin:.35rem 0}
.note{color:#80521c}
.path{display:block;color:#17576b;margin:.35rem 0}
.notice{padding:12px 16px;border-radius:8px;margin:12px 0}
.finished{margin:8px 0 22px;font-size:.95rem;font-weight:650;color:#007569}
.finished.warn{color:#965300}
.finished .line{justify-content:space-between}
.finished .rail{margin-top:8px;border-top:8px solid;border-radius:12px}
footer{overflow-wrap:anywhere;padding:16px 0}
@media(max-width:640px){dl{grid-template-columns:1fr 1fr}.tree{padding:6px}main{margin-top:14px}}
@media print{body{background:white}article{break-inside:avoid}main{margin:0;width:100%}}
"""


def _row(item: Item) -> str:
    destination = ""
    if item.destination and item.action != "mkdir":
        destination = f'<code class="path">→ {escape(str(item.destination))}</code>'
    note = f'<p class="note">{escape(item.detail)}</p>' if item.detail else ""
    reason = f"<p>{escape(item.reason)}</p>"
    return f"""<article title="{escape(str(item.path))}">
    <div class="line"><small>{KIND[item.kind]}</small><b><bdi>{escape(item.path.name)}</bdi></b>
    <span class="tag {item.result}">{RESULT[item.result]}</span></div>
    <div class="meta"><strong>{ACTION[item.action]}</strong><span>{VALIDATION[item.validation]}</span>
    <span>{escape(item.analysis)}</span></div>{reason}{destination}{note}</article>"""


def _tree(state: RunState) -> str:
    root = state["options"].root
    rows = []
    opened = []
    # Trier par composants garde les descendants contigus sans récursion Python.
    items = sorted(state["items"], key=lambda item: item.path.relative_to(root).parts)
    parents = {item.path.parent for item in items}
    for item in items:
        while opened and not item.path.is_relative_to(opened[-1]):
            rows.append("</details>")
            opened.pop()
        if item.kind == "directory" and item.path != root and item.path in parents:
            rows.append(f"<details open><summary>{_row(item)}</summary>")
            opened.append(item.path)
        else:
            rows.append(_row(item))
    rows.extend("</details>" for _ in opened)
    return "".join(rows) or "<p>Aucun élément à afficher.</p>"


def _save(state: RunState, html: str):
    # Le navigateur peut relire le rapport pendant sa mise à jour.
    path = state["report_path"]
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", errors="replace", dir=path.parent, delete=False
    ) as out:
        out.write(html)
    Path(out.name).replace(path)


LIVE_CSS = """
main{max-width:880px}
header{display:flex;align-items:center;justify-content:space-between;gap:12px}
.live{display:flex;align-items:center;gap:8px;color:#007469;font-weight:600;font-size:.85rem}
.live::before{content:"";width:8px;height:8px;background:#079b80;border-radius:100%;
box-shadow:0 0 0 4px #d2f3e8}
@media(prefers-reduced-motion:no-preference){.live::before{animation:pulse 1s ease-in-out infinite alternate}}
@keyframes pulse{to{box-shadow:0 0 0 7px #d2f3e82b}}
nav{display:flex;margin:32px 0 14px;gap:12px}
nav span{flex:1;font-size:.87rem;font-weight:550;color:#556974;border-top:3px solid #d5dfe2;padding-top:9px}
nav .past{border-color:#65c5ae;color:#22645c}
nav .current{border-color:var(--active);color:var(--active);font-weight:750}
section{background:white;border:1px solid #d6dfe3;border-radius:14px;padding:clamp(16px,4vw,32px)}
section h2{color:var(--active);margin:0 auto 0 0;font-size:1.55rem}
.percent{font-size:2rem;color:var(--active);letter-spacing:-.04em;font-variant-numeric:tabular-nums}
.rail{margin:12px 0 6px;border-radius:12px;overflow:hidden;height:14px;background:#e6edf0}
.fill{height:100%;border-radius:12px;background:var(--active);
background-image:linear-gradient(110deg, transparent 25%,#ffffff38 45%,transparent 65%);
background-size:230px 100%;animation:slide 2.4s linear infinite}
.busy{width:24%;animation:wait 1.5s ease-in-out alternate infinite}
@keyframes slide{to{background-position:230px 0}}
@keyframes wait{to{transform:translateX(318%)}}
@media(prefers-reduced-motion:reduce){.fill{animation:none}}
.work{border-top:1px solid #dbe5e8;margin-top:22px;padding-top:18px}
.work p{font-size:1.14rem;font-weight:650;overflow-wrap:anywhere}
.work .path{color:#28424f}
.model{overflow-wrap:anywhere;color:var(--active);font-size:.87rem}
dl{margin-top:16px}
dl>div:nth-child(2) dd{color:#8e5b16}
@media(max-width:600px){nav{gap:4px}nav span{font-size:.7rem}.live{font-size:.72rem}section h2{font-size:1.25rem}}
"""


def _mode_label(options: Options) -> str:
    mode = "Nettoyage" if options.mode == "clean" else "Organisation"
    return f"{mode} · --must-act" if options.must_act else mode


def write_progress(state: RunState, event: Progress):
    options = state["options"]
    phases = ["Préparation", "Analyse"]
    if options.execution == "approve":
        phases.append("Validation")
    phases.extend(["Exécution", "Rapport"])
    step = phases.index(event.phase)
    timeline = "".join(
        f'<span class="{"current" if i == step else "past" if i < step else ""}">{name}</span>'
        for i, name in enumerate(phases)
    )
    color = {"Validation": "#966000", "Exécution": "#5943ac", "Analyse": "#006f7f"}.get(
        event.phase, "#007569"
    )
    current = ""
    if event.current:
        current = f'<code class="path"><bdi>{escape(str(event.current.relative_to(options.root)))}</bdi></code>'
    model = f'<div class="model">LM Studio · {escape(event.model)}</div>' if event.model else ""
    if event.total:
        percent = f"{event.percent} %"
        bar = f'<div class="fill" style="width:{event.percent}%"></div>'
        unit = {
            "Analyse": "Éléments traités",
            "Validation": "Réponses reçues",
            "Exécution": "Actions traitées",
        }.get(event.phase, "Rapports enregistrés")
        count = f"{unit} · {event.completed} sur {event.total}"
    else:
        percent = "…"
        bar = '<div class="fill busy"></div>'
        count = "Décompte en cours" if event.phase == "Préparation" else "Aucun élément"
    mode = _mode_label(options)
    html = f"""<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<meta http-equiv="refresh" content="2">
<title>{percent} · {event.phase} · VacAgent</title><style>{CSS}{LIVE_CSS}</style></head>
<body><main style="--active:{color}"><header><div class="brand">VacAgent · Suivi local</div>
<div class="live">En cours</div></header>
<h1>{mode} · {"Sur validation" if options.execution == "approve" else "Automatique"}</h1>
<code>{escape(str(options.root))}</code><nav aria-label="Étapes">{timeline}</nav>
<section><div class="line"><h2>{event.phase}</h2><strong class="percent">{percent}</strong></div>
<div class="rail">{bar}</div><small>{count}</small>
<div class="work"><small>Action en cours</small><p>{escape(event.activity)}</p>{current}{model}</div></section>
<dl><div><dt>Décisions</dt><dd>{event.decisions}</dd></div><div><dt>Ignorés</dt><dd>{event.skipped}</dd></div>
<div><dt>Déplacements</dt><dd>{event.moved}</dd></div><div><dt>Erreurs</dt><dd>{event.errors}</dd></div></dl>
<footer>Actualisation toutes les 2 secondes · Reprises du modèle {event.retries} ·
Le rapport final s’affichera ici.</footer></main></body></html>"""
    _save(state, html)


def write_report(state: RunState, *, retries: int = 0):
    options = state["options"]
    counts = Counter(item.result for item in state["items"])
    executed = Counter(i.action for i in state["items"] if i.result == "executed")
    processed = [i for i in state["items"] if i.action != "mkdir"]
    unchanged = sum(i.result == "skipped" for i in processed)
    stats = "".join(
        f"<div><dt>{label}</dt><dd>{number}</dd></div>"
        for number, label in (
            (executed["move"] + executed["review"], "Déplacements"),
            (executed["mkdir"], "Dossiers créés"),
            (counts["rejected"], "Refus"),
            (counts["error"], "Erreurs"),
        )
    )
    if state["interrupted"]:
        status = '<p class="notice">Exécution interrompue. Le rapport peut être partiel.</p>'
    else:
        label = "Traitement terminé avec des erreurs" if counts["error"] else "Traitement terminé"
        color = " warn" if counts["error"] else ""
        status = f"""<div class="finished{color}"><div class="line"><span>{label}</span>
        <span>100 %</span></div><div class="rail"></div></div>"""
    depth = (
        "racine seule"
        if not options.subdirs
        else "tous les niveaux"
        if options.max_depth is None
        else f"jusqu’au niveau {options.max_depth}"
    )
    mode = _mode_label(options)
    html = f"""<!doctype html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>VacAgent · {mode} · {state["run_id"]}</title><style>{CSS}</style></head>
<body><main><header><div class="brand">VacAgent · Rapport local</div>
<h1>{mode} · {"Sur validation" if options.execution == "approve" else "Automatique"}</h1>
<p><code>{escape(str(options.root))}</code></p>
<small>{options.mode} / {options.execution} · {state["started_at"][:19].replace("T", " ")} UTC · {depth} · mémoire racine
{"active" if options.root_memory else "désactivée"}{" · fichiers seuls" if options.files_only else ""}</small></header>
{status}<dl>{stats}</dl>
<p>Éléments traités <b>{len(processed)}</b> · Sans modification <b>{unchanged}</b> · Reprises du modèle <b>{retries}</b></p>
<h2>Arborescence et décisions</h2>
<p>Les chemins de départ sont conservés dans l’arbre. Une flèche indique la destination prévue.</p>
<section class="tree">{_tree(state)}</section>
<footer>Exécution {state["run_id"]} · Aucune suppression définitive</footer></main></body></html>"""
    _save(state, html)
