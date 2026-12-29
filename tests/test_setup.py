import json
from types import SimpleNamespace

import pytest

from octopai_tools import setup
from octopai_tools.client import OctopaiError
from octopai_tools.config import Credentials, load_credentials

URL = "https://demo.octopai.com"
PASSWORDS = ["simple", "p$ss ${HOME} #1", "it's", 'say "hi"', "back\\slash\\n", "end\\", "\\'", " spaces ", "pässwörd=1"]


@pytest.fixture
def computer(monkeypatch):
    """A fake keyboard, login and Claude Code."""
    state = SimpleNamespace(answers=[], password="secret-word", logins=[], commands=[], error=None, has_claude=True)

    class Client:
        def __init__(self, credentials):
            self.credentials = credentials

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def login(self):
            state.logins.append(self.credentials)
            if state.error:
                raise state.error

    def fake_run(command, **_):
        state.commands.append(command)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("builtins.input", lambda _="": state.answers.pop(0))
    monkeypatch.setattr(setup.getpass, "getpass", lambda _="": state.password)
    monkeypatch.setattr(setup, "OctopaiClient", Client)
    monkeypatch.setattr(setup.shutil, "which", lambda name: name if name != "claude" or state.has_claude else None)
    monkeypatch.setattr(setup.subprocess, "run", fake_run)
    return state


@pytest.mark.parametrize("password", PASSWORDS)
def test_saved_password_is_read_back_unchanged(tmp_path, password):
    credentials = Credentials("someone@example.com", password, URL)
    setup.save(credentials, tmp_path / ".env")
    assert load_credentials(tmp_path / ".env") == credentials


def test_new_setup_saves_tests_once_and_connects(tmp_path, computer, capsys):
    computer.answers = ["example.com", "demo.octopai.com", "", "someone@example.com", "y"]
    assert setup.run(tmp_path / ".env") == 0
    assert load_credentials(tmp_path / ".env") == Credentials("someone@example.com", "secret-word", URL)
    assert len(computer.logins) == 1
    assert computer.commands[0][:7] == ["claude", "mcp", "add", "--scope", "user", "octopai", "--"]
    output = capsys.readouterr().out
    assert "secret-word" not in output
    settings = json.loads(output[output.index("{"):output.rindex("}") + 1])
    assert settings["mcpServers"]["octopai"]["args"][-1] == "octopai-mcp"


def test_rejected_login_is_not_repeated_and_nothing_is_connected(tmp_path, computer):
    computer.answers, computer.error = ["demo.octopai.com", "a@example.com"], OctopaiError("Login failed: HTTP 401")
    assert setup.run(tmp_path / ".env") == 1
    assert len(computer.logins) == 1 and not computer.commands


def test_saved_settings_can_be_kept(tmp_path, computer):
    env = tmp_path / ".env"
    setup.save(Credentials("a@example.com", "old", URL), env)
    before = env.read_bytes()
    computer.answers, computer.has_claude = ["y"], False
    assert setup.run(env) == 0
    assert env.read_bytes() == before and computer.logins[0].password == "old" and not computer.commands
