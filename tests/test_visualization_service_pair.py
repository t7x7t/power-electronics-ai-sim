"""Read-only ``/v1/runs/<id>/pair`` route on the visualization service.

The route nests the unchanged ``pe-sim.change-set.v1`` document and adds a
verbatim projection of both sides' recorded conclusions.  These checks pin what
a consumer relies on: the envelope label, the projection being a copy rather
than a second reading, the deliberate asymmetry between the two sides (the
current package is strict, the paired earlier one is best-effort), the ``409``
/ ``404`` split, and byte-identical run directories afterwards.

The packages are produced by the real runner instead of being copied from a
fixture: pairing needs a manifest ``created_at`` strictly earlier than the
newer run's, and the manifest is written with whole-second resolution, so the
only honest way to get two distinct timestamps is to let two second-separated
runs happen.  That sleep is the single clock dependency in this file.
"""

from __future__ import annotations

import hashlib
import json
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
import time

import pytest

from pe_sim.contracts import ExperimentSpec, Timebase
from pe_sim.run_summary import build_run_summary
from pe_sim.runtime import FakePIController, FakePlant, Runner
from pe_sim.visualization_service import SERVICE_SCHEMA, create_server


EXPERIMENT = "buck-pair"

#: The manifest records ``created_at`` in whole seconds; the pairing rule needs
#: a strictly earlier timestamp, so the two runs cannot start in one second.
_ONE_SECOND = 1.05


def _run(root: Path, run_id: str, *, capacitance_f: float) -> Path:
    """Produce one published package with the real runner."""

    spec = ExperimentSpec(
        EXPERIMENT,
        run_id,
        "fake",
        "pi",
        Timebase(duration_s=0.002, control_period_s=0.001),
        output_dir=str(root),
        plant_config={"capacitance_f": capacitance_f},
        controller_config={"kp": 0.2},
    )
    result = Runner().run(spec, FakePlant(), FakePIController(kp=0.2))
    assert result.status in {"QUALIFIED", "RUN_OK"}, result.status
    return Path(result.run_dir)


def _serve(root: Path):
    server = create_server(root, "127.0.0.1", 0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _stop(server, thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


@pytest.fixture(scope="module")
def paired_root(tmp_path_factory):
    """A newer run and one strictly earlier sibling of the same experiment."""

    root = tmp_path_factory.mktemp("runs-pair")
    _run(root, "earlier-run", capacitance_f=470e-6)
    time.sleep(_ONE_SECOND)
    _run(root, "later-run", capacitance_f=220e-6)
    return root


@pytest.fixture
def paired_service(paired_root):
    server, thread = _serve(paired_root)
    yield server, paired_root
    _stop(server, thread)


@pytest.fixture
def single_service(tmp_path):
    """One run with no sibling, so there is nothing to pair against."""

    root = tmp_path / "runs"
    root.mkdir()
    _run(root, "only-run", capacitance_f=470e-6)
    server, thread = _serve(root)
    yield server, root
    _stop(server, thread)


def _raw(server, method, path):
    conn = HTTPConnection("127.0.0.1", server.server_address[1], timeout=20)
    conn.request(method, path)
    response = conn.getresponse()
    status, body = response.status, response.read()
    conn.close()
    return status, body


def _json(raw):
    return json.loads(raw) if raw else None


def _tree_state(root: Path) -> dict[str, str]:
    state: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            state[path.relative_to(root).as_posix()] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    return state


def test_the_pair_route_nests_the_change_set_and_labels_itself(paired_service):
    server, _ = paired_service
    status, body = _raw(server, "GET", "/v1/runs/later-run/pair")
    payload = _json(body)

    assert status == 200
    assert payload["schema_version"] == SERVICE_SCHEMA
    assert payload["plane"] == "pair"
    assert payload["is_evidence"] is False
    assert payload["change"]["schema"] == "pe-sim.change-set.v1"
    assert payload["change"]["pairing"]["rule"] == "auto_previous_same_experiment"
    assert payload["change"]["from"]["run_id"] == "earlier-run"
    assert payload["change"]["to"]["run_id"] == "later-run"
    assert "error" not in payload


def test_both_sides_are_a_field_for_field_projection_of_the_run_summary(
    paired_service,
):
    server, root = paired_service
    status, body = _raw(server, "GET", "/v1/runs/later-run/pair")
    payload = _json(body)

    assert status == 200
    for side, run_id in (("from", "earlier-run"), ("to", "later-run")):
        summary = build_run_summary(root / run_id)
        projected = payload["sides"][side]
        assert projected["run_id"] == summary["run_id"]
        assert projected["status"] == summary["status"]
        assert projected["claim"]["conclusion"] == summary["claim"]["conclusion"]
        assert projected["claim"]["narrowed_by"] == list(
            summary["claim"].get("narrowed_by") or []
        )
        assert projected["evidence"]["level"] == summary["evidence"]["level"]
        assert projected["qualification"]["level"] == summary["qualification"]["level"]
        acceptance = summary.get("acceptance")
        assert projected["acceptance"]["verdict"] == (
            acceptance.get("verdict") if isinstance(acceptance, dict) else None
        )
        # The projection adds nothing: exactly these keys, no derived verdict.
        assert set(projected) == {
            "run_id",
            "status",
            "claim",
            "evidence",
            "qualification",
            "acceptance",
            "acceptance_reason",
            # Integrity travels verbatim from the same summary, so a reader
            # can see that a side is (or is not) the package it claims to be.
            "package",
        }
        package = summary["package"]
        assert projected["package"]["integrity"] == package["integrity"] == "ok"
        assert projected["package"]["problems"] == list(package["problems"]) == []


def test_the_current_side_is_always_present_and_carries_no_reason(paired_service):
    server, _ = paired_service
    status, body = _raw(server, "GET", "/v1/runs/later-run/pair")
    payload = _json(body)

    assert status == 200
    assert payload["sides"]["to"]["run_id"] == "later-run"
    assert payload["sides"]["from_reason"] is None


def test_an_unreadable_previous_package_is_stated_not_fatal(paired_service):
    server, root = paired_service
    # The previous package is still readable enough to *pair* with (its
    # snapshot and manifest survive) but no longer enough to summarize.
    (root / "earlier-run" / "samples.json").unlink()

    status, body = _raw(server, "GET", "/v1/runs/later-run/pair")
    payload = _json(body)

    assert status == 200, payload
    assert payload["change"]["from"]["run_id"] == "earlier-run"
    assert payload["sides"]["from"] is None
    assert payload["sides"]["from_reason"], (
        "an unreadable previous package must say why, not disappear"
    )
    assert payload["sides"]["to"]["run_id"] == "later-run"


def test_a_run_without_an_earlier_sibling_is_409_not_422(single_service):
    server, _ = single_service
    status, body = _raw(server, "GET", "/v1/runs/only-run/pair")
    payload = _json(body)

    assert status == 409
    assert payload["error"]["code"] == "no_previous_run"
    assert "--previous" in payload["error"]["message"]


def test_unknown_run_returns_run_not_found(paired_service):
    server, _ = paired_service
    status, body = _raw(server, "GET", "/v1/runs/no-such-run/pair")

    assert status == 404
    assert _json(body)["error"]["code"] == "run_not_found"


def test_the_pair_read_does_not_change_the_run_directories(paired_service):
    server, root = paired_service
    before = _tree_state(root)

    status, _ = _raw(server, "GET", "/v1/runs/later-run/pair")

    assert status == 200
    assert _tree_state(root) == before
