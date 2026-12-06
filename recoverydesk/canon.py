"""Deterministic serialization, content hashes and desk seals.

The recovery disk is a set of *real files* rather than an in-memory story:

* every signed JSON artifact is sealed over the exact bytes written to disk,
  so a seal is checked by re-reading the file;
* every payload is bound into the disk manifest by ``sha256`` and size;
* the publishing desk and the recovery desk use distinct key ids.

The HMAC keys here are fixed toy secrets, exactly like the deterministic mock
mechanism in :mod:`privacydesk`.  This exercise is about the recovery
accounting and the verification chain, not real key management.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict

# Canonical form: sorted keys, no whitespace, unicode left as-is.  The same
# bytes are produced on every run, which is what makes seals and hashes
# reproducible across the Git worktree comparison and the two drill rounds.
CANON_KWARGS = dict(sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_bytes(obj: Any) -> bytes:
    return json.dumps(obj, **CANON_KWARGS).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> tuple[str, int]:
    raw = Path(path).read_bytes()
    return sha256_hex(raw), len(raw)


@dataclass(frozen=True)
class Seal:
    """A signature envelope stored next to the artifact it seals."""

    alg: str
    key_id: str
    sig: str

    def to_dict(self) -> Dict[str, str]:
        return {"alg": self.alg, "key_id": self.key_id, "sig": self.sig}

    @classmethod
    def from_dict(cls, data: Dict[str, str]) -> "Seal":
        return cls(alg=data["alg"], key_id=data["key_id"], sig=data["sig"])


class Signer:
    """HMAC-SHA256 signer with a key id and constant-time verification."""

    ALG = "HMAC-SHA256"

    def __init__(self, key_id: str, secret: str | bytes):
        self.key_id = key_id
        self._secret = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)

    def seal_bytes(self, data: bytes) -> Seal:
        sig = hmac.new(self._secret, data, hashlib.sha256).hexdigest()
        return Seal(alg=self.ALG, key_id=self.key_id, sig=sig)

    def seal_object(self, obj: Any) -> Seal:
        return self.seal_bytes(canonical_bytes(obj))

    def verify_bytes(self, data: bytes, seal: Seal | Dict[str, Any] | None) -> bool:
        if seal is None:
            return False
        if isinstance(seal, dict):
            try:
                seal = Seal.from_dict(seal)
            except KeyError:
                return False
        if seal.alg != self.ALG or seal.key_id != self.key_id:
            return False
        expected = self.seal_bytes(data).sig
        return hmac.compare_digest(expected, seal.sig)

    def verify_object(self, obj: Any, seal: Seal | Dict[str, Any] | None) -> bool:
        return self.verify_bytes(canonical_bytes(obj), seal)


# The two roles in the story hold separate toy keys.
PUBLISH_SIGNER = Signer("zongguan-publish-desk", "toy-secret-publishing-2344")
RECOVERY_SIGNER = Signer("huifu-recovery-desk", "toy-secret-recovery-2344")


def write_json(path: Path, obj: Any) -> bytes:
    """Write canonical JSON and return the exact bytes written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = canonical_bytes(obj)
    path.write_bytes(raw)
    return raw


def write_seal_sidecar(artifact: Path, signer: Signer) -> Path:
    """Sign the exact bytes of *artifact* and write ``<artifact>.sig``."""
    seal = signer.seal_bytes(artifact.read_bytes())
    sidecar = Path(str(artifact) + ".sig")
    write_json(sidecar, seal.to_dict())
    return sidecar


def read_seal_sidecar(artifact: Path) -> Seal:
    return Seal.from_dict(json.loads(Path(str(artifact) + ".sig").read_text("utf-8")))
