# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------

""" Unit tests for the credentials module. """

import json
import os
import tempfile
import unittest
from unittest import mock

from codechecker_client.credential_manager import simplify_credentials, \
    UserCredentials


class CredentialsTest(unittest.TestCase):
    """
    Testing the credentials.
    """

    def test_password_with_colon(self):
        """
        A saved password containing ':' is loaded without an error.
        """
        with tempfile.TemporaryDirectory() as tmp_dir:
            pass_file = os.path.join(tmp_dir, "passwords.json")
            with open(pass_file, 'w', encoding="utf-8") as f:
                json.dump({"credentials": {"localhost:8001": "carol:pa:ss"}},
                          f)
            os.chmod(pass_file, 0o600)

            with mock.patch.dict(os.environ, {
                    "CC_PASS_FILE": pass_file,
                    "CC_SESSION_FILE": os.path.join(tmp_dir, "session.json")}):
                cred = UserCredentials()

            self.assertEqual(cred.get_auth_string("localhost", 8001),
                             "carol:pa:ss")

    def test_get_auth_string(self):
        """
        Get authentication string from the credentials.
        """
        credentials = {
            "client_autologin": True,
            "credentials": {
                "*": "global:passphrase",
                "*:8080": "webserver:1234",
                "localhost": "local:admin",
                "localhost:6251": "super:secret",
                "https://localhost:443/Test": "local1:admin1",
                "https://myserver.com/Test": "serveruser:serverpassphrase",
                "https://some.server.com:12345/Product": "user:secretpwd"}}

        # Replace the key of the entries with host:port values.
        cred_simple = simplify_credentials(credentials["credentials"])

        self.assertIn('*', cred_simple)
        self.assertIn('*:8080', cred_simple)
        self.assertIn('localhost', cred_simple)
        self.assertIn('localhost:6251', cred_simple)
        self.assertIn('localhost:443', cred_simple)
        self.assertIn('myserver.com', cred_simple)
        self.assertIn('some.server.com:12345', cred_simple)
