# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------

"""
Test that sessions and personal access tokens, whose dates are stored in UTC,
are valid just before they expire and invalid just after, when the server
runs in a timezone that is not UTC.
"""


from datetime import timedelta

import sqlalchemy
from sqlalchemy.orm import sessionmaker

from codechecker_api.python.shared.ttypes import RequestFailed

from codechecker_server.database import db_cleanup
from codechecker_server.database.config_db_model import \
    Base as ConfigBase, PersonalAccessToken, Session as SessionRecord
from codechecker_server.session_manager import _Session, SessionManager

from .timezone_utils import TimezoneTestCase, utc_now


LIFETIME = 300
REFRESH_TIME = 60
MARGIN = 5


def _ago(seconds):
    return utc_now() - timedelta(seconds=seconds)


def _make_session(last_access):
    return _Session(token='a' * 32, username='user', groups=[],
                    session_lifetime=LIFETIME, refresh_time=REFRESH_TIME,
                    last_access=last_access)


def _config_db():
    engine = sqlalchemy.create_engine('sqlite://')
    ConfigBase.metadata.create_all(engine)
    return sessionmaker(bind=engine)


class SessionExpiryTestCase(TimezoneTestCase):
    """ Session lifetime and refresh time, measured from UTC last access. """

    def test_new_session_is_alive(self):
        session = _Session('a' * 32, 'user', [], LIFETIME, REFRESH_TIME)
        self.assertTrue(session.is_alive)
        self.assertFalse(session.is_refresh_time_expire)

    def test_alive_just_before_lifetime(self):
        self.assertTrue(_make_session(_ago(LIFETIME - MARGIN)).is_alive)

    def test_dead_just_after_lifetime(self):
        self.assertFalse(_make_session(_ago(LIFETIME + MARGIN)).is_alive)

    def test_refresh_time(self):
        self.assertFalse(
            _make_session(_ago(REFRESH_TIME - MARGIN)).is_refresh_time_expire)
        self.assertTrue(
            _make_session(_ago(REFRESH_TIME + MARGIN)).is_refresh_time_expire)


class ExpiredSessionCleanupTestCase(TimezoneTestCase):
    """ Session records are deleted from the DB once their lifetime ends. """

    def test_delete_expired_auth_sessions(self):
        factory = _config_db()
        session = factory()
        for token, age in (('a', LIFETIME - MARGIN), ('b', LIFETIME + MARGIN),
                           ('c', LIFETIME - MARGIN)):
            record = SessionRecord(token * 32, 'user' if token != 'c'
                                   else 'other', '')
            record.last_access = _ago(age)
            session.add(record)
        session.commit()
        session.close()

        db_cleanup.delete_expired_auth_sessions(factory, LIFETIME, 'user')

        session = factory()
        tokens = sorted(r.token[0] for r in session.query(SessionRecord))
        session.close()
        self.assertEqual(tokens, ['a', 'c'])

        # Without a user name every user's expired sessions are deleted.
        session = factory()
        record = session.query(SessionRecord) \
            .filter(SessionRecord.token == 'c' * 32).one()
        record.last_access = _ago(LIFETIME + MARGIN)
        session.commit()
        session.close()

        db_cleanup.delete_expired_auth_sessions(factory, LIFETIME, None)

        session = factory()
        tokens = sorted(r.token[0] for r in session.query(SessionRecord))
        session.close()
        self.assertEqual(tokens, ['a'])


class PersonalAccessTokenExpiryTestCase(TimezoneTestCase):
    """ Personal access tokens are rejected once their expiration passes. """

    def setUp(self):
        super().setUp()
        self.factory = _config_db()
        self.manager = SessionManager.__new__(SessionManager)
        self.manager._SessionManager__config_db_sessionmaker = self.factory

    def __add_token(self, expiration):
        session = self.factory()
        token = PersonalAccessToken('user', 'name', 't' * 32, '', 'group', 1)
        token.creation_date = token.last_access = _ago(3600)
        token.expiration = expiration
        session.add(token)
        session.commit()
        session.close()

    def __login(self):
        # pylint: disable=protected-access
        return self.manager._SessionManager__try_personal_access_token(
            'user:' + 't' * 32)

    def test_valid_just_before_expiration(self):
        self.__add_token(utc_now() + timedelta(seconds=MARGIN))
        self.assertEqual(self.__login(),
                         {'username': 'user', 'groups': ['group']})

        # A successful login records the access time in UTC.
        session = self.factory()
        token = session.query(PersonalAccessToken).one()
        session.close()
        self.assertAlmostEqual(token.last_access, utc_now(),
                               delta=timedelta(seconds=MARGIN))

    def test_invalid_just_after_expiration(self):
        self.__add_token(utc_now() - timedelta(seconds=MARGIN))
        with self.assertRaises(RequestFailed):
            self.__login()
