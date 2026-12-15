# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------

"""
Background task timestamps are stored as naive UTC, so a database in a
non-UTC time zone does not shift them.
"""

import unittest
from datetime import datetime, timezone

from codechecker_server.api.tasks import _db_timestamp_to_posix_epoch, \
    _posix_epoch_to_db_timestamp
from codechecker_server.database.config_db_model import BackgroundTask


class BackgroundTaskTimestampTest(unittest.TestCase):
    def test_timestamps_are_naive_utc(self):
        task = BackgroundTask("token", "kind", "summary", "machine", None)
        task.set_enqueued()
        task.set_running()
        task.set_finished()

        now = datetime.now(timezone.utc).timestamp()
        for value in (task.last_seen_at, task.enqueued_at,
                      task.started_at, task.finished_at):
            self.assertIsNone(value.tzinfo)
            self.assertAlmostEqual(_db_timestamp_to_posix_epoch(value), now,
                                   delta=5)

    def test_epoch_round_trip(self):
        value = _posix_epoch_to_db_timestamp(1700000000)
        self.assertIsNone(value.tzinfo)
        self.assertEqual(_db_timestamp_to_posix_epoch(value), 1700000000)
