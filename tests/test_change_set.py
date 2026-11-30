"""Focused checks for the read-only configuration diff between two runs.

The module under test never writes and never guesses, so the checks here are
mostly about *honesty*: one real change is one row, a missing document is an
``unsupported`` reason rather than an empty diff, a re-serialised snapshot is
not a change, and the run directories are byte-identical afterwards.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from pe_sim.change_set import (
    CHANGE_SET_SCHEMA,
    CHANGE_SET_SCHEMA_VERSION,
    ChangeSetError,
    build_change_set,
)
from pe_sim.cli import main
from pe_sim.error_codes import REJECTION_SCHEMA
from pe_sim.topology import (
    TopologyComponent,
    TopologyDescriptor,
    TopologyNet,
    TopologyPort,
)


def _snapshot(**overrides):
    document = {
        "schema_version": "0.2",
        "run_id": "run-a",
        "experiment_id": "buck",
        "plant_id": "buck",
        "controller_id": "pi",
        "seed": 0,
        "plant_config": {
            "capacitance_f": 470e-6,
            "inductance_h": 1e-4,
            "input_voltage_v": 12.0,
        },
        "controller_config": {"kp": 0.2},
        "timebase": {"control_period_s": 1e-5, "duration_s": 2e-3, "unit": "s"},
        "input_schedule": [],
        "initial_state": {"mode": "cold_start"},
    }
    document.update(overrides)
    return document


def _write_run(directory: Path, snapshot, *, name="run", indent=None) -> Path:
    """Create one run directory holding only the files the caller asked for."""

    run_dir = directory / name
    run_dir.mkdir(parents=True)
    if snapshot is not None:
        (run_dir / "config.snapshot.json").write_text(
            json.dumps(snapshot, sort_keys=True, indent=indent), encoding="utf-8"
        )
    return run_dir


def _reverse_keys(value):
    if isinstance(value, dict):
        return {key: _reverse_keys(value[key]) for key in reversed(list(value))}
    return value


def _descriptor(*, inductance=1e-4, extra_component=False, extra_net=False):
    nets = [TopologyNet("vin"), TopologyNet("vout"), TopologyNet("gnd", kind="reference")]
    if extra_net:
        nets.append(TopologyNet("snubber"))
    components = [
        TopologyComponent(
            "l1",
            "inductor",
            (TopologyPort("a", "vin"), TopologyPort("b", "vout")),
            parameters={"inductance_h": inductance},
        ),
        TopologyComponent(
            "c1",
            "capacitor",
            (TopologyPort("a", "vout"), TopologyPort("b", "gnd")),
            parameters={"capacitance_f": 470e-6},
        ),
    ]
    if extra_component:
        components.append(
            TopologyComponent(
                "r1",
                "resistor",
                (TopologyPort("a", "vout"), TopologyPort("b", "gnd")),
                parameters={"resistance_ohm": 10.0},
            )
        )
    return TopologyDescriptor("buck", tuple(components), tuple(nets))


def _write_descriptor(run_dir: Path, descriptor: TopologyDescriptor) -> None:
    (run_dir / "topology.json").write_text(
        json.dumps(descriptor.to_dict(), sort_keys=True), encoding="utf-8"
    )


def test_one_parameter_change_is_exactly_one_row_with_checked_arithmetic(tmp_path):
    previous = _write_run(tmp_path, _snapshot(), name="previous")
    changed = _snapshot()
    changed["plant_config"]["capacitance_f"] = 220e-6
    new = _write_run(tmp_path, changed, name="new")

    document = build_change_set(new, previous)

    assert document["schema"] == CHANGE_SET_SCHEMA
    assert document["schema_version"] == CHANGE_SET_SCHEMA_VERSION
    assert document["is_evidence"] is False
    assert document["unsupported"] is None
    assert len(document["parameters"]) == 1
    row = document["parameters"][0]
    assert (row["section"], row["name"]) == ("plant", "capacitance_f")
    assert row["before"] == pytest.approx(470e-6)
    assert row["after"] == pytest.approx(220e-6)
    assert row["delta"] == pytest.approx(220e-6 - 470e-6)
    assert row["ratio"] == pytest.approx(220e-6 / 470e-6)
    # Nothing else differs, so nothing else may be reported.
    assert document["unclassified"] == []
    assert document["schedule"] == {
        "changed": False,
        "events_before": 0,
        "events_after": 0,
    }


def test_two_calls_on_the_same_pair_are_byte_identical(tmp_path, capsys):
    previous = _write_run(tmp_path, _snapshot(), name="previous")
    changed = _snapshot()
    changed["timebase"]["control_period_s"] = 2e-5
    new = _write_run(tmp_path, changed, name="new")

    first_code = main(
        ["change-set", str(new), "--previous", str(previous), "--json"]
    )
    first = capsys.readouterr().out
    second_code = main(
        ["change-set", str(new), "--previous", str(previous), "--json"]
    )
    second = capsys.readouterr().out

    assert (first_code, second_code) == (0, 0)
    assert first == second
    assert len(first.strip().splitlines()) == 1
    assert json.loads(first)["schema"] == CHANGE_SET_SCHEMA
    assert build_change_set(new, previous) == build_change_set(new, previous)


def test_a_missing_snapshot_is_unsupported_and_not_an_empty_diff(tmp_path, capsys):
    previous = _write_run(tmp_path, _snapshot(), name="previous")
    new = _write_run(tmp_path, None, name="new")

    document = build_change_set(new, previous)

    assert document["unsupported"] is not None
    assert document["unsupported"]["reason"]
    assert "config_snapshot_missing_in_new_run" in document["unsupported"]["reason"]
    assert document["parameters"] == []
    assert document["compared_keys"] == []
    assert document["unclassified"] == []
    # Unknown counts stay null; ``false``/``0`` would claim "compared and
    # unchanged", which is exactly the empty diff this test forbids.
    assert document["schedule"] == {
        "changed": None,
        "events_before": None,
        "events_after": None,
    }
    assert document["to"]["config_digest"] is None
    assert document["from"]["config_digest"] is not None

    exit_code = main(["change-set", str(new), "--previous", str(previous)])
    text = capsys.readouterr().out
    assert exit_code == 0
    assert "unsupported:" in text
    assert "config_snapshot_missing_in_new_run" in text


def test_every_differing_top_level_key_is_reported(tmp_path):
    previous = _write_run(
        tmp_path,
        _snapshot(run_id="run-a", future_knob={"mode": "old"}),
        name="previous",
    )
    new = _write_run(
        tmp_path,
        _snapshot(run_id="run-b", future_knob={"mode": "new"}),
        name="new",
    )

    document = build_change_set(new, previous)

    assert document["compared_keys"] == sorted(document["compared_keys"])
    assert "future_knob" in document["compared_keys"]
    rows = {row["key"]: row for row in document["unclassified"]}
    assert rows["future_knob"]["before"] == {"mode": "old"}
    assert rows["future_knob"]["after"] == {"mode": "new"}
    # ``run_id`` is not a classified parameter either, and dropping it would be
    # exactly the silent loss this envelope forbids.
    assert rows["run_id"] == {"key": "run_id", "before": "run-a", "after": "run-b"}
    assert document["parameters"] == []


def test_config_digest_ignores_key_order_and_serialisation(tmp_path):
    canonical = _snapshot()
    reordered = _reverse_keys(canonical)

    previous = _write_run(tmp_path, canonical, name="previous")
    new = _write_run(tmp_path, reordered, name="new", indent=2)

    document = build_change_set(new, previous)

    assert document["from"]["config_digest"] == document["to"]["config_digest"]
    assert document["parameters"] == []
    assert document["unclassified"] == []
    assert document["schedule"]["changed"] is False


def _hashes(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_the_comparison_writes_nothing_into_either_run(tmp_path):
    previous = _write_run(tmp_path, _snapshot(), name="previous")
    new = _write_run(tmp_path, _snapshot(run_id="run-b"), name="new")
    for run_dir in (previous, new):
        (run_dir / "manifest.json").write_text("{}", encoding="utf-8")
        (run_dir / "samples.json").write_text("[]", encoding="utf-8")
        _write_descriptor(run_dir, _descriptor())
    before = {"previous": _hashes(previous), "new": _hashes(new)}

    build_change_set(new, previous)
    main(["change-set", str(new), "--previous", str(previous), "--json"])

    assert _hashes(previous) == before["previous"]
    assert _hashes(new) == before["new"]


def test_the_comparison_does_not_require_a_manifest(tmp_path):
    previous = _write_run(tmp_path, _snapshot(run_id="run-a"), name="previous")
    new = _write_run(tmp_path, _snapshot(run_id="run-b"), name="new")
    assert not (new / "manifest.json").exists()

    document = build_change_set(new, previous)

    assert document["unsupported"] is None
    assert document["from"]["run_id"] == "run-a"
    assert document["to"]["run_id"] == "run-b"
    assert document["from"]["experiment_id"] == "buck"


def test_the_manifest_supplies_identity_only_when_the_snapshot_omits_it(tmp_path):
    snapshot = _snapshot()
    snapshot.pop("run_id")
    previous = _write_run(tmp_path, snapshot, name="previous")
    (previous / "manifest.json").write_text(
        json.dumps({"run_id": "from-manifest", "experiment_id": "buck"}),
        encoding="utf-8",
    )
    new = _write_run(tmp_path, _snapshot(run_id="run-b"), name="new")

    document = build_change_set(new, previous)

    assert document["from"]["run_id"] == "from-manifest"
    assert document["to"]["run_id"] == "run-b"


def test_components_and_nets_come_from_a_topology_descriptor(tmp_path):
    previous = _write_run(tmp_path, _snapshot(), name="previous")
    new = _write_run(tmp_path, _snapshot(), name="new")
    _write_descriptor(previous, _descriptor(inductance=1e-4))
    _write_descriptor(
        new,
        _descriptor(inductance=2e-4, extra_component=True, extra_net=True),
    )

    document = build_change_set(new, previous)

    assert "components_reason" not in document
    # The descriptors' fingerprints also differ; the diff must name the
    # component and the parameter instead of pointing at the fingerprint.
    assert document["components"] == {
        "added": ["r1"],
        "removed": [],
        "changed": [
            {"component_id": "l1", "changed_fields": ["parameters.inductance_h"]}
        ],
    }
    assert document["nets"] == {"added": ["snubber"], "removed": []}


def test_components_are_null_with_a_reason_when_no_descriptor_exists(tmp_path):
    previous = _write_run(tmp_path, _snapshot(), name="previous")
    new = _write_run(tmp_path, _snapshot(), name="new")
    # A topology *id* in the manifest is not a descriptor and must not be used.
    (previous / "manifest.json").write_text(
        json.dumps({"plant": {"identity": {"topology": "buck"}}}), encoding="utf-8"
    )
    (new / "manifest.json").write_text(
        json.dumps({"plant": {"identity": {"topology": "buck"}}}), encoding="utf-8"
    )

    document = build_change_set(new, previous)

    assert document["components"] is None
    assert "no_topology_descriptor" in document["components_reason"]
    assert document["nets"] == {"added": [], "removed": []}


def test_ratio_is_null_for_a_zero_or_non_numeric_previous_value(tmp_path):
    previous_snapshot = _snapshot()
    previous_snapshot["plant_config"]["duty_limit"] = 0.0
    previous_snapshot["plant_config"]["label"] = "old"
    new_snapshot = _snapshot()
    new_snapshot["plant_config"]["duty_limit"] = 0.5
    new_snapshot["plant_config"]["label"] = "new"

    previous = _write_run(tmp_path, previous_snapshot, name="previous")
    new = _write_run(tmp_path, new_snapshot, name="new")

    document = build_change_set(new, previous)

    rows = {row["name"]: row for row in document["parameters"]}
    assert rows["duty_limit"]["delta"] == pytest.approx(0.5)
    assert rows["duty_limit"]["ratio"] is None
    assert rows["label"]["delta"] is None
    assert rows["label"]["ratio"] is None
    assert rows["label"]["before"] == "old"


def test_a_parameter_recorded_on_one_side_only_is_reported_once(tmp_path):
    previous_snapshot = _snapshot()
    previous_snapshot["controller_config"] = {"kp": 0.2}
    new_snapshot = _snapshot()
    new_snapshot["controller_config"] = {"kp": 0.2, "ki": 5.0}

    previous = _write_run(tmp_path, previous_snapshot, name="previous")
    new = _write_run(tmp_path, new_snapshot, name="new")

    document = build_change_set(new, previous)

    assert document["parameters"] == [
        {
            "section": "controller",
            "name": "ki",
            "before": None,
            "after": 5.0,
            "delta": None,
            "ratio": None,
        }
    ]


def test_cli_rejects_a_path_that_is_not_a_run_directory(tmp_path, capsys):
    previous = _write_run(tmp_path, _snapshot(), name="previous")
    missing = tmp_path / "missing"
    not_a_directory = tmp_path / "notes.txt"
    not_a_directory.write_text("not a run", encoding="utf-8")

    for target in (missing, not_a_directory):
        exit_code = main(
            ["change-set", str(target), "--previous", str(previous), "--json"]
        )
        payload = json.loads(capsys.readouterr().out)
        assert exit_code == 2
        assert payload["schema"] == REJECTION_SCHEMA
        assert payload["status"] == "RUN_INSPECTION_REJECTED"
        assert payload["error_code"] == "run_inspection_rejected"
        assert payload["scope"] == "change_set"
        with pytest.raises(ChangeSetError):
            build_change_set(target, previous)


def test_the_default_output_is_a_human_summary(tmp_path, capsys):
    previous = _write_run(tmp_path, _snapshot(), name="previous")
    changed = _snapshot()
    changed["plant_config"]["capacitance_f"] = 220e-6
    new = _write_run(tmp_path, changed, name="new")

    exit_code = main(["change-set", str(new), "--previous", str(previous)])
    text = capsys.readouterr().out

    assert exit_code == 0
    assert "from -> to:" in text
    assert "run-a" in text
    assert "parameters: 1 changed" in text
    assert "plant.capacitance_f" in text
    assert "components: not compared" in text
    assert "nets: 0 added, 0 removed" in text
    assert "schedule: unchanged" in text
    assert "unsupported: none" in text
    # The summary is a reading of the envelope, never a second implementation.
    assert text.strip().endswith("unsupported: none")
