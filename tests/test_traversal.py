import json
from dataclasses import replace
from pathlib import Path

import pytest

from vacagent.cli import main
from vacagent.engine import Options, run


@pytest.mark.parametrize(
    ("subdirs", "limit", "levels"),
    [
        (False, None, [0]),
        (True, 0, [0]),
        (True, 1, [0, 1]),
        (True, 2, [0, 1, 2]),
        (True, None, [0, 1, 2, 3]),
    ],
)
def test_depth(root, settings, decide, subdirs, limit, levels):
    folder = root
    for level in range(4):
        (folder / f"{level}.txt").write_text("valeur")
        folder = folder / "sous-dossier"
        folder.mkdir()
    state = run(
        Options(root, "organize", subdirs=subdirs, max_depth=limit), settings, decide=decide({})
    )
    assert [int(i.path.stem) for i in state["items"] if i.kind == "file"] == levels
    assert len(state["items"]) == 2 * len(levels)
    assert not (root / settings.review_dir).exists()


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["clean", "--max-depth", "2"], "nécessite --subdirs"),
        (["clean", "--subdirs", "--max-depth", "-1"], "positif ou nul"),
        (["organize", "relatif"], "absolu"),
    ],
)
def test_cli_validation_before_run(root, monkeypatch, capsys, args, message):
    monkeypatch.chdir(root)
    with pytest.raises(SystemExit) as exc:
        main(args)
    assert exc.value.code == 2
    assert message in capsys.readouterr().err
    assert not list(root.iterdir())


def test_independent_memory_only_root_disabled(root, settings, decide):
    a, b = root / "A", root / "B"
    a.mkdir()
    b.mkdir()
    for folder in (root, a, b):
        for number in range(2):
            (folder / f"{number}.txt").write_text("contenu")
    settings.conf.write_text(json.dumps({str(root): "hétérogène", str(a): "Impôts"}))
    calls = []
    state = run(
        Options(root, "clean", subdirs=True, root_memory=False),
        settings,
        decide=decide({}, calls, role="Hypothèse locale"),
    )
    top = [c for c in calls if c["folder"] == str(root)]
    assert len(top) == 4 and all(c["memory"] is None for c in top)
    assert all(str(root) not in c["known_directories"] for c in top)
    aa, ab, ba, bb = [c["memory"] for c in calls if c["folder"] != str(root)]
    assert aa["recent"] == ba["recent"] == []
    assert aa["role"] == ab["role"] == "Impôts"
    assert ba["role"] == "" and bb["role"] == "Hypothèse locale"
    assert [i["name"] for i in ab["recent"]] == ["0.txt"]
    assert [i["name"] for i in bb["recent"]] == ["0.txt"]
    assert all(
        i.action == "skip" for i in state["items"] if i.path.parent == root and i.kind == "file"
    )
    assert "Hypothèse locale" not in repr(state)
    assert "Hypothèse locale" not in state["log_path"].read_text()
    assert "Hypothèse locale" not in state["report_path"].read_text()


def test_memory_bounded_and_reset_between_runs(root, settings, decide):
    for i in range(28):
        (root / f"{i}.txt").write_text("texte")
    calls = []
    for _ in range(2):
        run(Options(root, "organize"), settings, decide=decide({}, calls))
    assert calls[0]["memory"]["recent"] == calls[28]["memory"]["recent"] == []
    assert len(calls[-1]["memory"]["recent"]) == 6
    assert len(calls[-1]["memory"]["sample"]) == 24


def test_artifacts_and_reserved_folders_excluded(root, settings, decide):
    settings = replace(settings, runs_dir=root / "reports")
    for folder in (root, root / "sub"):
        protected = folder / settings.review_dir
        protected.mkdir(parents=True)
        (protected / "hidden.txt").write_text("secret")
    (root / "visible.txt").write_text("ok")
    calls = []
    for mode in ("clean", "organize"):
        run(Options(root, mode, subdirs=True), settings, decide=decide({}, calls))
    assert [c["name"] for c in calls] == ["sub", "visible.txt"] * 2
    assert all("reports" not in c["memory"]["sample"] for c in calls)


@pytest.mark.parametrize("accept", [True, False])
def test_whole_directory_prunes_descendants(root, settings, decide, accept):
    folder = root / "lot"
    folder.mkdir()
    (folder / "a.txt").write_text("contenu")
    calls = []
    state = run(
        Options(root, "clean", subdirs=True),
        settings,
        decide=decide({"lot": ("review", "")}, calls),
        approve=lambda item: accept,
    )
    assert [c["name"] for c in calls] == ["lot"]
    assert len([i for i in state["items"] if i.action == "review"]) == 1
    assert "descendants non traités" in state["report_path"].read_text()
    assert "a.txt" not in state["report_path"].read_text()
    dest = root / settings.review_dir / "lot"
    assert (dest if accept else folder).joinpath("a.txt").read_text() == "contenu"
    assert folder.exists() != accept
    assert dest.exists() == accept


def test_unbounded_more_than_graph_default_steps(root, settings, decide):
    deep = root.joinpath(*["x"] * 32)
    deep.mkdir(parents=True)
    (deep / "texte").write_text("ok")
    state = run(Options(root, "organize", subdirs=True), settings, decide=decide({}))
    assert state["items"][-1].path == Path(deep / "texte")


def test_directory_sample_obeys_depth_and_exclusions(root, settings, decide):
    folder = root / "lot"
    folder.mkdir()
    for i in range(18):
        (folder / f"{i}.txt").write_text("contenu confidentiel")
    (folder / settings.review_dir).mkdir()
    calls = []
    for depth in (0, 1):
        run(
            Options(root, "clean", subdirs=True, max_depth=depth),
            settings,
            decide=decide({"lot": ("review", "")}, calls),
            approve=lambda _: False,
        )
    assert len(calls) == 2
    assert calls[0]["child_names"] is None
    assert 0 < len(calls[1]["child_names"]) <= 12
    assert settings.review_dir not in calls[1]["child_names"]
    assert "contenu confidentiel" not in repr(calls)


def test_directory_read_failure_recorded_once(root, settings, decide, monkeypatch):
    folder = root / "inaccessible"
    folder.mkdir()
    (folder / "secret").write_text("test")

    def denied(_):
        raise PermissionError("Lecture refusée")

    monkeypatch.setattr("vacagent.engine.planner.directory_sample", denied)
    calls = []
    state = run(Options(root, "organize", subdirs=True), settings, decide=decide({}, calls))
    assert not calls and len(state["items"]) == 1
    assert state["items"][0].result == "error"
    assert "Lecture refusée" in state["report_path"].read_text()
