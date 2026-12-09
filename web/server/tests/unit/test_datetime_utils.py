# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------

""" Test the helpers that produce the naive UTC values stored in the DB. """


from datetime import datetime, timedelta

from codechecker_server.database.datetime_utils import utc_from_timestamp, \
    utc_now, utc_to_timestamp

from .timezone_utils import TimezoneTestCase, utc_now as expected_utc_now


class DatetimeUtilsTestCase(TimezoneTestCase):
    """ The helpers must not depend on the process timezone. """

    def test_utc_now_is_naive_utc(self):
        now = utc_now()
        self.assertIsNone(now.tzinfo)
        self.assertAlmostEqual(now, expected_utc_now(),
                               delta=timedelta(seconds=5))

    def test_utc_from_timestamp(self):
        self.assertEqual(utc_from_timestamp(0), datetime(1970, 1, 1))
        self.assertEqual(utc_from_timestamp(1719835200),
                         datetime(2024, 7, 1, 12, 0, 0))
        self.assertEqual(utc_from_timestamp(1705320000),
                         datetime(2024, 1, 15, 12, 0, 0))
        self.assertIsNone(utc_from_timestamp(None))

    def test_utc_to_timestamp(self):
        self.assertEqual(utc_to_timestamp(datetime(2024, 7, 1, 12, 0, 0)),
                         1719835200)
        self.assertEqual(utc_to_timestamp(datetime(1970, 1, 1)), 0)
        self.assertIsNone(utc_to_timestamp(None))

    def test_round_trip(self):
        for ts in (0, 1711846799, 1711846800, 1729990800, 1729994400):
            self.assertEqual(utc_to_timestamp(utc_from_timestamp(ts)), ts)
