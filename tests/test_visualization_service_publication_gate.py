"""Every served run route refuses a package that does not verify as published.

``docs/26`` section 3.2 states the precondition once, for the whole service: a
run is served only when its manifest and ``.run-state.json`` identify a
published run, its artifact index matches the directory, and both recorded
digests recompute.

Only ``/parameters`` and ``/review`` used to enforce it, because their readers
raise on an invalid package.  ``/summary``, ``/change-set`` and ``/pair``
delegated to ``build_run_summary``, which deliberately describes whatever it is
handed, so a package whose state marker still said ``RUNNING`` -- or whose
files no longer matched the recorded digests -- was served as if it were a
published record.  ``_verified_run_dir`` is now the single gate; this file pins
that all five inspection routes answer the same ``422 invalid_run`` and that
discovery never advertises such a run.
"""

from __future__ import annotations

import json
from http.client import HTTPConnection
from pathlib import Path
import shutil
from threading import Thread

import pytest

from pe_sim.contracts import ExperimentSpec, Timebase
from pe_sim.runtime import FakePIController, FakePlant, Runner
from pe_sim.visualization_service import create_server


RUN_ID = "gate-run"

#: The five inspection routes that describe a run's own content or conclusion.
INSPECTION_ROUTES = ("summary", "change-set", "pair", "parameters", "review")


@pytest.fixture(scope="module")
def published(tmp_path_factory) -> Path:
    """One package the real runner published, used as the pristine source."""

    root = tmp_path_factory.mktemp("gate-source")
    spec = ExperimentSpec(
        "buck-gate",
        RUN_ID,
        "fake",
        "pi",
        Timebase(duration_s=0.002, control_period_s=0.001),
        output_dir=str(root),
        plant_config={"capacitance_f": 470e-6},
        controller_config={"kp": 0.2},
    )
    result = Runner().run(spec, FakePlant(), FakePIController(kp=0.2))
    assert result.status in {"QUALIFIED", "RUN_OK"}, result.status
    return Path(result.run_dir)


def _serve_source(tmp_path: Path, source: Path):
    """Copy the pristine package into a fresh runs root and serve it."""

    root = tmp_path / "runs"
    root.mkdir()
    run = root / RUN_ID
    shutil.copytree(source, run)
    server = create_server(root, "127.0.0.1", 0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, root, run


def _stop(server, thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def _raw(server, path):
    conn = HTTPConnection("127.0.0.1", server.server_address[1], timeout=20)
    conn.request("GET", path)
    response = conn.getresponse()
    status, body = response.status, response.read()
    conn.close()
    return status, body


def _json(raw):
    return json.loads(raw) if raw else None


def _write_state(run: Path, status: str) -> None:
    (run / ".run-state.json").write_text(
        json.dumps({"status": status, "run_id": RUN_ID}, sort_keys=True),
        encoding="utf-8",
    )


def test_an_unpublished_package_is_refused_by_every_inspection_route(
    tmp_path, published
):
    server, thread, _root, run = _serve_source(tmp_path, published)
    try:
        # The copy serves normally; the only change below is the state marker.
        status, _ = _raw(server, f"/v1/runs/{RUN_ID}/summary")
        assert status == 200

        _write_state(run, "RUNNING")

        for route in INSPECTION_ROUTES:
            status, body = _raw(server, f"/v1/runs/{RUN_ID}/{route}")
            assert status == 422, (route, status, body)
            payload = _json(body)
            assert payload["error"]["code"] == "invalid_run", route
            # The reader's own reason is surfaced, not a generic message.
            assert "PUBLISHED" in payload["error"]["message"], route
    finally:
        _stop(server, thread)


def test_a_package_whose_files_no_longer_match_its_digests_is_refused(
    tmp_path, published
):
    server, thread, _root, run = _serve_source(tmp_path, published)
    try:
        snapshot = json.loads((run / "config.snapshot.json").read_text(encoding="utf-8"))
        # A different but perfectly valid value: the JSON still parses, so only
        # the recorded ``package_sha256`` can notice the edit.
        snapshot["plant_config"]["capacitance_f"] = 220e-6
        (run / "config.snapshot.json").write_text(
            json.dumps(snapshot, sort_keys=True), encoding="utf-8"
        )

        for route in INSPECTION_ROUTES:
            status, body = _raw(server, f"/v1/runs/{RUN_ID}/{route}")
            assert status == 422, (route, status, body)
            payload = _json(body)
            assert payload["error"]["code"] == "invalid_run", route
            assert "package_sha256" in payload["error"]["message"], route
    finally:
        _stop(server, thread)


def test_discovery_never_advertises_a_refused_run(tmp_path, published):
    server, thread, _root, run = _serve_source(tmp_path, published)
    try:
        _write_state(run, "RUNNING")

        status, body = _raw(server, "/v1/discovery")
        assert status == 200
        # Discovery applies a stricter gate of its own (it also needs the three
        # visualization contracts), so the invariant pinned here is one-way and
        # that is exactly the invariant that matters: a run the routes refuse
        # is never advertised as one a consumer may fetch.
        assert [entry["run_id"] for entry in _json(body)["runs"]] == []
    finally:
        _stop(server, thread)


def test_refusing_a_run_leaves_the_service_answerable(tmp_path, published):
    server, thread, _root, run = _serve_source(tmp_path, published)
    try:
        _write_state(run, "RUNNING")

        refused, _ = _raw(server, f"/v1/runs/{RUN_ID}/summary")
        healthy, body = _raw(server, "/health")

        assert refused == 422
        # A refusal is about the package, never about the service: a consumer
        # must still be able to tell the two apart.
        assert healthy == 200
        assert _json(body)["status"] == "ok"
    finally:
        _stop(server, thread)
