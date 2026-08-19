"""Trello tracker config parsing — fields, env indirection, defaults."""

from __future__ import annotations

from pathlib import Path

import pytest

from symphony.workflow import TrackerConfig, build_service_config, load_workflow


def _workflow_text(extra: str = "") -> str:
    return f"""---
tracker:
  kind: trello
  project_slug: abc12345
  active_states: ["Ready", "In Progress"]
  terminal_states: ["Done"]
{extra}workspace:
  root: ~/symphony_workspaces
---

Do the work described in the ticket.
"""


def _build(tmp_path: Path, extra: str = ""):
    path = tmp_path / "WORKFLOW.md"
    path.write_text(_workflow_text(extra), encoding="utf-8")
    return build_service_config(load_workflow(path))


def test_defaults_when_fields_absent(tmp_path: Path) -> None:
    cfg = _build(tmp_path)
    assert cfg.tracker.kind == "trello"
    assert cfg.tracker.require_labels == ()
    assert cfg.tracker.identifier_prefix == "TRL"
    assert cfg.tracker.endpoint == "https://api.trello.com"


def test_require_labels_and_prefix_parse(tmp_path: Path) -> None:
    cfg = _build(
        tmp_path,
        '  require_labels: ["ai:ready"]\n  identifier_prefix: OPS\n',
    )
    assert cfg.tracker.require_labels == ("ai:ready",)
    assert cfg.tracker.identifier_prefix == "OPS"


def test_require_labels_lowercased(tmp_path: Path) -> None:
    cfg = _build(tmp_path, '  require_labels: ["AI:Ready"]\n')
    assert cfg.tracker.require_labels == ("ai:ready",)


def test_credentials_resolve_from_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TRELLO_API_KEY", "key-from-env")
    monkeypatch.setenv("TRELLO_TOKEN", "token-from-env")
    cfg = _build(tmp_path)
    assert cfg.tracker.api_key == "key-from-env"
    assert cfg.tracker.api_token == "token-from-env"


def test_trello_is_a_supported_tracker_kind(tmp_path: Path) -> None:
    """`validate_for_dispatch` rejects any kind outside the supported set,
    so the adapter is unreachable until `trello` is listed."""
    from symphony.workflow.constants import SUPPORTED_TRACKER_KINDS

    assert "trello" in SUPPORTED_TRACKER_KINDS


def test_tracker_config_stays_positionally_compatible() -> None:
    cfg = TrackerConfig("file", "", "", "slug", ("Ready",), ("Done",))
    assert cfg.api_token == ""
    assert cfg.require_labels == ()
    assert cfg.identifier_prefix == "TRL"
