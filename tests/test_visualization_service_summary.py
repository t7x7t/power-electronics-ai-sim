"""Read-only ``/v1/runs/<id>/summary`` route on the visualization service.

The route is a projection of :func:`pe_sim.run_summary.build_run_summary` for
an already published package.  These checks pin the parts a consumer relies
on: the envelope label, the absence of an evidence claim, field-for-field
equality with the library function (no recomputation in the service), the
shared rejection paths (404 / 422, never 500), byte stability, the read-only
write-method behaviour, discovery registration, and a package that is
byte-identical afterwards.
"""

from __future__ import annotations

import hashlib
import json
from http.client import HTTPConnection
from pathlib import Path
import shutil
from threading import Thread

import pytest

from pe_sim.run_summary import RUN_SUMMARY_SCHEMA, build_run_summary
from pe_sim.visualization_service import create_server


FIXTURE = Path(__file__).parent / "fixtures" / "visualization_service" / "buck-contract-fixture"
RUN_ID = FIXTURE.name


@pytest.fixture
def service(tmp_path):
    root = tmp_path / "runs"
    root.mkdir()
    run = root / RUN_ID
    shutil.copytree(FIXTURE, run)
    server = create_server(root, "127.0.0.1", 0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, root, run
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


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
            state[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return state


def test_summary_route_serves_the_documented_envelope(service):
    server, _, _ = service
    status, body = _raw(server, "GET", f"/v1/runs/{RUN_ID}/summary")
    payload = _json(body)
    assert status == 200
    assert payload["schema"] == RUN_SUMMARY_SCHEMA == "pe-sim.run-summary.v1"
    assert payload["schema_version"] == 1
    assert payload["is_evidence"] is False
    assert payload["run_id"] == RUN_ID
    assert "error" not in payload


def test_summary_is_a_field_for_field_projection_of_build_run_summary(service):
    server, _, run = service
    status, body = _raw(server, "GET", f"/v1/runs/{RUN_ID}/summary")
    assert status == 200
    # The service only projects the envelope; it must not derive its own copy.
    assert _json(body) == build_run_summary(run)


def test_unknown_run_returns_run_not_found(service):
    server, _, _ = service
    status, body = _raw(server, "GET", "/v1/runs/no-such-run/summary")
    assert status == 404
    assert _json(body)["error"]["code"] == "run_not_found"


@pytest.mark.parametrize("segment", ("..%2F..%2Fetc", "%2e%2e", ".."))
def test_traversal_is_rejected_without_reading_outside_the_root(service, segment, tmp_path):
    server, root, _ = service
    sentinel = tmp_path / "outside-secret.json"
    sentinel.write_text(json.dumps({"token": "outside-root-sentinel"}), encoding="utf-8")
    status, body = _raw(server, "GET", f"/v1/runs/{segment}/summary")
    # The shared ``_safe_run_dir`` guard answers 400 ``invalid_run_id`` for a
    # decoded separator or ``..``; the route never reaches the package reader.
    assert status in {400, 404, 422}
    assert _json(body)["error"]["code"] in {"invalid_run_id", "invalid_run", "run_not_found"}
    assert b"outside-root-sentinel" not in body


def test_directory_that_is_not_a_run_package_is_422_not_500(service):
    server, root, _ = service
    (root / "plain-dir").mkdir()
    (root / "plain-dir" / "notes.txt").write_text("not a package", encoding="utf-8")
    status, body = _raw(server, "GET", "/v1/runs/plain-dir/summary")
    assert status == 422
    assert _json(body)["error"]["code"] == "invalid_run"


def test_two_gets_return_the_same_bytes(service):
    server, _, _ = service
    first_status, first = _raw(server, "GET", f"/v1/runs/{RUN_ID}/summary")
    second_status, second = _raw(server, "GET", f"/v1/runs/{RUN_ID}/summary")
    assert first_status == second_status == 200
    assert first == second


@pytest.mark.parametrize("method", ("POST", "PUT", "DELETE"))
def test_summary_route_rejects_write_methods(service, method):
    server, _, _ = service
    status, body = _raw(server, method, f"/v1/runs/{RUN_ID}/summary")
    assert status == 405
    assert _json(body)["error"]["code"] == "read_only"


def test_discovery_advertises_the_summary_schema(service):
    server, _, _ = service
    status, body = _raw(server, "GET", "/v1/discovery")
    discovery = _json(body)
    assert status == 200
    assert discovery["inspection_schemas"]["summary"] == "pe-sim.run-summary.v1"
    assert discovery["inspection_schemas"]["parameters"] == "pe-sim.parameter-view.v1"
    assert discovery["inspection_schemas"]["claim"] == "pe-sim.claim.v1"
    assert discovery["inspection_schemas"]["review"] == "pe-sim.run-review.v1"


def test_summary_read_does_not_change_the_package(service):
    server, _, run = service
    before = _tree_state(run)
    status, _ = _raw(server, "GET", f"/v1/runs/{RUN_ID}/summary")
    assert status == 200
    assert _tree_state(run) == before
