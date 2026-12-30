import json
from dataclasses import replace
from io import BytesIO
from unittest.mock import Mock
from zipfile import ZipFile

import httpx
import pytest
from PIL import Image

from vacagent.cli import main
from vacagent.engine import Options, run
from vacagent.engine.model import FileDecision, IncompleteReading, LMStudio, ModelError


def configure(settings, folder):
    folder.mkdir(exist_ok=True, parents=True)
    settings.conf.write_text(json.dumps({str(folder): "Factures du magasin"}))
    return folder


def test_must_act_clean_only(root, capsys):
    with pytest.raises(ValueError, match="--must-act.*clean"):
        Options(root, "organize", must_act=True)
    with pytest.raises(SystemExit) as exc:
        main(["organize", str(root), "--must-act"])
    assert exc.value.code == 2 and "--must-act" in capsys.readouterr().err
    assert not list(root.iterdir())


@pytest.mark.parametrize("answer", [True, False, None])
def test_review_still_requires_approval(root, settings, decide, answer):
    source = root / "note.txt"
    source.write_text("brouillon")
    target = root / settings.review_dir / source.name
    calls = []

    def prompt(item):
        assert item.action == "review" and item.validation == "pending"
        assert item.destination == target and "--must-act" in item.reason
        assert source.exists() and not target.exists()
        if answer is None:
            raise EOFError
        return answer

    state = run(
        Options(root, "clean", must_act=True),
        settings,
        approve=prompt,
        decide=decide({source.name: ("skip", "")}, calls),
    )
    assert calls[0]["must_act"] and not calls[0]["known_directories"]
    assert state["interrupted"] == (answer is None)
    item = state["items"][-1]
    expected = {
        True: ("approved", "executed"),
        False: ("rejected", "rejected"),
        None: ("pending", "skipped"),
    }
    assert (item.validation, item.result) == expected[answer]
    assert source.exists() != bool(answer) and target.exists() == bool(answer)
    assert (target if answer else source).read_text() == "brouillon"
    assert "--must-act" in state["report_path"].read_text()
    rows = [json.loads(row) for row in state["log_path"].read_text().splitlines()]
    assert all(r["must_act"] for r in rows)
    event = next(r for r in rows if r["event"] == "analysis")
    assert event["action"] == "review" and event["destination"] == str(target)


@pytest.mark.parametrize("root_memory", [True, False])
def test_auto_routes_matches_and_falls_back_to_review(root, settings, decide, root_memory):
    known = configure(settings, root.parent / "factures")
    other = root.parent / "autre"
    other.mkdir()
    rules = {
        "facture": ("move", known),
        "à vérifier.txt": ("review", ""),
        "inconnu": ("skip", ""),
        "note": ("keep", ""),
        "hors config": ("move", other),
    }
    for name in rules:
        (root / name).write_text(name)
    state = run(
        Options(root, "clean", "auto", root_memory=root_memory, must_act=True),
        settings,
        decide=decide(rules),
        approve=lambda _: pytest.fail("Question en auto"),
    )
    for item in state["items"][1:]:
        assert item.validation == "not_required" and item.result == "executed"
        folder = known if item.path.name == "facture" else root / settings.review_dir
        assert (folder / item.path.name).read_text() == item.path.name
    assert not list(other.iterdir())


def test_existing_destination_and_ancestors_are_preserved(root, settings, decide):
    known = configure(settings, root / "classement" / "factures")
    (known / "facture").write_text("facture")
    (root / "copie").write_text("autre facture")
    calls = []
    state = run(
        Options(root, "clean", "auto", subdirs=True, must_act=True),
        settings,
        decide=decide({"facture": ("move", known), "copie": ("move", known)}, calls),
    )
    assert [c["name"] for c in calls] == ["copie", "facture"]
    assert (known / "facture").is_file() and (known / "copie").is_file()
    assert not list((root / settings.review_dir).iterdir())
    assert all(item.result != "error" for item in state["items"])


@pytest.mark.parametrize("files_only", [True, False])
def test_folder_moved_once_or_file_by_file(root, settings, decide, files_only):
    sub = root / "lot"
    sub.mkdir()
    (sub / "note").write_text("brouillon")
    calls = []
    run(
        Options(root, "clean", "auto", subdirs=True, files_only=files_only, must_act=True),
        settings,
        decide=decide({}, calls),
    )
    target = root / settings.review_dir
    assert [c["name"] for c in calls] == (["note"] if files_only else ["lot"])
    assert sub.exists() == files_only
    assert (target / ("note" if files_only else "lot/note")).read_text() == "brouillon"


@pytest.mark.parametrize("action", ["move", "skip", "keep", "review"])
def test_uncertain_classification_review_only_when_requested(root, settings, action):
    known = configure(settings, root.parent / "factures")
    source = root / "cours.docx"
    with ZipFile(source, "w") as archive:
        archive.writestr("word/document.xml", "<doc><p>Rapport de laboratoire</p></doc>")
    decision = FileDecision(
        action=action,
        destination=str(known) if action == "move" else "",
        reason="Correspondance incertaine.",
        role="",
        nature="Cours",
        certainty="uncertain",
    )
    for flag in (False, True):
        state = run(
            Options(root, "clean", "auto", must_act=flag), settings, decide=lambda *_: decision
        )
        item = state["items"][-1]
        assert item.action == ("review" if flag else "skip")
        assert "Contenu reconnu" not in item.analysis
        assert source.exists() != flag and not list(known.iterdir())
        assert (root / settings.review_dir / source.name).exists() == flag


@pytest.mark.parametrize("must_act", [False, True])
def test_unclassified_files_but_not_model_failures_go_to_review(root, settings, must_act):
    sources = [
        "securite.p8",
        "projet.env",
        "disque.dmg",
        "incomplet.txt",
        "panne.txt",
        "endommagé.pdf",
    ]
    for name in sources:
        (root / name).write_text("password=ValeurFictive" if name == "projet.env" else "test")
    (root / "lien").symlink_to(root / "panne.txt")
    calls = []

    def decide(mode, context):
        calls.append(context["name"])
        if context["name"] == "incomplet.txt":
            raise IncompleteReading("Page illisible")
        raise ModelError("Réponse tronquée")

    state = run(Options(root, "clean", "auto", must_act=must_act), settings, decide=decide)
    assert calls == ["incomplet.txt", "panne.txt"]
    assert (root / "lien").is_symlink() and (root / "panne.txt").exists()
    expected = set(sources) - {"panne.txt"} if must_act else set()
    assert {p.name for p in (root / settings.review_dir).iterdir()} == expected
    assert {p for p in sources if (root / p).exists()} == set(sources) - expected
    assert sum(i.result == "error" for i in state["items"]) == (1 if must_act else 2)
    assert (
        "ValeurFictive"
        not in repr(state) + state["report_path"].read_text() + state["log_path"].read_text()
    )


def test_collision_does_not_redirect_or_overwrite(root, settings, decide):
    archive = configure(settings, root.parent / "factures")
    review = root / settings.review_dir
    review.mkdir()
    for folder in (archive, review):
        (folder / f"{folder.name}.txt").write_text("déjà présent")
        (root / f"{folder.name}.txt").write_text("nouveau")
    state = run(
        Options(root, "clean", "auto", must_act=True),
        settings,
        decide=decide({f"{archive.name}.txt": ("move", archive)}),
    )
    for folder in (archive, review):
        assert (folder / f"{folder.name}.txt").read_text() == "déjà présent"
    assert (root / f"{archive.name}.txt").read_text() == "nouveau"
    assert (review / f"{review.name} (2).txt").read_text() == "nouveau"
    assert {i.action: i.result for i in state["items"][1:]} == {
        "move": "error",
        "review": "executed",
    }
    assert all("Collision" in i.detail for i in state["items"][1:])


def test_cli_prompt_and_schema_apply_only_to_final_classification(
    root, settings, monkeypatch, capsys
):
    settings = replace(settings, vision_model="test-vision")
    monkeypatch.setattr("vacagent.engine.graph.Settings.load", lambda: settings)
    image = BytesIO()
    Image.new("RGB", (80, 60), "blue").save(image, "PNG")
    source = root / "photo.png"
    source.write_bytes(image.getvalue())
    schemas = []

    def send(self, request, **kwargs):
        payload = json.loads(request.content)
        schema = payload["response_format"]["json_schema"]
        schemas.append(schema["name"])
        prompt, data = [m["content"] for m in payload["messages"]]
        if schema["name"] == "Observation":
            assert "--must-act" not in prompt and "action" not in schema["schema"]["properties"]
            reply = {"summary": "Couleur bleue.", "certainty": "clear"}
        else:
            assert json.loads(data)["must_act"] is True
            assert "--must-act" in prompt and "conf.json" in prompt
            assert (
                "action=review" in prompt
                and "Choisis skip" not in prompt
                and "action=skip" not in prompt
            )
            assert schema["schema"]["properties"]["action"]["enum"] == ["move", "review"]
            reply = dict(
                action="review",
                destination="",
                role="",
                reason="Aucun dossier adapté.",
                nature="Image",
                certainty="uncertain",
            )
        return httpx.Response(
            200, request=request, json={"choices": [{"message": {"content": json.dumps(reply)}}]}
        )

    monkeypatch.setattr(httpx.Client, "send", send)
    prompt = Mock(return_value="n")
    monkeypatch.setattr("builtins.input", prompt)
    assert main(["clean", str(root), "--must-act", "--files-only"]) == 0
    assert schemas == ["Observation", "FileDecision"] and source.exists()
    assert prompt.call_count == 1
    out = capsys.readouterr().out
    assert "Aucun dossier adapté" in out and "Mettre de côté" in out


def test_directory_prompt_and_default_mode_are_independent(root, settings):
    (root / "lot").mkdir()
    schema_choices = []

    def send(request):
        payload = json.loads(request.content)
        prompt = payload["messages"][0]["content"]
        choices = payload["response_format"]["json_schema"]["schema"]["properties"]["action"][
            "enum"
        ]
        schema_choices.append(choices)
        assert ("--must-act" in prompt) == ("skip" not in choices)
        reply = dict(
            action="review" if "--must-act" in prompt else "keep",
            destination="",
            role="",
            reason="Dossier",
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply)}}]})

    with httpx.Client(transport=httpx.MockTransport(send)) as client:
        for active in (True, False):
            run(
                Options(root, "clean", must_act=active),
                settings,
                decide=LMStudio(settings, client),
                approve=lambda _: False,
            )
    assert schema_choices == [["move", "review"], ["keep", "skip", "move", "review"]]
