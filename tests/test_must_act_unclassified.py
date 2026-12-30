import json
import os
from dataclasses import replace
from unittest.mock import Mock
from zipfile import ZipFile

import httpx
import pytest
from PIL import Image

from vacagent.cli import main
from vacagent.engine import Options, run
from vacagent.engine.extract import MAX_BYTES


def unexpected_call(*args, **kwargs):
    pytest.fail("Aucune requête au modèle ni approbation automatique attendue")


@pytest.mark.parametrize("answer", [True, False, None])
def test_unsupported_goes_through_normal_approval(root, settings, answer):
    source = root / "Installateur.DMG"
    source.write_bytes(b"contenu fictif")
    target = root / settings.review_dir / source.name
    events = []

    def prompt(item):
        assert item.action == "review" and item.validation == "pending"
        assert item.destination == target and source.is_file() and not target.exists()
        assert "non pris en charge" in item.reason and "Non analysé" in item.analysis
        assert "--must-act" in item.reason
        if answer is None:
            raise EOFError
        return answer

    approval = Mock(side_effect=prompt)
    state = run(
        Options(root, "clean", must_act=True),
        settings,
        decide=unexpected_call,
        approve=approval,
        on_progress=events.append,
    )
    assert approval.call_count == 1
    assert events[-1].decisions == 1 and events[-1].skipped == 0
    assert state["interrupted"] == (answer is None)
    assert source.exists() != bool(answer) and target.exists() == bool(answer)
    assert (target if answer else source).read_bytes() == b"contenu fictif"
    assert (
        state["items"][-1].result == {True: "executed", False: "rejected", None: "skipped"}[answer]
    )
    html = state["report_path"].read_text()
    assert "Mettre de côté" in html and "non pris en charge" in html and "Non analysé" in html
    assert "contenu fictif" not in html
    rows = [json.loads(row) for row in state["log_path"].read_text().splitlines()]
    proposal = next(row for row in rows if row["event"] == "analysis")
    assert proposal["action"] == "review" and proposal["destination"] == str(target)
    assert proposal["approval_required"] and proposal["validation"] == "pending"


def test_auto_clears_regular_files_without_model_or_permanent_deletion(root, settings, monkeypatch):
    from vacagent.engine import extract

    untouched = {".DS_Store", "a.p8", "data.har", ".env", "disk.dmg", "huge.mp4"}
    for name in untouched:
        (root / name).write_text("PRIVE_FICTIF")
    with (root / "huge.mp4").open("ab") as stream:
        stream.truncate(MAX_BYTES + 1)
    (root / "vide").touch()
    (root / "sans-extension").write_bytes(b"\x00\xff\xfe\xff")
    (root / "binaire.extension_inconnue").write_bytes(b"\xffx")
    (root / "protege.json").write_text('{"api_key":"PRIVE_FICTIF"}')
    (root / "illisible.docx").write_bytes(b"incorrect")
    with ZipFile(root / "archive.zip", "w") as archive:
        archive.writestr("contenu", "PRIVE_FICTIF")
    expected = {p.name: p.stat().st_ino for p in root.iterdir()}
    real_read = extract.read_bytes

    def read(path, *args):
        if path.name in untouched:
            pytest.fail("Lecture inutile ou sensible")
        return real_read(path, *args)

    monkeypatch.setattr(extract, "read_bytes", read)
    monkeypatch.setattr(httpx.Client, "send", unexpected_call)
    state = run(
        Options(root, "clean", "auto", must_act=True, files_only=True),
        settings,
        approve=unexpected_call,
    )
    review = root / settings.review_dir
    assert list(root.iterdir()) == [review]
    assert {p.name: p.stat().st_ino for p in review.iterdir()} == expected
    files = [i for i in state["items"] if i.kind == "file"]
    assert len(files) == len(expected)
    assert all(
        i.action == "review" and i.result == "executed" and i.validation == "not_required"
        for i in files
    )
    assert all(i.analysis == "Non analysé" for i in files)
    assert (
        "PRIVE_FICTIF"
        not in repr(state) + state["report_path"].read_text() + state["log_path"].read_text()
    )


@pytest.mark.parametrize("failure", [PermissionError("refus"), ValueError("source modifiée")])
def test_access_and_identity_errors_block_moves(root, settings, monkeypatch, failure):
    (root / "document.txt").write_text("exemple")
    (root / "lien").symlink_to(root / "document.txt")
    os.mkfifo(root / "pipe")
    monkeypatch.setattr("vacagent.engine.extract.read_bytes", Mock(side_effect=failure))
    state = run(Options(root, "clean", "auto", must_act=True), settings, decide=unexpected_call)
    assert (
        (root / "document.txt").exists()
        and (root / "lien").is_symlink()
        and (root / "pipe").is_fifo()
    )
    assert not list((root / settings.review_dir).iterdir())
    assert [i.result for i in state["items"] if i.kind == "file"] == ["error"]


@pytest.mark.parametrize("vision", ["", "test-vision"])
def test_image_without_usable_rendering(root, settings, monkeypatch, vision):
    settings = replace(settings, vision_model=vision)
    Image.new("RGB", (20, 20), "red").save(root / "exemple.png")
    monkeypatch.setattr(httpx.Client, "send", unexpected_call)
    monkeypatch.setattr(
        "vacagent.engine.vision.Visual.data_url", Mock(side_effect=ValueError("PRIVE_FICTIF"))
    )
    state = run(Options(root, "clean", "auto", must_act=True), settings)
    assert (root / settings.review_dir / "exemple.png").exists()
    assert "Lecture incomplète" in state["items"][-1].analysis
    assert "PRIVE_FICTIF" not in state["report_path"].read_text()


def test_repeat_download_and_nested_duplicates_are_numbered_before_approval(root, settings):
    review = root / settings.review_dir
    review.mkdir()
    (review / "outil.dmg").write_text("original")
    for folder in (root, root / "nested"):
        folder.mkdir(exist_ok=True)
        (folder / "outil.dmg").write_text(folder.name)
    destinations = []

    def approve(item):
        assert "Collision" in item.detail and not item.destination.exists()
        destinations.append(item.destination.name)
        return True

    run(
        Options(root, "clean", subdirs=True, files_only=True, must_act=True),
        settings,
        approve=approve,
        decide=unexpected_call,
    )
    assert destinations == ["outil (2).dmg", "outil (3).dmg"]
    assert (review / "outil.dmg").read_text() == "original"
    assert (review / "outil (2).dmg").read_text() == root.name
    assert (review / "outil (3).dmg").read_text() == "nested"


def test_approval_is_specific_to_original_and_exact_destination(root, settings):
    files = ["a.dmg", "b.dmg"]
    for file in files:
        (root / file).write_text("original")

    def approve(item):
        if item.path.name == "a.dmg":
            item.path.write_text("nouveau contenu")
        else:
            item.destination.write_text("collision tardive")
        return True

    state = run(
        Options(root, "clean", must_act=True), settings, approve=approve, decide=unexpected_call
    )
    assert all(i.result == "error" for i in state["items"] if i.kind == "file")
    assert all((root / name).is_file() for name in files)
    review = root / settings.review_dir
    assert [f.read_text() for f in review.iterdir()] == ["collision tardive"]


def test_cli_must_act_prompt_and_default_behavior(root, settings, monkeypatch, capsys):
    monkeypatch.setattr("vacagent.engine.graph.Settings.load", lambda: settings)
    monkeypatch.setattr(httpx.Client, "send", unexpected_call)
    (root / "image.dmg").write_bytes(b"demo")
    prompt = Mock(return_value="o")
    monkeypatch.setattr("builtins.input", prompt)
    assert main(["clean", str(root), "--files-only"]) == 0
    assert not prompt.called and (root / "image.dmg").exists()
    assert main(["clean", str(root), "--files-only", "--must-act"]) == 0
    assert prompt.call_count == 1 and (root / settings.review_dir / "image.dmg").is_file()
    out = capsys.readouterr().out
    assert "non pris en charge" in out and "Mettre de côté" in out and "--must-act" in out
