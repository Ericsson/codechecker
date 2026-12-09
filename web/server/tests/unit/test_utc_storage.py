# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------

"""
Test that the server writes dates into the database in UTC and converts the
POSIX timestamps of API filters to UTC, regardless of its own timezone.
"""


from datetime import datetime, timedelta

import sqlalchemy
from sqlalchemy.orm import sessionmaker

from codechecker_api.python.DBAccess_v6.ttypes import DateInterval, \
    ReportDate, ReportFilter, RunFilter

from codechecker_server.api.report_server import process_report_filter, \
    process_run_filter
from codechecker_server.database import db_cleanup
from codechecker_server.database.config_db_model import \
    PersonalAccessToken, Session as SessionRecord
from codechecker_server.database.run_db_model import \
    Base as RunBase, Run, RunLock

from .timezone_utils import TimezoneTestCase, utc_now


CLOSE = timedelta(seconds=5)

# 2024-07-01 12:00:00 UTC, when Budapest is at UTC+02:00.
SUMMER_TS = 1719835200
SUMMER_UTC = datetime(2024, 7, 1, 12, 0, 0)


def _bound_datetimes(clause) -> list:
    """ Return the datetime parameters bound in an SQL expression. """
    params = clause.compile().params
    return [v for v in params.values() if isinstance(v, datetime)]


class ModelDatesTestCase(TimezoneTestCase):
    """ Dates set by the database models are naive UTC values. """

    def test_run_date(self):
        run = Run('name', 'version')
        self.assertAlmostEqual(run.date, utc_now(), delta=CLOSE)

    def test_run_lock_dates(self):
        lock = RunLock('name', 'user')
        self.assertAlmostEqual(lock.locked_at, utc_now(), delta=CLOSE)

        lock.locked_at = datetime(2000, 1, 1)
        lock.touch()
        self.assertAlmostEqual(lock.locked_at, utc_now(), delta=CLOSE)

    def test_run_lock_expiry(self):
        grace = 600
        lock = RunLock('name', 'user')

        lock.locked_at = utc_now() - timedelta(seconds=grace - 5)
        self.assertFalse(lock.has_expired(grace))

        lock.locked_at = utc_now() - timedelta(seconds=grace + 5)
        self.assertTrue(lock.has_expired(grace))

    def test_auth_session_last_access(self):
        record = SessionRecord('a' * 32, 'user', '')
        self.assertAlmostEqual(record.last_access, utc_now(), delta=CLOSE)

    def test_personal_access_token_dates(self):
        token = PersonalAccessToken('user', 'name', 'a' * 32, '', '', 10)
        self.assertAlmostEqual(token.creation_date, utc_now(), delta=CLOSE)
        self.assertEqual(token.last_access, token.creation_date)
        self.assertEqual(token.expiration,
                         token.creation_date + timedelta(days=10))


class _FakeProduct:
    """ The parts of a Product that the run DB cleanup functions use. """

    def __init__(self, session_factory):
        self.session_factory = session_factory
        self.endpoint = 'test'


class RunLockCleanupTestCase(TimezoneTestCase):
    """ Expired run locks are removed based on UTC lock times. """

    def test_remove_expired_run_locks(self):
        engine = sqlalchemy.create_engine('sqlite://')
        RunBase.metadata.create_all(engine)
        factory = sessionmaker(bind=engine)
        timeout = db_cleanup.RUN_LOCK_TIMEOUT_IN_DATABASE

        session = factory()
        fresh = RunLock('fresh')
        fresh.locked_at = utc_now() - timedelta(seconds=timeout - 60)
        expired = RunLock('expired')
        expired.locked_at = utc_now() - timedelta(seconds=timeout + 60)
        session.add_all([fresh, expired])
        session.commit()
        session.close()

        db_cleanup.remove_expired_run_locks(_FakeProduct(factory))

        session = factory()
        names = [lock.name for lock in session.query(RunLock)]
        session.close()
        self.assertEqual(names, ['fresh'])


class FilterTimestampTestCase(TimezoneTestCase):
    """ POSIX timestamps in API filters are compared as UTC datetimes. """

    def setUp(self):
        super().setUp()
        engine = sqlalchemy.create_engine('sqlite://')
        RunBase.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)()

    def tearDown(self):
        self.session.close()
        super().tearDown()

    def __report_filter_dates(self, report_filter):
        clause, _ = process_report_filter(self.session, None, report_filter)
        return _bound_datetimes(clause)

    def test_first_detection_and_fix_date(self):
        self.assertEqual(
            self.__report_filter_dates(
                ReportFilter(firstDetectionDate=SUMMER_TS)),
            [SUMMER_UTC])
        self.assertEqual(
            self.__report_filter_dates(ReportFilter(fixDate=SUMMER_TS)),
            [SUMMER_UTC])

    def test_detected_and_fixed_intervals(self):
        interval = DateInterval(before=SUMMER_TS, after=SUMMER_TS)
        report_filter = ReportFilter(
            date=ReportDate(detected=interval, fixed=interval))
        self.assertEqual(self.__report_filter_dates(report_filter),
                         [SUMMER_UTC] * 4)

    def test_run_filter_times(self):
        query = process_run_filter(
            self.session, self.session.query(Run),
            RunFilter(beforeTime=SUMMER_TS, afterTime=SUMMER_TS))
        self.assertEqual(_bound_datetimes(query.statement),
                         [SUMMER_UTC] * 2)
