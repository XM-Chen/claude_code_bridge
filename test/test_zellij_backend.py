from __future__ import annotations

import subprocess

import terminal


def _completed(args: list[str], *, stdout: str = "", stderr: str = "", returncode: int = 0):
    return terminal.subprocess.CompletedProcess(args=args, returncode=returncode, stdout=stdout, stderr=stderr)


def test_get_backend_for_session_returns_zellij() -> None:
    backend = terminal.get_backend_for_session({"terminal": "zellij"})
    assert isinstance(backend, terminal.ZellijBackend)


def test_zellij_find_pane_by_title_marker_prefers_cwd(monkeypatch) -> None:
    backend = terminal.ZellijBackend()
    terminal.ZellijBackend._zellij_bin = "zellij"

    panes_json = """
    [
      {"session_name": "work", "tabs": [{"panes": [
        {"id": 1, "title": "CCB-Codex", "current_path": "/tmp/a"},
        {"id": 2, "title": "CCB-Codex", "current_path": "/tmp/b"}
      ]}]}
    ]
    """.strip()

    def fake_run(args, *run_args, **run_kwargs):
        if args[:3] == ["zellij", "action", "list-panes"]:
            return _completed(args, stdout=panes_json)
        raise AssertionError(f"unexpected command: {args}")

    monkeypatch.setattr(terminal, "_run", fake_run)
    assert backend.find_pane_by_title_marker("CCB-Codex", "/tmp/b") == "terminal_2"


def test_zellij_send_text_uses_pane_id_and_enter(monkeypatch) -> None:
    backend = terminal.ZellijBackend()
    terminal.ZellijBackend._zellij_bin = "zellij"
    calls: list[list[str]] = []

    def fake_run(args, *run_args, **run_kwargs):
        calls.append(list(args))
        return _completed(list(args))

    monkeypatch.setattr(terminal, "_run", fake_run)
    backend.send_text("terminal_7", "hello zellij")

    assert any(
        cmd == ["zellij", "action", "write-chars", "--pane-id", "terminal_7", "hello zellij"]
        for cmd in calls
    )
    assert any(cmd[:5] == ["zellij", "action", "send-keys", "--pane-id", "terminal_7"] for cmd in calls)


def test_zellij_send_text_targets_named_session_when_known(monkeypatch) -> None:
    backend = terminal.ZellijBackend()
    terminal.ZellijBackend._zellij_bin = "zellij"
    calls: list[list[str]] = []

    def fake_run(args, *run_args, **run_kwargs):
        cmd = list(args)
        calls.append(cmd)
        if cmd[:3] == ["zellij", "action", "list-panes"]:
            return _completed(cmd, stdout='[{"id": 7, "session_name": "work"}]')
        return _completed(cmd)

    monkeypatch.setattr(terminal, "_run", fake_run)
    backend.send_text("terminal_7", "hello zellij")

    assert any(
        cmd[:6] == ["zellij", "--session", "work", "action", "write-chars", "--pane-id"]
        for cmd in calls
    )
    assert any(
        cmd[:6] == ["zellij", "--session", "work", "action", "send-keys", "--pane-id"]
        for cmd in calls
    )


def test_zellij_session_exists_parses_ansi_output(monkeypatch) -> None:
    backend = terminal.ZellijBackend()
    terminal.ZellijBackend._zellij_bin = "zellij"

    def fake_run(args, *run_args, **run_kwargs):
        assert args == ["zellij", "list-sessions"]
        stdout = "\x1b[32;1mccb-demo\x1b[m [Created 1m ago]\nplain-session [Created 2m ago]\n"
        return _completed(list(args), stdout=stdout)

    monkeypatch.setattr(terminal, "_run", fake_run)
    assert backend.session_exists("ccb-demo") is True
    assert backend.session_exists("plain-session") is True
    assert backend.session_exists("missing") is False


def test_zellij_activate_attaches_existing_session_when_outside_zellij(monkeypatch) -> None:
    backend = terminal.ZellijBackend()
    terminal.ZellijBackend._zellij_bin = "zellij"
    monkeypatch.delenv("ZELLIJ_PANE_ID", raising=False)
    monkeypatch.delenv("ZELLIJ_SESSION_NAME", raising=False)
    monkeypatch.delenv("ZELLIJ", raising=False)

    def fake_run(args, *run_args, **run_kwargs):
        assert args[:3] == ["zellij", "action", "list-panes"]
        return _completed(list(args), stdout='[{"id": 7, "session_name": "work"}]')

    attached: dict[str, object] = {}

    def fake_subprocess_run(args, cwd=None):
        attached["args"] = list(args)
        attached["cwd"] = cwd
        return subprocess.CompletedProcess(args=args, returncode=0)

    monkeypatch.setattr(terminal, "_run", fake_run)
    monkeypatch.setattr(terminal.subprocess, "run", fake_subprocess_run)
    backend.activate("terminal_7")

    assert attached["args"] == ["zellij", "attach", "work"]


def test_zellij_start_session_uses_new_session_with_layout(monkeypatch) -> None:
    backend = terminal.ZellijBackend()
    terminal.ZellijBackend._zellij_bin = "zellij"
    started: dict[str, object] = {}

    def fake_subprocess_run(args, cwd=None):
        started["args"] = list(args)
        started["cwd"] = cwd
        return subprocess.CompletedProcess(args=args, returncode=0)

    monkeypatch.setattr(terminal.subprocess, "run", fake_subprocess_run)
    rc = backend.start_session("work", layout_path="C:/tmp/bootstrap.kdl", cwd="C:/repo")

    assert rc == 0
    assert started["args"] == [
        "zellij",
        "--session",
        "work",
        "--new-session-with-layout",
        "C:/tmp/bootstrap.kdl",
    ]
    assert started["cwd"] == "C:/repo"


def test_zellij_create_pane_falls_back_to_list_diff(monkeypatch) -> None:
    backend = terminal.ZellijBackend()
    terminal.ZellijBackend._zellij_bin = "zellij"
    list_calls = {"count": 0}

    def fake_run(args, *run_args, **run_kwargs):
        if args[:3] == ["zellij", "action", "list-panes"]:
            list_calls["count"] += 1
            if list_calls["count"] == 1:
                return _completed(list(args), stdout='[{"id": 1}]')
            return _completed(list(args), stdout='[{"id": 1}, {"id": 2, "title": "CCB-Claude"}]')
        if args[:2] == ["zellij", "run"]:
            return _completed(list(args), stdout="")
        raise AssertionError(f"unexpected command: {args}")

    monkeypatch.setattr(terminal, "_run", fake_run)
    pane_id = backend.create_pane("echo ok", cwd="/tmp", direction="right")
    assert pane_id == "terminal_2"


def test_zellij_create_pane_retries_when_new_pane_is_not_listed_immediately(monkeypatch) -> None:
    backend = terminal.ZellijBackend()
    terminal.ZellijBackend._zellij_bin = "zellij"
    list_calls = {"count": 0}

    def fake_run(args, *run_args, **run_kwargs):
        if args[:3] == ["zellij", "action", "list-panes"]:
            list_calls["count"] += 1
            if list_calls["count"] <= 2:
                return _completed(list(args), stdout='[{"id": 1}]')
            return _completed(list(args), stdout='[{"id": 1}, {"id": 2, "title": "CCB-Claude"}]')
        if args[:2] == ["zellij", "run"]:
            return _completed(list(args), stdout="")
        raise AssertionError(f"unexpected command: {args}")

    monkeypatch.setattr(terminal, "_run", fake_run)
    monkeypatch.setattr(terminal.time, "sleep", lambda *_args, **_kwargs: None)
    pane_id = backend.create_pane("echo ok", cwd="/tmp", direction="right")
    assert pane_id == "terminal_2"


def test_zellij_create_pane_uses_run_command(monkeypatch) -> None:
    backend = terminal.ZellijBackend()
    terminal.ZellijBackend._zellij_bin = "zellij"
    seen: dict[str, list[str]] = {}

    def fake_run(args, *run_args, **run_kwargs):
        if args[:3] == ["zellij", "action", "list-panes"]:
            return _completed(list(args), stdout='[{"id": 1}]')
        if args[:2] == ["zellij", "run"]:
            seen["args"] = list(args)
            return _completed(list(args), stdout="terminal_2")
        raise AssertionError(f"unexpected command: {args}")

    monkeypatch.setattr(terminal, "_run", fake_run)
    pane_id = backend.create_pane("echo ok", cwd="/tmp", direction="right")
    assert pane_id == "terminal_2"
    assert seen["args"][:2] == ["zellij", "run"]
