"""A public release already acknowledged is replayed without a second debit."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from privacydesk.core import Budget
from privacydesk.query_desk import QueryDesk


class RepeatAcknowledgedRelease(unittest.TestCase):
    def test_replay_preserves_public_release_and_charge(self):
        desk = QueryDesk(Budget({"example-home": 1.0}))
        slots = [(4, "morning", ("example-home",))]
        signed = desk.ask_detailed("public-morning", slots)
        desk.ack(signed.record.release_id)
        public = desk.deliver_exhibit("public-morning")

        replay = desk.ask_detailed("public-morning", slots)
        desk.ack(replay.record.release_id)

        self.assertEqual(desk.deliver_exhibit("public-morning"), public)
        self.assertEqual(desk.charge_total(), 1.0)


if __name__ == "__main__":
    unittest.main()
