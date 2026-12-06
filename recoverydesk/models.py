"""Domain models for the branch recovery desk.

Vocabulary mirrors the story:

* ``ShiftCommitment`` is the promise the main library signed for one terminal
  for one shift.  A terminal either shows a *slice* of one published table
  (``route="table"``) or its own *shift-authorized image value*
  (``route="direct"``).
* ``ReaderHead`` is the physical read head in the machine.  It declares which
  package/container versions it can read and whether it can reassemble a
  shared table base into its own slice.
* ``priority`` is the rank in the signed boot order (1 = highest priority);
  the recovery runner activates terminals in exactly that order.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Tuple

# --- boot pipeline step ids (the per-machine signed boot sequence) ---------
STEP_PREFLIGHT = "disk_preflight"
STEP_SEALS = "verify_seals"
STEP_FORMAT = "check_reader_format"
STEP_VALIDITY = "check_validity_period"
STEP_LOAD = "load_material"
STEP_VERIFY_VALUE = "verify_commitment_value"
STEP_INSTALL = "install_to_terminal_root"
STEP_MOUNT = "mount_real_board"
STEP_RENDER = "render_screen"

BOOT_STEPS: Tuple[str, ...] = (
    STEP_PREFLIGHT,
    STEP_SEALS,
    STEP_FORMAT,
    STEP_VALIDITY,
    STEP_LOAD,
    STEP_VERIFY_VALUE,
    STEP_INSTALL,
    STEP_MOUNT,
    STEP_RENDER,
)

# --- terminal outcome codes -------------------------------------------------
STATUS_BOOTED = "booted"
STATUS_FAILED = "failed"
STATUS_NOT_CARRIED = "not_carried"

# Failure reasons are explicit so the re-registration log can show, from the
# packages each machine received, exactly which ends did not start and why.
REASON_MATERIAL_NOT_ON_DISK = "material_not_on_disk"
REASON_MATERIAL_MISSING = "material_missing_after_packing"
REASON_PREFLIGHT = "disk_preflight_failed"
REASON_SEAL_INVALID = "seal_invalid"
REASON_HASH_MISMATCH = "hash_mismatch"
REASON_FORMAT_UNREADABLE = "package_version_unreadable_by_head"
REASON_VALIDITY_EXPIRED = "validity_window_expired"
REASON_PERIOD_STALE = "publication_period_stale"
REASON_SLICE_UNSUPPORTED = "slice_not_in_published_table"
REASON_COMMITMENT_MISMATCH = "restored_value_differs_from_signed_commitment"
REASON_PAYLOAD_EMPTY = "payload_empty_or_unreadable"
REASON_BOARD_REJECTED = "real_board_rejected_exhibit"
REASON_FRAME = "frame_decode_failed"


@dataclass(frozen=True)
class Validity:
    """Validity window of a shift commitment (ISO-8601 with offset)."""

    period: int
    shift_id: str
    valid_from: str
    valid_until: str

    def covers(self, now_iso: str) -> bool:
        now = datetime.fromisoformat(now_iso)
        start = datetime.fromisoformat(self.valid_from)
        end = datetime.fromisoformat(self.valid_until)
        return start <= now <= end

    def to_dict(self) -> Dict[str, Any]:
        return {
            "period": self.period,
            "shift_id": self.shift_id,
            "valid_from": self.valid_from,
            "valid_until": self.valid_until,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Validity":
        return cls(
            period=int(data["period"]),
            shift_id=str(data["shift_id"]),
            valid_from=str(data["valid_from"]),
            valid_until=str(data["valid_until"]),
        )


@dataclass(frozen=True)
class ReaderHead:
    """A terminal read-head generation and the package versions it reads."""

    head_id: str
    label: str
    readable_formats: Tuple[str, ...]
    can_assemble_slices: bool

    def can_read(self, package_format: str) -> bool:
        return package_format in self.readable_formats


# The two head generations in the rehearsal.  RH-1 is the old read head: it
# only reads plain PKG/v1 direct packages and cannot reassemble BASE/v2.
READER_HEADS: Dict[str, ReaderHead] = {
    "RH-1": ReaderHead(
        head_id="RH-1",
        label="旧读头 RH-1（仅直装 PKG/v1，无底稿重组能力）",
        readable_formats=("PKG/v1",),
        can_assemble_slices=False,
    ),
    "RH-2": ReaderHead(
        head_id="RH-2",
        label="新读头 RH-2（可读 PKG/v1、PKG/v2 与共享底稿 BASE/v2 并重组切片）",
        readable_formats=("PKG/v1", "PKG/v2", "BASE/v2"),
        can_assemble_slices=True,
    ),
}


def head_of(head_id: str) -> ReaderHead:
    if head_id not in READER_HEADS:
        raise KeyError(f"unknown reader head {head_id!r}")
    return READER_HEADS[head_id]


@dataclass(frozen=True)
class ShiftCommitment:
    """One signed promise for one branch terminal in one shift."""

    terminal_id: str
    branch: str
    panel_title: str
    priority: int  # 1 = first in the signed boot order
    head_id: str  # registered/nominal read head
    route: str    # "table" (slice of a published table) | "direct" (own value)
    validity: Validity
    expected_value: int
    fingerprint: str
    period: int = 0
    # table route:
    table_release_id: str | None = None
    slots: Tuple[Tuple[int, str], ...] = ()
    # direct route:
    release_id: str | None = None
    query_key: str | None = None
    # Per-machine boot sequence (same canonical pipeline for every terminal,
    # but registered per terminal by the recovery desk).
    boot_steps: Tuple[str, ...] = BOOT_STEPS

    def to_dict(self) -> Dict[str, Any]:
        return {
            "terminal_id": self.terminal_id,
            "branch": self.branch,
            "panel_title": self.panel_title,
            "priority": self.priority,
            "head_id": self.head_id,
            "route": self.route,
            "validity": self.validity.to_dict(),
            "expected_value": self.expected_value,
            "fingerprint": self.fingerprint,
            "period": self.period,
            "table_release_id": self.table_release_id,
            "slots": [list(s) for s in self.slots],
            "release_id": self.release_id,
            "query_key": self.query_key,
            "boot_steps": list(self.boot_steps),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ShiftCommitment":
        return cls(
            terminal_id=data["terminal_id"],
            branch=data["branch"],
            panel_title=data["panel_title"],
            priority=int(data["priority"]),
            head_id=data["head_id"],
            route=data["route"],
            validity=Validity.from_dict(data["validity"]),
            expected_value=int(data["expected_value"]),
            fingerprint=data["fingerprint"],
            period=int(data.get("period", data["validity"]["period"])),
            table_release_id=data.get("table_release_id"),
            slots=tuple((int(p), str(s)) for p, s in data.get("slots", ())),
            release_id=data.get("release_id"),
            query_key=data.get("query_key"),
            boot_steps=tuple(data.get("boot_steps", BOOT_STEPS)),
        )

    @property
    def required_format(self) -> str:
        """The material version this commitment's nominal path needs."""
        if self.route == "table":
            return "BASE/v2"
        # Direct packages are built in the format its registered head reads.
        return "PKG/v1" if self.head_id == "RH-1" else "PKG/v2"
