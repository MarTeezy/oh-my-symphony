"""Windows host compatibility: console encoding and symlink privilege.

Both failures below are Windows-only and were hit on a real Win11 host:
`symphony doctor` aborted with a traceback that reads like a failed check,
and `symphony project add` aborted mid-bootstrap with `WinError 1314`.
"""

from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import symphony.projects as projects_module
from symphony.cli.doctor import _emit, check_agent_cli
from symphony.projects import _link_or_junction


# --- console encoding -------------------------------------------------


def _cp1252_stdout() -> io.TextIOWrapper:
    """A stdout that behaves like a stock Windows console."""
    return io.TextIOWrapper(io.BytesIO(), encoding="cp1252", newline="")


def test_emit_survives_a_character_the_console_cannot_encode(monkeypatch) -> None:
    stream = _cp1252_stdout()
    monkeypatch.setattr(sys, "stdout", stream)
    _emit("claude \u2192 C:\\bin\\claude.EXE")  # U+2192 is not in cp1252
    stream.flush()
    written = stream.buffer.getvalue().decode("cp1252")
    assert "claude" in written
    assert "claude.EXE" in written


def test_emit_passes_encodable_text_through_unchanged(monkeypatch) -> None:
    stream = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="")
    monkeypatch.setattr(sys, "stdout", stream)
    _emit("agent.kind=claude \u2192 ok \u2014 fine")
    stream.flush()
    assert "\u2192 ok \u2014 fine" in stream.buffer.getvalue().decode("utf-8")


def test_agent_cli_message_is_console_safe(tmp_path: Path) -> None:
    """The resolved-binary line is the one doctor message that carried a
    character cp1252 cannot represent."""

    class _Agent:
        kind = "claude"

    class _Claude:
        command = sys.executable

    class _Cfg:
        agent = _Agent()
        claude = _Claude()

    message = check_agent_cli(_Cfg()).message  # type: ignore[arg-type]
    message.encode("cp1252")  # must not raise


# --- symlink privilege ------------------------------------------------


def test_symlink_is_used_when_it_works(tmp_path: Path) -> None:
    target = tmp_path / "skills" / "symphony-skill"
    target.mkdir(parents=True)
    link = tmp_path / ".claude" / "skills" / "symphony-skill"
    link.parent.mkdir(parents=True)

    calls: list[list[str]] = []

    def fake_symlink(self: Path, value: Any, target_is_directory: bool = False) -> None:
        calls.append(Path(value))

    monkey = pytest.MonkeyPatch()
    monkey.setattr(Path, "symlink_to", fake_symlink)
    try:
        assert _link_or_junction(link, Path("../../skills/symphony-skill"), target)
    finally:
        monkey.undo()
    assert calls == [Path("../../skills/symphony-skill")]


def test_falls_back_to_a_directory_junction_on_windows(monkeypatch, tmp_path) -> None:
    """`symlink_to` raises WinError 1314 without Developer Mode or admin;
    `mklink /J` needs neither."""
    target = tmp_path / "skills" / "symphony-skill"
    target.mkdir(parents=True)
    link = tmp_path / ".claude" / "skills" / "symphony-skill"
    link.parent.mkdir(parents=True)

    def boom(self: Path, value: Any, target_is_directory: bool = False) -> None:
        raise OSError(1314, "A required privilege is not held by the client")

    seen: dict[str, Any] = {}

    def fake_run(argv: list[str], **kwargs: Any):
        seen["argv"] = argv
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(Path, "symlink_to", boom)
    monkeypatch.setattr(projects_module.subprocess, "run", fake_run)

    assert _link_or_junction(
        link, Path("../../skills/symphony-skill"), target, windows=True
    )
    # The junction needs absolute paths — mklink does not resolve the
    # relative form a symlink accepts.
    assert seen["argv"][:4] == ["cmd", "/c", "mklink", "/J"]
    assert seen["argv"][4] == str(link)
    assert seen["argv"][5] == str(target)


def test_returns_false_when_both_mechanisms_fail(monkeypatch, tmp_path) -> None:
    """Bootstrap must continue: the skills link is a convenience, not a
    reason to abandon a half-populated repository."""
    target = tmp_path / "skills" / "symphony-skill"
    target.mkdir(parents=True)
    link = tmp_path / ".claude" / "skills" / "symphony-skill"
    link.parent.mkdir(parents=True)

    def boom(self: Path, value: Any, target_is_directory: bool = False) -> None:
        raise OSError(1314, "A required privilege is not held by the client")

    def fake_run(argv: list[str], **kwargs: Any):
        return subprocess.CompletedProcess(argv, 1, "", "You do not have sufficient privilege")

    monkeypatch.setattr(Path, "symlink_to", boom)
    monkeypatch.setattr(projects_module.subprocess, "run", fake_run)

    assert not _link_or_junction(
        link, Path("../../skills/symphony-skill"), target, windows=True
    )


def test_symlink_failure_is_not_swallowed_on_posix(monkeypatch, tmp_path) -> None:
    target = tmp_path / "skills" / "symphony-skill"
    target.mkdir(parents=True)
    link = tmp_path / ".claude" / "skills" / "symphony-skill"
    link.parent.mkdir(parents=True)

    def boom(self: Path, value: Any, target_is_directory: bool = False) -> None:
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(Path, "symlink_to", boom)
    assert not _link_or_junction(
        link, Path("../../skills/symphony-skill"), target, windows=False
    )
