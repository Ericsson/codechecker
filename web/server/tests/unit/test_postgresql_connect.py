# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------
""" Regression tests for PostgreSQL connection checks. """


import unittest
from unittest.mock import patch

from codechecker_api.python.shared.ttypes import DBStatus

from codechecker_server.database.database import PostgreSQLServer


class PostgreSQLConnectTest(unittest.TestCase):
    """ Ensure that connection checks do not start a psql subprocess. """

    def test_connect_does_not_invoke_psql(self):
        server = PostgreSQLServer(
            'test', {'identifier': 'test'}, '/tmp', 'localhost', 5432,
            'codechecker', 'codechecker_config')

        for status in (DBStatus.OK, DBStatus.FAILED_TO_CONNECT):
            with self.subTest(status=status):
                with patch.object(server, 'check_schema',
                                  return_value=status) as check_schema:
                    with patch('subprocess.check_output',
                               side_effect=AssertionError(
                                   'Unexpected subprocess')) as check_output:
                        self.assertEqual(server.connect(), status)

                check_schema.assert_called_once_with()
                check_output.assert_not_called()
