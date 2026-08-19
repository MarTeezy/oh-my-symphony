"""Fenced `yaml symphony` config block extraction from a Trello card body."""

from __future__ import annotations

from symphony.trackers._card_config import parse_card_config


def test_absent_block_returns_description_unchanged() -> None:
    desc, cfg = parse_card_config("Just a plain task body.")
    assert desc == "Just a plain task body."
    assert cfg == {}


def test_none_description() -> None:
    desc, cfg = parse_card_config(None)
    assert desc == ""
    assert cfg == {}


def test_block_is_extracted_and_stripped() -> None:
    body = (
        "Add the login form.\n"
        "\n"
        "```yaml symphony\n"
        "blocked_by: [TRL-41]\n"
        "skills: [loops-api]\n"
        "request: onboarding-revamp\n"
        "```\n"
        "\n"
        "Trailing note.\n"
    )
    desc, cfg = parse_card_config(body)
    assert "```" not in desc
    assert "Add the login form." in desc
    assert "Trailing note." in desc
    assert cfg == {
        "blocked_by": ["TRL-41"],
        "skills": ["loops-api"],
        "request": "onboarding-revamp",
    }


def test_malformed_yaml_leaves_text_and_returns_empty() -> None:
    body = "Task.\n\n```yaml symphony\nblocked_by: [unclosed\n```\n"
    desc, cfg = parse_card_config(body)
    assert cfg == {}
    assert "unclosed" in desc


def test_non_mapping_block_returns_empty() -> None:
    body = "Task.\n\n```yaml symphony\n- just\n- a\n- list\n```\n"
    desc, cfg = parse_card_config(body)
    assert cfg == {}


def test_only_the_first_block_is_consumed() -> None:
    body = (
        "```yaml symphony\nrequest: first\n```\n"
        "```yaml symphony\nrequest: second\n```\n"
    )
    desc, cfg = parse_card_config(body)
    assert cfg == {"request": "first"}
    assert "second" in desc


def test_crlf_line_endings() -> None:
    body = "Task.\r\n\r\n```yaml symphony\r\nrequest: r1\r\n```\r\n"
    _desc, cfg = parse_card_config(body)
    assert cfg == {"request": "r1"}


def test_a_plain_yaml_fence_is_not_swallowed() -> None:
    """Only the `symphony` info string marks configuration; an ordinary
    yaml snippet in a card body stays part of the description."""
    body = "Task.\n\n```yaml\nrequest: nope\n```\n"
    desc, cfg = parse_card_config(body)
    assert cfg == {}
    assert "request: nope" in desc
