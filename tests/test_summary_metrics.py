"""Checks for the four result metrics of one run package.

``pe_sim.summary_metrics`` is the only place the result formulas exist, so the
checks here are about the *recording* around each number: which reference was
used, whether a sign and a ``null`` survive, whether a sampling verdict blocks
a peak-to-peak, and whether measuring leaves the package byte-identical.

Every package is written with the project's own digest helpers, so
``inspect_run`` accepts it exactly as it accepts a produced run.  Nothing here
writes into ``runs/``: each package lives under pytest's ``tmp_path``.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import pytest

from pe_sim.artifacts import artifact_index, manifest_digest, package_digest
from pe_sim.cli import main
from pe_sim.error_codes import REJECTION_SCHEMA
from pe_sim.spec_check import METRIC_PROVIDERS, check_acceptance
from pe_sim.summary_metrics import (
    DEFAULT_SETTLING_BAND,
    METRIC_UNIT_OF,
    NEVER_SETTLED,
    REFERENCE_FROM_PLANT,
    REFERENCE_FROM_SCHEDULE,
    REFERENCE_NOT_RECORDED,
    SAMPLED_BELOW_NYQUIST,
    SAMPLING_ADEQUACY_UNKNOWN,
    SETTLED_SINCE_SCHEDULE_STEP,
    SETTLED_SINCE_TRACE_START,
    STEADY_STATE_WINDOW_NOT_RECORDED,
    SUMMARY_METRICS_SCHEMA,
    build_summary_metrics,
    render_summary_metrics,
)


#: Distinguishes "argument not supplied" from an explicit ``None``/``{}``.
_GIVEN = object()


# ---------------------------------------------------------------------------
# A self-consistent package with a controllable trace and config snapshot
# ---------------------------------------------------------------------------


def _manifest(run_id, *, experiment_id="demo_buck", findings=None):
    """The manifest skeleton; digests are filled in by ``_write_package``."""

    return {
        "run_id": run_id,
        "status": "QUALIFIED",
        "run_mode": "exploratory",
        "created_at": "2026-10-30T06:09:22Z",
        "source_commit": "a" * 40,
        "working_tree_status": "dirty",
        "evidence_level": "functional",
        "experiment_id": experiment_id,
        "qualification": {
            "level": "partial",
            "passed": True,
            "limitations": [],
            "checks": {
                "level": "partial",
                "passed": True,
                "limitations": [],
                "findings": list(findings or []),
            },
        },
        "applicability": {
            "blocked": False,
            "checks": {
                "level": "assessed",
                "passed": True,
                "limitations": [],
                "findings": [],
            },
        },
        "safety": {"passed": True},
        "recovery": {"requested": False, "resumed": False, "source": None},
    }


def _steady_state_finding(start_index, end_index):
    """The one finding whose recorded window defines the ripple interval."""

    return {
        "rule_id": "qualification.steady_state",
        "severity": "warning",
        "passed": True,
        "category": "steady_state_not_reached",
        "message": "recorded steady-state window used by the ripple metric",
        "evidence": {"window": {"start_index": start_index, "end_index": end_index}},
    }


def _rows(values, *, step_s=1e-4):
    """A uniform trace with the given ``vout`` values, one every ``step_s``."""

    return [
        {"time_s": index * step_s, "vout": value, "inductor_current": 0.1}
        for index, value in enumerate(values)
    ]


def _write_package(
    root: Path,
    *,
    run_id="run-1",
    samples=None,
    plant_config=_GIVEN,
    timebase=_GIVEN,
    input_schedule=_GIVEN,
    qualification_findings=None,
    experiment_id="demo_buck",
) -> Path:
    """Write a package whose recorded digests are self-consistent.

    ``plant_config=None``/``input_schedule=None`` omit the key entirely, which
    is how "the fact was not recorded" is expressed; an empty dict is a
    recorded-but-empty object and remains distinguishable.
    """

    run_dir = root / run_id
    run_dir.mkdir(parents=True)

    rows = (
        samples
        if samples is not None
        else [
            {"time_s": 0.0, "vout": 0.0, "inductor_current": 0.0},
            {"time_s": 1e-5, "vout": 0.01, "inductor_current": 0.2},
        ]
    )
    (run_dir / "samples.json").write_text(json.dumps(rows), encoding="utf-8")
    (run_dir / ".run-state.json").write_text(
        json.dumps({"run_id": run_id, "status": "PUBLISHED"}), encoding="utf-8"
    )

    resolved_timebase = {"duration_s": 1e-3} if timebase is _GIVEN else timebase
    resolved_plant = (
        {"switching_frequency_hz": 1000.0} if plant_config is _GIVEN else plant_config
    )
    resolved_schedule = (
        [{"time_s": 0.0, "vref": 1.0}] if input_schedule is _GIVEN else input_schedule
    )
    config: dict = {}
    if resolved_timebase is not None:
        config["timebase"] = resolved_timebase
    if resolved_plant is not None:
        config["plant_config"] = resolved_plant
    if resolved_schedule is not None:
        config["input_schedule"] = resolved_schedule
    (run_dir / "config.snapshot.json").write_text(
        json.dumps(config, sort_keys=True), encoding="utf-8"
    )

    manifest = _manifest(
        run_id,
        experiment_id=experiment_id,
        findings=qualification_findings,
    )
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


def _target(metric, comparator, value, unit, *, target_id="t1"):
    return {
        "id": target_id,
        "metric": metric,
        "comparator": comparator,
        "value": value,
        "unit": unit,
    }


def _spec(*targets, experiment_id="demo_buck"):
    return {
        "schema": "pe-sim.acceptance-spec.v1",
        "schema_version": 1,
        "experiment_id": experiment_id,
        "targets": list(targets),
    }


# ---------------------------------------------------------------------------
# overshoot_pct: the reference is recorded, and the sign is kept
# ---------------------------------------------------------------------------


def test_overshoot_is_measured_against_the_recorded_vref(tmp_path):
    run = _write_package(
        tmp_path, run_id="overshoot-vref", samples=_rows([0.0, 1.2, 1.0, 0.9])
    )

    entry = build_summary_metrics(run)["metrics"]["overshoot_pct"]

    assert entry["basis"] == "vref"
    assert entry["unit"] == "%"
    assert entry["value"] == pytest.approx(20.0)


def test_overshoot_without_a_vref_uses_the_final_value_as_basis(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="overshoot-final",
        samples=_rows([0.0, 1.2, 1.0]),
        input_schedule=None,
    )

    document = build_summary_metrics(run)
    entry = document["metrics"]["overshoot_pct"]

    assert document["reference"]["source"] is None
    assert entry["basis"] == "final"
    # (1.2 - 1.0) / |1.0| * 100
    assert entry["value"] == pytest.approx(20.0)


def test_overshoot_keeps_the_sign_when_the_reference_is_never_reached(tmp_path):
    run = _write_package(
        tmp_path, run_id="undershoot", samples=_rows([0.0, 0.6, 0.9])
    )

    entry = build_summary_metrics(run)["metrics"]["overshoot_pct"]

    # (0.9 - 1.0) / 1.0 * 100; an undershoot is a negative overshoot, not 0.
    assert entry["value"] == pytest.approx(-10.0)
    assert entry["value"] < 0.0


# ---------------------------------------------------------------------------
# settling_time_s: when the response enters the band and stays there
# ---------------------------------------------------------------------------


def test_settling_time_is_the_time_the_trace_enters_the_band_for_good(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="settling",
        samples=_rows([0.0, 0.5, 0.5, 1.0, 1.0]),
    )

    entry = build_summary_metrics(run)["metrics"]["settling_time_s"]

    # t=[0,1,2,3,4]e-4; the last sample outside the +/-2 % band is t=2e-4, so
    # the response is settled from the first sample after it.
    assert entry["value"] == pytest.approx(3e-4)
    assert entry["reason"] is None


def test_settling_time_is_not_the_tail_duration_it_used_to_report(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="settling-tail",
        samples=_rows([0.0, 0.5, 0.5, 1.0, 1.0]),
    )

    entry = build_summary_metrics(run)["metrics"]["settling_time_s"]

    # The old formula reported ``t_end - t[last_outside]``: how long the tail
    # has been continuously in band.  That is a recorded fact worth keeping,
    # but it is not a settling time -- a ``settling_time_s <= X`` target fed
    # the tail duration prefers the run that left the band most recently.
    assert entry["time_in_band_at_end_s"] == pytest.approx(2e-4)
    assert entry["value"] != pytest.approx(entry["time_in_band_at_end_s"])


def test_a_trace_that_leaves_the_band_at_its_last_sample_never_settled(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="settling-late-exit",
        samples=_rows([1.0, 1.0, 1.0, 0.5]),
    )

    entry = build_summary_metrics(run)["metrics"]["settling_time_s"]

    # In band for three samples and outside at the end, so it is outside the
    # band *now*: ``never_settled``, never ``0.0`` -- zero would read as the
    # best possible settling time and would make the target prefer this run.
    assert entry["value"] is None
    assert entry["reason"] == NEVER_SETTLED
    assert entry["time_in_band_at_end_s"] == 0.0


def test_settling_time_counts_from_the_recorded_step_instant(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="settling-origin",
        samples=_rows([0.0, 0.5, 0.5, 1.0, 1.0]),
        input_schedule=[
            {"time_s": 0.0, "vref": 1.0},
            {"time_s": 2e-4, "vref": 1.0},
        ],
    )

    entry = build_summary_metrics(run)["metrics"]["settling_time_s"]

    # The last recorded schedule instant inside the trace is 2e-4 and the
    # response is settled from 3e-4: one sample interval after that step.
    assert entry["since"] == SETTLED_SINCE_SCHEDULE_STEP
    assert entry["since_time_s"] == pytest.approx(2e-4)
    assert entry["value"] == pytest.approx(1e-4)


def test_settling_time_without_a_recorded_step_counts_from_the_trace_start(
    tmp_path,
):
    run = _write_package(
        tmp_path,
        run_id="settling-no-step",
        samples=_rows([0.0, 0.5, 0.5, 1.0, 1.0]),
        input_schedule=[],
    )

    entry = build_summary_metrics(run)["metrics"]["settling_time_s"]

    assert entry["since"] == SETTLED_SINCE_TRACE_START
    assert entry["since_time_s"] == 0.0
    assert entry["value"] == pytest.approx(3e-4)


def test_a_step_instant_one_ulp_off_the_settling_sample_is_still_the_origin(
    tmp_path,
):
    run = _write_package(
        tmp_path,
        run_id="settling-ulp",
        samples=_rows([0.0, 0.5, 0.5, 1.0]),
        input_schedule=[
            # The same physical moment as the last sample, recorded through a
            # different code path and therefore one unit in the last place
            # later.
            {"time_s": math.nextafter(3e-4, math.inf), "vref": 1.0}
        ],
    )

    entry = build_summary_metrics(run)["metrics"]["settling_time_s"]

    # Exact ordering would decide the step came *after* the response settled,
    # move the origin back to the trace start, and report 3e-4 instead of 0.
    assert entry["since"] == SETTLED_SINCE_SCHEDULE_STEP
    assert entry["since_time_s"] == pytest.approx(3e-4)
    assert entry["value"] == pytest.approx(0.0)


def test_settling_time_records_its_band_and_reference(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="settling-band",
        samples=_rows([0.0, 0.5, 0.5, 1.0, 1.0]),
    )

    entry = build_summary_metrics(run)["metrics"]["settling_time_s"]

    assert entry["band"] == 0.02
    assert entry["band"] == pytest.approx(DEFAULT_SETTLING_BAND)
    assert entry["reference_used"] == "vref"
    assert entry["unit"] == "s"


def test_settling_time_is_zero_when_the_trace_never_leaves_the_band(tmp_path):
    run = _write_package(
        tmp_path, run_id="inside", samples=_rows([1.0, 1.0, 1.01])
    )

    entry = build_summary_metrics(run)["metrics"]["settling_time_s"]

    assert entry["value"] == 0.0
    assert entry["reason"] is None


def test_settling_time_is_null_when_the_trace_never_enters_the_band(tmp_path):
    run = _write_package(
        tmp_path, run_id="outside", samples=_rows([0.0, 0.5])
    )

    entry = build_summary_metrics(run)["metrics"]["settling_time_s"]

    assert entry["value"] is None
    assert entry["reason"] == NEVER_SETTLED


# ---------------------------------------------------------------------------
# steady_state_error_v: the sign is kept and a missing reference is ``null``
# ---------------------------------------------------------------------------


def test_steady_state_error_keeps_the_sign(tmp_path):
    run = _write_package(
        tmp_path, run_id="error-sign", samples=_rows([1.0, 1.0, 0.9])
    )

    entry = build_summary_metrics(run)["metrics"]["steady_state_error_v"]

    assert entry["value"] == pytest.approx(-0.1)
    assert entry["unit"] == "V"


def test_steady_state_error_is_null_without_a_recorded_reference(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="no-reference",
        samples=_rows([1.0, 1.0, 0.9]),
        input_schedule=None,
        plant_config={},
    )

    document = build_summary_metrics(run)
    entry = document["metrics"]["steady_state_error_v"]

    assert entry["value"] is None
    assert entry["reason"] == REFERENCE_NOT_RECORDED
    # The envelope says the same thing once, where the reference lives.
    assert document["reference"]["source"] is None
    assert document["reference"]["vref_v"] is None


def test_a_recorded_plant_default_vref_is_a_valid_reference(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="plant-vref",
        samples=_rows([0.0, 1.2, 1.0]),
        input_schedule=None,
        plant_config={"switching_frequency_hz": 1000.0, "default_vref_v": 1.0},
    )

    reference = build_summary_metrics(run)["reference"]

    assert reference["source"] == REFERENCE_FROM_PLANT
    assert reference["vref_v"] == 1.0


def test_the_schedule_reference_wins_over_the_plant_default(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="schedule-vref",
        samples=_rows([0.0, 1.2, 1.0]),
        input_schedule=[{"time_s": 0.0, "vref": 1.0}],
        plant_config={"switching_frequency_hz": 1000.0, "default_vref_v": 5.0},
    )

    reference = build_summary_metrics(run)["reference"]

    assert reference["source"] == REFERENCE_FROM_SCHEDULE
    assert reference["vref_v"] == 1.0


# ---------------------------------------------------------------------------
# ripple_pp_v: only on a recorded window, and only when sampling can see it
# ---------------------------------------------------------------------------


def test_ripple_pp_is_max_minus_min_over_the_recorded_window(tmp_path):
    values = [0.0, 1.0, 1.05, 0.95, 1.02, 1.0, 1.0]
    run = _write_package(
        tmp_path,
        run_id="ripple",
        samples=_rows(values),
        # 10 samples per switching period (1 ms period, 0.1 ms interval).
        qualification_findings=[_steady_state_finding(1, 4)],
    )

    document = build_summary_metrics(run)
    entry = document["metrics"]["ripple_pp_v"]

    assert document["sampling"]["samples_per_switching_period"] == pytest.approx(10.0)
    assert entry["window"] == {
        "start_s": pytest.approx(1e-4),
        "end_s": pytest.approx(4e-4),
        "sample_count": 4,
    }
    assert entry["value"] == pytest.approx(max(values[1:5]) - min(values[1:5]))
    assert entry["value"] == pytest.approx(0.1)


def test_ripple_pp_is_null_without_a_recorded_steady_state_window(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="no-window",
        samples=_rows([0.0, 1.0, 1.05, 0.95, 1.0]),
    )

    document = build_summary_metrics(run)
    entry = document["metrics"]["ripple_pp_v"]

    # The switching frequency is known, so the refusal is about the window.
    assert document["sampling"]["switching_frequency_hz"] == 1000.0
    assert entry["value"] is None
    assert entry["reason"] == STEADY_STATE_WINDOW_NOT_RECORDED


def test_ripple_pp_is_null_at_two_or_fewer_samples_per_switching_period(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="below-nyquist",
        # 0.5 ms interval against a 1 ms period is exactly 2 samples/period.
        samples=_rows([0.0, 1.0, 1.05, 0.95, 1.0], step_s=5e-4),
        qualification_findings=[_steady_state_finding(1, 3)],
    )

    document = build_summary_metrics(run)
    entry = document["metrics"]["ripple_pp_v"]

    assert document["sampling"]["samples_per_switching_period"] == pytest.approx(2.0)
    assert entry["value"] is None
    # The reason is the sampling verdict's own token, not a second threshold
    # decided here: exactly two samples per period sits on the fold.
    assert entry["reason"] == "at_nyquist"


def test_ripple_pp_is_null_when_the_switching_frequency_was_not_recorded(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="unknown-fsw",
        samples=_rows([0.0, 1.0, 1.05, 0.95, 1.0]),
        plant_config={},
        qualification_findings=[_steady_state_finding(1, 3)],
    )

    document = build_summary_metrics(run)
    entry = document["metrics"]["ripple_pp_v"]

    # The arithmetic is available but unverified: an unrecorded fsw means the
    # peak-to-peak could be an alias, so it must not be reported as a ripple.
    assert document["sampling"]["switching_frequency_hz"] is None
    assert document["sampling"]["samples_per_switching_period"] is None
    assert entry["value"] is None
    assert entry["reason"] == SAMPLING_ADEQUACY_UNKNOWN
    # And explicitly not the max-min of the window.
    assert entry["value"] != 0.1


# ---------------------------------------------------------------------------
# The envelope: never evidence, reproducible, read-only
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "package_kwargs",
    [
        {"run_id": "gate-recorded"},
        {"run_id": "gate-unrecorded", "input_schedule": None, "plant_config": {}},
    ],
    ids=["all-metrics", "reference-and-fsw-missing"],
)
def test_the_envelope_is_never_evidence(tmp_path, package_kwargs):
    run = _write_package(tmp_path, **package_kwargs)

    document = build_summary_metrics(run)

    assert document["evidence_gate"] == "none"
    assert document["is_evidence"] is False
    assert document["schema"] == SUMMARY_METRICS_SCHEMA


def test_two_calls_return_the_same_document(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="repeatable",
        samples=_rows([0.0, 1.2, 1.0, 0.9]),
        qualification_findings=[_steady_state_finding(1, 2)],
    )

    first = build_summary_metrics(run)
    second = build_summary_metrics(run)

    assert first == second
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_measuring_writes_nothing_into_the_package(tmp_path, capsys):
    run = _write_package(
        tmp_path,
        run_id="read-only",
        samples=_rows([0.0, 1.2, 1.0, 0.9]),
        qualification_findings=[_steady_state_finding(1, 2)],
    )
    before = _hashes(run)

    build_summary_metrics(run)
    render_summary_metrics(build_summary_metrics(run))
    assert main(["run-metrics", str(run), "--json"]) == 0
    capsys.readouterr()

    assert _hashes(run) == before


# ---------------------------------------------------------------------------
# The CLI surface
# ---------------------------------------------------------------------------


def test_json_cli_emits_one_line_with_the_schema(tmp_path, capsys):
    run = _write_package(
        tmp_path, run_id="cli-json", samples=_rows([0.0, 1.2, 1.0, 0.9])
    )

    exit_code = main(["run-metrics", str(run), "--json"])
    text = capsys.readouterr().out

    assert exit_code == 0
    assert len(text.strip().splitlines()) == 1
    document = json.loads(text)
    assert document["schema"] == SUMMARY_METRICS_SCHEMA
    assert document["run_id"] == "cli-json"


def test_a_directory_that_is_not_a_run_package_is_rejected(tmp_path, capsys):
    not_a_run = tmp_path / "not-a-run"
    not_a_run.mkdir()

    exit_code = main(["run-metrics", str(not_a_run), "--json"])
    text = capsys.readouterr().out

    assert exit_code == 2
    assert "pe-sim.rejection.v1" in text
    assert json.loads(text)["schema"] == REJECTION_SCHEMA


def test_the_human_rendering_shows_the_reason_of_a_null_metric(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="render",
        samples=_rows([0.0, 1.0, 1.05, 0.95, 1.0]),
        plant_config={},
    )

    text = render_summary_metrics(build_summary_metrics(run))

    assert text.splitlines()[0] == "render | evidence_gate=none"
    assert "ripple_pp_v: null V (sampling_adequacy_unknown)" in text


# ---------------------------------------------------------------------------
# The unit vocabulary is the module's own
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("metric", sorted(METRIC_UNIT_OF))
def test_every_metric_reports_the_declared_unit(tmp_path, metric):
    run = _write_package(tmp_path, run_id=f"unit-{metric}")

    document = build_summary_metrics(run)

    assert document["metrics"][metric]["unit"] == METRIC_UNIT_OF[metric]


# ---------------------------------------------------------------------------
# check_acceptance reads the metrics through the providers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("limit", "verdict", "reason"),
    [(25.0, "pass", None), (5.0, "fail", "outside_target")],
    ids=["within-target", "outside-target"],
)
def test_check_acceptance_compares_overshoot_against_the_declared_target(
    tmp_path, limit, verdict, reason
):
    run = _write_package(
        tmp_path,
        run_id=f"acceptance-{verdict}",
        samples=_rows([0.0, 1.2, 1.0, 0.9]),
    )
    spec = _spec(_target("overshoot_pct", "<=", limit, "%"))

    document = check_acceptance(spec, run)
    row = document["targets"][0]

    assert "overshoot_pct" in METRIC_PROVIDERS
    assert row["observed"] == pytest.approx(20.0)
    assert row["observed_unit"] == METRIC_UNIT_OF["overshoot_pct"]
    assert row["verdict"] == verdict
    assert row["reason"] == reason
    assert row["reason"] != "no_provider"


def test_check_acceptance_reports_a_unit_mismatch(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="acceptance-unit",
        samples=_rows([0.0, 1.2, 1.0, 0.9]),
    )
    spec = _spec(_target("overshoot_pct", "<=", 25.0, "1"))

    document = check_acceptance(spec, run)
    row = document["targets"][0]

    assert row["verdict"] == "unknown"
    assert row["reason"] == "unit_mismatch"
    # The reading is reported, but nothing is compared across units.
    assert row["observed"] == pytest.approx(20.0)
    assert row["observed_unit"] == "%"


def test_check_acceptance_lists_no_unknown_metric_for_overshoot(tmp_path):
    run = _write_package(
        tmp_path,
        run_id="acceptance-known",
        samples=_rows([0.0, 1.2, 1.0, 0.9]),
    )
    spec = _spec(_target("overshoot_pct", "<=", 25.0, "%"))

    document = check_acceptance(spec, run)

    assert document["unknown_metrics"] == []
    assert "overshoot_pct" not in document["unknown_metrics"]
