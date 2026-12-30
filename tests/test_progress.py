import io
import json
from dataclasses import replace
from zipfile import ZipFile

import httpx
import pytest
from PIL import Image
from rich.console import Console

from vacagent.engine import Options, run
from vacagent.engine.extract import MAX_CHARS
from vacagent.engine.model import LMStudio
from vacagent.terminal import Terminal


def test_progress_tracks_only_permitted_entries_and_prunes(root, settings, decide):
    nested = root / "lot" / "enfant"
    nested.mkdir(parents=True)
    (nested / "jamais-ouvert.txt").write_text("privé")
    (nested.parent / "a").write_text("A")
    (root / "note").write_text("note")
    (root / "lien").symlink_to(nested, target_is_directory=True)
    settings = replace(settings, runs_dir=root / "reports")
    events, paths = [], []
    state = run(
        Options(root, "clean", subdirs=True, max_depth=1),
        settings,
        decide=decide({"lot": ("review", "")}),
        progress=paths.append,
        on_progress=events.append,
        approve=lambda _: False,
    )
    analysis = [e for e in events if e.phase == "Analyse"]
    assert analysis[0].total == 5
    assert analysis[-1].total == analysis[-1].completed == 3
    assert analysis[-1].percent == 100
    assert [e.percent for e in analysis] == sorted(e.percent for e in analysis)
    assert paths == [root / "lien", root / "lot", root / "note"]
    assert nested not in [e.current for e in events]
    assert all(e.phase != "Exécution" for e in events)
    assert events[-1].moved == 0 and events[-1].skipped == 1
    assert (nested / "jamais-ouvert.txt").is_file()
    html = state["report_path"].read_text()
    assert "<dt>Déplacements</dt><dd>0" in html and "<dt>Dossiers créés</dt><dd>1" in html


def test_progress_approval_and_interruption(root, settings, decide):
    source = root / "<essai>.txt"
    source.write_text("CONTENU_PRIVE")
    events = []

    def prompt(item):
        event = events[-1]
        assert event.phase == "Validation" and event.current == item.path
        assert event.total == 1 and event.percent == 0
        live = event.report_path.read_text()
        assert 'http-equiv="refresh"' in live and "réponse attendue" in live
        assert "&lt;essai&gt;" in live and "<essai>" not in live
        assert "CONTENU_PRIVE" not in live and "<script" not in live
        raise KeyboardInterrupt

    state = run(
        Options(root, "clean"),
        settings,
        decide=decide({source.name: ("review", "")}),
        approve=prompt,
        on_progress=events.append,
    )
    assert state["interrupted"] and source.exists()
    assert events[-1].phase == "Interrompu" and events[-1].percent == 0
    final = state["report_path"].read_text()
    assert 'http-equiv="refresh"' not in final and "100 %" not in final


@pytest.mark.parametrize("execution", ["approve", "auto"])
def test_progress_live_terminal_and_final_html(root, settings, decide, execution):
    (root / "x[red]y.txt").write_text("TEST_PRIVÉ")
    events = []
    output = io.StringIO()
    console = Console(
        file=output,
        width=92,
        force_terminal=True,
        force_interactive=True,
        color_system="standard",
        no_color=False,
    )
    terminal = Terminal(root, console)

    def publish(event):
        events.append(event)
        terminal(event)

    def accept(item):
        assert execution == "approve" and not terminal.live.is_started
        return True

    state = run(
        Options(root, "organize", execution),
        settings,
        approve=accept,
        decide=decide({"x[red]y.txt": ("move", "Archives")}),
        on_progress=publish,
    )
    phases = list(dict.fromkeys(e.phase for e in events))
    assert phases == ["Préparation", "Analyse"] + (
        ["Validation"] if execution == "approve" else []
    ) + ["Exécution", "Rapport", "Terminé"]
    actions = [e for e in events if e.phase == "Exécution"]
    assert actions[-1].completed == actions[-1].total == 2
    assert events[-1].moved == 1 and events[-1].percent == 100 and not terminal.live.is_started
    assert (root / "Archives" / "x[red]y.txt").is_file()
    ansi = output.getvalue()
    assert "Suivi en direct" in ansi and "100 %" in ansi and "\x1b[" in ansi
    assert "TEST_PRIVÉ" not in ansi + repr(events)
    html = state["report_path"].read_text()
    assert 'http-equiv="refresh"' not in html and "<dt>Déplacements</dt><dd>1" in html


def test_text_and_visual_progress_per_part(root, settings):
    settings = replace(settings, vision_model="vision-test")
    buf = io.BytesIO()
    Image.new("RGB", (200, 200), "blue").save(buf, "PNG")
    with ZipFile(root / "test.docx", "w") as archive:
        archive.writestr("word/document.xml", "<doc><p>" + "z" * (MAX_CHARS + 1) + "</p></doc>")
        archive.writestr("word/media/a.png", buf.getvalue())
        archive.writestr("word/media/b.png", buf.getvalue())
    events, calls = [], []

    def respond(request):
        e = events[-1]
        payload = json.loads(request.content)
        assert e.model == payload["model"] and e.parts == 5
        live = e.report_path.read_text()
        assert e.activity in live and e.model in live and f"{e.percent} %" in live
        assert "data:image/" not in live and "OBSERVATION_PRIVEE" not in live
        calls.append(e)
        if e.part < 5:
            fields = {"summary": "OBSERVATION_PRIVEE", "certainty": "clear"}
        else:
            fields = dict(
                action="keep",
                reason="Note à conserver.",
                nature="Note",
                destination="",
                role="",
                certainty="clear",
            )
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(fields)}}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        state = run(
            Options(root, "organize"),
            settings,
            decide=LMStudio(settings, client),
            on_progress=events.append,
        )
    assert [c.percent for c in calls] == [0, 20, 40, 60, 80]
    assert [c.model for c in calls] == ["vision-test"] * 2 + [settings.model] * 3
    assert "image 2 sur 2" in calls[1].activity
    assert "bloc 2 sur 2" in calls[3].activity
    assert "Décision" in calls[4].activity
    assert events[-1].decisions == 1 and events[-1].errors == 0
    assert "OBSERVATION_PRIVEE" not in repr(events) + state["report_path"].read_text()


def test_inaccessible_during_inventory_counted_once(root, settings, decide, monkeypatch):
    from vacagent.engine import planner

    folder = root / "fermé"
    folder.mkdir()
    original = planner.list_directory

    def denied(path, **kwargs):
        if path == folder:
            raise PermissionError("Accès refusé")
        return original(path, **kwargs)

    monkeypatch.setattr(planner, "list_directory", denied)
    events = []
    state = run(
        Options(root, "organize", subdirs=True, files_only=True),
        settings,
        decide=decide({}),
        on_progress=events.append,
    )
    assert len(state["items"]) == 1
    assert events[-1].errors == 1 and events[-1].skipped == 0
    html = state["report_path"].read_text()
    assert "Accès refusé" in html and "Traitement terminé avec des erreurs" in html


def test_empty_root_and_plain_text_output(root, settings, decide):
    output = io.StringIO()
    terminal = Terminal(root, Console(file=output, force_terminal=False))
    run(Options(root, "organize"), settings, decide=decide({}), on_progress=terminal)
    assert "Terminé 100 %" in output.getvalue() and "\x1b" not in output.getvalue()
