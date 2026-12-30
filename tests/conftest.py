import os
import socket

import pytest

from vacagent.engine import Settings
from vacagent.engine.model import Decision


@pytest.fixture(autouse=True)
def isolate_offline_tests(request, tmp_path, monkeypatch):
    """Keep local settings, network and tracing out of the default suite."""
    if request.path.name == "live_lmstudio.py":
        return
    for name in tuple(os.environ):
        if name.startswith(("LM_STUDIO_", "VACAGENT_", "LANGSMITH_", "LANGCHAIN_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("VACAGENT_HOME", str(tmp_path.resolve() / "settings"))
    monkeypatch.setenv("HOME", str(tmp_path.resolve()))
    connect = socket.socket.connect

    def offline(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            pytest.fail("A default test tried to use the network")
        return connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", offline)


@pytest.fixture
def root(tmp_path):
    folder = tmp_path.resolve() / "à trier"
    folder.mkdir()
    return folder


@pytest.fixture
def settings(tmp_path):
    base = tmp_path.resolve()
    conf = base / "conf.json"
    conf.write_text("{}", encoding="utf-8")
    return Settings("test-text", review_dir="À vérifier", conf=conf, runs_dir=base / "runs")


@pytest.fixture
def decide():
    """Un décideur déterministe par nom, sans remplacer le graphe ni les outils."""

    def factory(rules, calls=None, role=""):
        def answer(mode, context):
            if calls is not None:
                calls.append(context)
            action, dest = rules.get(context["name"], ("keep", ""))
            return Decision(
                action=action,
                destination=str(dest),
                role=role,
                reason=f"Justification de {action} pour ce test.",
            )

        return answer

    return factory
