"""Read-only configuration diff between two run directories.

``config.snapshot.json`` is the complete ``ExperimentSpec`` a run recorded, so
two of them can be compared without importing a Plant, a Controller, or a
solver.  This module turns that comparison into one envelope
(``pe-sim.change-set.v1``) that answers "what changed between these two runs":

- ``parameters[]``: one row per recorded value that actually differs, with the
  arithmetic ``delta`` and ``ratio`` when both sides are numbers;
- ``components`` / ``nets``: structural changes read from a recorded
  ``TopologyDescriptor`` when one is available;
- ``schedule``: whether the input schedule changed, and how many events each
  side recorded;
- ``unclassified[]``: every differing top-level key this module does not
  classify, so no difference is ever dropped silently;
- ``unsupported``: a reason instead of an empty diff when either side did not
  record a configuration at all;
- ``pairing``: how the ``from`` side was chosen - explicitly, or by the one
  rule this module may apply on its own (the most recent strictly earlier
  sibling run recording the same ``experiment_id``; a tie is refused, never
  broken by directory name).

What this module does **not** do:

- it does **not** verify package integrity; hashes, artifact indexes and
  provenance are ``pe-sim inspect-run``'s job, and this view is not evidence
  (``is_evidence`` is always ``false``);
- it does **not** write into either run directory, not even a cache file,
  because any write would change the package's ``package_sha256``;
- it does **not** infer parameter differences from a ``TopologyDescriptor``
  fingerprint: the fingerprint changes for every edit, so it can say *that*
  something changed but never *which* component or parameter, and using it
  would be a guess dressed as a diff;
- it does **not** guess missing data: a missing or unreadable document is
  reported as ``unsupported``/``null`` with a reason, and an unknown value is
  never filled with ``0`` or ``1``;
- it does **not** require ``manifest.json``; run identity is copied from the
  snapshot first and only read from the manifest when the snapshot lacks it;
- it does **not** search a configured runs root (``run_store.discovery_root``)
  when ``previous_run_dir`` is omitted: the scan stays inside
  ``new_run_dir``'s parent, so the answer depends only on the path the caller
  named, not on ``PE_SIM_RUNS_ROOT`` or the working directory.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from .jsonutil import json_safe, stable_sha256
from .topology import TopologyComponent, TopologyDescriptor


#: Schema tag for the envelope returned by ``pe-sim change-set``.
CHANGE_SET_SCHEMA = "pe-sim.change-set.v1"

#: Envelope version.  Only a change in the *meaning* of a key bumps it; adding
#: a key does not, because clients must tolerate unknown keys.
CHANGE_SET_SCHEMA_VERSION = 1

#: The classified parameter sections, in fixed order, and the snapshot key each
#: one is read from.  Any other recorded key is reported under ``unclassified``.
PARAMETER_SECTIONS: tuple[tuple[str, str], ...] = (
    ("plant", "plant_config"),
    ("controller", "controller_config"),
    ("timebase", "timebase"),
)

_SCHEDULE_KEY = "input_schedule"
_CLASSIFIED_KEYS = frozenset(key for _, key in PARAMETER_SECTIONS) | {_SCHEDULE_KEY}
_CONFIG_SNAPSHOT = "config.snapshot.json"
_MANIFEST = "manifest.json"
_TOPOLOGY = "topology.json"
_COMPONENT_FIELDS = ("kind", "model_id", "symbol_id")


class _Absent:
    """Sentinel for "this side did not record the value at all".

    It is distinct from ``None`` on purpose: a recorded JSON ``null`` and a
    missing key are different facts, and only the recorded one may be printed
    as a value.
    """

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "ABSENT"


_ABSENT = _Absent()


class ChangeSetError(ValueError):
    """Raised when a run path cannot be read as a directory at all."""


# ---------------------------------------------------------------------------
# Small canonical-encoding helpers
# ---------------------------------------------------------------------------


def _text(value: Any) -> str | None:
    """Return a recorded non-empty string, never a coerced one."""

    return value if isinstance(value, str) and value else None


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_finite(value: Any) -> bool:
    return _is_number(value) and math.isfinite(float(value))


def _same_value(before: Any, after: Any) -> bool:
    """Decide whether two recorded values are the same.

    Numbers are compared numerically, so an integer ``1`` and a float ``1.0``
    are the same recorded value rather than a "change" with ``delta`` 0.  Every
    other value is compared through the project's canonical JSON encoding,
    which normalises mapping key order and turns non-finite floats into
    ``null``.
    """

    if before is _ABSENT or after is _ABSENT:
        return before is after
    if _is_finite(before) and _is_finite(after):
        return float(before) == float(after)
    return stable_sha256(before) == stable_sha256(after)


def _recorded(value: Any) -> Any:
    """Return the JSON-safe view of a recorded value; ``_ABSENT`` becomes null."""

    return None if value is _ABSENT else json_safe(value)


def _read_json(path: Path) -> tuple[Any, str | None]:
    """Read one JSON document, reporting *why* it could not be read."""

    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _ABSENT, "missing"
    except (OSError, UnicodeDecodeError):
        return _ABSENT, "unreadable"
    try:
        return json.loads(text), None
    except json.JSONDecodeError:
        return _ABSENT, "unreadable"


def _directory(path: str | Path, description: str) -> Path:
    directory = Path(path).expanduser().resolve()
    if not directory.exists():
        raise ChangeSetError(f"{description} run directory does not exist: {directory}")
    if not directory.is_dir():
        raise ChangeSetError(f"{description} run path is not a directory: {directory}")
    return directory


# ---------------------------------------------------------------------------
# Reading one side
# ---------------------------------------------------------------------------


def _load_snapshot(run_dir: Path) -> tuple[Any, str | None]:
    """Return the recorded configuration, or the reason there is none."""

    document, problem = _read_json(run_dir / _CONFIG_SNAPSHOT)
    if problem is not None:
        return _ABSENT, problem
    if not isinstance(document, Mapping):
        return _ABSENT, "not_an_object"
    return document, None


def _side_identity(run_dir: Path, snapshot: Any) -> dict[str, Any]:
    """Return ``run_id``, ``experiment_id`` and the configuration digest.

    The snapshot is what the run was actually configured with, so it wins; the
    manifest is only consulted for a field the snapshot did not record.  A
    value neither document records stays ``null`` instead of being guessed from
    the directory name.
    """

    identity: dict[str, Any] = {
        "run_id": None,
        "experiment_id": None,
        "config_digest": None,
    }
    if isinstance(snapshot, Mapping):
        identity["run_id"] = _text(snapshot.get("run_id"))
        identity["experiment_id"] = _text(snapshot.get("experiment_id"))
        identity["config_digest"] = stable_sha256(snapshot)
    if identity["run_id"] is None or identity["experiment_id"] is None:
        manifest, _ = _read_json(run_dir / _MANIFEST)
        if isinstance(manifest, Mapping):
            identity["run_id"] = identity["run_id"] or _text(manifest.get("run_id"))
            identity["experiment_id"] = identity["experiment_id"] or _text(
                manifest.get("experiment_id")
            )
    return identity


# ---------------------------------------------------------------------------
# Pairing the ``from`` side
# ---------------------------------------------------------------------------

#: The timestamp format ``runtime._build_run_manifest`` writes, in UTC.
_CREATED_AT_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _created_at(run_dir: Path) -> tuple[datetime | None, str | None]:
    """Return ``manifest.json``'s ``created_at``, or why it cannot be used.

    The manifest is the only document that records when a run was created, so a
    timestamp recorded anywhere else is not consulted: ordering two runs by two
    different clocks would be a guess.
    """

    manifest, problem = _read_json(run_dir / _MANIFEST)
    if problem is not None:
        return None, problem
    if not isinstance(manifest, Mapping):
        return None, "not_an_object"
    recorded = _text(manifest.get("created_at"))
    if recorded is None:
        return None, "missing"
    try:
        return datetime.strptime(recorded, _CREATED_AT_FORMAT), None
    except ValueError:
        return None, "unparseable"


def _explicit_pairing() -> dict[str, Any]:
    """The block for a caller-supplied ``--previous``: nothing was searched."""

    return {
        "rule": "explicit",
        "search_root": None,
        "candidates_examined": 0,
        "candidates_unreadable": 0,
        "selected_run_id": None,
        "reason": None,
    }


def _auto_previous(new_dir: Path, new_snapshot: Any) -> tuple[Path, dict[str, Any]]:
    """Find the newest strictly earlier sibling run of the same experiment.

    One level only: ``new_dir.parent`` is enumerated, ``new_dir`` itself is
    skipped, and nothing is read from a configured runs root
    (``run_store.discovery_root``) - the answer depends only on the path the
    caller named, never on the process environment.

    A candidate is a child directory whose recorded configuration is readable
    and whose ``experiment_id`` equals the new run's.  It is *selected* only
    when its ``created_at`` is parseable and strictly earlier.  The newest such
    candidate wins; if two share the newest timestamp the pairing is refused,
    because a directory name is not a recorded fact and picking one would be a
    guess.
    """

    experiment_id = _side_identity(new_dir, new_snapshot)["experiment_id"]
    if experiment_id is None:
        raise ChangeSetError(
            "the new run records no experiment_id, so an earlier run cannot be "
            f"matched in {new_dir.parent}; pass --previous explicitly"
        )
    new_created_at, new_problem = _created_at(new_dir)
    if new_created_at is None:
        raise ChangeSetError(
            "the new run has no usable manifest.json created_at "
            f"({new_problem}), so earlier runs cannot be ordered by time; "
            "pass --previous explicitly"
        )

    root = new_dir.parent
    try:
        entries = sorted(root.iterdir(), key=lambda entry: entry.name)
    except OSError as exc:
        raise ChangeSetError(
            f"cannot list {root} to look for an earlier run ({exc}); "
            "pass --previous explicitly"
        ) from exc

    examined = 0
    unreadable = 0
    earlier: list[tuple[datetime, str, Path, Any]] = []
    for child in entries:
        if child == new_dir or not child.is_dir():
            continue
        snapshot, problem = _load_snapshot(child)
        if problem is not None:
            unreadable += 1
            continue
        candidate_experiment = _side_identity(child, snapshot)["experiment_id"]
        if candidate_experiment is None:
            unreadable += 1
            continue
        if candidate_experiment != experiment_id:
            continue
        # Same experiment and readable: this is a candidate even when its
        # created_at turns out to be unusable, so the count tells the whole
        # story of what was looked at.
        examined += 1
        created_at, _ = _created_at(child)
        if created_at is None or not created_at < new_created_at:
            continue
        earlier.append((created_at, child.name, child, snapshot))

    if not earlier:
        raise ChangeSetError(
            f"no earlier run of experiment '{experiment_id}' was found under "
            f"{root}; pass --previous explicitly"
        )

    newest = max(entry[0] for entry in earlier)
    winners = [entry for entry in earlier if entry[0] == newest]
    if len(winners) > 1:
        listed = ", ".join(entry[1] for entry in winners)
        raise ChangeSetError(
            f"{len(winners)} runs of experiment '{experiment_id}' share the latest "
            f"earlier created_at {newest.strftime(_CREATED_AT_FORMAT)} under {root}: "
            f"{listed}; the choice is ambiguous, so pass --previous explicitly"
        )

    _, _, selected_dir, selected_snapshot = winners[0]
    pairing: dict[str, Any] = {
        "rule": "auto_previous_same_experiment",
        "search_root": str(root),
        "candidates_examined": examined,
        "candidates_unreadable": unreadable,
        "selected_run_id": _side_identity(selected_dir, selected_snapshot)["run_id"],
        "reason": f"the most recent earlier run of the same experiment under {root}",
    }
    return selected_dir, pairing


# ---------------------------------------------------------------------------
# Parameters
# ---------------------------------------------------------------------------


def _section_mapping(value: Any) -> Mapping[str, Any] | None:
    """Return a section as a mapping, or ``None`` when it cannot be diffed.

    A section the side did not record is treated as empty so each value on the
    other side still gets a row (with ``null`` for the unrecorded side).  A
    recorded section that is not an object cannot be diffed name by name, and
    its top-level key is reported as unclassified instead of being dropped.
    """

    if value is _ABSENT:
        return {}
    return value if isinstance(value, Mapping) else None


def _parameter_row(section: str, name: str, before: Any, after: Any) -> dict[str, Any]:
    """Build one row; arithmetic is only reported for finite numbers."""

    delta: Any = None
    ratio: Any = None
    if _is_finite(before) and _is_finite(after):
        delta = json_safe(after - before)
        if float(before) != 0.0:
            quotient = float(after) / float(before)
            ratio = quotient if math.isfinite(quotient) else None
    return {
        "section": section,
        "name": name,
        "before": _recorded(before),
        "after": _recorded(after),
        "delta": delta,
        "ratio": ratio,
    }


def _parameter_rows(
    before: Mapping[str, Any], after: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return the differing parameter rows and the undiffable section keys."""

    rows: list[dict[str, Any]] = []
    undiffable: list[str] = []
    for section, key in PARAMETER_SECTIONS:
        left = _section_mapping(before.get(key, _ABSENT))
        right = _section_mapping(after.get(key, _ABSENT))
        if left is None or right is None:
            if not _same_value(before.get(key, _ABSENT), after.get(key, _ABSENT)):
                undiffable.append(key)
            continue
        for name in sorted(set(left) | set(right)):
            left_value = left.get(name, _ABSENT)
            right_value = right.get(name, _ABSENT)
            if _same_value(left_value, right_value):
                continue
            rows.append(_parameter_row(section, name, left_value, right_value))
    rows.sort(key=lambda row: (row["section"], row["name"]))
    return rows, undiffable


# ---------------------------------------------------------------------------
# Unclassified top-level keys
# ---------------------------------------------------------------------------


def _unclassified_rows(
    before: Mapping[str, Any], after: Mapping[str, Any], extra_keys: list[str]
) -> list[dict[str, Any]]:
    """List every differing top-level key this module does not classify."""

    rows: list[dict[str, Any]] = []
    for key in sorted(set(before) | set(after)):
        if key in _CLASSIFIED_KEYS:
            continue
        left = before.get(key, _ABSENT)
        right = after.get(key, _ABSENT)
        if _same_value(left, right):
            continue
        rows.append({"key": key, "before": _recorded(left), "after": _recorded(right)})
    # A classified section whose value is not an object keeps its information
    # here: its rows could not be produced, so the whole recorded value is the
    # diff.
    for key in extra_keys:
        left = before.get(key, _ABSENT)
        right = after.get(key, _ABSENT)
        rows.append({"key": key, "before": _recorded(left), "after": _recorded(right)})
    rows.sort(key=lambda row: str(row["key"]))
    return rows


# ---------------------------------------------------------------------------
# Schedule
# ---------------------------------------------------------------------------


def _schedule_section(
    before: Mapping[str, Any], after: Mapping[str, Any], *, compared: bool
) -> dict[str, Any]:
    """Report the schedule change; unknown parts stay ``null``.

    ``changed``, ``events_before`` and ``events_after`` are ``null`` when the
    comparison could not happen at all, because ``false``/``0`` would read as
    "compared and unchanged".
    """

    if not compared:
        return {"changed": None, "events_before": None, "events_after": None}
    left = before.get(_SCHEDULE_KEY, _ABSENT)
    right = after.get(_SCHEDULE_KEY, _ABSENT)
    return {
        "changed": not _same_value(left, right),
        "events_before": len(left) if isinstance(left, list) else None,
        "events_after": len(right) if isinstance(right, list) else None,
    }


# ---------------------------------------------------------------------------
# Components and nets
# ---------------------------------------------------------------------------


def _parse_descriptor(document: Any) -> tuple[TopologyDescriptor | None, str | None]:
    if not isinstance(document, Mapping):
        return None, "invalid_topology_descriptor"
    try:
        return TopologyDescriptor.from_dict(document), None
    except (KeyError, TypeError, ValueError):
        return None, "invalid_topology_descriptor"


def _descriptor_of(run_dir: Path) -> tuple[TopologyDescriptor | None, str | None]:
    """Find one usable descriptor, or say why there is none.

    The two supported locations are a ``topology.json`` written next to the
    package (the shape ``export-workbench`` produces) and a descriptor embedded
    in the manifest.  A string such as ``plant.identity.topology = "buck"`` is a
    topology *id*, not a descriptor, and is not used.
    """

    path = run_dir / _TOPOLOGY
    if path.is_file():
        document, problem = _read_json(path)
        if problem is not None:
            return None, "unreadable_topology_descriptor"
        return _parse_descriptor(document)
    manifest, problem = _read_json(run_dir / _MANIFEST)
    if problem is None and isinstance(manifest, Mapping):
        plant = manifest.get("plant")
        for candidate in (
            manifest.get("topology"),
            plant.get("topology") if isinstance(plant, Mapping) else None,
        ):
            if isinstance(candidate, Mapping):
                return _parse_descriptor(candidate)
    return None, "no_topology_descriptor"


def _changed_fields(before: TopologyComponent, after: TopologyComponent) -> list[str]:
    """Name the component fields that differ, down to the parameter name."""

    fields: list[str] = []
    for name in _COMPONENT_FIELDS:
        if not _same_value(getattr(before, name), getattr(after, name)):
            fields.append(name)
    if not _same_value(
        [port.to_dict() for port in before.ports],
        [port.to_dict() for port in after.ports],
    ):
        fields.append("ports")
    left_parameters = dict(before.parameters)
    right_parameters = dict(after.parameters)
    for name in sorted(set(left_parameters) | set(right_parameters)):
        if not _same_value(
            left_parameters.get(name, _ABSENT), right_parameters.get(name, _ABSENT)
        ):
            fields.append("parameters." + name)
    return sorted(fields)


def _component_diff(
    previous: TopologyDescriptor, new: TopologyDescriptor
) -> dict[str, list[Any]]:
    left = {component.component_id: component for component in previous.components}
    right = {component.component_id: component for component in new.components}
    changed: list[dict[str, Any]] = []
    for component_id in sorted(set(left) & set(right)):
        fields = _changed_fields(left[component_id], right[component_id])
        if fields:
            changed.append({"component_id": component_id, "changed_fields": fields})
    # A component id appears in exactly one list: a changed component is never
    # also reported as added or removed.
    return {
        "added": sorted(set(right) - set(left)),
        "removed": sorted(set(left) - set(right)),
        "changed": changed,
    }


def _net_diff(previous: TopologyDescriptor, new: TopologyDescriptor) -> dict[str, list[str]]:
    left = {net.net_id for net in previous.nets}
    right = {net.net_id for net in new.nets}
    return {"added": sorted(right - left), "removed": sorted(left - right)}


# ---------------------------------------------------------------------------
# The envelope
# ---------------------------------------------------------------------------


def build_change_set(
    new_run_dir: str | Path, previous_run_dir: str | Path | None = None
) -> dict[str, Any]:
    """Compare the recorded configuration of two run directories.

    ``previous_run_dir`` is the ``from`` side and ``new_run_dir`` the ``to``
    side.  When ``previous_run_dir`` is ``None`` the ``from`` side is the one
    run this module is willing to find on its own: the most recent strictly
    earlier sibling directory of ``new_run_dir`` that records the same
    ``experiment_id``.  The search never leaves ``new_run_dir``'s parent, and a
    tie for "most recent" is refused instead of broken by directory name.
    The function only reads; neither directory is opened for writing.
    A run path that is not a directory raises :class:`ChangeSetError`; any
    missing *document* inside an existing directory is reported through
    ``unsupported`` instead, because a package without a recorded
    configuration is a fact this view can state, not an error it should hide.
    """

    new_dir = _directory(new_run_dir, "new")
    new_snapshot, new_problem = _load_snapshot(new_dir)
    if previous_run_dir is None:
        previous_dir, pairing = _auto_previous(new_dir, new_snapshot)
    else:
        previous_dir = _directory(previous_run_dir, "previous")
        pairing = _explicit_pairing()

    previous_snapshot, previous_problem = _load_snapshot(previous_dir)

    problems: list[str] = []
    if previous_problem is not None:
        problems.append(f"config_snapshot_{previous_problem}_in_previous_run")
    if new_problem is not None:
        problems.append(f"config_snapshot_{new_problem}_in_new_run")
    unsupported = {"reason": "; ".join(problems)} if problems else None
    compared = unsupported is None

    parameters: list[dict[str, Any]] = []
    compared_keys: list[str] = []
    unclassified: list[dict[str, Any]] = []
    if compared:
        parameters, undiffable = _parameter_rows(previous_snapshot, new_snapshot)
        compared_keys = sorted(set(previous_snapshot) | set(new_snapshot))
        unclassified = _unclassified_rows(previous_snapshot, new_snapshot, undiffable)

    previous_descriptor, previous_reason = _descriptor_of(previous_dir)
    new_descriptor, new_reason = _descriptor_of(new_dir)
    components: dict[str, list[Any]] | None
    components_reason: str | None = None
    if previous_descriptor is not None and new_descriptor is not None:
        components = _component_diff(previous_descriptor, new_descriptor)
        nets = _net_diff(previous_descriptor, new_descriptor)
    else:
        components = None
        reasons: list[str] = []
        if previous_descriptor is None:
            reasons.append(f"{previous_reason}_in_previous_run")
        if new_descriptor is None:
            reasons.append(f"{new_reason}_in_new_run")
        components_reason = "; ".join(reasons)
        # Without a descriptor nothing was compared; the empty lists mirror the
        # envelope shape and ``components_reason`` says why they are empty.
        nets = {"added": [], "removed": []}

    document: dict[str, Any] = {
        "schema": CHANGE_SET_SCHEMA,
        "schema_version": CHANGE_SET_SCHEMA_VERSION,
        "is_evidence": False,
        "from": _side_identity(previous_dir, previous_snapshot),
        "to": _side_identity(new_dir, new_snapshot),
        "pairing": pairing,
        "compared_keys": compared_keys,
        "parameters": parameters,
        "components": components,
        "nets": nets,
        "schedule": _schedule_section(
            previous_snapshot if compared else {}, new_snapshot if compared else {},
            compared=compared,
        ),
        "unclassified": unclassified,
        "unsupported": unsupported,
    }
    if components is None:
        document["components_reason"] = components_reason
    return document


# ---------------------------------------------------------------------------
# Human-readable summary
# ---------------------------------------------------------------------------


def _format_number(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return json.dumps(value)
    if isinstance(value, int):
        return str(value)
    return f"{float(value):.12g}"


def _side_text(side: Mapping[str, Any]) -> str:
    run_id = side.get("run_id")
    experiment_id = side.get("experiment_id")
    return (
        f"{run_id if isinstance(run_id, str) else '<unrecorded run>'}"
        f" ({experiment_id if isinstance(experiment_id, str) else '<unrecorded experiment>'})"
    )


def _pairing_text(document: Mapping[str, Any]) -> str:
    """Name the pairing rule, without inventing one for an older envelope."""

    pairing = document.get("pairing")
    rule = pairing.get("rule") if isinstance(pairing, Mapping) else None
    if rule == "explicit":
        return "pairing: explicit"
    if rule == "auto_previous_same_experiment":
        return "pairing: automatic (most recent earlier run of the same experiment)"
    return "pairing: not recorded"


def render_change_set(document: Mapping[str, Any]) -> str:
    """Render the envelope as one short line per fact, for a terminal reader."""

    lines: list[str] = [
        f"from -> to: {_side_text(document['from'])} -> {_side_text(document['to'])}",
        _pairing_text(document),
    ]
    unsupported = document.get("unsupported")
    parameters = document.get("parameters") or []
    if unsupported is not None:
        lines.append(f"parameters: not compared ({unsupported['reason']})")
    else:
        lines.append(f"parameters: {len(parameters)} changed")
        for row in parameters:
            text = (
                f"  {row['section']}.{row['name']}: "
                f"{json.dumps(row['before'], ensure_ascii=False)} -> "
                f"{json.dumps(row['after'], ensure_ascii=False)}"
            )
            details: list[str] = []
            if row["delta"] is not None:
                details.append("delta=" + _format_number(row["delta"]))
            if row["ratio"] is not None:
                details.append("ratio=" + _format_number(row["ratio"]))
            if details:
                text += " (" + ", ".join(details) + ")"
            lines.append(text)

    components = document.get("components")
    if components is None:
        lines.append(f"components: not compared ({document.get('components_reason')})")
    else:
        lines.append(
            "components: "
            f"{len(components['added'])} added, "
            f"{len(components['removed'])} removed, "
            f"{len(components['changed'])} changed"
        )
        for item in components["changed"]:
            lines.append(
                f"  {item['component_id']}: " + ", ".join(item["changed_fields"])
            )

    nets = document.get("nets") or {"added": [], "removed": []}
    lines.append(f"nets: {len(nets['added'])} added, {len(nets['removed'])} removed")

    schedule = document.get("schedule") or {}
    if schedule.get("changed") is None:
        lines.append("schedule: not compared")
    else:
        state = "changed" if schedule["changed"] else "unchanged"
        lines.append(
            f"schedule: {state} "
            f"({_format_number(schedule.get('events_before'))} -> "
            f"{_format_number(schedule.get('events_after'))} events)"
        )

    unclassified = document.get("unclassified") or []
    lines.append(f"unclassified: {len(unclassified)} top-level key(s) differ")
    for row in unclassified:
        lines.append(f"  {row['key']}")

    lines.append(
        "unsupported: " + (unsupported["reason"] if unsupported is not None else "none")
    )
    return "\n".join(lines)


__all__ = [
    "CHANGE_SET_SCHEMA",
    "CHANGE_SET_SCHEMA_VERSION",
    "PARAMETER_SECTIONS",
    "ChangeSetError",
    "build_change_set",
    "render_change_set",
]
