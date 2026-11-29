# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------

""" Helpers for unit tests that depend on the process timezone. """


from datetime import datetime, timezone
import os
import time
import unittest


def utc_now() -> datetime:
    """ The current time as a naive UTC datetime, like database values. """
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TimezoneTestCase(unittest.TestCase):
    """
    Runs every test with the process timezone set to TIMEZONE. The default
    has a non-zero UTC offset and DST, so mixing up local time and UTC makes
    the tests fail.
    """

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
