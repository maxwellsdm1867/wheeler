"""Style guards on the act bodies, which double as the prompts the model reads.

The model copies the register of its prompt, so an act full of em dashes or
shouted MUST/NEVER produces Wheeler writing that breaks the project style rule
(CLAUDE.md: never use em dashes) and, on Opus 5.x, overtriggers the rule it
shouts. Code blocks and inline code are exempt: Cypher keywords are uppercase.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ACTS = sorted(Path(".claude/commands/wh").glob("*.md"))
SHOUTED = re.compile(r"(?<![A-Za-z_])(MUST|NEVER|ALWAYS|MANDATORY|CRITICAL|DO NOT)(?![A-Za-z_])")


def _prose_lines(text: str):
    in_code = False
    body = text.split("\n---\n", 1)[1] if text.startswith("---\n") else text
    for n, line in enumerate(body.split("\n"), 1):
        if line.lstrip().startswith("```"):
            in_code = not in_code
            continue
        if not in_code:
            yield n, re.sub(r"`[^`]*`", "", line)


@pytest.mark.parametrize("path", ACTS, ids=lambda p: p.name)
def test_no_em_dashes(path):
    hits = [n for n, line in _prose_lines(path.read_text()) if "—" in line]
    assert hits == [], f"{path.name}: em dash on body lines {hits}"


@pytest.mark.parametrize("path", ACTS, ids=lambda p: p.name)
def test_no_shouted_directives(path):
    hits = [(n, m.group(0)) for n, line in _prose_lines(path.read_text())
            for m in SHOUTED.finditer(line)]
    assert hits == [], f"{path.name}: write the rule and its reason in normal case: {hits}"


def test_node_linked_skills_block_is_identical_everywhere():
    """The block is duplicated per act on purpose (each act stands alone when
    served by get_act), and its wording is eval-tuned. Copies must not drift."""
    blocks = {}
    for path in ACTS:
        if path.name == "CLAUDE.md":
            continue
        text = path.read_text()
        if "## Node-linked skills" in text:
            blocks[path.name] = text.split("## Node-linked skills", 1)[1].split("$ARGUMENTS", 1)[0]
    assert len(blocks) >= 2
    assert len(set(blocks.values())) == 1, f"drifted copies among {sorted(blocks)}"
