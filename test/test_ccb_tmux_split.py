from __future__ import annotations

import importlib.util
import json
from importlib.machinery import SourceFileLoader
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace


def _load_ccb_module() -> object:
    repo_root = Path(__file__).resolve().parents[1]
    ccb_path = repo_root / "ccb"
    loader = SourceFileLoader("ccb_script", str(ccb_path))
    spec = importlib.util.spec_from_loader("ccb_script", loader)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def test_run_up_sorts_providers_in_tmux(monkeypatch, tmp_path: Path) -> None:
    ccb = _load_ccb_module()
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".ccb").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("TMUX_PANE", "%0")
    monkeypatch.setattr(ccb, "detect_terminal", lambda: "tmux")

    launcher = ccb.AILauncher(providers=["opencode", "gemini", "codex"])
    launcher.terminal_type = "tmux"

    called: list[str] = []

    def _start_provider(p: str, **_kwargs) -> str:
        called.append(p)
        return f"%{len(called)}"

    monkeypatch.setattr(launcher, "_start_provider", _start_provider)
    monkeypatch.setattr(launcher, "_warmup_provider", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(launcher, "_maybe_start_caskd", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(launcher, "_start_claude", lambda: 0)
    monkeypatch.setattr(launcher, "_start_provider_in_current_pane", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(launcher, "cleanup", lambda: None)

    rc = launcher.run_up()
    assert rc == 0
    assert called == ["gemini", "opencode"]


def test_start_codex_tmux_writes_bridge_pid(monkeypatch, tmp_path: Path) -> None:
    ccb = _load_ccb_module()
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".ccb").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("TMUX_PANE", "%0")

    # Ensure runtime dir lands under tmp_path.
    monkeypatch.setattr(ccb.tempfile, "gettempdir", lambda: str(tmp_path))

    # Avoid creating real FIFOs in unit tests.
    monkeypatch.setattr(
        ccb.os,
        "mkfifo",
        lambda p, _mode=0o600: Path(p).write_text("", encoding="utf-8"),
        raising=False,
    )

    # Fake tmux backend methods (no real tmux dependency).
    class _FakeTmuxBackend:
        def __init__(self, *args, **kwargs):
            self._created = 0

        def create_pane(
            self,
            cmd: str,
            cwd: str,
            direction: str = "right",
            percent: int = 50,
            parent_pane: str | None = None,
        ) -> str:
            self._created += 1
            return f"%{10 + self._created}"

        def set_pane_title(self, pane_id: str, title: str) -> None:
            return None

        def set_pane_user_option(self, pane_id: str, name: str, value: str) -> None:
            return None

        def respawn_pane(
            self,
            pane_id: str,
            *,
            cmd: str,
            cwd: str | None = None,
            stderr_log_path: str | None = None,
            remain_on_exit: bool = True,
        ) -> None:
            return None

    monkeypatch.setattr(ccb, "TmuxBackend", _FakeTmuxBackend)

    # Fake `tmux display-message ... #{pane_pid}`.
    def _fake_run(argv, *args, **kwargs):
        if argv[:3] == ["tmux", "display-message", "-p"] and "#{pane_pid}" in argv:
            return subprocess.CompletedProcess(argv, 0, stdout="12345\n", stderr="")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(ccb.subprocess, "run", _fake_run)

    class _FakePopen:
        def __init__(self, *args, **kwargs):
            self.pid = 999

    monkeypatch.setattr(ccb.subprocess, "Popen", lambda *a, **k: _FakePopen(*a, **k))

    launcher = ccb.AILauncher(providers=["codex"])
    launcher.terminal_type = "tmux"

    pane_id = launcher._start_codex_tmux()
    assert pane_id is not None

    runtime = Path(launcher.runtime_dir) / "codex"
    assert (runtime / "bridge.pid").exists()
    assert (runtime / "bridge.pid").read_text(encoding="utf-8").strip() == "999"


def test_run_up_backfills_existing_claude_session_work_dir_fields(monkeypatch, tmp_path: Path) -> None:
    ccb = _load_ccb_module()
    monkeypatch.chdir(tmp_path)
    cfg_dir = tmp_path / ".ccb"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    session_file = cfg_dir / ".claude-session"
    session_file.write_text(json.dumps({"active": True}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("TMUX_PANE", "%0")
    monkeypatch.setattr(ccb, "detect_terminal", lambda: "tmux")

    launcher = ccb.AILauncher(providers=["codex"])
    launcher.terminal_type = "tmux"

    monkeypatch.setattr(launcher, "_start_provider_in_current_pane", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(launcher, "cleanup", lambda: None)

    rc = launcher.run_up()
    assert rc == 0

    data = json.loads(session_file.read_text(encoding="utf-8"))
    assert data.get("work_dir") == str(tmp_path.resolve())
    assert data.get("work_dir_norm")


def test_detect_terminal_type_prefers_current_zellij_over_inherited_codex_terminal(
    monkeypatch,
    tmp_path: Path,
) -> None:
    ccb = _load_ccb_module()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("WEZTERM_PANE", "25")
    monkeypatch.setenv("ZELLIJ", "0")
    monkeypatch.setenv("ZELLIJ_PANE_ID", "4")
    monkeypatch.setenv("ZELLIJ_SESSION_NAME", "work")
    monkeypatch.setenv("CODEX_TERMINAL", "wezterm")
    monkeypatch.setenv("CODEX_WEZTERM_PANE", "25")
    monkeypatch.setattr(ccb, "detect_terminal", lambda: "zellij")

    launcher = ccb.AILauncher(providers=["codex"])

    assert launcher.terminal_type == "zellij"


def test_detect_terminal_type_keeps_explicit_ccb_terminal_override(
    monkeypatch,
    tmp_path: Path,
) -> None:
    ccb = _load_ccb_module()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CCB_TERMINAL", "wezterm")
    monkeypatch.setenv("CODEX_TERMINAL", "zellij")
    monkeypatch.setattr(ccb, "detect_terminal", lambda: "zellij")

    launcher = ccb.AILauncher(providers=["codex"])

    assert launcher.terminal_type == "wezterm"


def test_cmd_start_bootstraps_zellij_before_lock(monkeypatch, tmp_path: Path) -> None:
    ccb = _load_ccb_module()
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".ccb").mkdir(parents=True, exist_ok=True)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("WEZTERM_PANE", raising=False)
    monkeypatch.delenv("ZELLIJ", raising=False)
    monkeypatch.delenv("ZELLIJ_PANE_ID", raising=False)
    monkeypatch.delenv("ZELLIJ_SESSION_NAME", raising=False)
    monkeypatch.setenv("WT_SESSION", "1")
    monkeypatch.setattr(ccb, "detect_terminal", lambda: None)
    monkeypatch.setattr(ccb, "get_shell_type", lambda: "powershell")
    monkeypatch.setattr(ccb.shutil, "which", lambda name: "zellij.exe" if str(name).startswith("zellij") else None)
    monkeypatch.setattr(
        ccb,
        "load_start_config",
        lambda _work_dir: SimpleNamespace(data={}, path=None),
    )

    def fail_try_acquire(self):
        raise AssertionError("ProviderLock.try_acquire should not run before zellij bootstrap")

    monkeypatch.setattr(ccb.ProviderLock, "try_acquire", fail_try_acquire)
    monkeypatch.setattr(ccb.AILauncher, "bootstrap_into_zellij", lambda self: 23)

    args = SimpleNamespace(providers=["codex"], resume=False, auto=False)
    assert ccb.cmd_start(args) == 23


def test_bootstrap_into_zellij_reuses_existing_project_session(monkeypatch, tmp_path: Path) -> None:
    ccb = _load_ccb_module()
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".ccb").mkdir(parents=True, exist_ok=True)

    launcher = ccb.AILauncher(providers=["codex"])

    attached: dict[str, object] = {}

    class _FakeZellijBackend:
        def session_exists(self, session_name: str) -> bool:
            attached["session_exists"] = session_name
            return True

        def attach_session(self, session_name: str, *, cwd: str | None = None) -> int:
            attached["attach_session"] = session_name
            attached["cwd"] = cwd
            return 0

    monkeypatch.setattr(ccb, "ZellijBackend", _FakeZellijBackend)
    rc = launcher.bootstrap_into_zellij()

    assert rc == 0
    assert attached["session_exists"] == launcher._zellij_session_name()
    assert attached["attach_session"] == launcher._zellij_session_name()
    assert attached["cwd"] == str(tmp_path.resolve())
