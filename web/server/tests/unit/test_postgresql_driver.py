# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------
""" Unit tests for selecting and using the PostgreSQL database driver. """


import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import sessionmaker

from codechecker_api.python.ProductManagement_v6.ttypes import \
    DatabaseConnection, ProductConfiguration

from codechecker_server.database.config_db_model import Base, \
    Product as ORMProduct
from codechecker_server.database.database import PostgreSQLServer
from codechecker_server.server import CCSimpleHttpServer

from codechecker_web.shared import host_check


class PostgreSQLDriverTest(unittest.TestCase):
    """ Tests for choosing the driver and creating an engine with it. """

    def setUp(self):
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('CODECHECKER_DB_DRIVER', None)

    def test_psycopg_is_the_default_driver(self):
        self.assertEqual(host_check.get_postgresql_driver_name(), 'psycopg')

    def test_pg8000_is_used_without_psycopg(self):
        with patch.dict('sys.modules', {'psycopg': None}):
            self.assertEqual(host_check.get_postgresql_driver_name(),
                             'pg8000')

    def test_engine_is_created_with_psycopg(self):
        server = PostgreSQLServer('test', {'identifier': 'test'}, '',
                                  'localhost', 5432, 'user', 'db', 'pass')

        engine = server.create_engine()

        self.assertEqual(engine.dialect.driver, 'psycopg')


class DatabaseUsedTest(unittest.TestCase):
    """
    Tests for CCSimpleHttpServer.is_database_used. The connection strings of
    the products are stored together with the name of the driver which was in
    use when the product was added.
    """

    def __is_used(self, stored_connection, database):
        engine = create_engine('sqlite://')
        Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        session.add(ORMProduct('stored', stored_connection))
        session.commit()

        server = SimpleNamespace(
            workspace_directory='/workspace',
            cfg_sess_private=session,
            _CCSimpleHttpServer__engine=SimpleNamespace(
                url=make_url('sqlite+pysqlite:////workspace/config.sqlite')))

        product = ProductConfiguration(
            endpoint='new',
            connection=DatabaseConnection(
                engine='postgresql',
                host='localhost',
                port=5432,
                database=database))

        return CCSimpleHttpServer.is_database_used(server, product)

    def test_same_database_is_used_with_any_driver(self):
        for driver in ('psycopg', 'psycopg2', 'pg8000'):
            with self.subTest(driver=driver):
                self.assertTrue(self.__is_used(
                    f'postgresql+{driver}://user:pass@localhost:5432/db',
                    'db'))

    def test_other_database_is_not_used(self):
        self.assertFalse(self.__is_used(
            'postgresql+psycopg://user:pass@localhost:5432/db', 'other'))
