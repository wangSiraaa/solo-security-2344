"""The capacity-limited recovery disk: real files, real byte accounting.

A :class:`DiskImage` is a directory on disk.  Every payload file is recorded in
``DISK_MANIFEST.json`` with sha256/size/kind and the manifest itself is
sealed by the recovery desk.  The planner admits terminal materials in the
*signed boot order* and stops at the first commitment whose load set no longer
fits the cap -- a lower-priority terminal is never packed ahead of a
higher-priority one.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

from .canon import (
    RECOVERY_SIGNER,
    Signer,
    sha256_file,
    sha256_hex,
    write_json,
    write_seal_sidecar,
)
from .models import ShiftCommitment

MANIFEST_NAME = "DISK_MANIFEST.json"
MANIFEST_SIG_NAME = MANIFEST_NAME + ".sig"
# Room reserved for the manifest + its seal sidecar when planning payloads.
MANIFEST_RESERVE_BYTES = 2048


class DiskFull(RuntimeError):
    pass


@dataclass(frozen=True)
class FileEntry:
    path: str
    sha256: str
    size: int
    kind: str = "material"          # base | package | frame | provenance | registry
    format: Optional[str] = None    # e.g. BASE/v2, PKG/v1, PKG/v2

    def to_dict(self) -> dict:
        return {
            "sha256": self.sha256,
            "size": self.size,
            "kind": self.kind,
            "format": self.format,
        }

    @classmethod
    def from_dict(cls, arcname: str, data: dict) -> "FileEntry":
        return cls(
            path=arcname,
            sha256=data["sha256"],
            size=int(data["size"]),
            kind=data.get("kind", "material"),
            format=data.get("format"),
        )


@dataclass(frozen=True)
class PlannedFile:
    arcname: str            # path inside the disk
    source: Path            # source file in the export/desk tree
    kind: str = "material"
    fmt: Optional[str] = None


@dataclass
class PackPlan:
    strategy: str
    capacity_bytes: int
    carried: List[str] = field(default_factory=list)   # terminal ids, boot order
    omitted: List[str] = field(default_factory=list)
    files: List[str] = field(default_factory=list)     # arcnames selected
    content_bytes: int = 0                             # sum of selected content files
    manifest_reserve: int = MANIFEST_RESERVE_BYTES

    @property
    def projected_total(self) -> int:
        return self.content_bytes + self.manifest_reserve


class DiskImage:
    """A file-backed disk with a hard capacity cap enforced on the tree."""

    def __init__(self, root: Path | str, capacity_bytes: int, disk_id: str):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.capacity_bytes = int(capacity_bytes)
        self.disk_id = disk_id
        self.entries: Dict[str, FileEntry] = {}

    def add_bytes(self, arcname: str, data: bytes, *, kind: str = "material",
                  fmt: Optional[str] = None) -> FileEntry:
        path = self.root / arcname
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        entry = FileEntry(
            path=arcname, sha256=sha256_hex(data), size=len(data),
            kind=kind, format=fmt,
        )
        self.entries[arcname] = entry
        return entry

    def add_file(self, planned: PlannedFile) -> FileEntry:
        data = Path(planned.source).read_bytes()
        return self.add_bytes(
            planned.arcname, data, kind=planned.kind, fmt=planned.fmt
        )

    def content_bytes(self) -> int:
        return sum(e.size for e in self.entries.values())

    def write_manifest(self, signer: Signer = RECOVERY_SIGNER) -> Path:
        total = tree_bytes(self.root)  # payload already on disk
        body = {
            "format": "DISKMAN/1",
            "disk_id": self.disk_id,
            "capacity_bytes": self.capacity_bytes,
            "file_count": len(self.entries),
            "content_bytes": self.content_bytes(),
            "files": {arc: e.to_dict() for arc, e in sorted(self.entries.items())},
        }
        manifest_path = self.root / MANIFEST_NAME
        write_json(manifest_path, body)
        write_seal_sidecar(manifest_path, signer)
        final_total = tree_bytes(self.root)
        if final_total > self.capacity_bytes:
            raise DiskFull(
                f"disk {self.disk_id!r} needs {final_total} bytes but cap is "
                f"{self.capacity_bytes}"
            )
        return manifest_path


def tree_bytes(root: Path | str) -> int:
    root = Path(root)
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file())


def tree_hashes(root: Path | str) -> Dict[str, str]:
    """sha256 of every file keyed by posix relative path (disk snapshot)."""
    root = Path(root)
    out: Dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[p.relative_to(root).as_posix()] = sha256_file(p)[0]
    return out


def withdraw_files(root: Path | str, arcnames: Sequence[str]) -> List[str]:
    """Physically remove files from a rehearsal disk; return removed arcs."""
    root = Path(root)
    removed: List[str] = []
    for arc in arcnames:
        path = root / arc
        if path.exists():
            path.unlink()
            removed.append(arc)
    return removed


# --- planning ---------------------------------------------------------------

def plan_packaging(
    *,
    strategy: str,
    capacity_bytes: int,
    ordered: Sequence[ShiftCommitment],
    required_for: Callable[[ShiftCommitment], Sequence[PlannedFile]],
    global_files: Sequence[PlannedFile] = (),
    manifest_reserve: int = MANIFEST_RESERVE_BYTES,
) -> PackPlan:
    """Select files for the disk in signed boot order under the cap.

    Global files (provenance basis + the recovery registry) are always taken.
    A terminal is carried only if its *new* load set fits; at the first
    non-fitting priority the planner stops, so the signed order is honored.
    Shared artifacts (one table base used by several slice terminals) are
    counted once.
    """
    plan = PackPlan(
        strategy=strategy,
        capacity_bytes=int(capacity_bytes),
        manifest_reserve=manifest_reserve,
    )
    selected: Dict[str, PlannedFile] = {}

    def add_all(files: Sequence[PlannedFile]) -> int:
        added = 0
        for pf in files:
            if pf.arcname not in selected:
                selected[pf.arcname] = pf
                added += Path(pf.source).stat().st_size
        return added

    add_all(global_files)
    plan.files = sorted(selected)
    plan.content_bytes = sum(Path(pf.source).stat().st_size for pf in selected.values())

    for commitment in ordered:
        needed = list(required_for(commitment))
        new_bytes = 0
        for pf in needed:
            if pf.arcname not in selected:
                new_bytes += Path(pf.source).stat().st_size
        if plan.content_bytes + new_bytes + manifest_reserve <= capacity_bytes:
            add_all(needed)
            plan.carried.append(commitment.terminal_id)
            plan.files = sorted(selected)
            plan.content_bytes = sum(
                Path(pf.source).stat().st_size for pf in selected.values()
            )
        else:
            plan.omitted.append(commitment.terminal_id)
            # Signed order: do not jump to lower-priority terminals.
            break
    plan.fits = plan.projected_total <= capacity_bytes
    return plan


def materialize_plan(disk_root: Path | str, plan: PackPlan,
                     file_index: Dict[str, PlannedFile],
                     *, disk_id: str, capacity_bytes: int,
                     signer: Signer = RECOVERY_SIGNER) -> DiskImage:
    """Copy the planned files into *disk_root* and seal the disk manifest."""
    disk = DiskImage(disk_root, capacity_bytes, disk_id)
    for arc in plan.files:
        pf = file_index[arc]
        disk.add_file(pf)
    disk.write_manifest(signer)
    return disk


def copy_disk(source: Path | str, destination: Path | str) -> Path:
    """Copy a packed disk tree to a rehearsal location (mutations stay there)."""
    dst = Path(destination)
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(Path(source), dst)
    return dst


# --- preflight --------------------------------------------------------------

def preflight_disk(disk_root: Path | str,
                   signer: Signer = RECOVERY_SIGNER) -> dict:
    """Verify the disk seal and every manifest entry against real bytes."""
    root = Path(disk_root)
    manifest_path = root / MANIFEST_NAME
    result: dict = {
        "disk_root": str(root),
        "manifest_present": manifest_path.exists(),
        "manifest_seal_ok": False,
        "manifest": None,
        "missing": [],
        "hash_mismatches": [],
        "size_mismatches": [],
        "unlisted_files": [],
        "tree": tree_hashes(root) if root.exists() else {},
    }
    if not manifest_path.exists():
        return result
    raw = manifest_path.read_bytes()
    sig_path = Path(str(manifest_path) + ".sig")
    if sig_path.exists():
        from .canon import read_seal_sidecar
        seal = read_seal_sidecar(manifest_path)
        result["manifest_seal_ok"] = signer.verify_bytes(raw, seal)
    try:
        import json
        body = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return result
    result["manifest"] = body
    for arc, entry in body.get("files", {}).items():
        path = root / arc
        if not path.exists():
            result["missing"].append(arc)
            continue
        digest, size = sha256_file(path)
        if digest != entry["sha256"]:
            result["hash_mismatches"].append(arc)
        if size != entry["size"]:
            result["size_mismatches"].append(arc)
    listed = set(body.get("files", {})) | {MANIFEST_NAME, MANIFEST_SIG_NAME}
    for arc in result["tree"]:
        if arc not in listed:
            result["unlisted_files"].append(arc)
    return result
