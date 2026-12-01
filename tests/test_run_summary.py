"""Checks for the read-only aggregate view of one run package.

The module under test is an *aggregation*, so these checks are about honesty
rather than arithmetic: the claim must be the inspection's own object, a level
must be copied and never re-derived, a missing document must be a ``null`` with
a reason instead of an empty section, lineage must never pair two different
experiments, and the package must be byte-identical afterwards.

``runs/demo-buck`` is a local artifact (``runs/`` is git-ignored), so the tests
that read it skip when the package is absent.  Everything else builds a small
self-consistent package with the project's own digest helpers.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil

import pytest

from pe_sim.artifacts import artifact_index, manifest_digest, package_digest
from pe_sim.cli import main
from pe_sim.error_codes import REJECTION_SCHEMA
from pe_sim.inspection import RunInspectionError, inspect_run
from pe_sim.run_summary import (
    RUN_SUMMARY_SCHEMA,
    RUN_SUMMARY_SCHEMA_VERSION,
    build_run_summary,
    render_run_summary,
)
from pe_sim.spec_check import ACCEPTANCE_SPEC_SCHEMA


REPOSITORY = Path(__file__).resolve().parents[1]
DEMO = REPOSITORY / "runs" / "demo-buck"

needs_demo = pytest.mark.skipif(
    not (DEMO / "manifest.json").is_file(),
    reason="runs/demo-buck is a local artifact under a git-ignored directory",
)


# ---------------------------------------------------------------------------
# A small but self-consistent package
# ---------------------------------------------------------------------------


def _manifest(
    run_id,
    *,
    experiment_id="demo_buck",
    created_at="2026-10-30T06:09:22Z",
    evidence_level="functional",
    qualification_level="partial",
    omit_experiment_id=False,
):
    document = {
        "run_id": run_id,
        "status": "QUALIFIED",
        "run_mode": "exploratory",
        "created_at": created_at,
        "source_commit": "a" * 40,
        "working_tree_status": "dirty",
        "evidence_level": evidence_level,
        "qualification": {
            "level": qualification_level,
            "passed": True,
            "limitations": ["steady_state_not_reached"],
            "checks": {
                "level": qualification_level,
                "passed": True,
                "limitations": ["steady_state_not_reached"],
                "findings": [
                    {
                        "rule_id": "qualification.steady_state",
                        "severity": "warning",
                        "passed": True,
                        "category": "steady_state_not_reached",
                        "message": "the settled window does not meet the declared thresholds",
                    }
                ],
            },
        },
        "applicability": {
            "blocked": False,
            "checks": {"level": "assessed", "passed": True, "limitations": [], "findings": []},
        },
        "safety": {"passed": True},
        "recovery": {"requested": False, "resumed": False, "source": None},
    }
    if omit_experiment_id:
        document.pop("experiment_id", None)
    else:
        document["experiment_id"] = experiment_id
    return document


def _write_package(
    root: Path,
    *,
    run_id,
    preflight=None,
    qualification=None,
    manifest_extra=None,
    **manifest_overrides,
) -> Path:
    """Write a package whose recorded digests are self-consistent."""

    run_dir = root / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "samples.json").write_text(
        json.dumps(
            [
                {"time_s": 0.0, "vout": 0.0, "inductor_current": 0.0},
                {"time_s": 1e-5, "vout": 0.01, "inductor_current": 0.2},
            ]
        ),
        encoding="utf-8",
    )
    (run_dir / ".run-state.json").write_text(
        json.dumps({"run_id": run_id, "status": "PUBLISHED"}), encoding="utf-8"
    )
    if qualification is not None:
        (run_dir / "qualification.json").write_text(
            json.dumps(qualification, sort_keys=True), encoding="utf-8"
        )
    if preflight is not None:
        (run_dir / "preflight.json").write_text(
            json.dumps(preflight, sort_keys=True), encoding="utf-8"
        )
    manifest = _manifest(run_id, **manifest_overrides)
    if manifest_extra:
        manifest.update(manifest_extra)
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


def _hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# The demo package: the claim is copied, not recomputed
# ---------------------------------------------------------------------------


@needs_demo
def test_the_claim_is_the_inspection_object_verbatim():
    summary = build_run_summary(DEMO)
    inspection = inspect_run(DEMO)

    assert summary["schema"] == RUN_SUMMARY_SCHEMA
    assert summary["schema_version"] == RUN_SUMMARY_SCHEMA_VERSION
    assert summary["is_evidence"] is False
    # Copied, never re-derived: identity of value, not just of shape.
    assert summary["claim"] == inspection.summary["claim"]
    assert summary["source_commit"] == inspection.summary["source_commit"]
    assert summary["working_tree_status"] == inspection.summary["working_tree_status"]


@needs_demo
def test_gates_keep_the_recorded_order_and_count():
    summary = build_run_summary(DEMO)
    preflight = _read_json(DEMO / "preflight.json")

    assert len(summary["gates"]) == 6
    assert [gate["gate_id"] for gate in summary["gates"]] == [
        gate["gate_id"] for gate in preflight["gates"]
    ]
    assert [gate["status"] for gate in summary["gates"]] == [
        gate["status"] for gate in preflight["gates"]
    ]


@needs_demo
def test_levels_are_copied_from_the_manifest_and_no_analysis_is_guessed():
    summary = build_run_summary(DEMO)
    manifest = _read_json(DEMO / "manifest.json")

    assert summary["evidence"]["level"] == manifest["evidence_level"]
    assert summary["qualification"]["level"] == manifest["qualification"]["level"]
    analysis = summary["analysis"]
    assert analysis["declared"] is False
    assert analysis["kind"] is None
    # The reason names the exact conventional path that was checked, so a
    # misspelled spec filename is visible instead of looking like "no
    # declaration exists".
    assert analysis["reason"].startswith("no_spec_declared")
    expected = (DEMO.parent / "specs" / "demo_buck.json").resolve()
    assert str(expected) in analysis["reason"]
    assert summary["acceptance"] is None
    assert summary["intent"]["declared"] is False
    assert summary["unsupported"] is None


@needs_demo
def test_two_json_calls_are_byte_identical(capsys):
    first_code = main(["run-summary", str(DEMO), "--json"])
    first = capsys.readouterr().out
    second_code = main(["run-summary", str(DEMO), "--json"])
    second = capsys.readouterr().out

    assert (first_code, second_code) == (0, 0)
    assert first == second
    assert len(first.strip().splitlines()) == 1
    assert json.loads(first)["schema"] == RUN_SUMMARY_SCHEMA


@needs_demo
def test_summarizing_writes_nothing_into_the_package():
    before = _hashes(DEMO)

    build_run_summary(DEMO)
    assert main(["run-summary", str(DEMO), "--json"]) == 0
    render_run_summary(build_run_summary(DEMO))

    assert _hashes(DEMO) == before


@needs_demo
def test_the_human_summary_starts_with_the_four_facts(capsys):
    exit_code = main(["run-summary", str(DEMO)])
    text = capsys.readouterr().out

    assert exit_code == 0
    first = text.splitlines()[0]
    fields = [part.strip() for part in first.split("|")]
    assert len(fields) == 4
    assert fields[0] == "demo-buck"
    assert fields[1] == "QUALIFIED"
    assert fields[2] == "functional"
    assert fields[3] == build_run_summary(DEMO)["claim"]["conclusion"]
    # The rendered view is a reading of the envelope, not a field dump.
    assert "package_sha256" not in text
    assert "sources" not in text


# ---------------------------------------------------------------------------
# Consistency between the manifest and the qualification sidecar
# ---------------------------------------------------------------------------


def test_a_matching_sidecar_produces_no_issue(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(
        root,
        run_id="run-a",
        qualification={"level": "partial", "passed": True, "limitations": [], "schema_version": "qualification-v3"},
    )

    summary = build_run_summary(run)

    assert summary["consistency"]["checked"] == ["qualification.level"]
    assert summary["consistency"]["issues"] == []
    assert summary["sources"] == ["manifest.json", "qualification.json"]


def test_a_sidecar_level_that_contradicts_the_manifest_is_an_issue(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(
        root,
        run_id="run-a",
        qualification={"level": "partial", "passed": True, "limitations": [], "schema_version": "qualification-v3"},
    )
    sidecar_path = run / "qualification.json"
    sidecar = _read_json(sidecar_path)
    # Another legal value of the same vocabulary: the two documents now record
    # different answers to "how completely were the checks evaluated?".
    sidecar["level"] = "assessed"
    sidecar_path.write_text(json.dumps(sidecar, sort_keys=True), encoding="utf-8")

    summary = build_run_summary(run)

    assert summary["consistency"]["checked"] == ["qualification.level"]
    issues = summary["consistency"]["issues"]
    assert len(issues) == 1
    assert issues[0] == {
        "field": "qualification.level",
        "manifest": "partial",
        "sidecar": "assessed",
        "source": "qualification.json",
    }
    # A package whose sidecar no longer matches its own hash is still
    # describable; the integrity verdict, not an exception, carries the damage.
    assert summary["package"]["integrity"] == "invalid"
    assert summary["package"]["problems"]


# ---------------------------------------------------------------------------
# Gates: unknown is null, and a recorded empty list is empty
# ---------------------------------------------------------------------------


def test_a_missing_preflight_is_null_with_a_reason(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(
        root,
        run_id="run-a",
        preflight={"gates": [{"gate_id": "experiment_spec", "status": "pass"}]},
    )
    (run / "preflight.json").unlink()

    summary = build_run_summary(run)

    assert summary["gates"] is None
    assert summary["gates_reason"]
    assert "preflight.json" not in summary["sources"]
    assert "manifest.json" in summary["sources"]
    assert summary["sources"] == sorted(summary["sources"])
    # A deleted document is a reason, never an empty gate list.
    assert "gates_reason" in summary


def test_a_recorded_empty_gate_list_stays_empty(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(root, run_id="run-a", preflight={"gates": [], "schema_version": "preflight-v1"})

    summary = build_run_summary(run)

    assert summary["gates"] == []
    assert "gates_reason" not in summary
    assert "preflight.json" in summary["sources"]


def test_a_preflight_without_a_gate_array_is_unknown_not_empty(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(root, run_id="run-a", preflight={"schema_version": "preflight-v1"})

    summary = build_run_summary(run)

    assert summary["gates"] is None
    assert summary["gates_reason"]


# ---------------------------------------------------------------------------
# Lineage
# ---------------------------------------------------------------------------


def test_the_newer_run_points_at_the_older_run_of_the_same_experiment(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    older = _write_package(root, run_id="run-old", created_at="2026-01-01T00:00:00Z")
    newer = _write_package(root, run_id="run-new", created_at="2026-02-01T00:00:00Z")

    lineage = build_run_summary(newer)["lineage"]

    assert lineage["previous_by_experiment"] == "run-old"
    assert lineage["derived_by"] == "same experiment_id, older created_at"
    assert lineage["parent_run_id"] is None
    assert lineage["reason"] is None
    # The older run has no predecessor, and says why instead of reaching
    # forward to the newer one.
    older_lineage = build_run_summary(older)["lineage"]
    assert older_lineage["previous_by_experiment"] is None
    assert older_lineage["derived_by"]


def test_a_single_run_has_no_lineage_and_a_reason_free_explanation(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(root, run_id="only-run")

    lineage = build_run_summary(run)["lineage"]

    assert lineage["previous_by_experiment"] is None
    assert lineage["derived_by"] == "no other run of this experiment under the same root"


def test_runs_of_different_experiments_are_never_paired(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    older = _write_package(
        root, run_id="buck-run", experiment_id="buck", created_at="2026-01-01T00:00:00Z"
    )
    newer = _write_package(
        root, run_id="boost-run", experiment_id="boost", created_at="2026-02-01T00:00:00Z"
    )

    assert build_run_summary(newer)["lineage"]["previous_by_experiment"] is None
    assert build_run_summary(older)["lineage"]["previous_by_experiment"] is None


def test_a_missing_experiment_id_is_not_inferred(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    _write_package(root, run_id="run-old", created_at="2026-01-01T00:00:00Z")
    run = _write_package(
        root,
        run_id="run-new",
        created_at="2026-02-01T00:00:00Z",
        omit_experiment_id=True,
    )

    lineage = build_run_summary(run)["lineage"]

    assert lineage["previous_by_experiment"] is None
    assert lineage["reason"] == "no_experiment_id"
    assert lineage["derived_by"]


def test_the_resume_source_is_copied_from_the_recovery_block(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(root, run_id="run-a")
    manifest_path = run / "manifest.json"
    manifest = _read_json(manifest_path)
    manifest["recovery"] = {
        "requested": True,
        "resumed": True,
        "source": {"run_id": "earlier-run", "reason": "resume"},
    }
    manifest_path.write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")

    lineage = build_run_summary(run)["lineage"]

    assert lineage["resume_source"] == {"run_id": "earlier-run", "reason": "resume"}
    assert lineage["parent_run_id"] is None


# ---------------------------------------------------------------------------
# Determinism, evidence status and rejection
# ---------------------------------------------------------------------------


def test_the_same_package_summarizes_identically_twice(tmp_path, capsys):
    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(root, run_id="run-a", preflight={"gates": []})

    assert build_run_summary(run) == build_run_summary(run)
    first_code = main(["run-summary", str(run), "--json"])
    first = capsys.readouterr().out
    second_code = main(["run-summary", str(run), "--json"])
    second = capsys.readouterr().out
    assert (first_code, second_code) == (0, 0)
    assert first == second


def test_the_view_is_never_evidence(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(root, run_id="run-a")

    assert build_run_summary(run)["is_evidence"] is False


def test_a_directory_that_is_not_a_run_package_is_rejected(tmp_path, capsys):
    missing = tmp_path / "missing"
    not_a_run = tmp_path / "notes"
    not_a_run.mkdir()

    for target in (missing, not_a_run):
        with pytest.raises(RunInspectionError):
            build_run_summary(target)
        exit_code = main(["run-summary", str(target), "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert exit_code == 2
        assert payload["schema"] == REJECTION_SCHEMA
        assert payload["status"] == "RUN_INSPECTION_REJECTED"
        assert payload["error_code"] == "run_inspection_rejected"
        assert payload["scope"] == "run_summary"


@needs_demo
def test_a_copy_of_the_demo_package_summarizes_identically(tmp_path):
    copy = tmp_path / "runs" / "demo-buck"
    shutil.copytree(DEMO, copy)

    original = build_run_summary(DEMO)
    copied = build_run_summary(copy)

    assert copied["claim"] == original["claim"]
    assert copied["gates"] == original["gates"]
    assert copied["package"]["package_sha256"] == original["package"]["package_sha256"]


# ---------------------------------------------------------------------------
# Sampling and analysis match: always present, never invented
# ---------------------------------------------------------------------------


def _acceptance(kind):
    return {
        "schema": "pe-sim.acceptance-spec.v1",
        "schema_version": 1,
        "experiment_id": "demo_buck",
        "analysis": {"kind": kind},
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


def _annotated_package(tmp_path: Path) -> Path:
    root = tmp_path / "runs"
    root.mkdir()
    return _write_package(root, run_id="run-a")


def test_the_summary_exposes_sampling_and_analysis_match(tmp_path):
    run = _annotated_package(tmp_path)

    summary = build_run_summary(run)

    sampling = summary["sampling"]
    assert sampling["sample_count"] == 2
    assert sampling["sample_interval_s"] == pytest.approx(1e-5)
    # This package records no config snapshot, so there is no switching
    # frequency and therefore no Nyquist verdict: unknown with a reason,
    # never a guess.
    assert sampling["switching_frequency_hz"] is None
    assert sampling["nyquist_verdict"] == "unknown"
    assert sampling["nyquist_reason"] == "switching_frequency_not_recorded"
    assert summary["analysis_match"] == {
        "declared": False,
        "kind": None,
        "verdict": None,
        "reason": "no_analysis_declared",
        "notes": [],
    }


def test_the_summary_and_the_check_agree_on_sampling_and_analysis_match(tmp_path):
    run = _annotated_package(tmp_path)
    spec = tmp_path / "acceptance.json"
    spec.write_text(json.dumps(_acceptance("C4")), encoding="utf-8")

    summary = build_run_summary(run, spec_path=spec)

    # Recomputed with the same functions, so the two views cannot disagree.
    assert summary["sampling"] == summary["acceptance"]["sampling"]
    assert summary["analysis_match"] == summary["acceptance"]["analysis_match"]
    assert summary["analysis_match"]["verdict"] == "unknown"
    assert summary["analysis_match"]["reason"] == "requires_capability_analysis:ac"
    assert summary["acceptance"]["verdict"] != "pass"


def test_two_summaries_of_a_specified_package_are_byte_identical(tmp_path, capsys):
    run = _annotated_package(tmp_path)
    spec = tmp_path / "acceptance.json"
    spec.write_text(json.dumps(_acceptance("C1")), encoding="utf-8")

    first_code = main(["run-summary", str(run), "--spec", str(spec), "--json"])
    first = capsys.readouterr().out
    second_code = main(["run-summary", str(run), "--spec", str(spec), "--json"])
    second = capsys.readouterr().out

    assert (first_code, second_code) == (0, 0)
    assert first == second
    payload = json.loads(first)
    assert payload["sampling"]["nyquist_verdict"] == "unknown"
    assert payload["analysis_match"] == {
        "declared": True,
        "kind": "C1",
        "verdict": "pass",
        "reason": None,
        "notes": [],
    }


def test_summarizing_a_specified_package_writes_nothing(tmp_path):
    run = _annotated_package(tmp_path)
    before = _hashes(run)

    build_run_summary(run)
    render_run_summary(build_run_summary(run))

    assert _hashes(run) == before


def test_the_human_summary_names_an_unanswerable_analysis_kind(tmp_path, capsys):
    run = _annotated_package(tmp_path)
    spec = tmp_path / "acceptance.json"
    spec.write_text(json.dumps(_acceptance("C4")), encoding="utf-8")

    assert main(["run-summary", str(run), "--spec", str(spec)]) == 0
    text = capsys.readouterr().out

    assert "analysis C4: unknown (requires_capability_analysis:ac)" in text


# ---------------------------------------------------------------------------
# The controller: configuration identity and source baseline are two facts
# ---------------------------------------------------------------------------


def _controller(hash_value="a" * 64, controller_id="pi"):
    return {
        "id": controller_id,
        "hash": hash_value,
        "identity": {"kind": "fixture_controller"},
    }


def _baseline(status, *, reviewed=False):
    return {
        "implementation_sha256": "c" * 64,
        "baseline_sha256": "c" * 64 if status != "not_pinned" else None,
        "status": status,
        "reviewed": reviewed,
        "recorded_at": "2026-11-30",
        "recorded_by": "automated baseline, not a review",
        "reviewer": "project maintainer" if reviewed else None,
        "acceptance_ids": [] if reviewed else None,
        "solve_path": ["controllers.py", "builtin_controllers.py", "controller_registry.py"],
    }


def test_a_recorded_controller_reports_identity_and_baseline_separately(tmp_path, monkeypatch):
    import pe_sim.run_summary as run_summary_module

    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(
        root, run_id="run-a", manifest_extra={"controller": _controller()}
    )
    # Pin the baseline explicitly: this test is about how the section reports an
    # unsigned baseline, not about whether the shipped pin happens to be signed.
    monkeypatch.setattr(
        run_summary_module, "controller_baseline", lambda: _baseline("baseline_only")
    )

    summary = build_run_summary(run)
    controller = summary["controller"]

    # What the run recorded: which controller with which parameters.
    assert controller["id"] == "pi"
    assert controller["declared_hash"] == "a" * 64
    # What the checkout says about the source: the real baseline digest.
    assert len(controller["code"]["digest"]) == 64
    assert controller["code"]["baseline_sha256"] == controller["code"]["digest"]
    assert controller["status"] == "baseline_only"
    assert controller["pinned"] is True
    assert controller["reviewed"] is False
    assert controller["reason"]
    # The view never upgrades itself because it reports a controller.
    assert summary["is_evidence"] is False


def test_drifted_controller_sources_are_reported_as_drift(tmp_path, monkeypatch):
    import pe_sim.run_summary as run_summary_module

    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(
        root, run_id="run-a", manifest_extra={"controller": _controller()}
    )
    monkeypatch.setattr(
        run_summary_module, "controller_baseline", lambda: _baseline("drift")
    )

    controller = build_run_summary(run)["controller"]

    assert controller["status"] == "drift"
    assert controller["pinned"] is False
    assert controller["reviewed"] is False
    assert "no longer hash to the recorded baseline" in controller["reason"]


def test_no_recorded_baseline_is_not_a_pass(tmp_path, monkeypatch):
    import pe_sim.run_summary as run_summary_module

    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(
        root, run_id="run-a", manifest_extra={"controller": _controller()}
    )
    monkeypatch.setattr(
        run_summary_module, "controller_baseline", lambda: _baseline("not_pinned")
    )

    controller = build_run_summary(run)["controller"]

    assert controller["status"] == "not_pinned"
    assert controller["pinned"] is False
    assert controller["reviewed"] is False


def test_a_human_signed_baseline_is_reported_as_reviewed(tmp_path, monkeypatch):
    import pe_sim.run_summary as run_summary_module

    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(
        root, run_id="run-a", manifest_extra={"controller": _controller()}
    )
    monkeypatch.setattr(
        run_summary_module,
        "controller_baseline",
        lambda: _baseline("reviewed", reviewed=True),
    )

    controller = build_run_summary(run)["controller"]

    assert controller["status"] == "reviewed"
    assert controller["pinned"] is True
    assert controller["reviewed"] is True
    assert controller["reason"] is None
    assert controller["code"]["reviewer"] == "project maintainer"


def test_a_package_without_a_controller_says_so(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(root, run_id="run-a")

    controller = build_run_summary(run)["controller"]

    assert controller["pinned"] is None
    assert controller["reviewed"] is False
    assert controller["status"] == "no_controller_recorded"
    assert controller["reason"]


def test_the_human_summary_flags_an_unreviewed_controller(tmp_path, capsys, monkeypatch):
    import pe_sim.run_summary as run_summary_module

    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(
        root, run_id="run-a", manifest_extra={"controller": _controller()}
    )
    monkeypatch.setattr(
        run_summary_module, "controller_baseline", lambda: _baseline("baseline_only")
    )

    assert main(["run-summary", str(run)]) == 0
    text = capsys.readouterr().out

    assert "controller: pi (matches the recorded baseline; no human review)" in text

# ---------------------------------------------------------------------------
# The default spec path is derived from package data, so it is contained
# ---------------------------------------------------------------------------


def _acceptance_spec(experiment_id):
    """A minimal valid acceptance spec: enough to be loaded, never judged here."""

    return {
        "schema": ACCEPTANCE_SPEC_SCHEMA,
        "schema_version": 1,
        "experiment_id": experiment_id,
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


def test_an_experiment_id_that_escapes_the_specs_directory_is_not_followed(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    # ``<run_dir>/../specs/<experiment_id>.json`` with this id resolves to
    # ``<tmp>/outside-spec.json``, one level above the runs root.
    run = _write_package(root, run_id="escaping", experiment_id="../../outside-spec")
    escaped = tmp_path / "outside-spec.json"
    escaped.write_text(
        json.dumps(_acceptance_spec("../../outside-spec")), encoding="utf-8"
    )

    summary = build_run_summary(run)

    # The manifest is package data, not a trusted path component: the default
    # lookup refuses to leave ``specs/`` and names the reason instead.
    assert summary["analysis"]["reason"].startswith("no_spec_declared")
    assert "not a safe path component" in summary["analysis"]["reason"]
    assert summary["acceptance"] is None


def test_an_explicit_spec_path_outside_the_runs_root_is_still_honoured(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    run = _write_package(root, run_id="explicit")
    explicit = tmp_path / "elsewhere" / "spec.json"
    explicit.parent.mkdir()
    explicit.write_text(json.dumps(_acceptance_spec("demo_buck")), encoding="utf-8")

    summary = build_run_summary(run, spec_path=explicit)

    # Containing the *derived* default must not restrict a caller that names a
    # different verification document on purpose (docs/73 section 7).
    assert summary["acceptance"] is not None
