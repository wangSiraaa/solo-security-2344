"""The recovery desk's separate registry and the re-registration log.

The publishing side produces materials; the *recovery desk* separately keeps
the registry of every branch terminal's readable package version, its signed
boot order and its shift commitment.  Every rehearsal/real recovery run
appends a :class:`Registration` (复机登记) with one :class:`BootResult` per
terminal, including exactly which disk artifacts the machine read and which
files were installed under its own root.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .canon import (
    RECOVERY_SIGNER,
    PUBLISH_SIGNER,
    Seal,
    Signer,
    write_json,
    write_seal_sidecar,
    read_seal_sidecar,
)
from .models import ShiftCommitment, head_of


REGISTRY_FORMAT = "REGCAR/1"
REGISTRATION_FORMAT = "REGRUN/1"


@dataclass
class RegisteredCommitment:
    commitment: ShiftCommitment
    publisher_seal: Seal

    def reader_snapshot(self) -> Dict[str, Any]:
        """The terminal's readable package versions as registered at the desk."""
        head = head_of(self.commitment.head_id)
        return {
            "head_id": head.head_id,
            "label": head.label,
            "readable_formats": list(head.readable_formats),
            "can_assemble_slices": head.can_assemble_slices,
        }

    def to_dict(self) -> dict:
        return {
            "commitment": self.commitment.to_dict(),
            "publisher_seal": self.publisher_seal.to_dict(),
            "reader": self.reader_snapshot(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "RegisteredCommitment":
        return cls(
            commitment=ShiftCommitment.from_dict(data["commitment"]),
            publisher_seal=Seal.from_dict(data["publisher_seal"]),
        )

    def seal_valid(self, signer: Signer = PUBLISH_SIGNER) -> bool:
        return signer.verify_object(self.commitment.to_dict(), self.publisher_seal)


class RecoveryDeskRegistry:
    """The desk-side record: commitments keyed by terminal + signed order."""

    def __init__(self, desk_id: str, shift_id: str, current_period: int,
                 registered_at: str,
                 entries: Optional[Dict[str, RegisteredCommitment]] = None,
                 activation_order: Optional[List[str]] = None):
        self.desk_id = desk_id
        self.shift_id = shift_id
        self.current_period = current_period
        self.registered_at = registered_at
        self.entries: Dict[str, RegisteredCommitment] = entries or {}
        # Signed activation order defaults to priority order.
        self.activation_order: List[str] = activation_order or [
            c.terminal_id for c in self.ordered()
        ]
        self.registry_seal: Optional[Seal] = None

    # -- construction --------------------------------------------------------
    @classmethod
    def from_commitments(cls, desk_id: str, registered_at: str,
                        signed: List[tuple[ShiftCommitment, Seal]]) -> "RecoveryDeskRegistry":
        entries = {c.terminal_id: RegisteredCommitment(c, seal) for c, seal in signed}
        ordered = sorted((c for c, _ in signed), key=lambda c: c.priority)
        return cls(
            desk_id=desk_id,
            shift_id=ordered[0].validity.shift_id if ordered else "",
            current_period=ordered[0].period if ordered else 0,
            registered_at=registered_at,
            entries=entries,
            activation_order=[c.terminal_id for c in ordered],
        )

    def add(self, commitment: ShiftCommitment, seal: Seal) -> None:
        self.entries[commitment.terminal_id] = RegisteredCommitment(commitment, seal)
        self.activation_order = [
            c.terminal_id for c in self.ordered()
        ]

    # -- reads ---------------------------------------------------------------
    def get(self, terminal_id: str) -> ShiftCommitment:
        return self.entries[terminal_id].commitment

    def ordered(self) -> List[ShiftCommitment]:
        """Commitments in the signed boot/activation order."""
        by_id = self.entries
        return [by_id[tid].commitment for tid in self.activation_order if tid in by_id]

    def head_profile(self, terminal_id: str, override_head: Optional[str] = None):
        return head_of(override_head or self.get(terminal_id).head_id)

    def verify_publisher_seals(self, signer: Signer = PUBLISH_SIGNER) -> Dict[str, bool]:
        return {tid: rc.seal_valid(signer) for tid, rc in self.entries.items()}

    # -- persistence ---------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "format": REGISTRY_FORMAT,
            "desk_id": self.desk_id,
            "shift_id": self.shift_id,
            "current_period": self.current_period,
            "registered_at": self.registered_at,
            "activation_order": list(self.activation_order),
            "terminals": {tid: rc.to_dict() for tid, rc in sorted(self.entries.items())},
            "registry_seal": self.registry_seal.to_dict() if self.registry_seal else None,
        }

    def save(self, path: Path | str, signer: Signer = RECOVERY_SIGNER) -> Path:
        path = Path(path)
        body = {k: v for k, v in self.to_dict().items() if k != "registry_seal"}
        raw = write_json(path, body)
        self.registry_seal = signer.seal_bytes(raw)
        # Rewrite with the seal embedded for a self-contained registry file,
        # then refresh the sidecar over the exact final bytes.
        final = self.to_dict()
        write_json(path, final)
        write_seal_sidecar(path, signer)
        return path

    @classmethod
    def load(cls, path: Path | str, signer: Signer = RECOVERY_SIGNER,
             verify: bool = True) -> "RecoveryDeskRegistry":
        path = Path(path)
        data = json.loads(path.read_text("utf-8"))
        registry = cls(
            desk_id=data["desk_id"],
            shift_id=data["shift_id"],
            current_period=int(data["current_period"]),
            registered_at=data["registered_at"],
            entries={
                tid: RegisteredCommitment.from_dict(rc)
                for tid, rc in data.get("terminals", {}).items()
            },
            activation_order=list(data.get("activation_order", [])),
        )
        seal_data = data.get("registry_seal")
        if seal_data:
            registry.registry_seal = Seal.from_dict(seal_data)
        if verify:
            sidecar = Path(str(path) + ".sig")
            if sidecar.exists():
                sidecar_seal = read_seal_sidecar(path)
                # The sidecar seals the file bytes that contain the embedded
                # seal too; verify against current bytes.
                if not signer.verify_bytes(path.read_bytes(), sidecar_seal):
                    raise ValueError("recovery registry sidecar seal invalid")
            elif seal_data and not signer.verify_object(
                {k: v for k, v in data.items() if k != "registry_seal"},
                Seal.from_dict(seal_data),
            ):
                raise ValueError("recovery registry seal invalid")
        return registry


@dataclass
class StepResult:
    step: str
    ok: bool
    detail: str = ""

    def to_dict(self) -> dict:
        return {"step": self.step, "ok": self.ok, "detail": self.detail}


@dataclass
class BootResult:
    terminal_id: str
    sequence: int
    registered_head: str
    actual_head: str
    status: str
    reason: Optional[str] = None
    reason_detail: str = ""
    route: str = ""
    required_artifacts: List[str] = field(default_factory=list)
    loaded_artifacts: List[Dict[str, Any]] = field(default_factory=list)
    installed_files: List[Dict[str, Any]] = field(default_factory=list)
    steps: List[StepResult] = field(default_factory=list)
    exhibit_id: Optional[str] = None
    public_value: Optional[int] = None
    screen: Optional[str] = None
    review_flags: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "terminal_id": self.terminal_id,
            "sequence": self.sequence,
            "registered_head": self.registered_head,
            "actual_head": self.actual_head,
            "status": self.status,
            "reason": self.reason,
            "reason_detail": self.reason_detail,
            "route": self.route,
            "required_artifacts": list(self.required_artifacts),
            "loaded_artifacts": list(self.loaded_artifacts),
            "installed_files": list(self.installed_files),
            "steps": [s.to_dict() for s in self.steps],
            "exhibit_id": self.exhibit_id,
            "public_value": self.public_value,
            "screen": self.screen,
            "review_flags": list(self.review_flags),
        }


@dataclass
class Registration:
    """One 复机登记: the recovery desk's record of a full boot round."""

    run_id: str
    round_label: str
    created_at: str
    desk_id: str
    disk_id: str
    clock: str
    shift_id: str
    head_overrides: Dict[str, str]
    preflight: Dict[str, Any]
    results: List[BootResult] = field(default_factory=list)

    def summary(self) -> Dict[str, Any]:
        by_status: Dict[str, int] = {}
        by_reason: Dict[str, int] = {}
        for r in self.results:
            by_status[r.status] = by_status.get(r.status, 0) + 1
            if r.reason:
                by_reason[r.reason] = by_reason.get(r.reason, 0) + 1
        return {
            "run_id": self.run_id,
            "round": self.round_label,
            "total": len(self.results),
            "by_status": by_status,
            "by_reason": by_reason,
            "booted_terminal_ids": [r.terminal_id for r in self.results if r.status == "booted"],
            "failed_terminal_ids": [r.terminal_id for r in self.results if r.status == "failed"],
            "not_carried_terminal_ids": [
                r.terminal_id for r in self.results if r.status == "not_carried"
            ],
        }

    def save(self, path: Path | str) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "format": REGISTRATION_FORMAT,
            **{k: v for k, v in self.__dict__.items() if k != "results"},
            "summary": self.summary(),
            "results": [r.to_dict() for r in self.results],
        }
        write_json(path, payload)
        return path
