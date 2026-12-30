import json
import secrets
from dataclasses import replace
from unittest.mock import Mock

import httpx
import pytest

from vacagent.cli import main
from vacagent.engine import Options, Settings, run
from vacagent.engine.model import LMStudio


def reply(action, destination="", reason="Facture identifiée."):
    content = json.dumps(
        {
            "action": action,
            "reason": reason,
            "destination": destination,
            "role": "",
            "nature": "Facture",
            "certainty": "clear",
        }
    )
    return {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}


def test_openai_protocol_and_conf(root, settings):
    archive = root.parent / "archive"
    archive.mkdir()
    settings.conf.write_text(json.dumps({str(archive): "Factures de la maison"}))
    settings = replace(settings, api_key=secrets.token_urlsafe())
    (root / "note").write_text("FACTURE 01")

    def handle(request):
        assert request.method == "POST"
        assert str(request.url) == "http://127.0.0.1:1234/v1/chat/completions"
        assert request.headers["Authorization"] == f"Bearer {settings.api_key}"
        payload = json.loads(request.content)
        assert payload["model"] == "test-text"
        assert payload["response_format"]["type"] == "json_schema"
        system, user = payload["messages"]
        assert system["role"] == "system" and "mode clean" in system["content"]
        context = json.loads(user["content"])
        assert context["known_directories"] == {"D1": "Factures de la maison"}
        assert str(root.parent) not in user["content"]
        assert context["excerpt"] == "FACTURE 01" and context["name"] == "note"
        return httpx.Response(200, json=reply("move", "D1"))

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        state = run(Options(root, "clean", "auto"), settings, decide=LMStudio(settings, client))
    assert (archive / "note").read_text() == "FACTURE 01"
    assert settings.api_key not in repr(settings) + repr(state) + state["log_path"].read_text()


@pytest.mark.parametrize(
    "response",
    [
        {"choices": []},
        {},
        {"choices": [{"message": {"content": "texte invalide"}}]},
        reply("delete"),
        reply("move", "Admin", " "),
        reply("move", "Admin", "x" * 300),
        {"choices": [{"message": {"content": "incomplet"}, "finish_reason": "length"}]},
        {"choices": [{"message": {"content": None}}]},
    ],
)
def test_invalid_response_cannot_move(root, settings, response):
    source = root / "note"
    source.write_text("test")
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=response))
    with httpx.Client(transport=transport) as client:
        state = run(Options(root, "organize", "auto"), settings, decide=LMStudio(settings, client))
    assert source.exists() and state["items"][0].result == "error"
    assert "Réponse" in state["items"][0].detail


@pytest.mark.parametrize("failure", ["timeout", "404"])
def test_failed_connection_reported_once_and_no_prompts(root, settings, failure):
    for name in ("a", "b"):
        (root / name).write_text("test")

    def fail(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("extrait confidentiel")
        return httpx.Response(404, text="extrait confidentiel")

    handler = Mock(side_effect=fail)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        state = run(
            Options(root, "organize"),
            settings,
            decide=LMStudio(settings, client),
            approve=lambda _: pytest.fail("Aucune proposition valide"),
        )
    assert handler.call_count == 1
    assert all(i.result == "error" for i in state["items"])
    assert "extrait confidentiel" not in state["report_path"].read_text()


@pytest.fixture
def env(root, settings, monkeypatch):
    monkeypatch.chdir(root)
    monkeypatch.setenv("LM_STUDIO_MODEL", settings.model)
    monkeypatch.setenv("LM_STUDIO_BASE_URL", settings.base_url)
    monkeypatch.setenv("LM_STUDIO_API_KEY", "")
    monkeypatch.setenv("VACAGENT_REVIEW_DIR", settings.review_dir)
    monkeypatch.setenv("VACAGENT_RUNS_DIR", str(settings.runs_dir))
    monkeypatch.setenv("VACAGENT_CONF", str(settings.conf))
    return settings


@pytest.mark.parametrize(("answer", "executed"), [("o", True), ("N", False), ("", False)])
def test_cli_default_current_path_and_approval(root, env, monkeypatch, capsys, answer, executed):
    (root / "note").write_text("à vérifier")

    def send(self, request, **kwargs):
        assert "Authorization" not in request.headers
        return httpx.Response(200, json=reply("review"), request=request)

    monkeypatch.setattr(httpx.Client, "send", send)
    prompt = Mock(return_value=answer)
    monkeypatch.setattr("builtins.input", prompt)
    assert main(["clean", "--no-root-memory"]) == 0
    assert prompt.call_count == 1
    assert (root / env.review_dir / "note").exists() == executed
    out = capsys.readouterr().out
    for value in (
        str(root / "note"),
        str(root / env.review_dir / "note"),
        "Facture identifiée.",
        "Mettre de côté",
        "approve",
        "rapport.html",
        "actions.jsonl",
    ):
        assert value in out


def test_cli_auto_explicit_path(root, env, monkeypatch):
    (root / "note").write_text("une facture")

    def send(self, request, **kwargs):
        return httpx.Response(200, json=reply("move", "Factures"), request=request)

    monkeypatch.setattr(httpx.Client, "send", send)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("Pas de question en auto"))
    assert (
        main(["organize", str(root), "--execution", "auto", "--subdirs", "--max-depth", "2"]) == 0
    )
    assert (root / "Factures" / "note").is_file()


def test_cli_end_of_input(root, env, monkeypatch):
    (root / "note").write_text("une facture")

    def send(self, request, **kwargs):
        return httpx.Response(200, json=reply("move", "Factures"), request=request)

    monkeypatch.setattr(httpx.Client, "send", send)
    monkeypatch.setattr("builtins.input", Mock(side_effect=EOFError))
    assert main(["organize"]) == 130
    assert (root / "note").exists() and not (root / "Factures").exists()
    assert len(list(env.runs_dir.glob("*/rapport.html"))) == 1


def test_env_is_not_loaded_from_analyzed_folder(root, env, monkeypatch):
    (root / ".env").write_text("LM_STUDIO_MODEL=MODELE_DU_DOSSIER\n")
    monkeypatch.delenv("LM_STUDIO_MODEL")
    monkeypatch.setenv("VACAGENT_HOME", str(root.parent))
    (root.parent / ".env").write_text("LM_STUDIO_MODEL=MODELE_CONFIGURE\n")
    assert Settings.load().model == "MODELE_CONFIGURE"


def test_truncated_decision_retried_once_without_executing_partial_json(root, settings):
    source = root / "test"
    source.write_text("info")
    events, budgets = [], []

    def send(request):
        budgets.append(json.loads(request.content)["max_tokens"])
        if len(budgets) == 1:
            candidate = reply("review")
            candidate["choices"][0]["finish_reason"] = "length"
            return httpx.Response(200, json=candidate)
        return httpx.Response(200, json=reply("keep"))

    with httpx.Client(transport=httpx.MockTransport(send)) as client:
        state = run(
            Options(root, "clean", "auto"),
            settings,
            decide=LMStudio(settings, client),
            on_progress=events.append,
        )
    assert budgets == [2048, 4096] and source.exists()
    assert state["items"][-1].action == "keep"
    assert events[-1].retries == 1 and events[-1].errors == 0
    assert any("4096" in e.activity for e in events)
    rows = [json.loads(row) for row in state["log_path"].read_text().splitlines()]
    assert len([r for r in rows if r["event"] == "retry"]) == 1


@pytest.mark.parametrize(
    ("code", "message", "expected"),
    [
        (400, "Channel Error", 3),
        (400, "Failed to load model: Engine protocol startup was aborted.", 3),
        (400, "Unsupported schema", 1),
        (400, "context length exceeded", 1),
        (429, "busy", 3),
        (500, "server error", 3),
        (401, "denied", 1),
        (403, "forbidden", 1),
    ],
)
def test_http_retries_are_limited_and_sanitized(
    root, settings, monkeypatch, code, message, expected
):
    source = root / "test"
    source.write_text("test")
    events, delays = [], []
    monkeypatch.setattr("vacagent.engine.model.sleep", delays.append)
    handler = Mock(
        side_effect=lambda req: httpx.Response(code, json={"error": message + " PRIVE_XYZ"})
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        state = run(
            Options(root, "organize", "auto"),
            settings,
            decide=LMStudio(settings, client),
            on_progress=events.append,
        )
    assert source.is_file() and handler.call_count == expected
    assert delays == ([2, 5] if expected == 3 else [])
    assert events[-1].errors == 1 and events[-1].retries == expected - 1
    assert events[-1].decisions == events[-1].moved == 0
    assert (
        "PRIVE_XYZ"
        not in repr(events) + state["report_path"].read_text() + state["log_path"].read_text()
    )
    detail = state["items"][0].detail
    assert f"HTTP {code}" in detail and "Décision de classement" in detail


def test_recovery_after_http_failure_keeps_one_approval(root, settings, monkeypatch):
    (root / "a").write_text("test")
    monkeypatch.setattr("vacagent.engine.model.sleep", lambda _: None)
    answer = Mock(return_value=True)
    handler = Mock(side_effect=[httpx.Response(500), httpx.Response(200, json=reply("review"))])
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        state = run(
            Options(root, "clean"), settings, approve=answer, decide=LMStudio(settings, client)
        )
    assert handler.call_count == 2 and answer.call_count == 1
    assert (root / settings.review_dir / "a").is_file()
    assert state["items"][-1].result == "executed"


def test_max_tokens_setting(env, monkeypatch):
    monkeypatch.setenv("LM_STUDIO_MAX_TOKENS", "3000")
    assert Settings.load().max_tokens == 3000
    for invalid in ("0", "invalide", "90000"):
        monkeypatch.setenv("LM_STUDIO_MAX_TOKENS", invalid)
        with pytest.raises(ValueError, match="LM_STUDIO_MAX_TOKENS"):
            Settings.load()


@pytest.mark.parametrize("show", [True, False])
def test_ui_opens_only_local_report_on_request(root, env, monkeypatch, show):
    from pathlib import Path
    from urllib.parse import unquote, urlsplit

    def browser(url, new):
        parts = urlsplit(url)
        assert parts.scheme == "file" and not parts.netloc and new == 2
        path = Path(unquote(parts.path))
        assert path.is_relative_to(env.runs_dir) and path.name == "rapport.html"
        assert 'http-equiv="refresh"' in path.read_text()
        return True

    opened = Mock(side_effect=browser)
    monkeypatch.setattr("webbrowser.open", opened)
    assert main(["organize", *(["--ui"] if show else [])]) == 0
    assert opened.call_count == int(show)
    html = next(env.runs_dir.glob("*/rapport.html")).read_text()
    assert "Rapport local" in html and 'http-equiv="refresh"' not in html


def test_ui_failure_does_not_stop_cli(root, env, monkeypatch, capsys):
    monkeypatch.setattr("webbrowser.open", Mock(side_effect=OSError))
    assert main(["organize", "--ui"]) == 0
    assert "Ouverture impossible" in capsys.readouterr().out


def test_recent_destination_uses_alias_and_private_files_stay_out(root, monkeypatch):
    monkeypatch.setenv("VACAGENT_HOME", str(root))
    assert main(["init", "--model", "offline"]) == 0
    settings = Settings.load()
    archive = root.parent / "private-directory"
    archive.mkdir()
    settings.conf.write_text(json.dumps({str(archive): "Factures"}))
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("hidden")
    for name in ("a.txt", "b.txt"):
        (root / name).write_text("synthetic invoice")
    payloads = []

    def handle(request):
        body = json.loads(request.content)["messages"][-1]["content"]
        assert str(root.parent) not in body and archive.name not in body
        payloads.append(json.loads(body))
        return httpx.Response(200, json=reply("move", "D1"))

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        state = run(
            Options(root, "clean", "auto", subdirs=True, must_act=True),
            settings,
            decide=LMStudio(settings, client),
        )
    assert len([i for i in state["items"] if i.kind == "file"]) == len(payloads) == 2
    assert sorted(payloads[0]["memory"]["sample"]) == ["a.txt", "b.txt"]
    assert payloads[-1]["memory"]["recent"][0]["destination"] == "D1"
    assert sorted(p.name for p in archive.iterdir()) == ["a.txt", "b.txt"]
    assert settings.conf.is_file() and settings.env_file.is_file()


def test_organize_only_sends_relative_internal_context(root, settings):
    inbox = root / "inbox"
    inbox.mkdir()
    (inbox / "a.txt").write_text("test")
    settings.conf.write_text(json.dumps({str(root.parent): "external", str(inbox): "current"}))
    payloads = []

    def handle(request):
        body = json.loads(request.content)["messages"][-1]["content"]
        assert str(root.parent) not in body and "external" not in body
        payloads.append(json.loads(body))
        return httpx.Response(200, json=reply("keep"))

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        run(
            Options(root, "organize", subdirs=True, files_only=True),
            settings,
            decide=LMStudio(settings, client),
        )
    assert len(payloads) == 1
    assert payloads[0]["known_directories"] == {"inbox": "current"}
    assert payloads[0]["root"] == "." and payloads[0]["folder"] == "inbox"


def test_clean_rejects_raw_paths_even_for_configured_destinations(root, settings):
    archive = root.parent / "archive"
    archive.mkdir()
    settings.conf.write_text(json.dumps({str(archive): "Factures"}))
    (root / "note").write_text("test")
    transport = httpx.MockTransport(
        lambda req: httpx.Response(200, json=reply("move", str(archive)))
    )
    with httpx.Client(transport=transport) as client:
        state = run(Options(root, "clean", "auto"), settings, decide=LMStudio(settings, client))
    assert (root / "note").exists() and next(
        i for i in state["items"] if i.path.name == "note"
    ).result == "error"


def test_client_ignores_proxies_and_redirects(root, settings, monkeypatch):
    (root / "note").write_text("test")
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid")
    calls = []

    def send(self, request, **kwargs):
        calls.append(str(request.url))
        assert not self.trust_env and not self.follow_redirects
        return httpx.Response(307, headers={"Location": "https://example.invalid"}, request=request)

    monkeypatch.setattr(httpx.Client, "send", send)
    state = run(Options(root, "clean", "auto"), settings)
    assert calls == [settings.base_url + "/chat/completions"]
    assert (root / "note").exists() and next(
        i for i in state["items"] if i.path.name == "note"
    ).result == "error"
