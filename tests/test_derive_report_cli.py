"""``pe-sim derive-report`` and the ``metrics`` section of ``run-summary``.

The command under test is a thin surface over
:func:`pe_sim.derive.write_derived_report`, so these checks are about the one
thing the surface adds: a destination gate that ``_assert_outside_run`` cannot
provide.  ``_assert_outside_run`` compares the *source* package with the
destination, so a destination that is a *different* run package passes it and
is then written into - which changes that package's ``package_sha256`` and
turns one published record into another.

The tests use one real published package (BuckPlant + FakePIController under a
clean-provenance override, the same construction ``test_derived_metrics`` uses)
because ``load_run_evidence`` verifies the whole artifact index; a hand-written
directory is not eligible input.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from pe_sim import ExperimentSpec, FakePIController, Timebase
from pe_sim.cli import main
from pe_sim.dirty import DirtyAnalysis
from pe_sim.error_codes import REJECTION_SCHEMA
from pe_sim.provenance import GitProvenance
from pe_sim.reference_plants import BuckPlant
from pe_sim.run_summary import (
    RUN_SUMMARY_SCHEMA,
    build_run_summary,
    render_run_summary,
)
from pe_sim.runtime import Runner
import pe_sim.runtime as runtime_module
import pe_sim.run_summary as run_summary_module
from pe_sim.summary_metrics import build_summary_metrics


DERIVED_SCHEMA = "pe-sim.derived-report.v1"


def _clean_provenance(patch: pytest.MonkeyPatch) -> None:
    observed_git = runtime_module.collect_git_provenance()
    observed_worktree = runtime_module.analyze_git_worktree()
    clean_git = GitProvenance(
        source_commit="a" * 40,
        branch=observed_git.branch if observed_git.branch != "unavailable" else "test",
        working_tree_status="clean",
        status="known",
        limitations=(),
    )
    clean_worktree = DirtyAnalysis(
        status="clean",
        source_commit=clean_git.source_commit,
        branch=clean_git.branch,
        repo_root=observed_worktree.repo_root,
        paths=(),
        paths_by_category={
            category: ()
            for category in ("source", "config", "tests", "docs", "generated", "other")
        },
        reasons=(),
        suggestions=(),
    )
    patch.setattr(runtime_module, "collect_git_provenance", lambda: clean_git)
    patch.setattr(runtime_module, "analyze_git_worktree", lambda: clean_worktree)


@pytest.fixture(scope="module")
def published_run(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("derive-report-cli")
    with pytest.MonkeyPatch.context() as patch:
        _clean_provenance(patch)
        plant = BuckPlant(
            input_voltage_v=12.0,
            inductance_h=100e-6,
            capacitance_f=470e-6,
            load_resistance_ohm=10.0,
            integration_step_s=1e-6,
        )
        spec = ExperimentSpec(
            "derive-report-cli",
            "buck-run",
            plant.topology,
            "pi",
            Timebase(duration_s=100e-6, control_period_s=10e-6),
            output_dir=str(root),
            seed=17,
        )
        result = Runner().run(spec, plant, FakePIController(kp=0.2))
    assert result.status == "QUALIFIED"
    return result.run_dir


def _hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _package_with_manifest(root: Path, name: str) -> Path:
    """Create the minimum a run package is recognised by: one marker file."""

    package = root / name
    package.mkdir(parents=True)
    (package / "manifest.json").write_text("{}", encoding="utf-8")
    return package


# ---------------------------------------------------------------------------
# The happy path
# ---------------------------------------------------------------------------


def test_derivation_writes_a_report_outside_the_package(published_run, tmp_path, capsys):
    destination = tmp_path / "derived"
    before = _hashes(published_run)

    exit_code = main(["derive-report", str(published_run), str(destination)])

    assert exit_code == 0
    report_path = destination / "derived-report.json"
    assert report_path.is_file()
    report = _read_json(report_path)
    assert report["schema"] == DERIVED_SCHEMA
    text = capsys.readouterr().out
    assert f"{published_run} -> {destination}" in text
    assert "ripple_pp=" in text
    assert "sha256: " in text
    assert _hashes(published_run) == before


def test_two_calls_produce_the_same_report_sha256(published_run, tmp_path, capsys):
    first = main(["derive-report", str(published_run), str(tmp_path / "first"), "--json"])
    first_out = json.loads(capsys.readouterr().out)
    second = main(["derive-report", str(published_run), str(tmp_path / "second"), "--json"])
    second_out = json.loads(capsys.readouterr().out)

    assert (first, second) == (0, 0)
    assert first_out["sha256"] == second_out["sha256"]
    path = Path(first_out["path"])
    assert hashlib.sha256(path.read_bytes()).hexdigest() == first_out["sha256"]


def test_json_output_is_one_line_with_path_sha256_and_report(published_run, tmp_path, capsys):
    exit_code = main(
        ["derive-report", str(published_run), str(tmp_path / "json"), "--json"]
    )
    out = capsys.readouterr().out

    assert exit_code == 0
    assert len(out.strip().splitlines()) == 1
    payload = json.loads(out)
    assert set(payload) == {"path", "sha256", "report"}
    assert payload["report"]["schema"] == DERIVED_SCHEMA
    assert payload["report"]["source"]["run_id"] == published_run.name
    assert Path(payload["path"]).is_file()


def test_human_output_adds_thd_when_a_fundamental_is_given(published_run, tmp_path, capsys):
    samples = _read_json(published_run / "samples.json")
    sample_rate = 1.0 / (samples[1]["time_s"] - samples[0]["time_s"])
    fundamental = sample_rate / 16.0

    exit_code = main(
        [
            "derive-report",
            str(published_run),
            str(tmp_path / "thd"),
            "--signal",
            "vout",
            "--fundamental-hz",
            str(fundamental),
        ]
    )
    text = capsys.readouterr().out

    assert exit_code == 0
    assert "vout: ripple_pp=" in text
    assert " thd=" in text
    report = _read_json(tmp_path / "thd" / "derived-report.json")
    assert set(report["metrics"]) == {"vout"}
    assert report["metrics"]["vout"]["thd"]["harmonics"] == 5


def test_a_valid_power_pair_is_recorded(published_run, tmp_path):
    exit_code = main(
        [
            "derive-report",
            str(published_run),
            str(tmp_path / "power"),
            "--signal",
            "vout",
            "--power-pair",
            "vout:action",
            "--json",
        ]
    )
    assert exit_code == 0
    report = _read_json(tmp_path / "power" / "derived-report.json")
    assert report["power_factor"]["voltage_field"] == "vout"
    assert report["power_factor"]["current_field"] == "action"


# ---------------------------------------------------------------------------
# The destination gate: a run package is never a destination
# ---------------------------------------------------------------------------


def test_a_destination_inside_the_source_package_is_rejected(published_run, capsys):
    before = _hashes(published_run)
    target = published_run / "derived"

    exit_code = main(["derive-report", str(published_run), str(target)])
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert payload["schema"] == REJECTION_SCHEMA
    assert not target.exists()
    assert _hashes(published_run) == before


def test_a_destination_that_is_another_run_package_is_rejected(tmp_path, published_run, capsys):
    other = _package_with_manifest(tmp_path / "elsewhere", "other-run")
    before = _hashes(other)

    exit_code = main(["derive-report", str(published_run), str(other), "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert payload["schema"] == REJECTION_SCHEMA
    assert payload["status"] == "CONFIG_REJECTED"
    assert payload["error_code"] == "invalid_request"
    assert payload["reason"] == "destination_is_a_run_package"
    assert payload["scope"] == "derive_report"
    # Nothing was written, so the other package is still the record it was.
    assert _hashes(other) == before
    assert not (other / "derived-report.json").exists()


def test_a_destination_that_holds_run_packages_is_rejected(tmp_path, published_run, capsys):
    runs_root = tmp_path / "runs"
    _package_with_manifest(runs_root, "run-a")

    exit_code = main(["derive-report", str(published_run), str(runs_root)])
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert payload["reason"] == "destination_is_a_run_package"
    assert not (runs_root / "derived-report.json").exists()


def test_an_unpublished_package_marker_is_also_refused(tmp_path, published_run, capsys):
    # ``.run-state.json`` marks a run that is still in progress; it is a
    # package subtree for the same reason a published one is.
    in_progress = tmp_path / "in-progress"
    in_progress.mkdir()
    (in_progress / ".run-state.json").write_text("{}", encoding="utf-8")

    exit_code = main(["derive-report", str(published_run), str(in_progress)])
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert payload["reason"] == "destination_is_a_run_package"


# ---------------------------------------------------------------------------
# Refused options: exit 2, a rejection envelope, and no output file
# ---------------------------------------------------------------------------


def test_max_bytes_one_is_rejected_without_writing(published_run, tmp_path, capsys):
    destination = tmp_path / "tiny"

    exit_code = main(
        ["derive-report", str(published_run), str(destination), "--max-bytes", "1"]
    )
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert payload["schema"] == REJECTION_SCHEMA
    assert not destination.exists()


@pytest.mark.parametrize("raw", ["0", "-5", "abc", "1.5"])
def test_a_malformed_max_bytes_is_rejected(raw, published_run, tmp_path, capsys):
    destination = tmp_path / "bad-bytes"

    exit_code = main(
        ["derive-report", str(published_run), str(destination), "--max-bytes", raw]
    )
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert payload["schema"] == REJECTION_SCHEMA
    assert payload["reason"] == "invalid_derive_report_option"
    assert not destination.exists()


@pytest.mark.parametrize("raw", ["vout", "vout:", ":action", "vout:action:extra"])
def test_a_malformed_power_pair_is_rejected(raw, published_run, tmp_path, capsys):
    destination = tmp_path / "bad-pair"

    exit_code = main(
        ["derive-report", str(published_run), str(destination), "--power-pair", raw]
    )
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert payload["reason"] == "invalid_derive_report_option"
    assert not destination.exists()


@pytest.mark.parametrize("raw", ["0", "-1", "nan", "inf", "fifty"])
def test_a_non_positive_fundamental_is_rejected(raw, published_run, tmp_path, capsys):
    destination = tmp_path / "bad-fundamental"

    exit_code = main(
        ["derive-report", str(published_run), str(destination), "--fundamental-hz", raw]
    )
    payload = json.loads(capsys.readouterr().out)

    assert exit_code == 2
    assert payload["reason"] == "invalid_derive_report_option"
    assert not destination.exists()


# ---------------------------------------------------------------------------
# run-summary carries the four metrics verbatim
# ---------------------------------------------------------------------------


def test_run_summary_embeds_the_summary_metrics_verbatim(published_run, capsys):
    summary = build_run_summary(published_run)

    assert summary["metrics"] == build_summary_metrics(published_run)
    assert summary["metrics"]["schema"] == "pe-sim.summary-metrics.v1"
    # Honest provenance: the section is computed, not a document in the package.
    assert summary["metrics_source"].startswith("computed:")
    assert "not a file inside the package" in summary["metrics_source"]
    assert "metrics_reason" not in summary

    exit_code = main(["run-summary", str(published_run), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert exit_code == 0
    assert payload["metrics"] == summary["metrics"]


def test_the_human_summary_only_hints_at_the_metrics(published_run):
    document = build_run_summary(published_run)
    lines = render_run_summary(document).splitlines()

    first = [part.strip() for part in lines[0].split("|")]
    assert len(first) == 4
    assert lines[-1] == "metrics: see --json"


def test_run_summary_survives_a_failing_metrics_build(published_run, monkeypatch, capsys):
    # A package missing ``samples.json`` cannot be a run package at all -
    # ``inspect_run`` refuses it before any metrics are computed - so the
    # failure is injected at the one boundary that decides ``metrics``.
    def explode(run_dir):
        raise RuntimeError("metrics are unavailable in this test")

    monkeypatch.setattr(run_summary_module, "build_summary_metrics", explode)

    summary = build_run_summary(published_run)

    assert summary["schema"] == RUN_SUMMARY_SCHEMA
    assert summary["metrics"] is None
    assert summary["metrics_reason"]
    assert "RuntimeError" in summary["metrics_reason"]
    assert render_run_summary(summary).splitlines()[-1] == (
        "metrics: not available (see --json for the reason)"
    )

    exit_code = main(["run-summary", str(published_run), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert exit_code == 0
    assert payload["metrics"] is None
    assert payload["metrics_reason"]
