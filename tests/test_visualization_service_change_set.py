"""Read-only ``/v1/runs/<id>/change-set`` route on the visualization service.

The route is a projection of :func:`pe_sim.change_set.build_change_set` for a
run directory inside the served runs root, with the ``from`` side paired
automatically against the most recent strictly earlier sibling recording the
same ``experiment_id``.  These checks pin the parts a consumer relies on: the
envelope label, field-for-field equality with the library function (no
recomputation in the service), the pairing rule and the ``from`` run, the
``409 no_previous_run`` split from the ``422 invalid_run`` catch-all, ``404``
for an unknown or misnamed run, discovery registration, and byte-identical
run directories afterwards.

The server/request helpers and the byte-stability helper mirror
``tests/test_visualization_service_summary.py`` on purpose: one idiom for
"start a server on port 0 and read it over ``http.client``".
"""

from __future__ import annotations

import hashlib
import json
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

import pytest

from pe_sim.artifacts import artifact_index, manifest_digest, package_digest
from pe_sim.change_set import CHANGE_SET_SCHEMA, build_change_set
from pe_sim.visualization_service import create_server


EXPERIMENT = "buck-sibling"


def _snapshot(run_id: str, experiment_id: str, *, inductance_h: float = 1e-4) -> dict:
    """Only the keys change-set classifies; nothing else is needed to diff."""

    return {
        "schema_version": "0.2",
        "run_id": run_id,
        "experiment_id": experiment_id,
        "plant_config": {"inductance_h": inductance_h, "capacitance_f": 470e-6},
        "controller_config": {"kp": 0.2},
        "timebase": {"control_period_s": 1e-5, "duration_s": 2e-3},
        "input_schedule": [],
    }


def _write_run(
    root: Path,
    name: str,
    *,
    run_id: str | None = None,
    experiment_id: str = EXPERIMENT,
    created_at: str = "2026-01-01T00:00:00Z",
    inductance_h: float = 1e-4,
) -> Path:
    """One *published* run package carrying exactly the documents these checks need.

    The route refuses anything that does not pass the publication gate
    (``docs/26`` section 3.2), so a hand-written manifest is not enough: the
    derived digests are computed here the same way the writers compute them.
    """

    run = root / name
    run.mkdir(parents=True, exist_ok=True)
    (run / "config.snapshot.json").write_text(
        json.dumps(
            _snapshot(run_id or name, experiment_id, inductance_h=inductance_h),
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    (run / "samples.json").write_text(
        json.dumps(
            [
                {"time_s": 0.0, "vout": 0.0},
                {"time_s": 1e-3, "vout": 0.5},
                {"time_s": 2e-3, "vout": 1.0},
            ],
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    recorded_run_id = run_id or name
    (run / ".run-state.json").write_text(
        json.dumps({"status": "PUBLISHED", "run_id": recorded_run_id}, sort_keys=True),
        encoding="utf-8",
    )
    manifest: dict = {
        "run_id": recorded_run_id,
        "experiment_id": experiment_id,
        "created_at": created_at,
    }
    manifest["artifacts"] = artifact_index(run)
    manifest["manifest_sha256"] = manifest_digest(manifest)
    manifest["package_sha256"] = package_digest(run, manifest)
    manifest["hashes"] = {
        "manifest_sha256": manifest["manifest_sha256"],
        "package_sha256": manifest["package_sha256"],
    }
    (run / "manifest.json").write_text(
        json.dumps(manifest, sort_keys=True), encoding="utf-8"
    )
    return run


def _serve(root: Path):
    server = create_server(root, "127.0.0.1", 0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _stop(server, thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


@pytest.fixture
def paired_service(tmp_path):
    """``later-run`` has one strictly earlier sibling of the same experiment."""

    root = tmp_path / "runs"
    root.mkdir()
    _write_run(root, "earlier-run", created_at="2026-01-01T00:00:00Z")
    _write_run(
        root,
        "later-run",
        created_at="2026-01-02T00:00:00Z",
        inductance_h=2e-4,
    )
    server, thread = _serve(root)
    yield server, root
    _stop(server, thread)


@pytest.fixture
def unpaired_service(tmp_path):
    """Only a sibling of a different experiment exists."""

    root = tmp_path / "runs"
    root.mkdir()
    _write_run(root, "boost-run", experiment_id="boost", created_at="2026-01-01T00:00:00Z")
    _write_run(root, "later-run", created_at="2026-01-02T00:00:00Z")
    server, thread = _serve(root)
    yield server, root
    _stop(server, thread)


def _raw(server, method, path):
    conn = HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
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


def test_change_set_route_pairs_the_most_recent_earlier_sibling(paired_service):
    server, _ = paired_service
    status, body = _raw(server, "GET", "/v1/runs/later-run/change-set")
    assert status == 200
    document = _json(body)
    assert document["schema"] == CHANGE_SET_SCHEMA == "pe-sim.change-set.v1"
    assert document["schema_version"] == 1
    assert document["is_evidence"] is False
    assert document["pairing"]["rule"] == "auto_previous_same_experiment"
    assert document["from"]["run_id"] == "earlier-run"
    assert document["to"]["run_id"] == "later-run"
    assert [(row["section"], row["name"]) for row in document["parameters"]] == [
        ("plant", "inductance_h")
    ]
    assert document["parameters"][0]["delta"] == pytest.approx(1e-4)
    assert document["parameters"][0]["ratio"] == pytest.approx(2.0)
    assert "error" not in document


def test_change_set_is_a_field_for_field_projection_of_build_change_set(paired_service):
    server, root = paired_service
    status, body = _raw(server, "GET", "/v1/runs/later-run/change-set")
    assert status == 200
    # The service only projects the envelope; it must not derive its own copy.
    assert _json(body) == build_change_set(root / "later-run")


def test_only_a_different_experiment_sibling_is_409_not_422(unpaired_service):
    server, _ = unpaired_service
    status, body = _raw(server, "GET", "/v1/runs/later-run/change-set")
    payload = _json(body)
    assert status == 409
    assert payload["schema_version"] == "pe-sim.visualization-service.v1"
    assert payload["error"]["code"] == "no_previous_run"
    # The library message is the honest reason; it must ask for --previous.
    assert "--previous" in payload["error"]["message"]


def test_directory_that_is_not_a_run_package_is_422_not_500(unpaired_service):
    server, root = unpaired_service
    (root / "plain-dir").mkdir()
    (root / "plain-dir" / "notes.txt").write_text("not a package", encoding="utf-8")
    status, body = _raw(server, "GET", "/v1/runs/plain-dir/change-set")
    payload = _json(body)
    # The publication gate runs before pairing, so "this is not a package" is
    # the same ``422 invalid_run`` every other run route answers.  ``409``
    # stays reserved for "it is a package, but there is nothing to compare".
    assert status == 422
    assert payload["error"]["code"] == "invalid_run"


def test_unknown_run_returns_run_not_found(paired_service):
    server, _ = paired_service
    status, body = _raw(server, "GET", "/v1/runs/no-such-run/change-set")
    assert status == 404
    assert _json(body)["error"]["code"] == "run_not_found"


def test_recorded_identity_must_match_the_requested_directory(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    _write_run(root, "old-buck", created_at="2026-01-01T00:00:00Z")
    # A readable snapshot whose recorded run_id differs from its directory.
    _write_run(
        root,
        "misnamed",
        run_id="recorded-id",
        created_at="2026-01-02T00:00:00Z",
    )
    server, thread = _serve(root)
    try:
        status, body = _raw(server, "GET", "/v1/runs/misnamed/change-set")
        assert status == 404
        assert _json(body)["error"]["code"] == "run_not_found"
    finally:
        _stop(server, thread)


def test_discovery_advertises_the_change_set_schema(paired_service):
    server, _ = paired_service
    status, body = _raw(server, "GET", "/v1/discovery")
    discovery = _json(body)
    assert status == 200
    assert discovery["inspection_schemas"]["change_set"] == "pe-sim.change-set.v1"
    # The change set is an inspection surface, not a visualization contract.
    assert set(discovery["contract_schemas"]) == {"topology", "trace", "outputs"}


def test_change_set_read_does_not_change_the_run_directories(paired_service):
    server, root = paired_service
    before = _tree_state(root)
    status, _ = _raw(server, "GET", "/v1/runs/later-run/change-set")
    assert status == 200
    # Byte hashes, not mtimes: reading may touch access times, and a hash is
    # the idiom both this file family and tests/test_change_set.py already use.
    assert _tree_state(root) == before
