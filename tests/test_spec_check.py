"""Checks for the independent acceptance target (``pe-sim.acceptance-spec.v1``).

The module under test turns "was this simulation good enough?" into a machine
verdict, so these tests are about the three-state discipline rather than about
arithmetic: ``fail`` beats ``unknown`` beats ``pass``; ``unknown`` is never
upgraded because a neighbouring target passed; a misspelled metric, a missing
provider, a non-finite reading and a mismatched unit all stay ``unknown`` with
a reason; and the package is byte-identical afterwards.

A spec belongs to an experiment, so a package of another experiment (or one
that records no experiment at all) yields ``unknown`` for every row and no
``pass`` anywhere.  The spec itself has closed key sets: an unknown key, an
empty target list, or a ``within`` comparator without a tolerance is an input
error, not a verdict.

``tests/test_run_summary.py`` builds the same self-consistent package; the
helper here adds ``metrics.json`` and ``config.snapshot.json`` because those
are the two documents the current providers read.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from pe_sim.artifacts import artifact_index, manifest_digest, package_digest
from pe_sim.cli import main
from pe_sim.error_codes import REJECTION_SCHEMA
from pe_sim.inspection import inspect_run
from pe_sim.run_summary import build_run_summary
from pe_sim.spec_check import (
    ACCEPTANCE_CHECK_SCHEMA,
    ACCEPTANCE_SPEC_SCHEMA,
    AcceptanceSpec,
    AcceptanceSpecError,
    assess_analysis_match,
    assess_sampling,
    check_acceptance,
    load_acceptance_spec,
    parse_acceptance_document,
    render_acceptance_check,
)


# ---------------------------------------------------------------------------
# A small but self-consistent package
# ---------------------------------------------------------------------------


def _manifest(
    run_id,
    *,
    experiment_id="demo_buck",
    evidence_level="functional",
    qualification_level="partial",
    omit_experiment_id=False,
    findings=None,
):
    document = {
        "run_id": run_id,
        "status": "QUALIFIED",
        "run_mode": "exploratory",
        "created_at": "2026-10-30T06:09:22Z",
        "source_commit": "a" * 40,
        "working_tree_status": "dirty",
        "qualification": {
            "level": qualification_level,
            "passed": True,
            "limitations": [],
            "checks": {
                "level": qualification_level,
                "passed": True,
                "limitations": [],
                "findings": [] if findings is None else findings,
            },
        },
        "safety": {"passed": True},
        "recovery": {"requested": False, "resumed": False, "source": None},
    }
    if evidence_level is not None:
        document["evidence_level"] = evidence_level
    if omit_experiment_id:
        document.pop("experiment_id", None)
    else:
        document["experiment_id"] = experiment_id
    return document


def _write_package(
    root: Path,
    *,
    run_id="run-a",
    sample_count=None,
    duration_s=0.002,
    metrics_marker=None,
    write_config=True,
    write_metrics=True,
    samples=None,
    plant_config=None,
    control_period_s=None,
    findings=None,
    **manifest_overrides,
) -> Path:
    """Write a package whose recorded digests are self-consistent.

    ``samples`` replaces the default two-row trace; ``plant_config`` and
    ``control_period_s`` add the two recorded facts the sampling assessment
    reads, and ``findings`` fills the qualification checks block.
    """

    rows = (
        [{"time_s": 0.0, "vout": 0.0}, {"time_s": 1e-5, "vout": 0.01}]
        if samples is None
        else samples
    )
    run_dir = root / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "samples.json").write_text(json.dumps(rows), encoding="utf-8")
    (run_dir / ".run-state.json").write_text(
        json.dumps({"run_id": run_id, "status": "PUBLISHED"}), encoding="utf-8"
    )
    if write_metrics:
        metrics = (
            {"sample_count": len(rows) if sample_count is None else sample_count}
            if metrics_marker is None
            else metrics_marker
        )
        (run_dir / "metrics.json").write_text(
            json.dumps(metrics), encoding="utf-8"
        )
    if write_config:
        config = {
            "run_id": run_id,
            "experiment_id": manifest_overrides.get("experiment_id", "demo_buck"),
            "timebase": {"duration_s": duration_s, "unit": "s"},
        }
        if control_period_s is not None:
            config["timebase"]["control_period_s"] = control_period_s
        if plant_config is not None:
            config["plant_config"] = plant_config
        (run_dir / "config.snapshot.json").write_text(
            json.dumps(config), encoding="utf-8"
        )
    manifest = _manifest(run_id, findings=findings, **manifest_overrides)
    manifest["artifacts"] = artifact_index(run_dir)
    manifest["manifest_sha256"] = manifest_digest(manifest)
    manifest["package_sha256"] = package_digest(run_dir, manifest)
    manifest["hashes"] = {
        "manifest_sha256": manifest["manifest_sha256"],
        "package_sha256": manifest["package_sha256"],
    }
    (run_dir / "manifest.json").write_text(
        json.dumps(manifest, sort_keys=True), encoding="utf-8"
    )
    return run_dir


def _package(tmp_path: Path, **overrides) -> Path:
    root = tmp_path / "runs"
    root.mkdir()
    return _write_package(root, **overrides)


def _spec_document(**overrides):
    document = {
        "schema": ACCEPTANCE_SPEC_SCHEMA,
        "schema_version": 1,
        "experiment_id": "demo_buck",
        "targets": [
            {
                "id": "enough_samples",
                "metric": "sample_count",
                "comparator": ">=",
                "value": 2,
                "unit": "1",
            }
        ],
    }
    document.update(overrides)
    return document


def _write_spec(path: Path, document) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _row(document, target_id):
    return next(row for row in document["targets"] if row["id"] == target_id)


# ---------------------------------------------------------------------------
# The three reachable verdicts
# ---------------------------------------------------------------------------


def test_all_pass_is_reachable(tmp_path):
    run = _package(tmp_path)
    document = _spec_document(
        analysis={"kind": "C1"},
        requirements={
            "evidence_level": "functional",
            "qualification_level": "partial",
            "claim_conclusion": "no_claim",
        },
        targets=[
            {
                "id": "enough_samples",
                "metric": "sample_count",
                "comparator": ">=",
                "value": 2,
                "unit": "1",
            },
            {
                "id": "short_enough",
                "metric": "duration_s",
                "comparator": "<=",
                "value": 0.01,
                "unit": "s",
            },
        ],
    )

    check = check_acceptance(document, run)

    assert check["schema"] == ACCEPTANCE_CHECK_SCHEMA
    assert check["is_evidence"] is False
    assert check["verdict"] == "pass"
    assert check["counts"] == {"pass": 5, "fail": 0, "unknown": 0}
    assert check["unknown_metrics"] == []
    assert check["analysis"] == {"declared": True, "kind": "C1"}
    assert check["spec"]["schema"] == ACCEPTANCE_SPEC_SCHEMA
    assert check["spec"]["digest"]
    assert all(row["reason"] is None for row in check["requirements"])


def test_a_failing_target_makes_the_whole_check_fail(tmp_path):
    run = _package(tmp_path)
    document = _spec_document(
        targets=[
            {
                "id": "enough_samples",
                "metric": "sample_count",
                "comparator": ">=",
                "value": 100,
                "unit": "1",
            }
        ]
    )

    check = check_acceptance(document, run)

    assert check["verdict"] == "fail"
    assert _row(check, "enough_samples") == {
        "id": "enough_samples",
        "metric": "sample_count",
        "comparator": ">=",
        "value": 100,
        "unit": "1",
        "observed": 2,
        "observed_unit": "1",
        "verdict": "fail",
        "reason": "outside_target",
    }


def test_an_unknown_target_makes_the_whole_check_unknown(tmp_path):
    run = _package(tmp_path)
    document = _spec_document(
        targets=[
            {
                "id": "gain_margin",
                "metric": "gain_margin_db",
                "comparator": ">=",
                "value": 6.0,
                "unit": "dB",
            }
        ]
    )

    check = check_acceptance(document, run)

    assert check["verdict"] == "unknown"
    assert _row(check, "gain_margin")["reason"] == "no_provider"
    assert _row(check, "gain_margin")["observed"] is None
    assert _row(check, "gain_margin")["observed_unit"] is None


# ---------------------------------------------------------------------------
# Precedence: fail > unknown > pass, and unknown is never a pass
# ---------------------------------------------------------------------------


def test_fail_dominates_unknown(tmp_path):
    run = _package(tmp_path)
    document = _spec_document(
        targets=[
            {
                "id": "failing",
                "metric": "sample_count",
                "comparator": ">=",
                "value": 100,
                "unit": "1",
            },
            {
                "id": "unmeasurable",
                "metric": "gain_margin_db",
                "comparator": ">=",
                "value": 6.0,
                "unit": "dB",
            },
        ]
    )

    check = check_acceptance(document, run)

    assert check["verdict"] == "fail"
    assert check["counts"] == {"pass": 0, "fail": 1, "unknown": 1}


def test_a_pass_never_rescues_an_unknown(tmp_path):
    run = _package(tmp_path)
    document = _spec_document(
        targets=[
            {
                "id": "passing",
                "metric": "sample_count",
                "comparator": ">=",
                "value": 1,
                "unit": "1",
            },
            {
                "id": "unmeasurable",
                "metric": "ripple_pp",
                "comparator": "<=",
                "value": 0.01,
                "unit": "V",
            },
        ]
    )

    check = check_acceptance(document, run)

    assert _row(check, "passing")["verdict"] == "pass"
    assert check["verdict"] == "unknown"
    assert check["counts"] == {"pass": 1, "fail": 0, "unknown": 1}


# ---------------------------------------------------------------------------
# Unknown reasons that are specific, never zero
# ---------------------------------------------------------------------------


def test_a_unit_mismatch_is_unknown_even_when_the_number_matches(tmp_path):
    run = _package(tmp_path)
    document = _spec_document(
        targets=[
            {
                "id": "enough_samples",
                "metric": "sample_count",
                "comparator": ">=",
                "value": 2,
                "unit": "s",
            }
        ]
    )

    check = check_acceptance(document, run)
    row = _row(check, "enough_samples")

    assert check["verdict"] == "unknown"
    assert row["reason"] == "unit_mismatch"
    # The reading is preserved, but it was not compared.
    assert row["observed"] == 2
    assert row["observed_unit"] == "1"
    assert check["unknown_metrics"] == []


def test_a_missing_observation_is_not_recorded_never_zero(tmp_path):
    run = _package(tmp_path, write_metrics=False)

    check = check_acceptance(_spec_document(), run)
    row = _row(check, "enough_samples")

    assert check["verdict"] == "unknown"
    assert row["reason"] == "not_recorded"
    assert row["observed"] is None


def test_a_non_finite_observation_is_unknown(tmp_path):
    run = _package(tmp_path, metrics_marker={"sample_count": float("nan")})

    check = check_acceptance(_spec_document(), run)
    row = _row(check, "enough_samples")

    assert check["verdict"] == "unknown"
    assert row["reason"] == "non_finite_observation"
    assert row["observed"] is None


def test_metrics_without_a_provider_are_listed_sorted_and_unique(tmp_path):
    run = _package(tmp_path)
    document = _spec_document(
        targets=[
            {
                "id": "efficiency",
                "metric": "efficiency",
                "comparator": ">=",
                "value": 0.9,
                "unit": "1",
            },
            {
                "id": "margin",
                "metric": "phase_margin_deg",
                "comparator": ">=",
                "value": 45.0,
                "unit": "deg",
            },
            {
                "id": "margin_again",
                "metric": "phase_margin_deg",
                "comparator": ">",
                "value": 30.0,
                "unit": "deg",
            },
        ]
    )

    check = check_acceptance(document, run)

    assert check["verdict"] == "unknown"
    assert check["unknown_metrics"] == ["efficiency", "phase_margin_deg"]
    assert {row["reason"] for row in check["targets"]} == {"no_provider"}


def test_a_misspelled_metric_is_visible_as_unknown_metric(tmp_path):
    run = _package(tmp_path)
    document = _spec_document(
        targets=[
            {
                "id": "typo",
                "metric": "over_shoot_pct",
                "comparator": "<=",
                "value": 5.0,
                "unit": "%",
            }
        ]
    )

    check = check_acceptance(document, run)

    assert check["verdict"] == "unknown"
    assert _row(check, "typo")["reason"] == "unknown_metric"
    assert check["unknown_metrics"] == ["over_shoot_pct"]


def test_a_duration_is_read_from_the_configuration_snapshot(tmp_path):
    run = _package(tmp_path, duration_s=0.002)
    document = _spec_document(
        targets=[
            {
                "id": "duration",
                "metric": "duration_s",
                "comparator": "within",
                "value": 0.002,
                "unit": "s",
                "tolerance": 1e-6,
            }
        ]
    )

    check = check_acceptance(document, run)

    assert check["verdict"] == "pass"
    assert _row(check, "duration")["observed"] == 0.002


def test_a_within_comparison_fails_outside_the_tolerance(tmp_path):
    run = _package(tmp_path, duration_s=0.003)
    document = _spec_document(
        targets=[
            {
                "id": "duration",
                "metric": "duration_s",
                "comparator": "within",
                "value": 0.002,
                "unit": "s",
                "tolerance": 1e-6,
            }
        ]
    )

    check = check_acceptance(document, run)

    assert check["verdict"] == "fail"
    assert _row(check, "duration")["reason"] == "outside_target"


# ---------------------------------------------------------------------------
# Requirements use their own ladders
# ---------------------------------------------------------------------------


def test_requirements_use_each_ladder_in_the_right_direction(tmp_path):
    run = _package(tmp_path)
    document = _spec_document(
        requirements={
            "evidence_level": "limited",
            "qualification_level": "assessed",
            "claim_conclusion": "no_claim",
        }
    )

    check = check_acceptance(document, run)
    rows = {row["key"]: row for row in check["requirements"]}

    # ``functional`` is below the required ``limited``.
    assert rows["evidence_level"]["verdict"] == "fail"
    # ``CHECK_LEVELS`` is ordered best-first; ``partial`` is below ``assessed``.
    assert rows["qualification_level"]["verdict"] == "fail"
    # ``no_claim`` is the weakest conclusion, so it is met.
    assert rows["claim_conclusion"]["verdict"] == "pass"
    assert check["verdict"] == "fail"


def test_a_missing_evidence_level_is_not_recorded(tmp_path):
    run = _package(tmp_path, evidence_level=None)
    document = _spec_document(requirements={"evidence_level": "functional"})

    check = check_acceptance(document, run)

    assert check["verdict"] == "unknown"
    assert check["requirements"][0]["reason"] == "not_recorded"
    assert check["requirements"][0]["observed"] is None


def test_an_unrecognized_level_is_unknown_not_a_pass_or_fail(tmp_path):
    run = _package(tmp_path, evidence_level="mystery")
    document = _spec_document(requirements={"evidence_level": "functional"})

    check = check_acceptance(document, run)

    assert check["verdict"] == "unknown"
    assert check["requirements"][0]["reason"] == "unrecognized_level"
    assert check["requirements"][0]["observed"] == "mystery"


# ---------------------------------------------------------------------------
# A spec belongs to one experiment
# ---------------------------------------------------------------------------


def test_an_experiment_id_mismatch_yields_unknown_and_no_pass(tmp_path):
    run = _package(tmp_path, experiment_id="other_experiment")
    document = _spec_document(
        requirements={"evidence_level": "diagnostic_only"},
        targets=[
            {
                "id": "enough_samples",
                "metric": "sample_count",
                "comparator": ">=",
                "value": 1,
                "unit": "1",
            },
            {
                "id": "efficiency",
                "metric": "efficiency",
                "comparator": ">=",
                "value": 0.9,
                "unit": "1",
            },
        ],
    )

    check = check_acceptance(document, run)

    assert check["verdict"] == "unknown"
    assert check["reason"] == "spec_experiment_id_mismatch"
    assert check["counts"] == {"pass": 0, "fail": 0, "unknown": 3}
    assert all(row["verdict"] == "unknown" for row in check["requirements"])
    assert all(row["verdict"] == "unknown" for row in check["targets"])
    assert all(
        row["reason"] == "spec_experiment_id_mismatch"
        for row in [*check["requirements"], *check["targets"]]
    )
    # No provider was consulted, so no measurement was dressed as a verdict,
    # but the metric vocabulary is still reported statically.
    assert all(row["observed"] is None for row in check["targets"])
    assert check["unknown_metrics"] == ["efficiency"]


def test_a_run_without_an_experiment_id_is_a_mismatch(tmp_path):
    run = _package(tmp_path, omit_experiment_id=True)

    check = check_acceptance(_spec_document(), run)

    assert check["verdict"] == "unknown"
    assert check["experiment_id"] is None
    assert check["reason"] == "spec_experiment_id_mismatch"
    assert check["counts"]["pass"] == 0


# ---------------------------------------------------------------------------
# Closed key sets and required fields
# ---------------------------------------------------------------------------


def test_empty_requirements_and_targets_are_rejected():
    document = _spec_document(targets=[])

    with pytest.raises(AcceptanceSpecError) as raised:
        parse_acceptance_document(document)

    assert raised.value.reason == "empty_acceptance"


def test_an_unknown_top_level_key_is_rejected():
    document = _spec_document(comment="looks harmless")

    with pytest.raises(AcceptanceSpecError) as raised:
        parse_acceptance_document(document)

    assert raised.value.reason == "schema_violation"
    assert "comment" in str(raised.value)


def test_an_unknown_nested_key_is_rejected():
    document = _spec_document(requirements={"evidence_level": "limited", "note": "x"})

    with pytest.raises(AcceptanceSpecError) as raised:
        parse_acceptance_document(document)

    assert raised.value.reason == "schema_violation"
    assert "note" in str(raised.value)


def test_within_without_a_tolerance_is_rejected():
    document = _spec_document(
        targets=[
            {
                "id": "duration",
                "metric": "duration_s",
                "comparator": "within",
                "value": 0.002,
                "unit": "s",
            }
        ]
    )

    with pytest.raises(AcceptanceSpecError) as raised:
        parse_acceptance_document(document)

    assert raised.value.reason == "schema_violation"
    assert "tolerance" in str(raised.value)


def test_a_tolerance_on_another_comparator_is_rejected():
    document = _spec_document(
        targets=[
            {
                "id": "enough_samples",
                "metric": "sample_count",
                "comparator": ">=",
                "value": 2,
                "unit": "1",
                "tolerance": 0.1,
            }
        ]
    )

    with pytest.raises(AcceptanceSpecError) as raised:
        parse_acceptance_document(document)

    assert raised.value.reason == "schema_violation"


def test_a_duplicate_target_id_is_rejected():
    target = {
        "id": "same",
        "metric": "sample_count",
        "comparator": ">=",
        "value": 1,
        "unit": "1",
    }
    document = _spec_document(targets=[target, dict(target)])

    with pytest.raises(AcceptanceSpecError) as raised:
        parse_acceptance_document(document)

    assert raised.value.reason == "schema_violation"
    assert "not unique" in str(raised.value)


def test_a_bad_comparator_is_rejected():
    document = _spec_document(
        targets=[
            {
                "id": "enough_samples",
                "metric": "sample_count",
                "comparator": "==",
                "value": 2,
                "unit": "1",
            }
        ]
    )

    with pytest.raises(AcceptanceSpecError) as raised:
        parse_acceptance_document(document)

    assert raised.value.reason == "schema_violation"


def test_a_missing_schema_tag_is_rejected():
    document = _spec_document()
    document.pop("schema")

    with pytest.raises(AcceptanceSpecError) as raised:
        parse_acceptance_document(document)

    assert raised.value.reason == "invalid_document"


# ---------------------------------------------------------------------------
# Encoding: a PowerShell BOM is valid input
# ---------------------------------------------------------------------------


def test_a_bom_encoded_spec_is_read(tmp_path):
    run = _package(tmp_path)
    path = tmp_path / "acceptance.json"
    text = json.dumps(_spec_document())
    path.write_text(text, encoding="utf-8-sig")
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")

    spec = load_acceptance_spec(path)
    check = check_acceptance(spec, run)

    assert spec.experiment_id == "demo_buck"
    assert check["verdict"] == "pass"
    assert check["spec"]["path"] == str(path.resolve())


# ---------------------------------------------------------------------------
# The command line and its exit codes
# ---------------------------------------------------------------------------


def _spec_file(tmp_path: Path, document) -> Path:
    return _write_spec(tmp_path / "acceptance.json", document)


def test_cli_exits_zero_on_pass(tmp_path, capsys):
    run = _package(tmp_path)
    spec = _spec_file(tmp_path, _spec_document())

    code = main(["check-acceptance", str(spec), "--run", str(run)])
    text = capsys.readouterr().out

    assert code == 0
    first = text.splitlines()[0]
    assert first == "pass | pass=1 fail=0 unknown=0 | run-a"


def test_cli_exits_one_on_fail(tmp_path, capsys):
    run = _package(tmp_path)
    spec = _spec_file(
        tmp_path,
        _spec_document(
            targets=[
                {
                    "id": "enough_samples",
                    "metric": "sample_count",
                    "comparator": ">=",
                    "value": 100,
                    "unit": "1",
                }
            ]
        ),
    )

    code = main(["check-acceptance", str(spec), "--run", str(run), "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 1
    assert payload["verdict"] == "fail"
    assert payload["counts"] == {"pass": 0, "fail": 1, "unknown": 0}


def test_cli_exits_three_on_unknown(tmp_path, capsys):
    run = _package(tmp_path)
    spec = _spec_file(
        tmp_path,
        _spec_document(
            targets=[
                {
                    "id": "efficiency",
                    "metric": "efficiency",
                    "comparator": ">=",
                    "value": 0.9,
                    "unit": "1",
                }
            ]
        ),
    )

    code = main(["check-acceptance", str(spec), "--run", str(run)])
    text = capsys.readouterr().out

    assert code == 3
    assert text.splitlines()[0] == "unknown | pass=0 fail=0 unknown=1 | run-a"
    assert "no_provider" in text
    assert "unknown metrics: efficiency" in text


def test_cli_rejects_a_bad_spec_with_exit_two(tmp_path, capsys):
    run = _package(tmp_path)
    spec = _spec_file(tmp_path, _spec_document(targets=[]))

    code = main(["check-acceptance", str(spec), "--run", str(run), "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 2
    assert payload["schema"] == REJECTION_SCHEMA
    assert payload["error_code"] == "invalid_request"
    assert payload["reason"] == "empty_acceptance"
    assert payload["scope"] == "acceptance_spec"


def test_cli_rejects_a_directory_that_is_not_a_package(tmp_path, capsys):
    spec = _spec_file(tmp_path, _spec_document())
    not_a_run = tmp_path / "notes"
    not_a_run.mkdir()

    code = main(["check-acceptance", str(spec), "--run", str(not_a_run), "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 2
    assert payload["schema"] == REJECTION_SCHEMA
    assert payload["error_code"] == "run_inspection_rejected"
    assert payload["scope"] == "acceptance_check"


# ---------------------------------------------------------------------------
# Read-only, and wired into run-summary
# ---------------------------------------------------------------------------


def test_checking_leaves_the_run_package_byte_identical(tmp_path, capsys):
    run = _package(tmp_path)
    spec = _spec_file(tmp_path, _spec_document())
    before = _hashes(run)

    check_acceptance(spec, run)
    main(["check-acceptance", str(spec), "--run", str(run), "--json"])
    capsys.readouterr()

    assert _hashes(run) == before


def test_run_summary_with_spec_declares_the_kind_and_carries_the_check(tmp_path):
    run = _package(tmp_path)
    spec_path = _write_spec(
        tmp_path / "outside" / "acceptance.json",
        _spec_document(analysis={"kind": "C1"}),
    )

    summary = build_run_summary(run, spec_path=spec_path)

    assert summary["analysis"] == {"declared": True, "kind": "C1"}
    acceptance = summary["acceptance"]
    assert acceptance["schema"] == ACCEPTANCE_CHECK_SCHEMA
    assert acceptance["is_evidence"] is False
    assert acceptance["verdict"] == "pass"
    assert "acceptance_reason" not in summary
    # The kind is a declaration from the sidecar, never a re-derived level.
    assert summary["is_evidence"] is False


def test_run_summary_finds_the_conventional_spec(tmp_path):
    run = _package(tmp_path)
    _write_spec(
        tmp_path / "runs" / "specs" / "demo_buck.json",
        _spec_document(analysis={"kind": "C1"}),
    )

    summary = build_run_summary(run)

    assert summary["analysis"]["declared"] is True
    assert summary["analysis"]["kind"] == "C1"
    assert summary["acceptance"]["verdict"] == "pass"


def test_run_summary_without_a_spec_names_the_exact_path_checked(tmp_path):
    run = _package(tmp_path)

    summary = build_run_summary(run)

    expected = (run.parent / "specs" / "demo_buck.json").resolve()
    assert summary["analysis"]["declared"] is False
    assert summary["analysis"]["kind"] is None
    assert summary["analysis"]["reason"].startswith("no_spec_declared")
    assert str(expected) in summary["analysis"]["reason"]
    assert summary["acceptance"] is None
    assert str(expected) in summary["acceptance_reason"]


def test_run_summary_reports_a_rejected_spec_without_failing(tmp_path):
    run = _package(tmp_path)
    _write_spec(
        tmp_path / "runs" / "specs" / "demo_buck.json",
        _spec_document(targets=[]),
    )

    summary = build_run_summary(run)

    assert summary["analysis"]["declared"] is False
    assert summary["analysis"]["reason"].startswith("spec_rejected")
    assert summary["acceptance"] is None
    assert "empty_acceptance" in summary["acceptance_reason"]


def test_the_spec_digest_is_stable_and_path_independent(tmp_path):
    run = _package(tmp_path)
    first = _write_spec(tmp_path / "a" / "acceptance.json", _spec_document())
    second = _write_spec(tmp_path / "b" / "acceptance.json", _spec_document())

    left = check_acceptance(first, run)
    right = check_acceptance(second, run)

    assert left["spec"]["digest"] == right["spec"]["digest"]
    assert left["spec"]["path"] != right["spec"]["path"]


def test_two_checks_of_the_same_pair_are_identical(tmp_path):
    run = _package(tmp_path)
    spec = _spec_file(tmp_path, _spec_document(analysis={"kind": "C1"}))

    assert check_acceptance(spec, run) == check_acceptance(spec, run)


def test_an_empty_in_memory_spec_is_never_a_pass(tmp_path):
    # A document is rejected when it asserts nothing, but a caller can build
    # the parsed object directly.  The verdict must then be the absence of a
    # check, not a vacuous green light.
    run = _package(tmp_path)
    empty = AcceptanceSpec(
        path="<in-memory>",
        digest="0" * 64,
        document={},
        experiment_id="demo_buck",
        analysis_kind=None,
        requirements=(),
        targets=(),
    )

    check = check_acceptance(empty, run)

    assert check["verdict"] == "unknown"
    assert check["reason"] == "empty_acceptance"
    assert check["counts"] == {"pass": 0, "fail": 0, "unknown": 0}


# ---------------------------------------------------------------------------
# Sampling sufficiency
# ---------------------------------------------------------------------------

#: Power-of-two values keep every ratio below exact, so a verdict never
#: depends on floating-point rounding.
_SWITCHING_HZ = 2 ** 17
_SWITCHING_PERIOD_S = 2 ** -17


def _match(run: Path, kind):
    return assess_analysis_match(
        kind, sampling=assess_sampling(run), inspection=inspect_run(run)
    )


def test_sampling_without_a_recorded_switching_frequency_is_unknown_not_guessed(
    tmp_path,
):
    # An averaged model records no switching frequency.  ``control_period_s``
    # is one control tick, not one switching period, and must never stand in
    # for the missing fact.
    run = _package(
        tmp_path, control_period_s=1e-5, plant_config={"capacitance_f": 4.7e-4}
    )

    sampling = assess_sampling(run)

    assert sampling["sample_count"] == 2
    assert sampling["sample_interval_s"] == pytest.approx(1e-5)
    assert sampling["sample_rate_hz"] == pytest.approx(1e5)
    assert sampling["switching_frequency_hz"] is None
    assert sampling["switching_frequency_reason"] == "switching_frequency_not_recorded"
    assert sampling["samples_per_switching_period"] is None
    assert sampling["resolved_harmonics_above_fundamental"] is None
    assert sampling["nyquist_verdict"] == "unknown"
    assert sampling["nyquist_reason"] == "switching_frequency_not_recorded"
    # The control period is reported as a number and never promoted.
    assert sampling["samples_per_control_period"] == pytest.approx(1.0)


def test_below_nyquist_fails_when_a_switching_period_holds_one_sample(tmp_path):
    run = _package(
        tmp_path,
        samples=[{"time_s": 0.0}, {"time_s": _SWITCHING_PERIOD_S}],
        plant_config={"switching_frequency_hz": _SWITCHING_HZ},
    )

    sampling = assess_sampling(run)

    assert sampling["samples_per_switching_period"] == 1.0
    assert sampling["nyquist_verdict"] == "fail"
    assert sampling["nyquist_reason"] == "below_nyquist"
    assert sampling["resolved_harmonics_above_fundamental"] == 0


def test_two_samples_per_switching_period_fail_at_the_fold(tmp_path):
    run = _package(
        tmp_path,
        samples=[
            {"time_s": 0.0},
            {"time_s": 2 ** -18},
            {"time_s": 2 ** -17},
        ],
        plant_config={"switching_frequency_hz": _SWITCHING_HZ},
    )

    sampling = assess_sampling(run)

    assert sampling["sample_interval_s"] == 2 ** -18
    assert sampling["sample_rate_hz"] == 2 ** 18
    assert sampling["samples_per_switching_period"] == 2.0
    assert sampling["resolved_harmonics_above_fundamental"] == 0
    # Strict Nyquist: two samples per period puts the fundamental on the fold,
    # so the waveform is not recoverable.  Named separately from ``below``.
    assert sampling["nyquist_verdict"] == "fail"
    assert sampling["nyquist_reason"] == "at_nyquist"


def test_four_samples_per_switching_period_resolve_one_harmonic(tmp_path):
    run = _package(
        tmp_path,
        samples=[{"time_s": index * 2 ** -20} for index in range(4)],
        plant_config={"switching_frequency_hz": 2 ** 18},
    )

    sampling = assess_sampling(run)

    assert sampling["samples_per_switching_period"] == 4.0
    assert sampling["resolved_harmonics_above_fundamental"] == 1
    assert sampling["nyquist_verdict"] == "pass"


def test_a_single_sample_package_has_no_interval_and_a_reason(tmp_path):
    run = _package(
        tmp_path,
        samples=[{"time_s": 0.0}],
        plant_config={"switching_frequency_hz": _SWITCHING_HZ},
    )

    sampling = assess_sampling(run)

    assert sampling["sample_count"] == 1
    assert sampling["sample_interval_s"] is None
    assert sampling["sample_interval_reason"] == "fewer_than_two_samples"
    assert sampling["sample_rate_hz"] is None
    assert sampling["resolved_harmonics_above_fundamental"] is None
    assert sampling["nyquist_verdict"] == "unknown"
    assert sampling["nyquist_reason"] == "sample_interval_not_measured"


def test_non_monotonic_timestamps_keep_the_median_of_the_positive_steps(tmp_path):
    # A backwards timestamp is excluded, not fatal: the reader must not crash
    # and the interval must still be the median of what is usable.
    run = _package(
        tmp_path,
        samples=[
            {"time_s": 0.0},
            {"time_s": 2e-5},
            {"time_s": 1e-5},
            {"time_s": 3e-5},
            {"time_s": 4e-5},
        ],
    )

    sampling = assess_sampling(run)

    # Positive steps are 2e-5, 2e-5 and 1e-5; the negative one is dropped.
    assert sampling["sample_count"] == 5
    assert sampling["sample_interval_s"] == pytest.approx(2e-5)


def test_samples_per_control_period_is_reported_and_carries_no_verdict(tmp_path):
    run = _package(
        tmp_path,
        samples=[{"time_s": 0.0}, {"time_s": 2 ** -19}, {"time_s": 2 ** -18}],
        plant_config={"switching_frequency_hz": _SWITCHING_HZ},
        control_period_s=2 ** -10,
    )

    sampling = assess_sampling(run)

    assert sampling["samples_per_control_period"] == 2 ** 9
    # The section's key set is closed; there is no verdict for this ratio.
    assert set(sampling) == {
        "sample_count",
        "sample_interval_s",
        "sample_rate_hz",
        "switching_frequency_hz",
        "samples_per_switching_period",
        "samples_per_control_period",
        "resolved_harmonics_above_fundamental",
        "nyquist_verdict",
        "nyquist_reason",
    }


# ---------------------------------------------------------------------------
# Analysis-type matching
# ---------------------------------------------------------------------------


def test_c1_and_c10_need_at_least_two_samples(tmp_path):
    run = _package(tmp_path, samples=[{"time_s": 0.0}])

    for kind in ("C1", "C10"):
        match = _match(run, kind)

        assert match["declared"] is True
        assert match["kind"] == kind
        assert match["verdict"] == "unknown"
        assert match["reason"] == "fewer_than_two_samples"
        assert match["notes"] == []


def test_c2_with_a_warning_finding_is_unknown_steady_state_not_reached(tmp_path):
    run = _package(
        tmp_path,
        findings=[
            {
                "rule_id": "qualification.steady_state",
                "severity": "warning",
                "passed": True,
                "category": "steady_state_not_reached",
                "message": "the settled window does not meet the declared thresholds",
            }
        ],
    )

    match = _match(run, "C2")

    assert match["verdict"] == "unknown"
    assert match["reason"] == "steady_state_not_reached"
    assert match["notes"] == []


def test_c2_with_a_non_warning_finding_passes(tmp_path):
    run = _package(
        tmp_path,
        findings=[
            {
                "rule_id": "qualification.steady_state",
                "severity": "info",
                "passed": True,
                "category": "steady_state",
                "message": "the settled window meets the declared steady-state thresholds",
            }
        ],
    )

    match = _match(run, "C2")

    assert match["verdict"] == "pass"
    assert match["reason"] is None


def test_c2_without_the_steady_state_finding_is_unknown_not_evaluated(tmp_path):
    run = _package(tmp_path)

    match = _match(run, "C2")

    assert match["verdict"] == "unknown"
    assert match["reason"] == "steady_state_rule_not_evaluated"


def test_c4_is_unknown_and_names_the_capability_analysis(tmp_path):
    run = _package(tmp_path)

    match = _match(run, "C4")

    assert match["verdict"] == "unknown"
    assert match["reason"] == "requires_capability_analysis:ac"
    # Guidance is prose for a reader and never a verdict input.
    assert len(match["notes"]) == 1
    assert "capability" in match["notes"][0]


def test_c8_is_out_of_scope_when_no_thermal_state_is_modelled(tmp_path):
    run = _package(tmp_path)

    match = _match(run, "C8")

    assert match["verdict"] == "unknown"
    assert match["reason"] == "out_of_scope:thermal_state_not_modelled"
    assert match["notes"]


def test_every_unanswerable_kind_carries_a_note(tmp_path):
    run = _package(tmp_path)
    sampling = assess_sampling(run)
    inspection = inspect_run(run)

    for kind in ("C3", "C4", "C5", "C6", "C8", "C9"):
        match = assess_analysis_match(kind, sampling=sampling, inspection=inspection)

        assert match["verdict"] == "unknown", kind
        assert match["notes"], kind


# ---------------------------------------------------------------------------
# The analysis-type cap: "answered nothing" is never "passed"
# ---------------------------------------------------------------------------


def test_c7_inherits_a_failing_sampling_verdict(tmp_path):
    run = _package(
        tmp_path,
        samples=[{"time_s": 0.0}, {"time_s": _SWITCHING_PERIOD_S}],
        plant_config={"switching_frequency_hz": _SWITCHING_HZ},
    )

    check = check_acceptance(_spec_document(analysis={"kind": "C7"}), run)

    assert check["analysis_match"]["verdict"] == "fail"
    assert check["analysis_match"]["reason"] == "sampling:below_nyquist"
    # The numeric target passes, yet the declared kind cannot be answered by
    # this package: at most ``unknown``, never ``pass``.
    assert _row(check, "enough_samples")["verdict"] == "pass"
    assert check["verdict"] == "unknown"
    assert check["reason"] == "analysis_type_not_answerable"


def test_c7_inherits_a_passing_sampling_verdict(tmp_path):
    run = _package(
        tmp_path,
        # Four samples per switching period: above the strict Nyquist fold.
        samples=[{"time_s": index * 2 ** -19} for index in range(4)],
        plant_config={"switching_frequency_hz": _SWITCHING_HZ},
    )

    check = check_acceptance(_spec_document(analysis={"kind": "C7"}), run)

    assert check["analysis_match"] == {
        "declared": True,
        "kind": "C7",
        "verdict": "pass",
        "reason": None,
        "notes": [],
    }
    assert check["verdict"] == "pass"
    assert "reason" not in check


def test_every_target_passing_is_not_a_pass_when_the_kind_is_unanswerable(tmp_path):
    run = _package(tmp_path)

    check = check_acceptance(_spec_document(analysis={"kind": "C4"}), run)

    assert check["counts"] == {"pass": 1, "fail": 0, "unknown": 0}
    assert check["verdict"] == "unknown"
    assert check["reason"] == "analysis_type_not_answerable"
    assert check["analysis_match"]["reason"] == "requires_capability_analysis:ac"


def test_the_human_rendering_never_calls_a_capped_check_all_pass(tmp_path):
    run = _package(tmp_path)
    check = check_acceptance(_spec_document(analysis={"kind": "C4"}), run)

    text = render_acceptance_check(check)

    # Every row passed, yet the document is ``unknown`` because the declared
    # analysis type cannot be answered.  A bare "all 1 entries pass" line would
    # report exactly the thing the cap exists to deny, so the rendering has to
    # say both facts out loud.
    assert text.splitlines()[0].startswith("unknown")
    assert "all 1 entries pass" in text
    assert "not pass" in text


def test_a_failing_target_outranks_an_unanswerable_kind(tmp_path):
    run = _package(tmp_path)
    spec = _spec_document(
        analysis={"kind": "C4"},
        targets=[
            {
                "id": "enough_samples",
                "metric": "sample_count",
                "comparator": ">=",
                "value": 100,
                "unit": "1",
            }
        ],
    )

    check = check_acceptance(spec, run)

    assert check["verdict"] == "fail"
    # A real miss is never hidden behind the analysis-type cap.
    assert "reason" not in check


def test_an_undeclared_kind_is_reported_as_not_declared(tmp_path):
    run = _package(tmp_path)

    check = check_acceptance(_spec_document(), run)

    assert check["analysis_match"] == {
        "declared": False,
        "kind": None,
        "verdict": None,
        "reason": "no_analysis_declared",
        "notes": [],
    }
    # No declaration means no cap: a clean numeric pass stays a pass.
    assert check["verdict"] == "pass"


def test_assessing_an_annotated_package_writes_nothing(tmp_path):
    run = _package(
        tmp_path,
        samples=[{"time_s": 0.0}, {"time_s": 2 ** -18}, {"time_s": 2 ** -17}],
        plant_config={"switching_frequency_hz": _SWITCHING_HZ},
        control_period_s=2 ** -10,
        findings=[
            {
                "rule_id": "qualification.steady_state",
                "severity": "info",
                "passed": True,
                "category": "steady_state",
                "message": "the settled window meets the declared steady-state thresholds",
            }
        ],
    )
    spec = _spec_document(analysis={"kind": "C2"})
    before = _hashes(run)

    first = check_acceptance(spec, run)
    second = check_acceptance(spec, run)

    assert first == second
    assert _hashes(run) == before
