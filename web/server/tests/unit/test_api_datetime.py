# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------

""" Test the conversion of datetimes to and from API date strings. """


from datetime import datetime, timedelta, timezone
import os
import time
import unittest

from codechecker_server.api.common import api_str_to_datetime, \
    datetime_to_api_str


class _TimezoneTestCase(unittest.TestCase):
    """ Runs every test with the process timezone set to TIMEZONE. """

    TIMEZONE = 'Europe/Budapest'

    def setUp(self):
        self.__old_tz = os.environ.get('TZ')
        os.environ['TZ'] = self.TIMEZONE
        time.tzset()

    def tearDown(self):
        if self.__old_tz is None:
            os.environ.pop('TZ', None)
        else:
            os.environ['TZ'] = self.__old_tz
        time.tzset()


class ApiDatetimeTestCase(_TimezoneTestCase):
    """
    The server stores naive datetimes in UTC. The API must send them with an
    explicit UTC offset and accept both the old offset-less format, which is
    in the server's local timezone, and the new one.
    """

    def test_none(self):
        self.assertIsNone(datetime_to_api_str(None))

    def test_naive_is_utc_in_summer(self):
        self.assertEqual(
            datetime_to_api_str(datetime(2024, 7, 1, 12, 0, 0, 123456)),
            '2024-07-01 12:00:00.123456+00:00')

    def test_naive_is_utc_in_winter(self):
        self.assertEqual(
            datetime_to_api_str(datetime(2024, 1, 15, 12, 0, 0, 123456)),
            '2024-01-15 12:00:00.123456+00:00')

    def test_microseconds_always_present(self):
        self.assertEqual(
            datetime_to_api_str(datetime(2024, 7, 1, 12, 0, 0)),
            '2024-07-01 12:00:00.000000+00:00')

    def test_aware_value_is_sent_in_utc(self):
        self.assertEqual(
            datetime_to_api_str(
                datetime(2024, 7, 1, 12, 0, 0,
                         tzinfo=timezone(timedelta(hours=2)))),
            '2024-07-01 10:00:00.000000+00:00')

    def test_parse_legacy_format_as_server_local(self):
        # Old servers sent offset-less dates in their local timezone, e.g. in
        # export files. They are converted to UTC.
        self.assertEqual(
            api_str_to_datetime('2024-07-01 12:00:00.123456'),
            datetime(2024, 7, 1, 10, 0, 0, 123456))
        self.assertEqual(
            api_str_to_datetime('2024-01-15 12:00:00.123456'),
            datetime(2024, 1, 15, 11, 0, 0, 123456))

    def test_parse_legacy_format_without_microseconds(self):
        # Old servers used str(), which drops the fraction when it is zero.
        self.assertEqual(
            api_str_to_datetime('2024-07-01 12:00:00'),
            datetime(2024, 7, 1, 10, 0, 0))

    def test_parse_offset_to_utc(self):
        # The result is naive and in UTC, like database values.
        self.assertEqual(
            api_str_to_datetime('2024-07-01 10:00:00.000000+00:00'),
            datetime(2024, 7, 1, 10, 0, 0))
        self.assertEqual(
            api_str_to_datetime('2024-07-01 12:00:00.000000+02:00'),
            datetime(2024, 7, 1, 10, 0, 0))
        self.assertEqual(
            api_str_to_datetime('2024-01-15 06:30:00.000001-05:00'),
            datetime(2024, 1, 15, 11, 30, 0, 1))

    def test_round_trip(self):
        # Around the spring DST change in Budapest, which must not matter.
        dt = datetime(2024, 3, 31, 0, 59, 59, 999999)
        self.assertEqual(api_str_to_datetime(datetime_to_api_str(dt)), dt)
        dt = dt + timedelta(hours=1)
        self.assertEqual(api_str_to_datetime(datetime_to_api_str(dt)), dt)


class ApiDatetimeOtherTimezoneTestCase(_TimezoneTestCase):
    """ The API format of UTC values does not depend on the server's TZ. """

    TIMEZONE = 'America/New_York'

    def test_naive_is_utc(self):
        self.assertEqual(
            datetime_to_api_str(datetime(2024, 7, 1, 12, 0, 0)),
            '2024-07-01 12:00:00.000000+00:00')

    def test_parse_legacy_format_as_server_local(self):
        self.assertEqual(
            api_str_to_datetime('2024-07-01 12:00:00'),
            datetime(2024, 7, 1, 16, 0, 0))
