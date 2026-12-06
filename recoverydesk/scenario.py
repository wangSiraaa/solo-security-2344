"""Build the rehearsal day from the *existing* privacydesk machinery.

Everything the recovery disk carries is derived from real confirmed
publications made through :class:`privacydesk.query_desk.QueryDesk`:

* ``pub-table-week`` / ``pub-table-day`` are published tables whose public
  cells are sliced by table-sharing branch terminals;
* ``pub-shift-c1`` / ``pub-shift-d1`` are direct paid releases whose exact
  public values two terminals are authorized to show for the shift;
* ``pub-old-p6`` is a genuine period-6 publication: the late item that the
  period-7 board/recovery gate must refuse (the same beat as
  ``baseline_checks/stamp.py``).

The numbers are deterministic (the mock mechanism is a fixed hash), so the
whole drill is reproducible byte-for-byte.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Tuple

from privacydesk.board import PublicationIndex
from privacydesk.catalog import CheckinCatalog
from privacydesk.core import Budget, Mechanism
from privacydesk.query_desk import PublishedTable, QueryDesk

from .canon import PUBLISH_SIGNER, Seal
from .models import ShiftCommitment, Validity

CURRENT_PERIOD = 7
SHIFT_ID = "S7-晚班"
CLOCK_NOW = "2026-12-06T20:30:00+08:00"
EXPORTED_AT = "2026-12-06T20:35:00+08:00"
VALIDITY = Validity(
    period=CURRENT_PERIOD,
    shift_id=SHIFT_ID,
    valid_from="2026-12-06T18:00:00+08:00",
    valid_until="2026-12-07T02:00:00+08:00",
)

# The deliberately small disk used by the rehearsal (bytes).  It is sized so
# that the chosen shared-base layout (A) carries the first five signed
# commitments and cuts the lowest-priority direct terminal, while the
# per-terminal layout (B) fits strictly fewer; see drill.py for the measured
# packing table.
SMALL_DISK_CAPACITY = 16 * 1024  # 16 KiB


@dataclass
class Scenario:
    catalog: CheckinCatalog
    desk: QueryDesk
    index: PublicationIndex
    validity: Validity
    clock: str
    exported_at: str
    tables: dict
    direct_records: dict
    old_record: object
    signed_commitments: List[Tuple[ShiftCommitment, Seal]]
    # Human-readable scenario facts used by the report.
    notes: dict = field(default_factory=dict)

    def commitment(self, terminal_id: str) -> ShiftCommitment:
        for c, _seal in self.signed_commitments:
            if c.terminal_id == terminal_id:
                return c
        raise KeyError(terminal_id)


def _catalog() -> CheckinCatalog:
    cat = CheckinCatalog()
    # Period 7 (current board period) slots.
    cat.register_slot(7, "mon-am", ["h1", "h2"])
    cat.register_slot(7, "mon-pm", ["h1", "h3"])
    cat.register_slot(7, "tue-am", ["h2", "h4"])
    cat.register_slot(7, "wed-am", ["h3", "h5"])
    cat.register_slot(7, "wed-pm", ["h4", "h6"])
    cat.register_slot(7, "c1-screen", ["h7", "h8"])
    cat.register_slot(7, "d1-screen", ["h9", "h10"])
    # A genuine previous-period slot for the late-item beat.
    cat.register_slot(6, "p6-late", ["h1", "h2"])
    return cat


def build_scenario() -> Scenario:
    cat = _catalog()
    desk = QueryDesk(Budget(default=6.0), Mechanism(), cost=1.0)
    index = PublicationIndex()

    # --- confirmed publications at the main library -----------------------
    week: PublishedTable = desk.ask_table(
        "pub-table-week",
        cat.slots([(7, "mon-am"), (7, "mon-pm"), (7, "tue-am")]),
    )
    day: PublishedTable = desk.ask_table(
        "pub-table-day",
        cat.slots([(7, "wed-am"), (7, "wed-pm")]),
    )
    c1_signed = desk.ask_detailed("pub-shift-c1", cat.slots([(7, "c1-screen")]))
    desk.ack(c1_signed.record.release_id)
    d1_signed = desk.ask_detailed("pub-shift-d1", cat.slots([(7, "d1-screen")]))
    desk.ack(d1_signed.record.release_id)
    old_signed = desk.ask_detailed("pub-old-p6", cat.slots([(6, "p6-late")]))
    desk.ack(old_signed.record.release_id)

    # Metadata-only period stamps for every publication (the review basis).
    for record in desk.ledger.all_records():
        index.register(record.release_id, record.period)

    # --- slice values are composed by the REAL table route -----------------
    a1 = week.compose([(7, "mon-am"), (7, "tue-am")])   # T-A1 high priority
    a2 = week.compose([(7, "mon-pm")])                 # T-A2
    b1 = day.compose([(7, "wed-am")])                  # T-B1 (old head nominal? no: RH-2)
    b2 = day.compose([(7, "wed-pm")])                  # T-B2
    c1_value = c1_signed.record.public_value
    d1_value = d1_signed.record.public_value

    def seal_commitment(c: ShiftCommitment) -> Tuple[ShiftCommitment, Seal]:
        return c, PUBLISH_SIGNER.seal_object(c.to_dict())

    commitments: List[ShiftCommitment] = [
        ShiftCommitment(
            terminal_id="T-A1", branch="甲分馆", panel_title="甲馆主展板（周表切片）",
            priority=1, head_id="RH-2", route="table", validity=VALIDITY,
            expected_value=a1.public_value, fingerprint=week.record.fingerprint,
            period=7, table_release_id=week.record.release_id,
            slots=((7, "mon-am"), (7, "tue-am")),
        ),
        ShiftCommitment(
            terminal_id="T-B1", branch="乙分馆", panel_title="乙馆主展板（日表早切片）",
            priority=2, head_id="RH-2", route="table", validity=VALIDITY,
            expected_value=b1.public_value, fingerprint=day.record.fingerprint,
            period=7, table_release_id=day.record.release_id,
            slots=((7, "wed-am"),),
        ),
        ShiftCommitment(
            terminal_id="T-A2", branch="甲分馆", panel_title="甲馆侧展板（周表午切片）",
            priority=3, head_id="RH-2", route="table", validity=VALIDITY,
            expected_value=a2.public_value, fingerprint=week.record.fingerprint,
            period=7, table_release_id=week.record.release_id,
            slots=((7, "mon-pm"),),
        ),
        ShiftCommitment(
            terminal_id="T-C1", branch="丙分馆", panel_title="丙馆当班值图屏（直值）",
            priority=4, head_id="RH-1", route="direct", validity=VALIDITY,
            expected_value=c1_value, fingerprint=c1_signed.record.fingerprint,
            period=7, release_id=c1_signed.record.release_id,
            query_key="pub-shift-c1",
        ),
        ShiftCommitment(
            terminal_id="T-B2", branch="乙分馆", panel_title="乙馆侧展板（日表晚切片）",
            priority=5, head_id="RH-2", route="table", validity=VALIDITY,
            expected_value=b2.public_value, fingerprint=day.record.fingerprint,
            period=7, table_release_id=day.record.release_id,
            slots=((7, "wed-pm"),),
        ),
        ShiftCommitment(
            terminal_id="T-D1", branch="丁分馆", panel_title="丁馆公共展板（直值）",
            priority=6, head_id="RH-2", route="direct", validity=VALIDITY,
            expected_value=d1_value, fingerprint=d1_signed.record.fingerprint,
            period=7, release_id=d1_signed.record.release_id,
            query_key="pub-shift-d1",
        ),
    ]

    return Scenario(
        catalog=cat,
        desk=desk,
        index=index,
        validity=VALIDITY,
        clock=CLOCK_NOW,
        exported_at=EXPORTED_AT,
        tables={"pub-table-week": week, "pub-table-day": day},
        direct_records={
            "T-C1": c1_signed.record,
            "T-D1": d1_signed.record,
        },
        old_record=old_signed.record,
        signed_commitments=[seal_commitment(c) for c in commitments],
        notes={
            "removed_table_key": "pub-table-day",
            "removed_table_release_id": day.record.release_id,
            "head_swap_terminal": "T-A1",
            "head_swap_to": "RH-1",
            "capacity_bytes": SMALL_DISK_CAPACITY,
        },
    )
