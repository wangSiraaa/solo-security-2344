"""An acknowledged publication cannot be used as an exhibit for a new period."""

from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from privacydesk.board import DisplayBoard, PeriodMismatch, PublicationIndex
from privacydesk.core import Budget
from privacydesk.query_desk import QueryDesk


class CheckPublicationPeriod(unittest.TestCase):
    def test_publication_stamp_survives_exhibit_relabeling(self):
        desk = QueryDesk(Budget())
        index = PublicationIndex()
        signed = desk.ask_detailed("show-4", [(4, "opening", ("example-home",))])
        desk.ack(signed.record.release_id)
        public = desk.deliver_exhibit("show-4", index)
        board = DisplayBoard(current_period=5, index=index)

        with self.assertRaises(PeriodMismatch):
            board.mount(replace(public, period=5))
        self.assertEqual(board.exhibits(), [])


if __name__ == "__main__":
    unittest.main()
