import stat

import pytest

from vacagent.cli import main
from vacagent.engine import Settings, config


def test_version_without_configuration(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out.startswith("vacagent ")
    assert not config.application_home().exists()


def test_init_uses_private_home_and_keeps_user_edits(root, monkeypatch, capsys):
    monkeypatch.chdir(root)
    model = 'local/Example "7B" ${HOME} #1'
    assert main(["init", "--model", model, "--vision-model", "example/vision"]) == 0
    home = config.application_home()
    settings = Settings.load()
    assert settings.model == model and settings.vision_model == "example/vision"
    assert settings.env_file == home / ".env"
    assert settings.conf == home / "conf.json"
    assert settings.runs_dir == home / "runs"
    assert not settings.api_key and not any(root.iterdir())
    assert config.known_directories(settings.conf) == {}
    for path in (home, settings.env_file, settings.conf):
        assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0
    settings.conf.write_text('{"~/Archive":"Bills"}')
    assert main(["init", "--model", "other"]) == 0
    assert Settings.load().model == model and model not in capsys.readouterr().out
    assert config.known_directories(settings.conf) == {config.absolute("~/Archive"): "Bills"}
    settings.conf.unlink()
    assert main(["init"]) == 0
    assert config.known_directories(settings.conf) == {} and Settings.load().model == model


def test_default_user_home_and_editable_compatibility(root, monkeypatch):
    monkeypatch.delenv("VACAGENT_HOME")
    monkeypatch.setenv("HOME", str(root))
    install_dir = root / "site-packages"
    install_dir.mkdir()
    monkeypatch.setattr(config, "PROJECT", install_dir)
    (install_dir / "pyproject.toml").touch()
    (install_dir / ".env").write_text("LM_STUDIO_MODEL=foreign")
    assert main(["init", "--model", "local"]) == 0
    assert Settings.load().model == "local"
    assert Settings.load().conf == root / ".vacagent" / "conf.json"

    checkout = install_dir.rename(root / "checkout")
    monkeypatch.setattr(config, "PROJECT", checkout)
    assert Settings.load().model == "foreign"
    assert Settings.load().conf == checkout / "conf.json"
    assert Settings.load().runs_dir == root / ".vacagent" / "runs"
    monkeypatch.setenv("VACAGENT_HOME", str(root / ".vacagent"))
    assert Settings.load().model == "local"
    monkeypatch.setenv("LM_STUDIO_MODEL", "environment")
    assert Settings.load().model == "environment"


def test_invalid_model_cannot_inject_settings():
    assert main(["init", "--model", "x\nVACAGENT_CONF=/invalid"]) == 1
    assert not config.application_home().exists()


@pytest.mark.parametrize("filename", [".env", "conf.json"])
def test_init_refuses_symlinks(root, filename, monkeypatch):
    target = root / "external"
    target.write_text("unchanged")
    monkeypatch.setenv("VACAGENT_HOME", str(root))
    (root / filename).symlink_to(target)
    assert main(["init"]) == 1
    assert target.read_text() == "unchanged"
    with pytest.raises(ValueError, match="invalide"):
        config.known_directories(root / filename) if filename == "conf.json" else Settings.load()


def test_missing_model_has_setup_hint(monkeypatch):
    assert main(["init"]) == 0
    with pytest.raises(ValueError, match="vacagent init"):
        Settings.load()
    monkeypatch.setenv("VACAGENT_HOME", "relative")
    assert main(["init"]) == 1
