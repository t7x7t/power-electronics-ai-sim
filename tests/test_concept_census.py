"""Keep the concept census from rotting.

``docs/74_concept_census_v0.md`` claims that a handful of level vocabularies
have exactly these values and exactly these user-visible render points.  A
claim in a document is worth nothing once the code changes underneath it, and
that is precisely how the project accumulated documents that disagreed with the
implementation.

So the values are pinned twice: once against the constants in code, and once
against the census text.  Changing a ladder therefore fails a test until the
census is updated in the same commit — the document cannot silently become a
lie, and the code cannot silently grow a new value that no reader was told
about.

Only **module-level constants** are covered.  Vocabularies that exist as inline
literals (the credibility status set, the qualification finding severities, the
preflight gate statuses) cannot be pinned this way without duplicating them, so
they are deliberately out of scope rather than pretended to be covered.
"""

from __future__ import annotations

from importlib import import_module
from pathlib import Path

import pytest


REPOSITORY = Path(__file__).resolve().parents[1]
CENSUS = REPOSITORY / "docs" / "74_concept_census_v0.md"

#: ``(label, module, attribute, values)`` for every vocabulary the census makes
#: a concrete claim about.  ``values`` is the exact tuple the constant must hold.
VOCABULARIES = (
    ("evidence ladder", "pe_sim.time_model", "RUNTIME_EVIDENCE_LEVELS",
     ("diagnostic_only", "functional", "limited", "comparable")),
    ("check completeness", "pe_sim.checks", "CHECK_LEVELS",
     ("assessed", "partial", "failed")),
    ("compatibility", "pe_sim.compatibility", "COMPATIBILITY_STATUSES",
     ("current", "read_only", "incompatible")),
    ("attestation trust", "pe_sim.attestation", "TRUST_LEVELS",
     ("none", "L1_pending", "L1_anchored")),
    ("plant trust", "pe_sim.plant_registry", "TRUST_LEVELS",
     ("reference", "third-party", "fixture")),
    ("parameter review", "pe_sim.model_claim", "_PARAMETER_REVIEW_STATUSES",
     ("unreviewed", "reviewed", "not_applicable")),
)


def _census_text() -> str:
    return CENSUS.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("label", "module", "attribute", "values"),
    VOCABULARIES,
    ids=[entry[0] for entry in VOCABULARIES],
)
def test_the_constant_still_holds_the_values_the_census_records(
    label: str, module: str, attribute: str, values: tuple[str, ...]
) -> None:
    actual = getattr(import_module(module), attribute)

    assert tuple(actual) == values, (
        f"{label}: {module}.{attribute} changed; update docs/74 §1 and this table "
        "in the same commit, or the census is now describing a vocabulary that "
        "no longer exists"
    )


@pytest.mark.parametrize(
    ("label", "module", "attribute", "values"),
    VOCABULARIES,
    ids=[entry[0] for entry in VOCABULARIES],
)
def test_the_census_still_names_every_value(
    label: str, module: str, attribute: str, values: tuple[str, ...]
) -> None:
    text = _census_text()

    missing = [value for value in values if value not in text]
    assert missing == [], (
        f"{label}: docs/74 no longer names {missing}; either the value was dropped "
        "from the code (then update both) or the census lost a row"
    )


def test_the_census_records_the_machine_only_finding_and_its_correction() -> None:
    """The finding, and the correction that narrowed it, must both stay."""

    text = _census_text()
    assert "只出现在机器信封里" in text, (
        "the distinction that matters is curated-human vs machine-only; 'rendered or not' "
        "was too coarse because every vocabulary reaches some JSON envelope"
    )
    assert "口径修正" in text, (
        "five rows were once called 'zero render points' and that was wrong; a reader who "
        "saw the earlier wording elsewhere must find the correction here"
    )


def test_the_census_is_reachable_from_the_archive_index() -> None:
    """A census nobody can find is a private note, not a record."""

    archive = (REPOSITORY / "docs" / "archive" / "README.md").read_text(encoding="utf-8")
    readme = (REPOSITORY / "README.md").read_text(encoding="utf-8")

    assert "74_concept_census" in archive or "74_concept_census" in readme, (
        "the census needs exactly one entry point; add it to the archive index or README"
    )
