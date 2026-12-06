"""Branch-terminal recovery from a single capacity-limited recovery disk.

The package builds on the existing ``privacydesk`` publication/board machinery
and adds the recovery layer the branch story needs:

* :mod:`recoverydesk.publisher` -- exportable, sealed recovery materials with
  review basis (confirmed publications, slice attribution, validity);
* :mod:`recoverydesk.disk` -- real file-backed disk, byte cap, signed boot-order
  packing plan and manifest preflight;
* :mod:`recoverydesk.registry` -- the recovery desk's separate terminal
  registry (readable package versions, boot order, shift commitments) and the
  per-round re-registration log;
* :mod:`recoverydesk.runner` -- boots each terminal from the files actually on
  the disk, verifies the chain and restores a displayable panel;
* :mod:`recoverydesk.drill` -- the small-disk two-incident rehearsal and the
  comparison report answering "how many panel commitments does one disk carry".
"""

from .models import (
    READER_HEADS,
    ShiftCommitment,
    Validity,
    ReaderHead,
)
from .registry import RecoveryDeskRegistry, Registration, BootResult
from .runner import RecoveryRunner
from .disk import DiskImage, PackPlan, plan_packaging, preflight_disk

__all__ = [
    "READER_HEADS",
    "ShiftCommitment",
    "Validity",
    "ReaderHead",
    "RecoveryDeskRegistry",
    "Registration",
    "BootResult",
    "RecoveryRunner",
    "DiskImage",
    "PackPlan",
    "plan_packaging",
    "preflight_disk",
]
