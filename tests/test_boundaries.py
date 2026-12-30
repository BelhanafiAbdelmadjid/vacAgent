import json
from dataclasses import replace

import pytest

from vacagent.engine import Options, run
from vacagent.engine.config import Settings


@pytest.mark.parametrize(
    "target",
    [
        "../ailleurs",
        "A/../../hors",
        "/tmp/hors",
        "À vérifier",
        "À VÉRIFIER/enfants",
        "A/À vérifier",
        "",
    ],
)
def test_organize_forbids_escape_and_review(root, settings, decide, target):
    source = root / "note"
    source.write_text("test")
    state = run(
        Options(root, "organize", "auto"), settings, decide=decide({"note": ("move", target)})
    )
    assert list(root.iterdir()) == [source]
    assert state["items"][0].result == "error"


def test_organize_forbids_review_action(root, settings, decide):
    (root / "note").write_text("test")
    state = run(
        Options(root, "organize", "auto"), settings, decide=decide({"note": ("review", "")})
    )
    assert not (root / settings.review_dir).exists()
    assert state["items"][0].result == "error"


def test_clean_only_known_existing_folder(root, settings, decide):
    unknown, missing = root.parent / "other", root.parent / "missing"
    unknown.mkdir()
    settings.conf.write_text(json.dumps({str(missing): "Inexistant"}))
    for file in ("one", "two"):
        (root / file).write_text("test")
    state = run(
        Options(root, "clean", "auto"),
        settings,
        decide=decide({"one": ("move", unknown), "two": ("move", missing)}),
    )
    assert not list(unknown.iterdir()) and not missing.exists()
    assert len([item for item in state["items"] if item.result == "error"]) == 2


def test_symlinks_as_entries_and_destinations(root, settings, decide):
    outside = root.parent / "outside"
    outside.mkdir()
    (outside / "secret").write_text("SECRET")
    (root / "link").symlink_to(outside, target_is_directory=True)
    (root / "filelink").symlink_to(outside / "secret")
    (root / "note").write_text("test")
    calls = []
    state = run(
        Options(root, "organize", "auto", True),
        settings,
        decide=decide({"note": ("move", "link/new")}, calls),
    )
    assert [c["name"] for c in calls] == ["note"]
    assert sum(i.kind == "symlink" and i.result == "skipped" for i in state["items"]) == 2
    assert (root / "note").exists() and not (outside / "new").exists()
    assert "SECRET" not in repr(calls)


def test_swapped_destination_and_changed_source(root, settings, decide):
    outside = root.parent / "outside"
    outside.mkdir()
    (root / "a").write_text("document initial")
    (root / "b").write_text("texte")
    review = root / settings.review_dir

    def approve(item):
        if item.path.name == "a":
            item.path.write_text("document modifié depuis l’analyse")
        else:
            review.rename(root / "old")
            review.symlink_to(outside, target_is_directory=True)
        return True

    state = run(
        Options(root, "clean"),
        settings,
        approve=approve,
        decide=decide({"a": ("review", ""), "b": ("review", "")}),
    )
    assert not list(outside.iterdir())
    assert (root / "a").exists() and (root / "b").exists()
    assert all(i.result == "error" for i in state["items"][1:])


def test_change_source_after_analysis(root, settings, decide):
    source = root / "a"
    source.write_text("initial")

    def approve(_):
        source.write_text("nouveau contenu")
        return True

    state = run(
        Options(root, "clean"), settings, approve=approve, decide=decide({"a": ("review", "")})
    )
    assert source.read_text() == "nouveau contenu"
    assert "source a changé" in state["items"][-1].detail


def test_cannot_move_into_self_or_route_into_moving_directory(root, settings, decide):
    (root / "a").mkdir()
    (root / "b").mkdir()
    (root / "c").write_text("texte")
    state = run(
        Options(root, "organize", "auto"),
        settings,
        decide=decide({"a": ("move", "a/sub"), "b": ("move", "archive"), "c": ("move", "b")}),
    )
    assert not (root / "a" / "sub").exists()
    assert (root / "archive" / "b").is_dir() and (root / "c").exists()
    assert [i.path.name for i in state["items"] if i.result == "error"] == ["a", "c"]


def test_cannot_move_target_of_another_proposal(root, settings, decide):
    (root / "a").write_text("test")
    (root / "b").mkdir()
    state = run(
        Options(root, "organize", "auto"),
        settings,
        decide=decide({"a": ("move", "b"), "b": ("move", "Dossier")}),
    )
    assert (root / "b" / "a").read_text() == "test"
    assert not (root / "Dossier").exists()
    assert state["items"][-1].result == "error"


def test_reserved_dir_cannot_be_a_link(root, settings, decide):
    outside = root.parent / "outside"
    outside.mkdir()
    (root / settings.review_dir).symlink_to(outside, target_is_directory=True)
    (root / "source").write_text("safe")
    state = run(Options(root, "clean", "auto"), settings, decide=decide({"source": ("review", "")}))
    assert not list(outside.iterdir()) and (root / "source").exists()
    assert all(i.result == "error" for i in state["items"])


def test_protected_artifacts_cannot_move_with_parent(root, settings, decide):
    settings = replace(settings, runs_dir=root / "export" / "runs")
    state = run(Options(root, "clean", "auto"), settings, decide=decide({"export": ("review", "")}))
    assert state["report_path"].is_file()
    assert state["items"][-1].result == "error"


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "/absolute", "a\\b", "null\0"])
def test_review_single_name(name):
    with pytest.raises(ValueError):
        Settings("test", review_dir=name)


@pytest.mark.parametrize(
    "invalid",
    [
        "http://example.org/v1",
        "http://127.0.0.1@other/v1",
        "file:///tmp",
        "http://localhost:1234/api",
    ],
)
def test_local_api_only(invalid):
    with pytest.raises(ValueError):
        Settings("test", base_url=invalid)


def test_invalid_conf_fails_without_analysis(root, settings, decide):
    settings.conf.write_text('{"relative":"description"}')
    calls = []
    (root / "source").write_text("texte")
    state = run(Options(root, "organize", "auto"), settings, decide=decide({}, calls))
    assert calls == [] and state["items"][0].result == "error"
    assert "Configuration" in state["report_path"].read_text()


def test_no_report_through_symlink(root, settings, decide):
    outside = root.parent / "outside"
    outside.mkdir()
    (root / "link").symlink_to(outside, target_is_directory=True)
    settings = replace(settings, runs_dir=root / "link" / "runs")
    with pytest.raises(OSError):
        run(Options(root, "organize", "auto"), settings, decide=decide({}))
    assert not list(outside.iterdir())


def test_directory_collision_after_approval_never_overwrites(root, settings, decide):
    source = root / "lot"
    source.mkdir()
    (source / "source.txt").write_text("texte")
    dest = root / settings.review_dir / source.name

    def accept_with_collision(_):
        dest.mkdir()
        return True

    state = run(
        Options(root, "clean"),
        settings,
        decide=decide({"lot": ("review", "")}),
        approve=accept_with_collision,
    )
    assert (source / "source.txt").exists()
    assert not list(dest.iterdir())
    assert state["items"][-1].result == "error"


def test_failed_move_does_not_stop_later_moves(root, settings, decide, monkeypatch):
    from vacagent.engine import graph

    original = graph.move_item

    def move(source, *args):
        if source.name == "a":
            raise PermissionError("Opération interdite")
        original(source, *args)

    monkeypatch.setattr(graph, "move_item", move)
    for name in ("a", "b"):
        (root / name).write_text("test")
    state = run(
        Options(root, "clean", "auto"),
        settings,
        decide=decide(
            {
                "a": ("review", ""),
                "b": ("review", ""),
            }
        ),
    )
    assert (root / "a").exists()
    assert (root / settings.review_dir / "b").exists()
    assert [i.result for i in state["items"][1:]] == ["error", "executed"]
    assert "Opération interdite" in state["report_path"].read_text()


@pytest.mark.parametrize("port", ["bad", "0", "999999"])
def test_invalid_local_port(port):
    with pytest.raises(ValueError, match="LM_STUDIO_BASE_URL"):
        Settings("test", base_url=f"http://localhost:{port}/v1")
