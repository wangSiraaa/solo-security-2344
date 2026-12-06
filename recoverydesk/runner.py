"""The recovery runner: bring each registered terminal back from the disk.

For every commitment in the signed boot order the runner walks the machine's
boot pipeline and records each step.  A terminal either ends ``booted`` with
a screen rebuilt from *installed files*, or ``failed`` with an explicit reason
code; a commitment whose materials never made it onto the capacity-limited
disk is ``not_carried``.  Nothing here invents a figure: the displayed value
must equal the signed commitment and must be reproduced from sealed bytes.
"""

from __future__ import annotations

import json
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional

from privacydesk.board import DisplayBoard, PeriodMismatch, PublicationIndex
from privacydesk.core import Exhibit

from .canon import (
    PUBLISH_SIGNER,
    RECOVERY_SIGNER,
    Signer,
    read_seal_sidecar,
    sha256_file,
)
from .disk import preflight_disk
from .frame import FrameError, PanelFrame, render_frame
from .models import (
    REASON_BOARD_REJECTED,
    REASON_COMMITMENT_MISMATCH,
    REASON_FORMAT_UNREADABLE,
    REASON_FRAME,
    REASON_HASH_MISMATCH,
    REASON_MATERIAL_MISSING,
    REASON_MATERIAL_NOT_ON_DISK,
    REASON_PERIOD_STALE,
    REASON_PAYLOAD_EMPTY,
    REASON_SEAL_INVALID,
    REASON_SLICE_UNSUPPORTED,
    REASON_VALIDITY_EXPIRED,
    STATUS_BOOTED,
    STATUS_FAILED,
    STATUS_NOT_CARRIED,
    STEP_FORMAT,
    STEP_INSTALL,
    STEP_LOAD,
    STEP_MOUNT,
    STEP_PREFLIGHT,
    STEP_RENDER,
    STEP_SEALS,
    STEP_VALIDITY,
    STEP_VERIFY_VALUE,
    ShiftCommitment,
    head_of,
)
from .registry import BootResult, Registration, StepResult, RecoveryDeskRegistry


def required_arcs(c: ShiftCommitment) -> List[str]:
    """Disk paths that must exist for one commitment's nominal route."""
    if c.route == "table":
        rid = c.table_release_id
        return [f"bases/{rid}.base.zlb", f"bases/{rid}.base.zlb.sig"]
    return [
        f"packages/{c.terminal_id}.pkg.json",
        f"packages/{c.terminal_id}.pkg.json.sig",
        f"packages/{c.terminal_id}.panel.frame",
    ]


def build_index_from_provenance(disk_root: Path,
                                signer: Signer = PUBLISH_SIGNER) -> tuple[PublicationIndex, bool, dict | None]:
    """Recover the metadata-only period index from the on-disk provenance."""
    prov_path = disk_root / "PROVENANCE.json"
    if not prov_path.exists():
        return PublicationIndex(), False, None
    raw = prov_path.read_bytes()
    seal_ok = False
    sig_path = Path(str(prov_path) + ".sig")
    if sig_path.exists():
        seal_ok = signer.verify_bytes(raw, read_seal_sidecar(prov_path))
    data = json.loads(raw.decode("utf-8"))
    index = PublicationIndex()
    for pub in data.get("confirmed_publications", []):
        index.register(pub["release_id"], int(pub["period"]))
    return index, seal_ok, data


class RecoveryRunner:
    def __init__(self, disk_root: Path | str, registry: RecoveryDeskRegistry,
                 *, clock: str, install_root: Path | str, run_id: str,
                 round_label: str, created_at: str,
                 head_overrides: Optional[Dict[str, str]] = None,
                 publish_signer: Signer = PUBLISH_SIGNER,
                 recovery_signer: Signer = RECOVERY_SIGNER):
        self.disk_root = Path(disk_root)
        self.registry = registry
        self.clock = clock
        self.install_root = Path(install_root)
        self.install_root.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.round_label = round_label
        self.created_at = created_at
        self.head_overrides = dict(head_overrides or {})
        self.publish_signer = publish_signer
        self.recovery_signer = recovery_signer

    # -- whole round ---------------------------------------------------------
    def run(self) -> Registration:
        preflight = preflight_disk(self.disk_root, self.recovery_signer)
        index, prov_seal_ok, provenance = build_index_from_provenance(
            self.disk_root, self.publish_signer
        )
        preflight["provenance_seal_ok"] = prov_seal_ok
        if provenance is not None:
            preflight["provenance_shift"] = provenance.get("validity", {}).get("shift_id")

        registration = Registration(
            run_id=self.run_id,
            round_label=self.round_label,
            created_at=self.created_at,
            desk_id=self.registry.desk_id,
            disk_id=(preflight.get("manifest") or {}).get("disk_id", "unknown"),
            clock=self.clock,
            shift_id=self.registry.shift_id,
            head_overrides=dict(self.head_overrides),
            preflight=preflight,
        )
        for seq, commitment in enumerate(self.registry.ordered(), start=1):
            actual_head = self.head_overrides.get(commitment.terminal_id, commitment.head_id)
            result = self.boot_one(commitment, seq, actual_head, preflight, index)
            registration.results.append(result)
        return registration

    # -- one terminal --------------------------------------------------------
    def boot_one(self, c: ShiftCommitment, seq: int, actual_head_id: str,
                 preflight: dict, index: PublicationIndex) -> BootResult:
        head = head_of(actual_head_id)
        result = BootResult(
            terminal_id=c.terminal_id, sequence=seq,
            registered_head=c.head_id, actual_head=actual_head_id,
            status=STATUS_FAILED, route=c.route,
            required_artifacts=required_arcs(c),
        )
        manifest = preflight.get("manifest") or {}
        files = manifest.get("files", {})

        # -- packing classification: carried vs cut by capacity -------------
        in_manifest = [a for a in result.required_artifacts if a in files]
        if not in_manifest:
            result.status = STATUS_NOT_CARRIED
            result.reason = REASON_MATERIAL_NOT_ON_DISK
            result.reason_detail = (
                "the signed commitment's artifacts are absent from the disk "
                "manifest (capacity cutoff in signed boot order)"
            )
            result.steps.append(StepResult(STEP_PREFLIGHT, True, result.reason_detail))
            return result

        missing = [a for a in in_manifest if not (self.disk_root / a).exists()]
        if missing:
            return self._fail(
                result, STEP_PREFLIGHT, False,
                f"manifest lists {missing} but the files are not on the disk",
                REASON_MATERIAL_MISSING,
                f"withdrawn/lost after packing: {missing}",
            )

        result.steps.append(StepResult(
            STEP_PREFLIGHT, True,
            f"disk manifest seal ok; head {actual_head_id} reads "
            f"{list(head.readable_formats)}",
        ))

        # Reader-format gate FIRST: the manifest is itself sealed and hashes
        # are checked at load time, so the declared package version is trusted
        # enough for the head to decide whether it can even parse the material.
        # A failed gate reads no artifact bytes and installs nothing.
        if c.route == "table":
            primary_arc = f"bases/{c.table_release_id}.base.zlb"
            declared_fmt = (files.get(primary_arc, {}).get("format") or "BASE/v2")
        else:
            primary_arc = f"packages/{c.terminal_id}.pkg.json"
            declared_fmt = files.get(primary_arc, {}).get("format") or c.required_format
        if not head.can_read(declared_fmt):
            return self._fail(
                result, STEP_FORMAT, False,
                f"head {head.head_id} cannot read {declared_fmt} "
                f"(readable: {list(head.readable_formats)}); "
                f"can_assemble_slices={head.can_assemble_slices}",
                REASON_FORMAT_UNREADABLE,
                f"the machine's actual read head {head.head_id} is older than "
                f"the packed material version {declared_fmt}; the disk bytes were "
                f"not changed between rounds and the package was not loaded",
            )
        result.steps.append(StepResult(
            STEP_FORMAT, True,
            f"{head.head_id} can read {declared_fmt} (declared in sealed manifest)",
        ))

        try:
            if c.route == "table":
                self._boot_table(c, head, files, index, result)
            else:
                self._boot_direct(c, head, files, index, result)
        except PeriodMismatch as exc:
            self._fail(result, STEP_MOUNT, False, str(exc),
                       REASON_PERIOD_STALE, str(exc))
        except FrameError as exc:
            self._fail(result, STEP_INSTALL, False, str(exc),
                       REASON_FRAME, str(exc))
        except (KeyError, ValueError, zlib.error, OSError, json.JSONDecodeError) as exc:
            self._fail(result, STEP_LOAD, False, f"{type(exc).__name__}: {exc}",
                       REASON_HASH_MISMATCH if isinstance(exc, KeyError) else REASON_FRAME,
                       str(exc))
        return result

    # -- table-slice route (Approach A: shared BASE/v2 draft + slice assembly)
    def _boot_table(self, c: ShiftCommitment, head, files: dict,
                    index: PublicationIndex, result: BootResult) -> None:
        rid = c.table_release_id
        base_arc = f"bases/{rid}.base.zlb"
        sig_arc = base_arc + ".sig"
        base_path = self.disk_root / base_arc

        # seals + hashes -----------------------------------------------------
        base_path = self.disk_root / base_arc
        seal_ok, base_bytes = self._verify_publisher_seal(base_path)
        if not seal_ok:
            self._fail(result, STEP_SEALS, False,
                       f"seal on {base_arc} does not verify", REASON_SEAL_INVALID,
                       "publisher seal missing/mismatched")
            return
        result.steps.append(StepResult(STEP_SEALS, True, f"{base_arc} publisher seal valid"))
        self._record_loaded(result, [base_arc, sig_arc])

        entry = files.get(base_arc, {})
        digest, size = sha256_file(base_path)
        if digest != entry.get("sha256") or size != entry.get("size"):
            self._fail(result, STEP_SEALS, False,
                       f"hash/size mismatch for {base_arc}", REASON_HASH_MISMATCH,
                       "disk manifest does not match bytes")
            return

        # validity / period gate --------------------------------------------
        if not c.validity.covers(self.clock):
            self._fail(result, STEP_VALIDITY, False,
                       f"clock {self.clock} outside validity {c.validity.valid_from}.."
                       f"{c.validity.valid_until}", REASON_VALIDITY_EXPIRED,
                       "shift commitment expired")
            return
        if c.period != self.registry.current_period:
            self._fail(result, STEP_VALIDITY, False,
                       f"commitment period {c.period} != board current period "
                       f"{self.registry.current_period}", REASON_PERIOD_STALE,
                       "late item from a previous board period must not be mounted")
            return
        result.steps.append(StepResult(STEP_VALIDITY, True,
                                       f"valid for {c.validity.shift_id}, period P{c.period}"))

        # load + reassemble the assigned slice from the shared draft ----------
        base = json.loads(zlib.decompress(base_bytes).decode("utf-8"))
        if base.get("format") != "BASE/v2" or base.get("release_id") != rid:
            self._fail(result, STEP_LOAD, False,
                       "base container format/release mismatch", REASON_SEAL_INVALID,
                       "decoded base is not the sealed table")
            return
        cell_map = {(int(p), str(s)): int(v) for p, s, v in base.get("cells", [])}
        missing_slots = [s for s in c.slots if s not in cell_map]
        if missing_slots:
            self._fail(result, STEP_LOAD, False,
                       f"table {rid} has no cells for {missing_slots}",
                       REASON_SLICE_UNSUPPORTED,
                       "the signed slice names a dimension the published table lacks")
            return
        slice_cells = [(p, s, cell_map[(p, s)]) for p, s in c.slots]
        value = sum(v for _p, _s, v in slice_cells)
        result.steps.append(StepResult(STEP_LOAD, True,
                                       f"decompressed BASE/v2; assembled {len(slice_cells)} "
                                       f"slice cell(s)"))

        if value != c.expected_value:
            self._fail(result, STEP_VERIFY_VALUE, False,
                       f"assembled value {value} != signed commitment "
                       f"{c.expected_value}", REASON_COMMITMENT_MISMATCH,
                       "refusing to show a number that does not match the promise")
            return
        result.steps.append(StepResult(STEP_VERIFY_VALUE, True,
                                      f"slice value {value} matches signed commitment"))

        ordered_slots = tuple(sorted(c.slots))
        exhibit = Exhibit(
            exhibit_id=f"{rid}:{'|'.join(f'{p}:{s}' for p, s in ordered_slots)}",
            lineage=rid, period=c.period, slots=ordered_slots,
            public_value=value, fingerprint=c.fingerprint,
            display_only=True, composed=True,
        )

        # install the terminal's own reassembled frame, then read it back --
        frame = render_frame(
            terminal_id=c.terminal_id, shift_id=c.validity.shift_id,
            period=c.period, title=c.panel_title,
            exhibit_id=exhibit.exhibit_id, lineage=rid, value=value,
            slots=ordered_slots, cells=slice_cells,
        )
        installed = self._install_frame(c.terminal_id, frame.encode(), result)
        frame_back = PanelFrame.decode((self.install_root / c.terminal_id / "panel.frame").read_bytes())
        if frame_back.value != c.expected_value or not frame_back.screen_rows:
            self._fail(result, STEP_INSTALL, False,
                       "installed frame is empty or value changed on read-back",
                       REASON_PAYLOAD_EMPTY, "installed file failed read-back")
            return
        result.steps.append(StepResult(STEP_INSTALL, True,
                                       f"installed {installed['path']} "
                                       f"sha256={installed['sha256'][:12]}"))

        # mount through the REAL read-only board with the publication index --
        self._mount_and_render(c, frame_back, exhibit, index, result)
        result.status = STATUS_BOOTED
        result.reason = None
        result.public_value = value
        result.exhibit_id = exhibit.exhibit_id
        result.screen = frame_back.screen_text()

    # -- direct route (own shift-authorized image package) ------------------
    def _boot_direct(self, c: ShiftCommitment, head, files: dict,
                     index: PublicationIndex, result: BootResult) -> None:
        pkg_arc = f"packages/{c.terminal_id}.pkg.json"
        frame_arc = f"packages/{c.terminal_id}.panel.frame"
        pkg_path = self.disk_root / pkg_arc

        seal_ok, pkg_bytes = self._verify_publisher_seal(pkg_path)
        if not seal_ok:
            self._fail(result, STEP_SEALS, False,
                       f"seal on {pkg_arc} does not verify", REASON_SEAL_INVALID,
                       "publisher seal missing/mismatched")
            return
        result.steps.append(StepResult(STEP_SEALS, True, f"{pkg_arc} publisher seal valid"))
        self._record_loaded(result, [pkg_arc, pkg_arc + ".sig", frame_arc])

        entry = files.get(pkg_arc, {})
        digest, size = sha256_file(pkg_path)
        if digest != entry.get("sha256") or size != entry.get("size"):
            self._fail(result, STEP_SEALS, False, "package manifest hash mismatch",
                       REASON_HASH_MISMATCH, "")
            return

        pkg = json.loads(pkg_bytes.decode("utf-8"))
        fmt = pkg.get("format", c.required_format)
        manifest_fmt = files.get(pkg_arc, {}).get("format")
        if manifest_fmt and fmt != manifest_fmt:
            self._fail(result, STEP_SEALS, False,
                       f"package declares {fmt} but disk manifest declares {manifest_fmt}",
                       REASON_HASH_MISMATCH, "package/manifest version disagreement")
            return

        if not c.validity.covers(self.clock):
            self._fail(result, STEP_VALIDITY, False, "shift validity window expired",
                       REASON_VALIDITY_EXPIRED, "")
            return
        if c.period != self.registry.current_period:
            self._fail(result, STEP_VALIDITY, False,
                       f"commitment period {c.period} != current period "
                       f"{self.registry.current_period}", REASON_PERIOD_STALE,
                       "late previous-period image refused")
            return
        result.steps.append(StepResult(STEP_VALIDITY, True,
                                       f"valid for {c.validity.shift_id}, period P{c.period}"))

        # the embedded commitment seal must match the registry commitment ----
        commitment_seal = pkg.get("commitment_seal")
        if not self.publish_signer.verify_object(pkg.get("commitment"), commitment_seal):
            self._fail(result, STEP_LOAD, False, "embedded commitment seal invalid",
                       REASON_SEAL_INVALID, "")
            return
        if pkg["commitment"]["terminal_id"] != c.terminal_id or \
                int(pkg["commitment"]["expected_value"]) != c.expected_value:
            self._fail(result, STEP_LOAD, False,
                       "package commitment does not match the recovery registry",
                       REASON_COMMITMENT_MISMATCH, "")
            return

        frame_path = self.disk_root / frame_arc
        frame_digest, frame_size = sha256_file(frame_path)
        if frame_digest != pkg.get("frame_sha256") or frame_size != pkg.get("frame_size"):
            self._fail(result, STEP_LOAD, False, "panel frame hash/size mismatch",
                       REASON_HASH_MISMATCH, "payload tampered or truncated")
            return
        frame_raw = frame_path.read_bytes()
        if not frame_raw.strip():
            self._fail(result, STEP_LOAD, False, "frame payload is empty",
                       REASON_PAYLOAD_EMPTY, "an empty image is not recovery")
            return
        frame = PanelFrame.decode(frame_raw)
        if frame.value != c.expected_value:
            self._fail(result, STEP_VERIFY_VALUE, False,
                       f"frame value {frame.value} != authorized {c.expected_value}",
                       REASON_COMMITMENT_MISMATCH,
                       "self-generated or relabeled numbers are not accepted")
            return
        result.steps.append(StepResult(STEP_LOAD, True,
                                       f"package {fmt} loaded; frame sha256={frame_digest[:12]}"))
        result.steps.append(StepResult(STEP_VERIFY_VALUE, True,
                                      f"authorized value {c.expected_value} reproduced"))

        installed = self._install_frame(c.terminal_id, frame_raw, result)
        frame_back = PanelFrame.decode(
            (self.install_root / c.terminal_id / "panel.frame").read_bytes()
        )
        if frame_back.value != c.expected_value or not frame_back.screen_rows:
            self._fail(result, STEP_INSTALL, False, "installed frame read-back failed",
                       REASON_PAYLOAD_EMPTY, "")
            return
        result.steps.append(StepResult(STEP_INSTALL, True,
                                       f"installed {installed['path']} "
                                       f"sha256={installed['sha256'][:12]}"))

        ex_data = pkg["exhibit"]
        exhibit = Exhibit(
            exhibit_id=ex_data["exhibit_id"], lineage=ex_data["lineage"],
            period=ex_data["period"],
            slots=tuple(tuple(s) for s in ex_data["slots"]),
            public_value=ex_data["public_value"], fingerprint=ex_data["fingerprint"],
            display_only=ex_data.get("display_only", False),
            composed=ex_data.get("composed", False),
        )
        self._mount_and_render(c, frame_back, exhibit, index, result)
        result.status = STATUS_BOOTED
        result.reason = None
        result.public_value = c.expected_value
        result.exhibit_id = exhibit.exhibit_id
        result.screen = frame_back.screen_text()

    # -- shared helpers ------------------------------------------------------
    def _verify_publisher_seal(self, artifact: Path) -> tuple[bool, bytes]:
        """Read an artifact and its ``.sig`` sidecar; verify the publisher seal.

        A missing or unreadable sidecar is a seal failure, never a frame
        failure.
        """
        try:
            raw = artifact.read_bytes()
        except OSError:
            return False, b""
        sig_path = Path(str(artifact) + ".sig")
        if not sig_path.exists():
            return False, raw
        try:
            seal = read_seal_sidecar(artifact)
        except (ValueError, OSError, KeyError):
            return False, raw
        return self.publish_signer.verify_bytes(raw, seal), raw

    def _record_loaded(self, result: BootResult, arcs: List[str]) -> None:
        for arc in arcs:
            path = self.disk_root / arc
            if path.exists():
                digest, size = sha256_file(path)
                result.loaded_artifacts.append(
                    {"path": arc, "sha256": digest, "size": size}
                )

    def _install_frame(self, terminal_id: str, frame_bytes: bytes,
                       result: BootResult) -> Dict[str, Any]:
        target_dir = self.install_root / terminal_id
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / "panel.frame"
        target.write_bytes(frame_bytes)
        digest, size = sha256_file(target)
        record = {"path": f"{terminal_id}/panel.frame", "sha256": digest, "size": size}
        result.installed_files.append(record)
        return record

    def _mount_and_render(self, c: ShiftCommitment, frame: PanelFrame,
                          exhibit: Exhibit, index: PublicationIndex,
                          result: BootResult) -> None:
        board = DisplayBoard(current_period=self.registry.current_period, index=index)
        board.mount(exhibit)  # raises PeriodMismatch for stale/relabeled items
        on_board = board.find(exhibit.exhibit_id)
        if on_board is None:
            self._fail(result, STEP_MOUNT, False,
                       "board did not keep the exhibit", REASON_BOARD_REJECTED, "")
            return
        board_describe = board.describe(self.registry.current_period)
        result.steps.append(StepResult(
            STEP_MOUNT, True,
            f"real DisplayBoard mounted {exhibit.exhibit_id[:20]}; {board_describe}",
        ))
        if not frame.screen_text().strip():
            self._fail(result, STEP_RENDER, False, "rendered screen is blank",
                       REASON_PAYLOAD_EMPTY, "")
            return
        result.steps.append(StepResult(
            STEP_RENDER, True,
            f"screen renders {len(frame.screen_rows)} rows with value {frame.value}",
        ))

    def _fail(self, result: BootResult, step: str, ok: bool, detail: str,
              reason: str, reason_detail: str) -> BootResult:
        result.steps.append(StepResult(step, ok, detail))
        result.status = STATUS_FAILED
        result.reason = reason
        result.reason_detail = reason_detail or detail
        return result
