"""The controller sign-off is bound to a digest, not to a file name.

A digest that matches a checked-in value proves one thing: nothing changed since
the value was written down.  It is not an approval, and the project already
says so in ``docs/72`` §11.  The remaining risk is that an approval recorded as
``reviewed: true`` gets *inherited*: whoever re-baselines the digest (an ordinary
maintenance action) would silently extend the previous reviewer's sign-off to
code that reviewer never saw.

The record therefore stores two digests in two places — ``review.digest`` is what
the human signed, ``implementation_sha256`` is what the machine baselined — and
these tests pin the separation.  ``review_stale`` exists only for that case, and
it must never read as an approval.

The last group checks the review packet itself: a procedure nobody can find, or
that names fields the code does not read, is not a procedure.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from pe_sim import identity
from pe_sim.cli import main
from pe_sim.identity import (
    CONTROLLER_BASELINE_STATUSES,
    CONTROLLER_COVERED_IDS,
    CONTROLLER_REVIEW_KEYS,
    CONTROLLER_SIGNOFF_FIELDS,
    CONTROLLER_SOLVE_PATH,
    CONTROLLER_STATUS_MEANINGS,
    CONTROLLER_WIRING_ONLY_IDS,
    REVIEW_IDENTITIES_SCHEMA,
    controller_baseline,
    controller_baseline_document,
    controller_digest,
    load_reviewed_identities,
    render_controller_baseline,
)


REPOSITORY = Path(__file__).resolve().parents[1]
PACKET = REPOSITORY / "docs" / "75_controller_signoff_v1.md"

#: ``pi`` and ``pid`` resolve to ``runtime.FakePIController``; their arithmetic is
#: outside the controller digest, so a sign-off may not name them.
BUILTIN_CONTROLLERS = tuple(CONTROLLER_COVERED_IDS) + tuple(CONTROLLER_WIRING_ONLY_IDS)

#: What a reviewer signs.  Every field is filled so the tests can tell "missing"
#: from "wrong".
def _signed(digest: str, **overrides: object) -> dict[str, object]:
    review: dict[str, object] = {
        "reviewed": True,
        "digest": digest,
        "reviewer": "project maintainer",
        "reviewed_at": "2026-12-01",
        "scope": list(CONTROLLER_COVERED_IDS),
        "acceptance_ids": ["controller-registry-v1"],
        "basis": "read the three modules against ADR 0007 and ran the controller suite",
    }
    review.update(overrides)
    return review


def _pin(review: object, baseline: str | None = None) -> dict[str, object]:
    return {
        "schema": REVIEW_IDENTITIES_SCHEMA,
        "backends": {},
        "controller_module": {
            "solve_path": list(CONTROLLER_SOLVE_PATH),
            "implementation_sha256": baseline if baseline is not None else controller_digest(),
            "recorded_at": "2026-11-30",
            "recorded_by": "automated baseline, not a review",
            "review": review,
        },
    }


def _install(monkeypatch: pytest.MonkeyPatch, document: dict[str, object]) -> None:
    monkeypatch.setattr(identity, "load_reviewed_identities", lambda: document)


# ---------------------------------------------------------------------------
# The shipped pin
# ---------------------------------------------------------------------------


def test_the_shipped_pin_uses_the_nested_review_shape():
    record = load_reviewed_identities()["controller_module"]

    assert isinstance(record.get("review"), dict), (
        "the flat reviewed/reviewer/reviewed_at/acceptance_ids keys cannot express "
        "which digest a human signed; migrate them into one 'review' object"
    )
    assert set(record["review"]) == set(CONTROLLER_REVIEW_KEYS)
    assert set(record) & set(CONTROLLER_REVIEW_KEYS) == set(), (
        "a second copy of the review fields at the top level would be read by "
        "nobody and would still look authoritative"
    )


def test_the_shipped_baseline_matches_the_sources():
    status = controller_baseline()

    assert status["implementation_sha256"] == status["baseline_sha256"]
    assert status["status"] in {"baseline_only", "reviewed", "review_stale"}
    assert status["review_shape"] == "nested"


# ---------------------------------------------------------------------------
# Signing a digest
# ---------------------------------------------------------------------------


def test_a_signoff_at_the_current_digest_reads_as_reviewed(monkeypatch):
    digest = controller_digest()
    _install(monkeypatch, _pin(_signed(digest)))

    status = controller_baseline()

    assert status["status"] == "reviewed"
    assert status["reviewed"] is True
    assert status["reviewed_digest"] == digest
    assert status["reviewed_at"] == "2026-12-01"
    assert status["reviewer"] == "project maintainer"
    assert status["review_scope"] == list(CONTROLLER_COVERED_IDS)


def test_a_signoff_may_not_claim_the_controllers_the_digest_excludes(monkeypatch):
    """``pi``/``pid`` compute in ``runtime.FakePIController``, outside the digest.

    Signing them would be a false approval: their arithmetic can change without
    moving the digest that was signed.
    """

    digest = controller_digest()
    _install(
        monkeypatch,
        _pin(_signed(digest, scope=list(BUILTIN_CONTROLLERS))),
    )

    status = controller_baseline()

    assert status["status"] == "review_scope_invalid"
    assert status["reviewed"] is False
    assert status["covered_ids"] == list(CONTROLLER_COVERED_IDS)
    assert status["wiring_only_ids"] == list(CONTROLLER_WIRING_ONLY_IDS)


def test_a_partial_scope_is_not_an_approval(monkeypatch):
    """The digest is module-level, so a subset of ids still moves together."""

    _install(monkeypatch, _pin(_signed(controller_digest(), scope=["type2"])))

    assert controller_baseline()["status"] == "review_scope_invalid"


def test_an_invalid_scope_still_reports_that_a_signature_exists(monkeypatch):
    """``review: none recorded`` would be a false statement about the file.

    The signature is there and names too much; saying nobody signed hides the
    one fact a reader must act on (that somebody signed the wrong thing).
    """

    _install(monkeypatch, _pin(_signed(controller_digest(), scope=["pi", "pid"])))

    document = controller_baseline_document()

    assert document["status"] == "review_scope_invalid"
    assert document["review"]["signed"] is True
    text = render_controller_baseline(document)
    assert "review: signed by project maintainer" in text
    assert "none recorded" not in text


def test_a_signoff_does_not_survive_a_rebaseline(monkeypatch):
    """The whole point of two digests: re-baselining must not carry a signature.

    The reviewer signed the old digest; somebody edited the controller source
    and updated ``implementation_sha256`` (an ordinary maintenance action).
    The signature is still in the file, and it still covers different code.
    """

    digest = controller_digest()
    _install(monkeypatch, _pin(_signed("0" * 64), baseline=digest))

    status = controller_baseline()

    assert status["status"] == "review_stale"
    assert status["reviewed"] is False
    assert status["baseline_sha256"] == digest
    assert status["reviewed_digest"] == "0" * 64


def test_a_signature_without_a_digest_is_stale_not_reviewed(monkeypatch):
    """``reviewed: true`` alone is a claim with no subject; it cannot be checked."""

    _install(monkeypatch, _pin(dict(_signed(controller_digest()), digest=None)))

    status = controller_baseline()

    assert status["status"] == "review_stale"
    assert status["reviewed"] is False


def test_a_flat_legacy_record_keeps_its_meaning(monkeypatch):
    """The flat shape could only ever have been signed at its own baseline."""

    digest = controller_digest()
    _install(
        monkeypatch,
        {
            "schema": REVIEW_IDENTITIES_SCHEMA,
            "backends": {},
            "controller_module": {
                "implementation_sha256": digest,
                "reviewed": True,
                "reviewer": "project maintainer",
                "reviewed_at": "2026-12-01",
                "acceptance_ids": ["controller-registry-v1"],
            },
        },
    )

    status = controller_baseline()

    assert status["status"] == "reviewed"
    assert status["review_shape"] == "flat"
    assert status["reviewed_digest"] == digest


def test_only_the_reviewed_status_reports_reviewed_true(monkeypatch):
    """No other status may be read as an approval by a careless caller."""
    # The parametrised case below does the work; this test exists so the
    # invariant has a name a reader can find from the status table.
    _install(monkeypatch, _pin({"reviewed": False, "digest": None}))
    assert controller_baseline()["reviewed"] is False


@pytest.mark.parametrize(
    ("status", "document"),
    [
        ("not_pinned", {"schema": REVIEW_IDENTITIES_SCHEMA, "backends": {}}),
        (
            "drift",
            {
                "schema": REVIEW_IDENTITIES_SCHEMA,
                "backends": {},
                "controller_module": {"implementation_sha256": "0" * 64},
            },
        ),
        ("baseline_only", _pin({"reviewed": False, "digest": None})),
        ("review_stale", _pin(_signed("0" * 64))),
        ("review_scope_invalid", _pin(_signed(controller_digest(), scope=["pi"]))),
    ],
    ids=["not_pinned", "drift", "baseline_only", "review_stale", "review_scope_invalid"],
)
def test_no_status_other_than_reviewed_reports_reviewed_true(
    monkeypatch, status: str, document: dict[str, object]
):
    _install(monkeypatch, document)

    result = controller_baseline()

    assert result["status"] == status
    assert result["reviewed"] is False


def test_reviewed_and_review_stale_are_distinct_vocabulary_values():
    assert {"reviewed", "review_stale"} <= set(CONTROLLER_BASELINE_STATUSES)
    assert len(set(CONTROLLER_BASELINE_STATUSES)) == len(CONTROLLER_BASELINE_STATUSES)


def test_every_status_has_one_sentence():
    """Two surfaces describe these states; they must not describe them differently."""

    missing = [status for status in CONTROLLER_BASELINE_STATUSES
               if status not in CONTROLLER_STATUS_MEANINGS]
    assert missing == []


# ---------------------------------------------------------------------------
# The read-only report
# ---------------------------------------------------------------------------


def test_the_report_names_what_a_signoff_still_needs(monkeypatch):
    # Drive an explicitly unsigned pin: this is about the report of an unsigned
    # record, not about whether the shipped pin happens to be signed.
    _install(monkeypatch, _pin({"reviewed": False, "digest": None}))

    document = controller_baseline_document()

    assert document["schema"] == "pe-sim.controller-baseline.v1"
    assert document["is_evidence"] is False
    assert document["review"]["signed"] is False
    assert document["missing_for_signoff"] == list(CONTROLLER_SIGNOFF_FIELDS)


def test_a_full_signoff_leaves_nothing_missing(monkeypatch):
    _install(monkeypatch, _pin(_signed(controller_digest())))

    document = controller_baseline_document()

    assert document["status"] == "reviewed"
    assert document["missing_for_signoff"] == []
    assert document["review"]["digest"] == controller_digest()


def test_the_cli_prints_the_shipped_state(capsys):
    assert main(["controller-baseline"]) == 0
    text = capsys.readouterr().out

    digest = controller_digest()
    assert digest in text
    assert f"baseline: {digest}" in text
    # Whichever state the pin is in, the report must name the digest and say
    # whether a signature exists.  It must never print a digest it did not just
    # compute from this checkout.
    assert "status: " in text
    assert "review: " in text


def test_the_cli_envelope_carries_the_digest_and_no_verdict(capsys):
    assert main(["controller-baseline", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)

    assert document["schema"] == "pe-sim.controller-baseline.v1"
    assert document["digest"] == controller_digest()
    assert document["is_evidence"] is False
    # A report about a checkout never claims a run was produced by it.
    assert "run_id" not in document


def test_the_text_report_matches_the_status_meanings(monkeypatch):
    _install(monkeypatch, _pin(_signed("0" * 64)))

    text = render_controller_baseline(controller_baseline_document())

    assert CONTROLLER_STATUS_MEANINGS["review_stale"] in text


# ---------------------------------------------------------------------------
# run-summary reports both digests
# ---------------------------------------------------------------------------


def test_run_summary_reports_a_stale_signoff_with_both_digests(monkeypatch):
    import pe_sim.run_summary as run_summary_module

    signed = "0" * 64
    current = controller_digest()
    monkeypatch.setattr(
        run_summary_module,
        "controller_baseline",
        lambda: {
            "implementation_sha256": current,
            "baseline_sha256": current,
            "status": "review_stale",
            "reviewed": False,
            "reviewed_digest": signed,
            "reviewed_at": "2026-12-01",
            "reviewer": "project maintainer",
            "review_scope": list(BUILTIN_CONTROLLERS),
            "acceptance_ids": ["controller-registry-v1"],
            "review_basis": "read the three modules",
            "review_shape": "nested",
            "recorded_at": "2026-11-30",
            "recorded_by": "automated baseline, not a review",
            "solve_path": list(CONTROLLER_SOLVE_PATH),
        },
    )

    # ``_controller_section`` is the pure mapping from a baseline to the
    # manifest-facing section; ``build_run_summary`` is covered elsewhere.
    section = run_summary_module._controller_section(
        {"controller": {"id": "pi", "hash": "a" * 64}}
    )

    assert section["status"] == "review_stale"
    assert section["pinned"] is True
    assert section["reviewed"] is False
    assert signed in section["reason"]
    assert current in section["reason"]
    assert section["code"]["reviewed_digest"] == signed
    assert section["code"]["reviewed_at"] == "2026-12-01"


# ---------------------------------------------------------------------------
# The coverage boundary is checked against the registry, not asserted in prose
# ---------------------------------------------------------------------------


def _registration_class(name: str) -> type:
    """Find the class a registration names, without trusting ``__module__``.

    ``docs/38`` §2.1 is explicit that ``__module__`` is writable and cannot
    place code; this helper therefore searches a declared list of modules and
    the caller reads the real defining file with ``inspect.getsourcefile``.
    """

    from importlib import import_module

    for module_name in ("pe_sim.controllers", "pe_sim.controller_registry", "pe_sim.runtime"):
        candidate = getattr(import_module(module_name), name, None)
        if isinstance(candidate, type):
            return candidate
    raise AssertionError(f"no module in the search list defines {name}")


def _defined_file(controller_id: str) -> str:
    from pe_sim.builtin_controllers import builtin_controller_registrations

    registrations = {entry.controller_id: entry for entry in builtin_controller_registrations()}
    source = inspect.getsourcefile(_registration_class(registrations[controller_id].class_name))
    package_root = Path(identity.__file__).resolve().parent
    return Path(source).resolve().relative_to(package_root).as_posix()


def test_the_registry_ships_exactly_the_controllers_the_scope_covers():
    from pe_sim.builtin_controllers import builtin_controller_registrations

    registered = {entry.controller_id for entry in builtin_controller_registrations()}

    assert registered == set(BUILTIN_CONTROLLERS), (
        "a builtin controller was added or removed; decide which side of the "
        "digest its code lives on and update CONTROLLER_COVERED_IDS / "
        "CONTROLLER_WIRING_ONLY_IDS in the same commit"
    )


@pytest.mark.parametrize("controller_id", CONTROLLER_COVERED_IDS)
def test_covered_controllers_are_defined_inside_the_solve_path(controller_id: str):
    assert _defined_file(controller_id) in CONTROLLER_SOLVE_PATH


@pytest.mark.parametrize("controller_id", CONTROLLER_WIRING_ONLY_IDS)
def test_registration_only_controllers_are_defined_outside_the_solve_path(controller_id: str):
    """``pi``/``pid`` compute in the frozen run loop, so they cannot be signed."""

    assert _defined_file(controller_id) not in CONTROLLER_SOLVE_PATH


# ---------------------------------------------------------------------------
# The packet: a procedure nobody can find is not a procedure
# ---------------------------------------------------------------------------


def test_the_summary_panel_names_every_controller_status():
    """The panel is the only human surface for this vocabulary.

    An unknown status still renders (``未复核（status）``), but the distinction a
    reader needs — "signed, but not this code" — is lost.  Keep the two maps
    equal to the vocabulary.
    """

    panel = (REPOSITORY / "examples" / "visualization_consumer" / "demo.js").read_text(
        encoding="utf-8"
    )
    start = panel.index("const CONTROLLER_STATUS_TEXT = {")
    block = panel[start : panel.index("};", start)]

    # ``reviewed`` never reaches the panel: it is the one status the panel skips.
    missing = [
        status
        for status in CONTROLLER_BASELINE_STATUSES
        if status != "reviewed" and f"{status}:" not in block
    ]
    assert missing == []


def test_the_review_packet_exists_and_names_the_two_digests():
    text = PACKET.read_text(encoding="utf-8")

    assert "review.digest" in text
    assert "implementation_sha256" in text
    for status in CONTROLLER_BASELINE_STATUSES:
        assert status in text, f"the packet no longer explains {status}"
    for module in CONTROLLER_SOLVE_PATH:
        assert module in text, f"the packet no longer names {module}"
    for controller_id in CONTROLLER_WIRING_ONLY_IDS:
        assert f"`{controller_id}`" in text, (
            "the packet must say which controllers the sign-off cannot cover"
        )


def test_the_packet_is_reachable_from_the_gap_record():
    gap = (REPOSITORY / "docs" / "72_backend_gap_requirements_v1.md").read_text(
        encoding="utf-8"
    )

    assert "75_controller_signoff_v1.md" in gap, (
        "docs/72 §11 is where a reader learns the sign-off is still open; it must "
        "point at the procedure that closes it"
    )


# ---------------------------------------------------------------------------
# Formal comparison reads the controller pin (docs/75 section 10)
# ---------------------------------------------------------------------------


def _formal_evidence_call(controller_manifests: dict[str, object] | None = None):
    """Call the formal preflight with otherwise complete evidence.

    Everything except the controller sources is held constant, so a failure can
    only come from the controller pin.  The shapes are the ones
    ``Runner`` builds: a spec with a seed and real contract hashes, a clean
    worktree record, a 40-character commit, and known environment provenance.
    """

    from types import SimpleNamespace

    from pe_sim.contracts import ExperimentSpec, Timebase
    from pe_sim.default_contracts import default_contract_refs
    from pe_sim.runtime import _require_formal_evidence

    spec = ExperimentSpec(
        "controller-gate",
        "formal",
        "fake",
        "pi",
        Timebase(duration_s=0.001),
        seed=0,
        output_dir="runs",
        contracts=default_contract_refs(),
    )
    worktree = SimpleNamespace(status="clean")
    git = SimpleNamespace(source_commit="a" * 40, working_tree_status="clean")
    plant = {"hash": "c" * 64, "identity": {"kind": "plant"}}
    controller = controller_manifests or {
        "hash": "b" * 64,
        "identity": {"kind": "controller"},
    }
    environment = {"status": "known", "backends": []}
    return lambda: _require_formal_evidence(
        spec, worktree, git, plant, controller, environment
    )


def test_a_formal_comparison_requires_a_signed_off_controller_source():
    call = _formal_evidence_call()

    # The shipped pin is signed, so this proves the gate is a gate and not a
    # constant refusal.
    call()


@pytest.mark.parametrize(
    ("document", "status"),
    [
        (_pin(_signed(controller_digest()), baseline="0" * 64), "drift"),
        (_pin(_signed("0" * 64)), "review_stale"),
        (_pin({"reviewed": False, "digest": None}), "baseline_only"),
        (_pin(_signed(controller_digest(), scope=["type2"])), "review_scope_invalid"),
        ({"schema": REVIEW_IDENTITIES_SCHEMA, "backends": {}}, "not_pinned"),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_an_unsigned_controller_source_refuses_a_formal_comparison(
    monkeypatch, document, status
):
    _install(monkeypatch, document)

    with pytest.raises(ValueError) as excinfo:
        _formal_evidence_call()()

    message = str(excinfo.value)
    assert message.startswith("formal comparison requires signed-off controller")
    assert f"'{status}'" in message, (
        "the message must name the recorded status; a reader has to know whether "
        "the code drifted, the sign-off went stale, or nobody ever signed"
    )
    assert CONTROLLER_STATUS_MEANINGS[status] in message, (
        "the message must reuse the one sentence that describes this status, "
        "otherwise two surfaces describe the same state differently"
    )
    assert "pe-sim controller-baseline" in message


def test_the_drift_message_names_both_digests(monkeypatch):
    _install(monkeypatch, _pin(_signed(controller_digest()), baseline="0" * 64))

    with pytest.raises(ValueError) as excinfo:
        _formal_evidence_call()()

    message = str(excinfo.value)
    assert controller_digest() in message
    assert "0" * 64 in message
    assert "covers the baseline rather than this code" in message


def test_the_controller_gate_refuses_before_a_run_directory_exists(
    monkeypatch, tmp_path
):
    import subprocess

    from pe_sim.contracts import ExperimentSpec, Timebase
    from pe_sim.default_contracts import default_contract_refs
    from pe_sim.runtime import FakePIController, FakePlant, Runner

    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-C", str(tmp_path), *args],
            check=True,
            capture_output=True,
            text=True,
        )

    git("init", "-q")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    (tmp_path / "baseline.txt").write_text("baseline", encoding="utf-8")
    git("add", "baseline.txt")
    git("commit", "-qm", "baseline")
    monkeypatch.chdir(tmp_path)
    _install(monkeypatch, _pin(_signed("0" * 64)))

    spec = ExperimentSpec(
        "controller-gate",
        "formal",
        "fake",
        "pi",
        Timebase(duration_s=0.002, control_period_s=0.001),
        seed=0,
        contracts=default_contract_refs(),
        output_dir="runs",
    )
    with pytest.raises(ValueError, match="signed-off controller"):
        Runner().run(spec, FakePlant(), FakePIController(), mode="formal_comparison")

    # The gate sits before ArtifactWriter, which is what creates the run root.
    assert not (tmp_path / "runs").exists()


def test_the_controller_gate_does_not_leak_into_exploratory_runs(
    monkeypatch, tmp_path
):
    from pe_sim.contracts import ExperimentSpec, Timebase
    from pe_sim.runtime import FakePIController, FakePlant, Runner

    _install(monkeypatch, _pin(_signed("0" * 64)))

    spec = ExperimentSpec(
        "controller-gate",
        "exploratory",
        "fake",
        "pi",
        Timebase(duration_s=0.002, control_period_s=0.001),
        output_dir=str(tmp_path),
    )
    result = Runner().run(spec, FakePlant(), FakePIController())

    manifest = json.loads((result.run_dir / "manifest.json").read_text())
    assert result.status == "QUALIFIED"
    assert manifest["run_mode"] == "exploratory"
