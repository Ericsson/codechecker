# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------

"""
Test the migrations that convert stored dates from the server's local time to
UTC, on SQLite and, if TEST_DBPORT and TEST_DBUSERNAME are set, PostgreSQL.
"""


from datetime import datetime, timezone
import itertools
import os
import shutil
import tempfile
import time
import unittest
from zoneinfo import ZoneInfo

from alembic import command, config
import sqlalchemy as sa

import codechecker_server
from codechecker_server.database.utc_migration import \
    convert_columns_from_utc, convert_columns_to_utc

from .timezone_utils import TimezoneTestCase


MIGRATIONS = os.path.join(os.path.dirname(codechecker_server.__file__),
                          'migrations')

# The heads before the UTC conversion migrations.
REPORT_PREVIOUS_HEAD = '57f54912b62f'
CONFIG_PREVIOUS_HEAD = '635389f535cd'

SOURCE_TZ_VAR = 'CC_DB_SOURCE_TIMEZONE'

# Local times in Europe/Budapest and the UTC values they must become. The
# spring change is 2024-03-31 02:00 -> 03:00 and the autumn change is
# 2024-10-27 03:00 -> 02:00.
BUDAPEST_CASES = [
    (datetime(2024, 1, 15, 12, 0, 0, 123456),
     datetime(2024, 1, 15, 11, 0, 0, 123456)),
    (datetime(2024, 3, 31, 1, 59, 59, 500000),
     datetime(2024, 3, 31, 0, 59, 59, 500000)),
    (datetime(2024, 3, 31, 3, 0, 0),
     datetime(2024, 3, 31, 1, 0, 0)),
    (datetime(2024, 7, 1, 12, 0, 0),
     datetime(2024, 7, 1, 10, 0, 0)),
    (datetime(2024, 10, 27, 1, 59, 59),
     datetime(2024, 10, 26, 23, 59, 59)),
    # Ambiguous: 02:00-03:00 happens twice. The first (summer time)
    # occurrence is assumed.
    (datetime(2024, 10, 27, 2, 30, 0),
     datetime(2024, 10, 27, 0, 30, 0)),
    (datetime(2024, 10, 27, 3, 0, 0),
     datetime(2024, 10, 27, 2, 0, 0)),
    (datetime(2024, 12, 31, 23, 59, 59, 999999),
     datetime(2024, 12, 31, 22, 59, 59, 999999)),
]

# America/New_York has negative offsets. The spring change is
# 2024-03-10 02:00 -> 03:00 and the autumn change is 2024-11-03 02:00 -> 01:00.
NEW_YORK_CASES = [
    (datetime(2024, 3, 10, 1, 59, 59), datetime(2024, 3, 10, 6, 59, 59)),
    (datetime(2024, 3, 10, 3, 0, 0), datetime(2024, 3, 10, 7, 0, 0)),
    (datetime(2024, 11, 3, 1, 30, 0), datetime(2024, 11, 3, 5, 30, 0)),
    (datetime(2024, 11, 3, 2, 0, 0), datetime(2024, 11, 3, 7, 0, 0)),
]


def _pg_url(database='postgres'):
    port = os.environ.get('TEST_DBPORT')
    user = os.environ.get('TEST_DBUSERNAME')
    if not port or not user:
        return None
    password = os.environ.get('PGPASSWORD', '')
    auth = f'{user}:{password}' if password else user
    return f'postgresql+psycopg2://{auth}@localhost:{port}/{database}'


class _DatabaseMixin:
    """ Creates an empty SQLite database for each test. """

    def create_engine(self):
        self.__dir = tempfile.mkdtemp()
        return sa.create_engine(
            'sqlite:///' + os.path.join(self.__dir, 'test.sqlite'))

    def drop_engine(self, engine):
        engine.dispose()
        shutil.rmtree(self.__dir, ignore_errors=True)


class _PostgresMixin:
    """ Creates an empty PostgreSQL database for each test. """

    __counter = itertools.count()

    def create_engine(self):
        if not _pg_url():
            raise unittest.SkipTest('TEST_DBPORT and TEST_DBUSERNAME are '
                                    'not set.')
        self.__name = f'cc_utc_test_{os.getpid()}_{next(self.__counter)}'
        admin = sa.create_engine(_pg_url(), isolation_level='AUTOCOMMIT')
        with admin.connect() as conn:
            conn.exec_driver_sql(f'CREATE DATABASE {self.__name}')
        admin.dispose()
        return sa.create_engine(_pg_url(self.__name))

    def drop_engine(self, engine):
        engine.dispose()
        admin = sa.create_engine(_pg_url(), isolation_level='AUTOCOMMIT')
        with admin.connect() as conn:
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS {self.__name}')
        admin.dispose()


class _ConversionTests:
    """
    Tests of the conversion helpers on a scratch table. Mixed into test cases
    with a database mixin.
    """

    def setUp(self):  # pylint: disable=invalid-name
        super().setUp()
        self.__old_source_tz = os.environ.pop(SOURCE_TZ_VAR, None)
        self.engine = self.create_engine()
        self.table = sa.Table(
            'dates', sa.MetaData(),
            sa.Column('id', sa.Integer, primary_key=True),
            sa.Column('a', sa.DateTime, nullable=True),
            sa.Column('b', sa.DateTime, nullable=True))
        self.table.metadata.create_all(self.engine)

        self.statements = []
        sa.event.listen(self.engine, 'before_cursor_execute',
                        self.__record_statement)

    def tearDown(self):  # pylint: disable=invalid-name
        sa.event.remove(self.engine, 'before_cursor_execute',
                        self.__record_statement)
        self.drop_engine(self.engine)
        if self.__old_source_tz is not None:
            os.environ[SOURCE_TZ_VAR] = self.__old_source_tz
        else:
            os.environ.pop(SOURCE_TZ_VAR, None)
        super().tearDown()

    def __record_statement(self, _conn, _cursor, statement, *_args):
        self.statements.append(statement)

    def updates(self):
        return [s for s in self.statements
                if s.lstrip().upper().startswith('UPDATE')]

    def insert(self, rows):
        with self.engine.begin() as conn:
            conn.execute(self.table.insert(), [
                {'id': i, 'a': a, 'b': b} for i, (a, b) in enumerate(rows)])

    def select(self):
        with self.engine.connect() as conn:
            return [(r.a, r.b) for r in conn.execute(
                sa.select(self.table.c.a, self.table.c.b)
                .order_by(self.table.c.id))]

    def to_utc(self):
        self.statements.clear()
        with self.engine.begin() as conn:
            convert_columns_to_utc(conn, 'dates', ['a', 'b'])

    def from_utc(self):
        self.statements.clear()
        with self.engine.begin() as conn:
            convert_columns_from_utc(conn, 'dates', ['a', 'b'])

    def check_cases(self, cases):
        # Column 'b' holds the same values in reverse order, so each row
        # converts two different values.
        local = [c[0] for c in cases]
        utc = [c[1] for c in cases]
        self.insert(list(zip(local, reversed(local))))

        self.to_utc()
        self.assertEqual(self.select(), list(zip(utc, reversed(utc))))
        self.assertEqual(len(self.updates()), 1, self.updates())

        self.from_utc()
        self.assertEqual(self.select(), list(zip(local, reversed(local))))
        self.assertEqual(len(self.updates()), 1, self.updates())

    def test_budapest_dst_boundaries(self):
        self.check_cases(BUDAPEST_CASES)

    def test_new_york_dst_boundaries(self):
        os.environ['TZ'] = 'America/New_York'
        time.tzset()
        self.check_cases(NEW_YORK_CASES)

    def test_source_timezone_override(self):
        # The data was stored by a Budapest server but the migration runs in
        # a process with a different timezone.
        os.environ['TZ'] = 'America/New_York'
        time.tzset()
        os.environ[SOURCE_TZ_VAR] = 'Europe/Budapest'
        self.check_cases(BUDAPEST_CASES)

    def test_offset_sign_change(self):
        # Samoa moved from UTC-10 to UTC+14 and skipped 2011-12-30. With
        # separate per-period updates a value could be shifted twice.
        os.environ[SOURCE_TZ_VAR] = 'Pacific/Apia'
        zone = ZoneInfo('Pacific/Apia')
        local = [datetime(2011, 12, 29, 12, 0), datetime(2011, 12, 29, 23, 0),
                 datetime(2011, 12, 31, 1, 0), datetime(2011, 12, 31, 12, 0)]
        cases = [(dt, dt.replace(tzinfo=zone).astimezone(timezone.utc)
                  .replace(tzinfo=None)) for dt in local]
        self.check_cases(cases)

    def test_many_years(self):
        cases = []
        for year in range(2012, 2027):
            cases.append((datetime(year, 1, 15, 12),
                          datetime(year, 1, 15, 11)))
            cases.append((datetime(year, 7, 1, 12), datetime(year, 7, 1, 10)))
        self.check_cases(cases)

    def test_nulls_are_kept(self):
        self.insert([(None, datetime(2024, 7, 1, 12)), (None, None)])
        self.to_utc()
        self.assertEqual(self.select(),
                         [(None, datetime(2024, 7, 1, 10)), (None, None)])
        self.from_utc()
        self.assertEqual(self.select(),
                         [(None, datetime(2024, 7, 1, 12)), (None, None)])

    def test_empty_table(self):
        self.to_utc()
        self.from_utc()
        self.assertEqual(self.select(), [])
        self.assertEqual(self.updates(), [])


class SQLiteConversionTestCase(_DatabaseMixin, _ConversionTests,
                               TimezoneTestCase):
    pass


class PostgresConversionTestCase(_PostgresMixin, _ConversionTests,
                                 TimezoneTestCase):
    pass


# A summer and a winter local time in Budapest, and their UTC values.
SUMMER_LOCAL = datetime(2024, 7, 1, 12, 0, 0, 123456)
SUMMER_UTC = datetime(2024, 7, 1, 10, 0, 0, 123456)
WINTER_LOCAL = datetime(2024, 1, 15, 12, 0, 0)
WINTER_UTC = datetime(2024, 1, 15, 11, 0, 0)


class _RowFactory:
    """
    Inserts rows into reflected tables, filling the required columns that a
    test does not care about and creating the rows they reference.
    """

    def __init__(self, conn):
        self.__conn = conn
        self.__metadata = sa.MetaData()
        self.__primary_keys = {}
        self.__counter = itertools.count()

    def table(self, name):
        return sa.Table(name, self.__metadata, autoload_with=self.__conn)

    def __dummy(self, column):
        col_type = column.type
        if isinstance(col_type, sa.Enum) and col_type.enums:
            return col_type.enums[0]
        if isinstance(col_type, sa.Boolean):
            return False
        if isinstance(col_type, sa.DateTime):
            return datetime(2000, 1, 1)
        if isinstance(col_type, (sa.Integer, sa.Numeric, sa.Float)):
            return 0
        if isinstance(col_type, sa.LargeBinary):
            return b'x'
        if isinstance(col_type, sa.CHAR) and col_type.length:
            return str(next(self.__counter)).rjust(col_type.length, 'x')
        return f'x{next(self.__counter)}'

    def insert(self, table_name, **values):
        """ Insert a row and return its primary key. """
        table = self.table(table_name)
        for column in table.columns:
            if column.name in values:
                continue
            if column.foreign_keys:
                fk = next(iter(column.foreign_keys))
                parent = fk.column.table.name
                if parent not in self.__primary_keys and \
                        not column.nullable:
                    self.insert(parent)
                if parent in self.__primary_keys:
                    values[column.name] = self.__primary_keys[parent]
                continue
            if column.primary_key and isinstance(column.type, sa.Integer):
                continue
            if column.nullable or column.server_default is not None:
                continue
            values[column.name] = self.__dummy(column)

        result = self.__conn.execute(table.insert().values(**values))
        primary_key = result.inserted_primary_key
        if primary_key and primary_key[0] is not None:
            self.__primary_keys.setdefault(table_name, primary_key[0])
        return primary_key[0] if primary_key else None

    def values(self, table_name, column):
        table = self.table(table_name)
        return [r[0] for r in self.__conn.execute(sa.select(table.c[column]))]


def _alembic_config(conn, schema):
    cfg = config.Config(attributes={'connection': conn,
                                    'database_name': 'test'})
    cfg.set_main_option('script_location', os.path.join(MIGRATIONS, schema))
    return cfg


class _MigrationTests:
    """
    Mixed into test cases with a database mixin.

    Upgrade a database with known local times to the head revision, check the
    UTC values, then downgrade and check that the local times come back.
    """

    def setUp(self):  # pylint: disable=invalid-name
        super().setUp()
        self.__old_source_tz = os.environ.pop(SOURCE_TZ_VAR, None)
        self.engine = self.create_engine()

    def tearDown(self):  # pylint: disable=invalid-name
        self.drop_engine(self.engine)
        if self.__old_source_tz is not None:
            os.environ[SOURCE_TZ_VAR] = self.__old_source_tz
        super().tearDown()

    def migrate(self, schema, func, revision):
        with self.engine.begin() as conn:
            func(_alembic_config(conn, schema), revision)

    def run_migration_test(self, schema, previous_head, fill, expected):
        """
        'fill' inserts rows through a _RowFactory. 'expected' maps
        (table, column) to the (before, after) value lists.
        """
        self.migrate(schema, command.upgrade, previous_head)
        with self.engine.begin() as conn:
            fill(_RowFactory(conn))

        self.migrate(schema, command.upgrade, 'head')
        with self.engine.connect() as conn:
            rows = _RowFactory(conn)
            for (table, column), (_, after) in expected.items():
                self.assertEqual(rows.values(table, column), after,
                                 f'{table}.{column} after upgrade')

        self.migrate(schema, command.downgrade, previous_head)
        with self.engine.connect() as conn:
            rows = _RowFactory(conn)
            for (table, column), (before, _) in expected.items():
                self.assertEqual(rows.values(table, column), before,
                                 f'{table}.{column} after downgrade')

    def test_report_db(self):
        def fill(rows):
            rows.insert('runs', name='run', date=SUMMER_LOCAL)
            rows.insert('run_locks', name='run', locked_at=WINTER_LOCAL)
            rows.insert('run_histories', time=SUMMER_LOCAL)
            rows.insert('reports', detected_at=SUMMER_LOCAL,
                        fixed_at=WINTER_LOCAL,
                        review_status_date=SUMMER_LOCAL)
            rows.insert('comments', created_at=WINTER_LOCAL)
            rows.insert('review_statuses', date=SUMMER_LOCAL)
            rows.insert('cleanup_plans', due_date=WINTER_LOCAL,
                        closed_at=SUMMER_LOCAL)

        summer = ([SUMMER_LOCAL], [SUMMER_UTC])
        winter = ([WINTER_LOCAL], [WINTER_UTC])
        self.run_migration_test('report', REPORT_PREVIOUS_HEAD, fill, {
            ('runs', 'date'): summer,
            ('run_locks', 'locked_at'): winter,
            ('run_histories', 'time'): summer,
            ('reports', 'detected_at'): summer,
            ('reports', 'fixed_at'): winter,
            ('reports', 'review_status_date'): summer,
            ('comments', 'created_at'): winter,
            ('review_statuses', 'date'): summer,
            ('cleanup_plans', 'due_date'): winter,
            ('cleanup_plans', 'closed_at'): summer,
        })

    def test_config_db(self):
        def fill(rows):
            rows.insert('products', latest_storage_date=SUMMER_LOCAL)
            session_id = rows.insert('auth_sessions',
                                     last_access=WINTER_LOCAL)
            rows.insert('personal_access_tokens',
                        creation_date=WINTER_LOCAL,
                        last_access=SUMMER_LOCAL,
                        expiration=SUMMER_LOCAL)
            rows.insert('oauth_sessions', expires_at=WINTER_LOCAL)
            rows.insert('oauth_tokens', expires_at=SUMMER_LOCAL,
                        auth_session_id=session_id)
            # Background tasks are already stored in UTC.
            rows.insert('background_tasks', enqueued_at=SUMMER_LOCAL,
                        started_at=SUMMER_LOCAL, finished_at=SUMMER_LOCAL,
                        last_seen_at=SUMMER_LOCAL)

        summer = ([SUMMER_LOCAL], [SUMMER_UTC])
        winter = ([WINTER_LOCAL], [WINTER_UTC])
        unchanged = ([SUMMER_LOCAL], [SUMMER_LOCAL])
        self.run_migration_test('config', CONFIG_PREVIOUS_HEAD, fill, {
            ('products', 'latest_storage_date'): summer,
            ('auth_sessions', 'last_access'): winter,
            ('personal_access_tokens', 'creation_date'): winter,
            ('personal_access_tokens', 'last_access'): summer,
            ('personal_access_tokens', 'expiration'): summer,
            ('oauth_sessions', 'expires_at'): winter,
            ('oauth_tokens', 'expires_at'): summer,
            ('background_tasks', 'enqueued_at'): unchanged,
            ('background_tasks', 'started_at'): unchanged,
            ('background_tasks', 'finished_at'): unchanged,
            ('background_tasks', 'last_seen_at'): unchanged,
        })


class SQLiteMigrationTestCase(_DatabaseMixin, _MigrationTests,
                              TimezoneTestCase):
    pass


class PostgresMigrationTestCase(_PostgresMixin, _MigrationTests,
                                TimezoneTestCase):
    pass
