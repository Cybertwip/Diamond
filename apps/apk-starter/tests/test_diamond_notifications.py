"""System alert handoff on the handheld, using real, private local sockets."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import socket
import tempfile
from types import SimpleNamespace

import pytest

from apk_starter import cli, diamond_notifications as alerts, install_request
from apk_starter.errors import StarterError

ENV = {"DIAMOND_APK_ENVIRONMENT": "1"}


@pytest.fixture
def listener(monkeypatch):
    # sockaddr_un has a small path budget on macOS.
    with tempfile.TemporaryDirectory(dir=os.path.relpath(tempfile.gettempdir())) as tmp:
        name = os.path.join(tmp, "s")
        monkeypatch.setattr(alerts, "SOCKET", name)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.settimeout(3)
            server.bind(name)
            server.listen()
            yield server


@pytest.mark.parametrize("answer,accepted", [
    (b"1 1 1 0\n", True), (b"1 1 -1 1\n", False), (b"2 1 1 0\n", False),
    (b"1 2 1 0\n", False), (b"1 1 1 1", False), (b"", False),
])
def test_store_confirmation_requires_an_explicit_matching_reply(listener, answer, accepted):
    app = SimpleNamespace(label="Sample", version_name="5")
    with ThreadPoolExecutor(max_workers=1) as worker:
        result = worker.submit(install_request.ask, app, "Aurora", False, ENV)
        with listener.accept()[0] as client:
            with client.makefile("rb") as reader:
                message = json.loads(reader.readline())
                assert message["kind"] == "prompt" and message["app"] == "Sample"
                assert message["actions"] == ["Cancel", "Install"]
                client.sendall(answer)
        assert result.result(timeout=2) is accepted


def test_uninstall_check_is_explicit_and_task_bound(listener):
    with ThreadPoolExecutor(max_workers=1) as worker:
        result = worker.submit(install_request.ask_uninstall, "Sample", ENV)
        with listener.accept()[0] as client:
            with client.makefile("rb") as reader:
                message = json.loads(reader.readline())
                assert message["check"] and message["danger"] and not message["checked"]
                client.sendall(b"1 1 1 1\n")
        assert result.result(timeout=2) == (True, True)


def test_progress_replaces_one_card_and_disconnects(listener):
    progress = alerts.Progress(ENV, "Store", "Start")
    progress.update("Next")
    progress.close()
    with listener.accept()[0] as client:
        with client.makefile("rb") as reader:
            frames = [json.loads(line) for line in reader]
    assert [(f["kind"], f["seq"], f["id"]) for f in frames] == [("progress", 1, 1), ("progress", 2, 1)]
    assert alerts.question({}, "title", "", [("ok", "OK")]) is None


@pytest.mark.parametrize("fail", [False, True])
def test_microg_helper_finishes_without_a_launcher(tmp_path, monkeypatch, fail):
    cards = []

    def setup(*args):
        if fail:
            raise StarterError("certificate verify failed")

    monkeypatch.setattr(cli, "setup_microg", setup)
    monkeypatch.setattr(alerts, "notify", lambda env, title, body, **fields: cards.append((title, fields)))
    assert cli.main(["--setup-microg-window"], dict(ENV, HOME=str(tmp_path))) == int(fail)
    assert len(cards) == 1 and bool(cards[0][1].get("error")) == fail
