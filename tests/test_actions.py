import json

import pytest

from vacagent.engine import Options, run


def test_defaults_and_approval_after_analysis(root, settings, decide):
    archive = root.parent / "archive"
    archive.mkdir()
    settings.conf.write_text(json.dumps({str(archive): "Factures"}))
    for filename in ["a.txt", "b.txt", "c.txt", "d.txt"]:
        (root / filename).write_text("une facture")
    calls, prompts = [], []

    def approve(item):
        assert len(calls) == 4
        assert item.reason and item.validation == "pending"
        prompts.append(item.path.name)
        return item.action == "move"

    state = run(
        Options(root, "clean"),
        settings,
        approve=approve,
        decide=decide(
            {"a.txt": ("move", archive), "b.txt": ("review", ""), "c.txt": ("skip", "")}, calls
        ),
    )
    assert prompts == ["a.txt", "b.txt"]
    assert (archive / "a.txt").read_text() == "une facture"
    assert not (root / "a.txt").exists()
    assert (root / "b.txt").exists()
    assert not list((root / settings.review_dir).iterdir())
    assert [(i.validation, i.result) for i in state["items"]] == [
        ("not_required", "executed"),
        ("approved", "executed"),
        ("rejected", "rejected"),
        ("not_required", "skipped"),
        ("not_required", "skipped"),
    ]
    rows = [json.loads(row) for row in state["log_path"].read_text().splitlines()]
    assert all(row["run_id"] == state["run_id"] and row["timestamp"] for row in rows)
    assert all(row["execution"] == "approve" for row in rows)
    assert [r["validation"] for r in rows if r["event"] == "validation"] == ["approved", "rejected"]
    executed = next(r for r in rows if r["event"] == "result")
    assert executed["approval_required"] and executed["result"] == "executed"
    assert executed["source"] == str(root / "a.txt")
    assert executed["destination"] == str(archive / "a.txt")
    assert "Refusée" in state["report_path"].read_text()


def test_auto_never_prompts_and_reuses_planned_folders(root, settings, decide):
    for name in ("a", "b"):
        (root / name).write_text("document")
    state = run(
        Options(root, "organize", "auto"),
        settings,
        approve=lambda _: pytest.fail("Aucune question en auto"),
        decide=decide({"a": ("move", "Admin/2026"), "b": ("move", "Admin/2026")}),
    )
    assert [i.action for i in state["items"]] == ["mkdir", "mkdir", "move", "move"]
    assert all(i.validation == "not_required" and i.result == "executed" for i in state["items"])
    assert sorted(p.name for p in (root / "Admin" / "2026").iterdir()) == ["a", "b"]
    assert "not_required" in state["log_path"].read_text()
    assert not (root / settings.review_dir).exists()


@pytest.mark.parametrize(("create", "move"), [(False, True), (True, False), (True, True)])
def test_mkdir_is_separate_and_never_implicit(root, settings, decide, create, move):
    source = root / "note"
    source.write_text("texte")
    state = run(
        Options(root, "organize"),
        settings,
        decide=decide({"note": ("move", "Notes")}),
        approve=lambda item: create if item.action == "mkdir" else move,
    )
    assert (root / "Notes").is_dir() == create
    assert (root / "Notes" / "note").exists() == (create and move)
    assert source.exists() != (create and move)
    if not create:
        assert state["items"][-1].result == "skipped"
    if not move:
        assert state["items"][-1].result == "rejected"


@pytest.mark.parametrize("interruption", [EOFError, KeyboardInterrupt])
def test_interrupted_approval_fails_closed(root, settings, decide, interruption):
    for name in ("a", "b", "c"):
        (root / name).write_text("texte")

    def approve(item):
        if item.path.name == "a":
            return True
        raise interruption

    state = run(
        Options(root, "clean"),
        settings,
        approve=approve,
        decide=decide({name: ("review", "") for name in "abc"}),
    )
    assert state["interrupted"]
    assert [i.validation for i in state["items"][1:]] == ["approved", "pending", "pending"]
    assert all(i.result == "skipped" for i in state["items"][1:])
    assert not list((root / settings.review_dir).iterdir())
    assert "interrompue" in state["report_path"].read_text()


def test_no_callback_means_no_execution(root, settings, decide):
    path = root / "a"
    path.write_text("Hello")
    state = run(Options(root, "clean"), settings, decide=decide({"a": ("review", "")}))
    assert state["interrupted"] and path.exists()


@pytest.mark.parametrize("late", [False, True])
def test_collision_even_after_analysis(root, settings, decide, late):
    source = root / "a"
    source.write_text("source")
    destination = root / settings.review_dir / "a"
    destination.parent.mkdir()
    if not late:
        destination.write_text("existant")

    def approve(item):
        assert late
        destination.write_text("existant")
        return True

    state = run(
        Options(root, "clean"), settings, decide=decide({"a": ("review", "")}), approve=approve
    )
    assert source.read_text() == "source" and destination.read_text() == "existant"
    assert state["items"][-1].result == "error"
    assert "Collision" in state["items"][-1].detail


def test_directory_move_in_organize_and_reserved_name(root, settings, decide):
    folder = root / "factures"
    folder.mkdir()
    (folder / "a").write_text("facture")
    state = run(
        Options(root, "organize", "auto", True),
        settings,
        decide=decide({"factures": ("move", "Finances")}),
    )
    assert (root / "Finances" / "factures" / "a").read_text() == "facture"
    assert [i.action for i in state["items"]] == ["mkdir", "move"]


def test_two_sources_cannot_claim_same_name(root, settings, decide):
    for subdir in ("A", "B"):
        (root / subdir).mkdir()
        (root / subdir / "same.txt").write_text(subdir)
    state = run(
        Options(root, "clean", "auto", subdirs=True),
        settings,
        decide=decide({"same.txt": ("review", "")}),
    )
    assert (root / settings.review_dir / "same.txt").read_text() == "A"
    assert (root / "B" / "same.txt").read_text() == "B"
    assert "Collision" in state["items"][-1].detail
