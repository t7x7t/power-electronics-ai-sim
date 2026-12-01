"""The shipped solve path must match its checked-in review pin."""

from __future__ import annotations

import pytest

from pe_sim import identity
from pe_sim.identity import (
    REVIEW_IDENTITIES_SCHEMA,
    controller_baseline,
    controller_digest,
    controller_sources,
    implementation_digest,
    implementation_sources,
    load_reviewed_identities,
    review_status,
)
from pe_sim.backends.ngspice_plants import NgspiceBuckPlant


def _plant(**overrides) -> NgspiceBuckPlant:
    values = {"solver_callable": lambda netlist: None, "control_period_s": 10e-6}
    values.update(overrides)
    return NgspiceBuckPlant(**values)


def test_solve_path_sources_are_declared_and_hashed():
    sources = implementation_sources("ngspice-buck")

    assert set(sources) == {
        "ngspice_plants.py",
        "netlist.py",
        "netlist_builder.py",
        "process.py",
        "settings.py",
        "wrdata.py",
    }
    assert all(len(digest) == 64 for digest in sources.values())
    assert implementation_digest("ngspice-buck") == implementation_digest("ngspice-buck")


def test_shipped_ngspice_adapter_matches_the_review_pin():
    status = review_status("ngspice-buck")

    assert status["status"] == "reviewed", status
    assert status["reviewed_implementation_sha256"] == implementation_digest("ngspice-buck")


def test_review_pin_document_has_the_expected_schema():
    document = load_reviewed_identities()

    assert document["schema"] == REVIEW_IDENTITIES_SCHEMA
    assert "ngspice-buck" in document["backends"]


# ---------------------------------------------------------------------------
# The controller source baseline: a drift alarm, not an approval
# ---------------------------------------------------------------------------


def test_the_controller_baseline_matches_the_shipped_pin():
    status = controller_baseline()

    # Shipped state: the sources hash to the value that was written down.  That
    # the baseline is *also* signed is a separate fact, checked where the
    # signature itself is verified (tests/test_controller_signoff.py); pinning
    # one particular value here only made the test fail when the owner signed.
    assert status["status"] in {"baseline_only", "review_stale", "reviewed"}
    assert status["implementation_sha256"] == status["baseline_sha256"]
    assert len(status["implementation_sha256"]) == 64
    assert status["recorded_at"]
    assert status["recorded_by"]
    # The one invariant worth pinning here: only the signed state reads as one.
    assert status["reviewed"] is (status["status"] == "reviewed")


def test_the_controller_digest_is_stable_and_covers_the_declared_files():
    assert controller_digest() == controller_digest()
    assert set(controller_sources()) == {
        "controllers.py",
        "builtin_controllers.py",
        "controller_registry.py",
    }


def test_drift_is_reported_when_the_recorded_digest_differs(monkeypatch):
    monkeypatch.setattr(
        identity,
        "load_reviewed_identities",
        lambda: {
            "schema": REVIEW_IDENTITIES_SCHEMA,
            "backends": {},
            "controller_module": {"implementation_sha256": "0" * 64},
        },
    )

    status = controller_baseline()

    assert status["status"] == "drift"
    assert status["reviewed"] is False
    assert status["baseline_sha256"] == "0" * 64


def test_an_absent_controller_section_is_not_pinned(monkeypatch):
    monkeypatch.setattr(
        identity,
        "load_reviewed_identities",
        lambda: {"schema": REVIEW_IDENTITIES_SCHEMA, "backends": {}},
    )

    status = controller_baseline()

    assert status["status"] == "not_pinned"
    assert status["baseline_sha256"] is None


def test_a_signed_record_reads_as_reviewed(monkeypatch):
    digest = controller_digest()
    monkeypatch.setattr(
        identity,
        "load_reviewed_identities",
        lambda: {
            "schema": REVIEW_IDENTITIES_SCHEMA,
            "backends": {},
            "controller_module": {
                "implementation_sha256": digest,
                "reviewed": True,
                "reviewer": "project maintainer",
                "acceptance_ids": ["stage16"],
            },
        },
    )

    status = controller_baseline()

    assert status["status"] == "reviewed"
    assert status["reviewed"] is True
    assert status["reviewer"] == "project maintainer"
    assert status["acceptance_ids"] == ["stage16"]


def test_plant_identity_reports_the_same_review_status():
    implementation = _plant().manifest_identity()["implementation"]

    assert implementation["sha256"] == implementation_digest("ngspice-buck")
    assert implementation["review"]["status"] == "reviewed"


def test_a_non_integer_control_ratio_is_accepted_after_the_phase_parameter():
    # ADR 0004 step 2: the carrier phase is a solve-segment parameter, so the
    # old integer-multiple restriction is gone.  The period is still validated.
    plant = _plant(control_period_s=25e-6, switching_frequency_hz=100e3)
    assert plant.control_period_s == pytest.approx(25e-6)

    with pytest.raises(ValueError, match="positive"):
        _plant(control_period_s=0.0, switching_frequency_hz=100e3)


def test_preview_netlist_does_not_invoke_the_solver():
    calls: list[str] = []
    plant = _plant(solver_callable=lambda netlist: calls.append(netlist))
    plant.reset({})

    text = plant.preview_netlist(duty=0.4)

    assert "V1 vin 0 DC" in text
    assert ".tran" in text
    assert calls == []


def test_unknown_backend_has_no_declared_solve_path():
    with pytest.raises(KeyError):
        implementation_digest("xyce")
