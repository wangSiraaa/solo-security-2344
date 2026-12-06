"""Publishing side: export genuinely installable recovery materials.

The full export tree (``recovery_materials/``) is the main library's
exportable recovery material.  It contains real files:

``PROVENANCE.json(.sig)``
    Review basis: every confirmed publication (release id, key, period,
    public cells/value, fingerprint, ledger confirmation), the table slice
    attribution to terminals, and the validity window.

``bases/<table>.base.zlb(.sig)``
    The compact shared published-table draft (Approach A): zlib-compressed
    canonical public cells, sealed over the compressed bytes.

``packages/<terminal>.pkg.json(.sig)`` + ``<terminal>.panel.frame``
    A self-contained direct package for the terminals that must show their
    own shift-authorized image value (and, in the counterfactual B layout,
    for every table-slice terminal too).

Everything public-only: no household ledger or true counts are exported.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

from privacydesk.core import Exhibit

from .canon import PUBLISH_SIGNER, Signer, canonical_bytes, write_json, write_seal_sidecar
from .frame import PanelFrame, render_frame
from .disk import PlannedFile
from .models import ShiftCommitment
from .scenario import Scenario


@dataclass
class MaterialLayout:
    """Arcname -> source file mapping for one exported material tree."""

    root: Path
    strategy: str

    def _p(self, arcname: str, kind: str, fmt: str | None = None) -> PlannedFile:
        return PlannedFile(arcname=arcname, source=self.root / arcname, kind=kind, fmt=fmt)

    def global_files(self) -> List[PlannedFile]:
        return [
            self._p("PROVENANCE.json", kind="provenance"),
            self._p("PROVENANCE.json.sig", kind="provenance"),
        ]

    def required_for(self, c: ShiftCommitment) -> List[PlannedFile]:
        if self.strategy == "shared-base":
            if c.route == "table":
                rid = c.table_release_id
                return [
                    self._p(f"bases/{rid}.base.zlb", kind="base", fmt="BASE/v2"),
                    self._p(f"bases/{rid}.base.zlb.sig", kind="base"),
                ]
            return [
                self._p(f"packages/{c.terminal_id}.pkg.json", kind="package",
                        fmt=c.required_format),
                self._p(f"packages/{c.terminal_id}.pkg.json.sig", kind="package"),
                self._p(f"packages/{c.terminal_id}.panel.frame", kind="frame"),
            ]
        # per-terminal layout (counterfactual Approach B): every terminal gets
        # its own directly installable, slice-baked package.
        return [
            self._p(f"packages/{c.terminal_id}.pkg.json", kind="package",
                    fmt=c.required_format),
            self._p(f"packages/{c.terminal_id}.pkg.json.sig", kind="package"),
            self._p(f"packages/{c.terminal_id}.panel.frame", kind="frame"),
        ]


def _confirmation_index(scenario: Scenario) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for entry in scenario.desk.ledger.journal():
        if entry.get("event") == "release" and entry.get("release_id"):
            out[entry["release_id"]] = {
                "reason": entry.get("reason"),
                "query_key": entry.get("query_key"),
                "period": entry.get("period"),
                "ledger_cost": entry.get("cost"),
                "public_value": entry.get("public_value"),
            }
    return out


def _write_provenance(scenario: Scenario, out: Path,
                      signer: Signer = PUBLISH_SIGNER) -> Path:
    confirmations = _confirmation_index(scenario)
    publications: List[dict] = []
    for record in scenario.desk.ledger.all_records():
        pub = {
            "release_id": record.release_id,
            "query_key": record.query_key,
            "kind": "published-table" if record.cells is not None else "direct-release",
            "period": record.period,
            "salt": record.salt,
            "perturbation": record.perturbation,
            "slots": [list(s) for s in record.slots],
            "public_value": record.public_value,
            "fingerprint": record.fingerprint,
            "confirmation": confirmations.get(record.release_id),
        }
        if record.cells is not None:
            pub["cells"] = [
                [p, s, pert, public]
                for (p, s), (pert, public) in sorted(record.cells.items())
            ]
        publications.append(pub)

    slice_attributions = []
    shift_images = []
    for c, seal in scenario.signed_commitments:
        base = {
            "terminal_id": c.terminal_id,
            "branch": c.branch,
            "panel_title": c.panel_title,
            "priority": c.priority,
            "head_id": c.head_id,
            "expected_value": c.expected_value,
            "commitment_seal": seal.to_dict(),
        }
        if c.route == "table":
            slice_attributions.append({
                **base,
                "table_release_id": c.table_release_id,
                "slots": [list(s) for s in c.slots],
                "fingerprint": c.fingerprint,
            })
        else:
            shift_images.append({
                **base,
                "release_id": c.release_id,
                "query_key": c.query_key,
                "fingerprint": c.fingerprint,
            })

    provenance = {
        "format": "RECPROV/1",
        "publisher_desk": "zongguan-publishing-desk",
        "exported_at": scenario.exported_at,
        "clock": scenario.clock,
        "validity": scenario.validity.to_dict(),
        "confirmed_publications": publications,
        "slice_attributions": slice_attributions,
        "shift_authorized_images": shift_images,
        "review_chain": [
            "verify PROVENANCE.json signature with the publishing key",
            "recompute each publication fingerprint from salt/key/evidence/value",
            "sum table public cells for an attributed slice and match expected_value",
            "check every commitment validity window and period against the shift",
            "verify every disk manifest hash and artifact seal",
        ],
    }
    path = out / "PROVENANCE.json"
    write_json(path, provenance)
    write_seal_sidecar(path, signer)
    return path


def _write_table_base(scenario: Scenario, table_key: str, out: Path,
                      signer: Signer = PUBLISH_SIGNER) -> Tuple[str, int, int]:
    table = scenario.tables[table_key]
    record = table.record
    payload = {
        "format": "BASE/v2",
        "release_id": record.release_id,
        "query_key": record.query_key,
        "period": record.period,
        "fingerprint": record.fingerprint,
        "validity": scenario.validity.to_dict(),
        "cells": [
            [p, s, public]
            for (p, s), (_pert, public) in sorted(record.cells.items())
        ],
    }
    raw = canonical_bytes(payload)
    compressed = zlib.compress(raw, level=9)
    base_dir = out / "bases"
    base_dir.mkdir(parents=True, exist_ok=True)
    artifact = base_dir / f"{record.release_id}.base.zlb"
    artifact.write_bytes(compressed)
    write_seal_sidecar(artifact, signer)
    return record.release_id, len(raw), len(compressed)


def _frame_for_direct(scenario: Scenario, c: ShiftCommitment) -> PanelFrame:
    record = scenario.direct_records[c.terminal_id]
    exhibit = Exhibit.from_record(record)
    return render_frame(
        terminal_id=c.terminal_id,
        shift_id=c.validity.shift_id,
        period=c.period,
        title=c.panel_title,
        exhibit_id=exhibit.exhibit_id,
        lineage=exhibit.lineage,
        value=exhibit.public_value,
        slots=exhibit.slots,
        cells=(),
    )


def _write_direct_package(scenario: Scenario, c: ShiftCommitment, out: Path,
                          seal: Seal, signer: Signer = PUBLISH_SIGNER) -> None:
    record = scenario.direct_records[c.terminal_id]
    exhibit = Exhibit.from_record(record)
    frame = _frame_for_direct(scenario, c)
    pkg_dir = out / "packages"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    frame_path = pkg_dir / f"{c.terminal_id}.panel.frame"
    frame_bytes = frame.encode()
    frame_path.write_bytes(frame_bytes)
    package = {
        "format": c.required_format,
        "package_kind": "direct-image",
        "terminal_id": c.terminal_id,
        "shift_id": c.validity.shift_id,
        "period": c.period,
        "commitment": c.to_dict(),
        "commitment_seal": seal.to_dict(),
        "exhibit": {
            "exhibit_id": exhibit.exhibit_id,
            "lineage": exhibit.lineage,
            "period": exhibit.period,
            "slots": [list(s) for s in exhibit.slots],
            "public_value": exhibit.public_value,
            "fingerprint": exhibit.fingerprint,
            "composed": exhibit.composed,
        },
        "frame_file": frame_path.name,
        "frame_sha256": frame.hash(),
        "frame_size": len(frame_bytes),
    }
    pkg_path = pkg_dir / f"{c.terminal_id}.pkg.json"
    write_json(pkg_path, package)
    write_seal_sidecar(pkg_path, signer)


def export_shared_base_materials(scenario: Scenario, out_dir: Path | str,
                                 signer: Signer = PUBLISH_SIGNER) -> MaterialLayout:
    """Publish the chosen Approach A tree: compact shared bases + direct pkgs."""
    out = Path(out_dir)
    if out.exists():
        import shutil
        shutil.rmtree(out)
    out.mkdir(parents=True)
    _write_provenance(scenario, out, signer)
    base_stats = []
    for table_key in scenario.tables:
        rid, raw_size, zlb_size = _write_table_base(scenario, table_key, out, signer)
        base_stats.append({"table_key": table_key, "release_id": rid,
                           "raw_bytes": raw_size, "compressed_bytes": zlb_size})
    seals = {c.terminal_id: seal for c, seal in scenario.signed_commitments}
    for c, _seal in scenario.signed_commitments:
        if c.route == "direct":
            _write_direct_package(scenario, c, out, seals[c.terminal_id], signer)
    layout = MaterialLayout(root=out, strategy="shared-base")
    layout.base_stats = base_stats  # type: ignore[attr-defined]
    return layout


def export_per_terminal_materials(scenario: Scenario, out_dir: Path | str,
                                  signer: Signer = PUBLISH_SIGNER) -> MaterialLayout:
    """Counterfactual Approach B: every terminal gets a baked direct package.

    Table-slice terminals receive only their own assigned public cells in a
    self-contained package (no shared base to reassemble).
    """
    out = Path(out_dir)
    if out.exists():
        import shutil
        shutil.rmtree(out)
    out.mkdir(parents=True)
    _write_provenance(scenario, out, signer)
    table_by_release = {t.record.release_id: t for t in scenario.tables.values()}
    seals = {c.terminal_id: seal for c, seal in scenario.signed_commitments}
    pkg_dir = out / "packages"
    pkg_dir.mkdir(parents=True)
    for c, _seal in scenario.signed_commitments:
        if c.route == "table":
            table = table_by_release[c.table_release_id]
            exhibit = table.compose(list(c.slots))
            cells = [
                (p, s, table.record.cells[(p, s)][1]) for (p, s) in c.slots
            ]
            frame = render_frame(
                terminal_id=c.terminal_id, shift_id=c.validity.shift_id,
                period=c.period, title=c.panel_title,
                exhibit_id=exhibit.exhibit_id, lineage=exhibit.lineage,
                value=exhibit.public_value, slots=list(c.slots), cells=cells,
            )
            frame_bytes = frame.encode()
            (pkg_dir / f"{c.terminal_id}.panel.frame").write_bytes(frame_bytes)
            package = {
                "format": c.required_format,
                "package_kind": "table-slice-direct",
                "terminal_id": c.terminal_id,
                "shift_id": c.validity.shift_id,
                "period": c.period,
                "commitment": c.to_dict(),
                "commitment_seal": seals[c.terminal_id].to_dict(),
                "exhibit": {
                    "exhibit_id": exhibit.exhibit_id,
                    "lineage": exhibit.lineage,
                    "period": exhibit.period,
                    "slots": [list(s) for s in exhibit.slots],
                    "public_value": exhibit.public_value,
                    "fingerprint": exhibit.fingerprint,
                    "composed": True,
                },
                "cells": [[p, s, v] for p, s, v in cells],
                "frame_file": f"{c.terminal_id}.panel.frame",
                "frame_sha256": frame.hash(),
                "frame_size": len(frame_bytes),
            }
            pkg_path = pkg_dir / f"{c.terminal_id}.pkg.json"
            write_json(pkg_path, package)
            write_seal_sidecar(pkg_path, signer)
        else:
            _write_direct_package(scenario, c, out, seals[c.terminal_id], signer)
    return MaterialLayout(root=out, strategy="per-terminal")
