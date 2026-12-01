"""The claim rule in the agent policy must track the code constant.

``docs/03_agent_operating_policy_v0.md`` §5 tells every agent to quote
``claim.conclusion`` verbatim and to carry ``claim.narrowed_by`` next to it.
A rule like that rots in two directions: the document can name a conclusion the
code cannot emit, or the code can grow a fifth conclusion the document never
mentions.  Both are silent until a reader trusts the wrong one.

So §5 is pinned against ``pe_sim.claim.CLAIM_CONCLUSIONS``.  The expectation is
the code constant, never a copy of the document text: adding a rung to the
ladder therefore fails this test until §5 is updated in the same commit, and
adding a word to §5 fails until the ladder gains it.

The section is cut out by its heading rather than by line numbers, so ordinary
paragraph edits do not break the test; only moving the rule out of §5 does.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from pe_sim.claim import CLAIM_CONCLUSIONS


REPOSITORY = Path(__file__).resolve().parents[1]
POLICY = REPOSITORY / "docs" / "03_agent_operating_policy_v0.md"
AGENTS = REPOSITORY / "agent" / "AGENTS.md"

#: §5 starts here; the next level-two heading ends it.
SECTION_START = "## 5. Agent 输出格式"
NEXT_SECTION = "\n## "

#: A backticked token shaped like a ladder word, e.g. ``comparison_eligible``.
#: Commands (``run-summary``), fields (``claim.conclusion``) and paths
#: (``docs/73``) are excluded by shape, not by an exhaustive deny list.
LADDER_SHAPE = re.compile(r"^[a-z][a-z0-9_]*$")
BACKTICKED = re.compile(r"`([^`]+)`")

#: Fenced blocks hold the report template, not the rule.  They must be removed
#: before backticks are paired: a fence is three backticks, so leaving it in
#: flips every later opening and closing pair and the extraction silently reads
#: the gaps between tokens instead of the tokens.
FENCED = re.compile(r"```.*?```", re.DOTALL)

#: Backticked identifiers §5 is allowed to use that are not rungs of the
#: conclusion ladder.  Keeping this list short is the point: any new lowercase
#: identifier in §5 should make a reader ask "is this a conclusion word?".
NON_LADDER_IDENTIFIERS = frozenset({"claim", "claim_reason", "narrowed_by"})

#: ``(pointer as written in §5, file that pointer must resolve to)``.
DOCUMENTED = (
    ("docs/51_claim_conclusion_v1.md", "docs/51_claim_conclusion_v1.md"),
    ("docs/73", "docs/73_acceptance_targets_v1.md"),
)


def _section_5() -> str:
    text = POLICY.read_text(encoding="utf-8")
    start = text.find(SECTION_START)
    assert start != -1, f"docs/03 no longer has the heading {SECTION_START!r}"
    end = text.find(NEXT_SECTION, start + len(SECTION_START))
    assert end != -1, (
        f"{SECTION_START!r} must stay followed by another level-two heading; "
        "otherwise this test cannot tell where §5 ends"
    )
    return text[start:end]


def _ladder_shaped_tokens(section: str) -> set[str]:
    prose = FENCED.sub(" ", section)
    return {
        token for token in BACKTICKED.findall(prose) if LADDER_SHAPE.match(token)
    }


def test_section_5_names_exactly_the_conclusions_the_code_defines() -> None:
    found = _ladder_shaped_tokens(_section_5()) - NON_LADDER_IDENTIFIERS
    expected = set(CLAIM_CONCLUSIONS)

    assert found == expected, (
        "docs/03 §5 and pe_sim.claim.CLAIM_CONCLUSIONS disagree: "
        f"document only={sorted(found - expected)}, "
        f"code only={sorted(expected - found)}. "
        "Update both in the same commit: §5 may not name a conclusion the code "
        "cannot emit, and may not omit one it can"
    )


def test_section_5_names_both_commands_a_conclusion_can_come_from() -> None:
    section = _section_5()

    for command in ("inspect-run", "run-summary"):
        assert f"pe-sim {command}" in section, (
            f"docs/03 §5 no longer names `pe-sim {command}`; the rule says the "
            "conclusion is copied from a command's output, so a reader must be "
            "told which commands produce it"
        )


def test_section_5_does_not_let_a_conclusion_travel_without_its_reasons() -> None:
    section = _section_5()

    assert "narrowed_by" in section, (
        "docs/03 §5 must require `claim.narrowed_by` next to the conclusion; a "
        "conclusion quoted without its reasons is the over-claim the claim "
        "module exists to prevent"
    )


def test_the_agent_entry_points_at_the_claim_rule_and_its_definitions() -> None:
    text = AGENTS.read_text(encoding="utf-8")

    assert "docs/03" in text, (
        "agent/AGENTS.md must point at docs/03 (the output format lives there)"
    )
    assert "51_claim_conclusion_v1" in text, (
        "agent/AGENTS.md must point at docs/51_claim_conclusion_v1.md; the "
        "entry rule is only enforceable if the meaning of each conclusion is "
        "one link away"
    )
    assert "claim.conclusion" in text, (
        "agent/AGENTS.md must name the field a conclusion is copied from; "
        "'quote the claim' without the field name is not a rule a reader can "
        "follow"
    )


@pytest.mark.parametrize(
    ("pointer", "resolved"),
    DOCUMENTED,
    ids=["claim-ladder", "acceptance-spec"],
)
def test_the_documents_section_5_points_at_exist(pointer: str, resolved: str) -> None:
    assert pointer in _section_5(), (
        f"docs/03 §5 no longer points at {pointer}; a rule that cites a document "
        "readers cannot find from the rule itself is a dead end"
    )
    assert (REPOSITORY / resolved).exists(), (
        f"docs/03 §5 points at {pointer}, but {resolved} does not exist"
    )
