"""Fenced ``yaml symphony`` config block parsing for card-style trackers.

Trello has no field for `blocked_by`, `skills`, or `request`, so they ride in
an optional fenced block in the card description. Kept separate from the
adapter because this is pure text handling: no HTTP, no config, instant tests.
"""

from __future__ import annotations

import re
from typing import Any

import yaml

from ..logging import get_logger

log = get_logger()

# Opening fence must carry the `symphony` info string so an ordinary yaml
# snippet in a card body is never swallowed as configuration.
_BLOCK_RE = re.compile(
    r"^[ \t]*```[ \t]*yaml[ \t]+symphony[ \t]*\r?\n"
    r"(?P<body>.*?)"
    r"^[ \t]*```[ \t]*\r?$\r?\n?",
    re.DOTALL | re.MULTILINE,
)


def parse_card_config(desc: str | None) -> tuple[str, dict[str, Any]]:
    """Split a card body into ``(description, config)``.

    Only the first block is consumed. A malformed or non-mapping block is
    left in the description untouched and yields an empty config, so a typo
    degrades to "no metadata" rather than losing the task body.
    """
    if not desc:
        return "", {}
    match = _BLOCK_RE.search(desc)
    if match is None:
        return desc, {}
    try:
        loaded = yaml.safe_load(match.group("body"))
    except yaml.YAMLError as exc:
        log.warning("trello_card_config_unparseable", error=str(exc))
        return desc, {}
    if not isinstance(loaded, dict):
        return desc, {}
    stripped = desc[: match.start()] + desc[match.end() :]
    return stripped.strip(), loaded
