#
# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------
"""
Authentication tests.
"""


import json
import os
import re
import subprocess
import unittest
import requests
import sqlalchemy

from codechecker_api.python.shared.ttypes import RequestFailed, Permission

from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

from codechecker_server.database.config_db_model import OAuthSession, \
    OAuthToken, PersonalAccessToken
from codechecker_server.database.database import DBSession
from codechecker_server.session_manager \
    import SessionManager as SessMgr

from codechecker_client.credential_manager import UserCredentials
from codechecker_web.shared import convert
from libtest import codechecker
from libtest import env

from . import setup_class_common, teardown_class_common


def utc_now():
    """ The current time as a naive UTC datetime, like database values. """
    return datetime.now(timezone.utc).replace(tzinfo=None)


class DictAuth(unittest.TestCase):
    """
    Dictionary based authentication tests.
    """

    def setup_class(self):
        setup_class_common()

    def teardown_class(self):
        teardown_class_common()

    def setup_method(self, _):
        # Get the test workspace used to authentication tests.
        self._test_workspace = os.environ['TEST_WORKSPACE']

        test_class = self.__class__.__name__
        print('Running ' + test_class + ' tests in ' + self._test_workspace)

        self._test_cfg = env.import_test_cfg(self._test_workspace)

    def test_privileged_access(self):
        """
        Tests that initially, a non-authenticating server is accessible,
        but an authenticating one is not.
        """

        auth_client = env.setup_auth_client(self._test_workspace,
                                            session_token='_PROHIBIT')
        handshake = auth_client.getAuthParameters()
        self.assertTrue(handshake.requiresAuthentication,
                        "Privileged server " +
                        "did not report that it requires authentication.")
        self.assertFalse(handshake.sessionStillActive, "Empty session was " +
                         "reported to be still active.")

        with self.assertRaises(RequestFailed):
            auth_client.performLogin("Username:Password", "invalid:invalid")
            print("Invalid credentials gave us a token!")

        with self.assertRaises(RequestFailed):
            auth_client.performLogin("Username:Password", None)
            print("Empty credentials gave us a token!")

        with self.assertRaises(RequestFailed):
            auth_client.performLogin("Username:Password", "colon:my:pass:word")
            print("Incorrect password gave us a token!")

        with self.assertRaises(RequestFailed):
            auth_client.performLogin("Username:Password", "colon:mypassword")
            print("Incorrect password gave us a token!")

        with self.assertRaises(RequestFailed):
            auth_client.performLogin("Username:Password",
                                     "hashtest1:hashtest1")
            print(("Pre-saved credentials with invalid "
                   "hash algorithm gave us a token!"))

        with self.assertRaises(RequestFailed):
            auth_client.performLogin("Username:Password",
                                     "hashtest2:hashtest2")
            print("Pre-saved credentials with invalid "
                  "hash value gave us a token!")

        # A non-authenticated session should return an empty user.
        user = auth_client.getLoggedInUser()
        self.assertEqual(user, "")

        self.session_token = auth_client.performLogin(
            "Username:Password", "cc:test")
        self.assertIsNotNone(self.session_token,
                             "Valid credentials didn't give us a token!")

        handshake = auth_client.getAuthParameters()
        self.assertTrue(handshake.requiresAuthentication,
                        "Privileged server " +
                        "did not report that it requires authentication.")
        self.assertFalse(handshake.sessionStillActive,
                         "Valid session was " + "reported not to be active.")

        client = env.setup_viewer_client(self._test_workspace,
                                         session_token=self.session_token)

        self.assertIsNotNone(client.getPackageVersion(),
                             "Privileged server didn't respond properly.")

        authd_auth_client = \
            env.setup_auth_client(self._test_workspace,
                                  session_token=self.session_token)
        user = authd_auth_client.getLoggedInUser()
        self.assertEqual(user, "cc")

        # No personal token in the database.
        personal_tokens = authd_auth_client.getPersonalAccessTokens()
        self.assertEqual(len(personal_tokens), 0)

        # Create a new personal token.
        description = "description"
        name = "name"
        expiration = 7
        exp_expiry_date = datetime.today() + timedelta(days=expiration)
        exp_expiry_date_str = exp_expiry_date.strftime("%Y-%m-%d")
        personal_token = authd_auth_client.newPersonalAccessToken(
            name, description, expiration)
        act_expiry_date_str = personal_token.expiration.split()[0]
        token = personal_token.token
        self.assertEqual(personal_token.description, description)
        self.assertEqual(act_expiry_date_str, exp_expiry_date_str)

        # Check whether the new token has been added.
        personal_tokens = authd_auth_client.getPersonalAccessTokens()
        self.assertEqual(len(personal_tokens), 1)
        self.assertEqual(personal_tokens[0].token, "")
        self.assertEqual(personal_tokens[0].name, name)
        self.assertEqual(personal_tokens[0].description, description)
        pers_token_expiry_str = personal_tokens[0].expiration.split()[0]
        self.assertEqual(pers_token_expiry_str, exp_expiry_date_str)

        auth_client = env.setup_auth_client(self._test_workspace,
                                            session_token=self.session_token)
        result = auth_client.destroySession()

        self.assertTrue(result, "Server did not allow us to destroy session.")

        valid_credentials = ["colon:my:password",
                             "colon123:my:password",
                             "hashtest3:hashtest3",
                             "hashtest4:hashtest4",
                             "hashtest5:hashtest5"]

        for credential in valid_credentials:
            self.session_token = auth_client.performLogin(
                "Username:Password", credential)
            self.assertIsNotNone(self.session_token,
                                 "Valid credentials didn't give us a token!")

            result = auth_client.destroySession()

            self.assertTrue(result,
                            "Server did not allow us to destroy session.")

        # Kill the session token that was created by login() too.
        codechecker.logout(self._test_cfg['codechecker_cfg'],
                           self._test_workspace)

        auth_token_client = \
            env.setup_auth_client(self._test_workspace,
                                  session_token=token)

        # Log-in by using an already generated personal token.
        self.session_token = auth_token_client.performLogin(
            "Username:Password", "cc:" + token)

        self.assertIsNotNone(self.session_token,
                             "Valid credentials didn't give us a token!")

        auth_token_client = \
            env.setup_auth_client(self._test_workspace,
                                  session_token=self.session_token)
        user = auth_token_client.getLoggedInUser()
        self.assertEqual(user, "cc")

        result = auth_token_client.destroySession()
        self.assertTrue(result, "Server did not allow us to destroy session.")

        # Kill the session token that was created by login() too.
        codechecker.logout(self._test_cfg['codechecker_cfg'],
                           self._test_workspace)

        self.session_token = auth_client.performLogin(
            "Username:Password", "cc:test")
        self.assertIsNotNone(self.session_token,
                             "Valid credentials didn't give us a token!")

        auth_client = env.setup_auth_client(self._test_workspace,
                                            session_token=self.session_token)
        # Remove the generated personal token.
        ret = auth_client.removePersonalAccessToken(name)
        self.assertTrue(ret)

        # Check whether no more personal token in the database.
        personal_tokens = auth_client.getPersonalAccessTokens()
        self.assertEqual(len(personal_tokens), 0)

        result = auth_client.destroySession()

        self.assertTrue(result, "Server did not allow us to destroy session.")

        # The server reports a HTTP 401 error which is not a valid
        # Thrift response. But if it does so, it passes the test!
        # FIXME: Because of the local session cache this check will fail.
        #        To enable this again we need to eliminate the local cache.
        # version = client.getPackageVersion()
        # self.assertIsNone(version,
        #                   "Privileged client allowed access after logout.")

        # handshake = auth_client.getAuthParameters()
        # self.assertFalse(handshake.sessionStillActive,
        #                  "Destroyed session was " +
        #                  "reported to be still active.")

    def try_login(self, provider, username, password,
                  state_expires_at=None):
        """
        Emulating login flow of user in CodeChecker.

        If 'state_expires_at' is given, the OAuth state created for the login
        expires then.
        """
        auth_client = env.setup_auth_client(
            self._test_workspace, session_token='_PROHIBIT')

        link = auth_client.createLink(provider)

        if state_expires_at is not None:
            state = parse_qs(urlparse(link).query)["state"][0]
            session_factory = env.create_sqlalchemy_session(
                self._test_workspace)
            with DBSession(session_factory) as session:
                session.query(OAuthSession) \
                    .filter(OAuthSession.state == state) \
                    .update({"expires_at": state_expires_at})
                session.commit()
        data = requests.get(
            url=f"{link}&username={username}&password={password}",
            timeout=10).json()

        if 'error' in data:
            raise RequestFailed(data['error'])

        link = link.split('?')[0]

        code, state = data['code'], data['state']

        # CSRF attack case
        if username == "user_csrf":
            state = "FAKESTATE"

        auth_string = f"{link}?code={code}&state={state}"

        # PKCE attack case
        if username == "user_pkce":
            code = "wrong_code"
            auth_string = f"{link}?code={code}&state={state}"

        self.session_token = auth_client.performLogin(
            "oauth", provider + "@" + auth_string)

        return {
            "session_token": self.session_token,
            "state": state
        }

    def test_oauth_insert_session(self):
        """
        Testing if correct login flow inserts user's session data in
        oauth_sessions table.
        """
        session_factory = env.create_sqlalchemy_session(self._test_workspace)

        state = self.try_login("github", "admin_github", "admin")\
            .get('state', None)
        result = env.validate_oauth_session(session_factory, state)
        self.assertTrue(result, "OAuth state wasn't inserted in Database")

        state = self.try_login("google", "user_google", "user")\
            .get('state', None)
        result = env.validate_oauth_session(session_factory, state)
        self.assertTrue(result, "OAuth state wasn't inserted in Database")

    def test_oauth_token_session(self):
        """
        Testing if correct login flow inserts
        user's oauth token data into the oauth_tokens table.
        """
        session_factory = env.create_sqlalchemy_session(self._test_workspace)

        session = self.try_login("github", "admin_github", "admin")
        self.assertTrue(session, "Authentication failed")

        result = env.validate_oauth_token_session(session_factory, "github1",)
        self.assertTrue(result, "Access_token wasn't inserted in Database")

        session = self.try_login("google", "user_google", "user")
        self.assertTrue(session, "Authentication failed")

        result = env.validate_oauth_token_session(session_factory, "google3",)
        self.assertTrue(result, "Access_token wasn't inserted in Database")

    def test_oauth_regular_users(self):
        """
        Tests if the regular users can log in with OAuth.
        """
        # The following user is in the list of allowed users: GITHUB
        session_token = self.try_login("github", "admin_github", "admin")\
            .get('session_token', None)
        self.assertIsNotNone(session_token,
                             "Valid credentials didn't give us a token!")

        session_token = self.try_login("google", "user_google", "user")\
            .get('session_token', None)
        self.assertIsNotNone(session_token,
                             "Valid credentials didn't give us a token!")

    def test_oauth_create_link(self):
        """
        Tests functionality of create_link method
        that checks if it creates unique links correctly.
        """
        auth_client = env.setup_auth_client(
            self._test_workspace, session_token='_PROHIBIT')
        session_factory = env.create_sqlalchemy_session(self._test_workspace)

        # check 1
        link_github = auth_client.createLink("github")
        parsed_query = parse_qs(urlparse(link_github).query)
        state = parsed_query.get("state")[0]
        result = env.validate_oauth_session(session_factory, state)
        self.assertIsNotNone(link_github,
                             "Authorization link for Github created empty")
        self.assertTrue(result, "create link wasn't seccesfully executed")

        # check 2
        link_google = auth_client.createLink("google")
        parsed_query = parse_qs(urlparse(link_google).query)
        state = parsed_query.get("state")[0]
        result = env.validate_oauth_session(session_factory, state)
        self.assertTrue(result, "create link wasn't seccesfully executed")
        self.assertIsNotNone(link_google,
                             "Authorization link for Google created empty")

        self.assertNotEqual(link_github,
                            link_google,
                            "Function created identical links")

    def test_oauth_invalid_credentials(self):
        """
        Testing the oauth using non-existent users.
        """

        with self.assertRaises(RequestFailed):
            self.try_login("google", "non-existant", "test")

        with self.assertRaises(RequestFailed):
            self.try_login("github", "non-existant", "test")

    def test_oauth_csrf_attack_protection(self):
        """
        Tests if authorization server returns a state
        that doesn't exist in database.
        """

        with self.assertRaises(RequestFailed):
            self.try_login("github", "user_csrf", "user")

        with self.assertRaises(RequestFailed):
            self.try_login("google", "user_csrf", "user")

    def test_oauth_pkce_attack_protection(self):
        """
        Tests using pkce user performs attack to validate presence of
        pkce attack protection.
        The user tries to login with a code_verifier that is not in the
        database, so the authentication should fail.
        """

        with self.assertRaises(RequestFailed):
            self.try_login("github", "user_pkce", "user")

        with self.assertRaises(RequestFailed):
            self.try_login("google", "user_pkce", "user")

    def test_oauth_incomplete_token_data(self):
        """
        Tests if in case of returned incomplete tokens data,
        etc.
        missing access_token,
        missing expires_in(access token expiration time),
        missing refresh_token,
        missing token type,
        missing scope,
        """

        with self.assertRaises(RequestFailed):
            self.try_login("github",
                           "user_incomplete_token",
                           "user")

    def test_oauth_remove_old_sessions(self):
        """
        Tests if the old oauth sessions are removed from database
        during the login process.
        Test manually inserts a session with expired time,
        etc(15 minutes ago) and then tries to login with valid credentials.
        The old session should be removed and the new one should be created.
        """

        session_factory = env.create_sqlalchemy_session(self._test_workspace)

        # user that should be removed
        state_r = "FAKESTATE"
        code_verifier_r = "54GJITG3gVBT"
        provider_r = "github"
        # creates a session that should expire on new login.
        expires_at_r = utc_now() - timedelta(minutes=32)

        env.insert_oauth_session(session_alchemy=session_factory,
                                 state=state_r,
                                 code_verifier=code_verifier_r,
                                 provider=provider_r,
                                 expires_at=expires_at_r)

        result = env.validate_oauth_session(session_factory, state_r)
        # validate that the session was inserted
        self.assertTrue(result, "Session that will be removed "
                        "was not inserted")

        # user that should login successfully and remove the old session
        session_token = self.try_login("github", "admin_github", "admin")\
            .get('session_token', None)
        self.assertIsNotNone(session_token,
                             "Valid credentials didn't give us a token!")

        validate_removed = env.validate_oauth_session(session_factory, state_r)
        self.assertFalse(validate_removed, "old oauth session wasn't removed")

    def test_oauth_state_valid_just_before_expiry(self):
        """
        The OAuth state is stored with a UTC expiry time. A login completed
        just before it expires succeeds, although the server's timezone is
        not UTC.
        """
        session_token = self.try_login(
            "github", "admin_github", "admin",
            state_expires_at=utc_now() + timedelta(seconds=30))\
            .get('session_token', None)
        self.assertIsNotNone(session_token,
                             "Login before the state expired failed!")

    def test_oauth_state_invalid_just_after_expiry(self):
        """ A login completed just after the OAuth state expired fails. """
        with self.assertRaises(RequestFailed):
            self.try_login("github", "admin_github", "admin",
                           state_expires_at=utc_now() - timedelta(seconds=30))

    def test_oauth_unexpired_state_is_kept(self):
        """
        Creating a login link removes the expired OAuth states only, not the
        ones that expire soon.
        """
        session_factory = env.create_sqlalchemy_session(self._test_workspace)

        state = "SOONSTATE"
        env.insert_oauth_session(
            session_alchemy=session_factory,
            state=state,
            code_verifier="54GJITG3gVBT",
            provider="github",
            expires_at=utc_now() + timedelta(seconds=60))

        auth_client = env.setup_auth_client(
            self._test_workspace, session_token='_PROHIBIT')
        auth_client.createLink("github")

        self.assertTrue(env.validate_oauth_session(session_factory, state),
                        "OAuth state that has not expired was removed")

    def test_oauth_token_expiry_is_utc(self):
        """
        The expiry of the provider's access token (3600 seconds in the mock
        server) is stored in UTC.
        """
        before = utc_now()
        session = self.try_login("github", "admin_github", "admin")
        self.assertTrue(session, "Authentication failed")
        after = utc_now()

        # Earlier logins stored the same access token, so check the token
        # that expires last, which is the one stored by this login.
        session_factory = env.create_sqlalchemy_session(self._test_workspace)
        with DBSession(session_factory) as db_session:
            expires_at = db_session.query(
                sqlalchemy.func.max(OAuthToken.expires_at)) \
                .filter(OAuthToken.access_token == "github1") \
                .scalar()

        self.assertIsNotNone(expires_at, "No OAuth token was stored")
        self.assertGreaterEqual(expires_at, before + timedelta(seconds=3600))
        self.assertLessEqual(expires_at, after + timedelta(seconds=3600))

    def test_oauth_wrong_callback_url_format(self):
        """
        Tests if 'always_off' provider with wrong callback URL format
        is not in the list of providers.
        In the test server configuration the 'always_off' provider
        is configured with a callback URL that does not match the
        expected format.
        """
        auth_client = env.setup_auth_client(
            self._test_workspace, session_token='_PROHIBIT')

        providers = auth_client.getOauthProviders()
        self.assertNotIn("always_off", providers, "'always_off' provider "
                         "should not be in the list of providers."
                         "Callback_URL checker is not working properly.")

    def test_oauth_callback_url_valid(self):
        """
        Tests a valid case of callback URL format.
        The callback URL should be in the format:
        <host>/login/OAuthLogin/<provider>
        """

        valid_callback_url = "https://example.com/login/OAuthLogin/github"
        self.assertTrue(SessMgr.check_callback_url_format("github",
                                                          valid_callback_url),
                        "Valid callback URL was rejected.")

        valid_callback_url = \
            "https://example-url.com:8002/login/OAuthLogin/github"
        self.assertTrue(SessMgr.check_callback_url_format("github",
                                                          valid_callback_url),
                        "Valid callback URL was rejected.")

        valid_callback_url = "https://example-url.com/login/OAuthLogin/github"
        self.assertTrue(SessMgr.check_callback_url_format("github",
                                                          valid_callback_url),
                        "Valid callback URL was rejected.")

    def test_oauth_callback_url_format_checker(self):
        """
        Tests if the callback URL format checker correctly
        rejects invalid callback URLs.
        The callback URL should be in the format:
        <host>/login/OAuthLogin/<provider>
        """

        invalid_callback_url = "https://example.com/login/OAuthLogin/banana"
        self.assertFalse(
            SessMgr.check_callback_url_format("github", invalid_callback_url),
            "Invalid callback URL was accepted.")

        invalid_callback_url = "https://example.com/login/OAuthLogin/github/"
        self.assertFalse(
            SessMgr.check_callback_url_format("github", invalid_callback_url),
            "Invalid callback URL was accepted.")

        invalid_callback_url = "https://examputhLogin/github/"
        self.assertFalse(
            SessMgr.check_callback_url_format("github", invalid_callback_url),
            "Invalid callback URL was accepted.")

        invalid_callback_url = \
            "https://example.com/login/OAuthLogin/github/extra"
        self.assertFalse(
            SessMgr.check_callback_url_format("github", invalid_callback_url),
            "Invalid callback URL was accepted.")

        invalid_callback_url = "https://example.com/OAuthLogin/github"
        self.assertFalse(
            SessMgr.check_callback_url_format("github", invalid_callback_url),
            "Invalid callback URL was accepted.")

    def test_nonauth_storage(self):
        """
        Storing the result should fail.
        Authentication is required by the server but before the
        store command there was no login so storing the report should fail.
        """

        test_dir = os.path.dirname(os.path.realpath(__file__))
        report_file = os.path.join(test_dir, 'clang-5.0-trunk.plist')

        codechecker_cfg = self._test_cfg['codechecker_cfg']

        store_cmd = [env.codechecker_cmd(), 'store', '--name', 'auth',
                     # Use the 'Default' product.
                     '--url', env.parts_to_url(codechecker_cfg),
                     report_file]

        with self.assertRaises(subprocess.CalledProcessError):
            subprocess.check_output(
                store_cmd, encoding="utf-8", errors="ignore")

    def test_cc_password_env_auth(self):
        """
        Tests authentication if credential is passed
        in the CC_PASSWORD env var.
        """

        codechecker_cfg = self._test_cfg['codechecker_cfg']

        # Login with good password
        my_env = os.environ.copy()
        my_env["CC_PASSWORD"] = "test"

        login_cmd = [env.codechecker_cmd(), 'cmd', 'login', 'cc',
                     '--url', env.parts_to_url(codechecker_cfg)]

        login_response = subprocess.check_output(
            login_cmd, env=my_env, encoding="utf-8", errors="ignore")
        self.assertTrue(login_response,
                        "Server reported successful authentication")

        logout_cmd = [env.codechecker_cmd(), 'cmd', 'login', 'cc',
                      '-d', '--url', env.parts_to_url(codechecker_cfg)]
        subprocess.check_output(
            logout_cmd, env=my_env, encoding="utf-8", errors="ignore")
        # Login with wrong password
        my_env["CC_PASSWORD"] = "wrong"

        login_cmd = [env.codechecker_cmd(), 'cmd', 'login', 'cc',
                     '--url', env.parts_to_url(codechecker_cfg)]

        with self.assertRaises(subprocess.CalledProcessError):
            subprocess.check_output(
                login_cmd, env=my_env, encoding="utf-8", errors="ignore")

    def test_group_auth(self):
        """
        Test for case insensitive group comparison at authorization.
        """
        auth_client = env.setup_auth_client(self._test_workspace,
                                            session_token='_PROHIBIT')

        # A non-authenticated session should return an empty user.
        user = auth_client.getLoggedInUser()
        self.assertEqual(user, "")

        # Create a SUPERUSER login.
        self.session_token = auth_client.performLogin(
            "Username:Password", "root:root")

        self.assertIsNotNone(self.session_token,
                             "Valid credentials didn't give us a token!")

        authd_auth_client = \
            env.setup_auth_client(self._test_workspace,
                                  session_token=self.session_token)
        user = authd_auth_client.getLoggedInUser()
        self.assertEqual(user, "root")

        product_name = self._test_cfg['codechecker_cfg']['viewer_product']
        pr_client = env.setup_product_client(
            self._test_workspace, product=product_name)
        product_id = pr_client.getCurrentProduct().id

        extra_params = {'productID': product_id}
        ret = authd_auth_client.addPermission(Permission.PRODUCT_ADMIN,
                                              "ADMIN_group",
                                              True,
                                              json.dumps(extra_params))
        self.assertTrue(ret)

        result = auth_client.destroySession()
        self.assertTrue(result, "Server did not allow us to destroy session.")

        # Perform login with a user who is in ADMIN_GROUP and check that
        # he has permission to perform operations.
        self.session_token = \
            auth_client.performLogin("Username:Password",
                                     "admin_group_user:admin123")

        self.assertIsNotNone(self.session_token,
                             "Valid credentials didn't give us a token!")

        client = env.setup_viewer_client(self._test_workspace,
                                         session_token=self.session_token)

        self.assertIsNotNone(client.allowsStoringAnalysisStatistics(),
                             "Privileged server didn't respond properly.")

        result = auth_client.destroySession()
        self.assertTrue(result, "Server did not allow us to destroy session.")

    def test_regex_groups(self):
        auth_client = env.setup_auth_client(self._test_workspace,
                                            session_token='_PROHIBIT')
        # First login as root.
        self.session_token = auth_client.performLogin(
            "Username:Password", "root:root")
        self.assertIsNotNone(self.session_token,
                             "root was unable to login!")

        # Then give SUPERUSER privs to admins_custom_group.
        authd_auth_client = \
            env.setup_auth_client(self._test_workspace,
                                  session_token=self.session_token)
        ret = authd_auth_client.addPermission(Permission.SUPERUSER,
                                              "admins_custom_group",
                                              True, None)
        self.assertTrue(ret)

        result = auth_client.destroySession()
        self.assertTrue(result, "Server did not allow us to destroy session.")

        # Login as a user who is in admins_custom_group.
        session_token = auth_client.performLogin(
            "Username:Password", "regex_admin:blah")
        self.assertIsNotNone(session_token,
                             "Valid credentials didn't give us a token!")

        # Do something privileged.
        client = env.setup_viewer_client(self._test_workspace,
                                         session_token=session_token)
        self.assertIsNotNone(client.allowsStoringAnalysisStatistics(),
                             "Privileged call failed.")

        result = auth_client.destroySession()
        self.assertTrue(result, "Server did not allow us to destroy session.")

        # Finally try to do the same with an unprivileged user.
        session_token = auth_client.performLogin(
            "Username:Password", "john:doe")
        self.assertIsNotNone(session_token,
                             "Valid credentials didn't give us a token!")

        client = env.setup_viewer_client(self._test_workspace,
                                         session_token=session_token)
        self.assertFalse(client.allowsStoringAnalysisStatistics(),
                         "Privileged call from unprivileged user"
                         " did not fail!")

        result = auth_client.destroySession()
        self.assertTrue(result, "Server did not allow us to destroy session.")

    def test_personal_access_tokens(self):
        """ Test personal access token commands. """
        codechecker_cfg = self._test_cfg['codechecker_cfg']
        host = codechecker_cfg['viewer_host']
        port = codechecker_cfg['viewer_port']

        new_token_cmd = [env.codechecker_cmd(), 'cmd', 'token', 'new',
                         '--url', env.parts_to_url(codechecker_cfg),
                         '--expiration', '10',
                         'my_token']

        with self.assertRaises(subprocess.CalledProcessError):
            subprocess.check_output(
                new_token_cmd,
                encoding="utf-8",
                errors="ignore")

        # Login to the server.
        auth_client = env.setup_auth_client(self._test_workspace,
                                            session_token='_PROHIBIT')

        # A non-authenticated session should return an empty user.
        user = auth_client.getLoggedInUser()
        self.assertEqual(user, "")

        # Create a SUPERUSER login.
        session_token = auth_client.performLogin("Username:Password",
                                                 "cc:test")

        self.assertIsNotNone(session_token,
                             "Valid credentials didn't give us a token!")

        cred_manager = UserCredentials()
        cred_manager.save_token(host, port, session_token)

        # Run the new token command after login.
        subprocess.check_output(
            new_token_cmd,
            encoding="utf-8",
            errors="ignore")

        # List personal access tokens.
        list_token_cmd = [env.codechecker_cmd(), 'cmd', 'token', 'list',
                          '--url', env.parts_to_url(codechecker_cfg),
                          '-o', 'json']

        out_json = subprocess.check_output(
            list_token_cmd, encoding="utf-8", errors="ignore")
        tokens = json.loads(out_json)
        self.assertEqual(len(tokens), 1)

        # Remove personal access token.
        del_token_cmd = [env.codechecker_cmd(), 'cmd', 'token', 'del',
                         '--url', env.parts_to_url(codechecker_cfg),
                         tokens[0]['name']]

        subprocess.check_output(
            del_token_cmd,
            encoding="utf-8",
            errors="ignore")

        cred_manager.save_token(host, port, session_token, True)

    def test_personal_access_token_dates_have_offset(self):
        """
        The dates of personal access tokens are sent with microseconds and an
        explicit UTC offset, like every other date in the API.
        """
        api_date = re.compile(
            r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{6}[+-]\d{2}:\d{2}$')

        auth_client = env.setup_auth_client(self._test_workspace,
                                            session_token='_PROHIBIT')
        session_token = auth_client.performLogin("Username:Password",
                                                 "cc:test")
        auth_client = env.setup_auth_client(self._test_workspace,
                                            session_token=session_token)
        token = auth_client.newPersonalAccessToken(
            "offset_token", "Token date test", 1)
        try:
            self.assertRegex(token.lastAccess, api_date)
            self.assertRegex(token.expiration, api_date)

            tokens = [t for t in auth_client.getPersonalAccessTokens()
                      if t.name == "offset_token"]
            self.assertEqual(len(tokens), 1)
            self.assertRegex(tokens[0].lastAccess, api_date)
            self.assertRegex(tokens[0].expiration, api_date)

            # The deprecated API lists the same tokens.
            for t in auth_client.getTokens():
                self.assertRegex(t.lastAccess, api_date)
        finally:
            auth_client.removePersonalAccessToken("offset_token")

    def test_personal_access_token_expiry(self):
        """
        A personal access token, whose expiration is stored in UTC, can be
        used to log in just before it expires but not just after, although
        the server's timezone is not UTC.
        """
        auth_client = env.setup_auth_client(self._test_workspace,
                                            session_token='_PROHIBIT')
        session_token = auth_client.performLogin("Username:Password",
                                                 "cc:test")
        auth_client = env.setup_auth_client(self._test_workspace,
                                            session_token=session_token)
        token = auth_client.newPersonalAccessToken(
            "expiry_token", "Token expiry test", 1)

        session_factory = env.create_sqlalchemy_session(self._test_workspace)

        def set_expiration(expiration):
            with DBSession(session_factory) as session:
                session.query(PersonalAccessToken) \
                    .filter(PersonalAccessToken.token == token.token) \
                    .update({"expiration": expiration})
                session.commit()

        def login():
            client = env.setup_auth_client(self._test_workspace,
                                           session_token='_PROHIBIT')
            return client.performLogin("Username:Password",
                                       f"cc:{token.token}")

        try:
            # A new token expires 1 day after it was created, in UTC.
            with DBSession(session_factory) as session:
                stored = session.query(PersonalAccessToken) \
                    .filter(PersonalAccessToken.token == token.token).one()
                self.assertAlmostEqual(stored.creation_date, utc_now(),
                                       delta=timedelta(minutes=1))
                self.assertEqual(stored.expiration,
                                 stored.creation_date + timedelta(days=1))

            set_expiration(utc_now() + timedelta(seconds=30))
            self.assertIsNotNone(login(),
                                 "Token was rejected before it expired!")

            set_expiration(utc_now() - timedelta(seconds=30))
            with self.assertRaises(RequestFailed):
                login()
        finally:
            auth_client.removePersonalAccessToken("expiry_token")

    def test_config_failed_auth_message_showing_in_cli(self):
        """
        Test if the failed_auth_message from the server config shows up in
        cli upon failed authentication.
        """

        auth_client = env.setup_auth_client(self._test_workspace,
                                            session_token='_PROHIBIT')

        with self.assertRaises(RequestFailed) as msg:
            auth_client.performLogin("Username:Password", "invalid:invalid")

        self.assertIn("Note: Personal access token based authentication only",
                      str(msg.exception))

    def test_announcement_showing_in_cli(self):
        """
        Test if the announcement message posted on the CodeChecker GUI shows
        up in the login, store, and diff CLI commands.
        """
        # Authenticate (SU permission required)
        auth_client = env.setup_auth_client(self._test_workspace,
                                            session_token='_PROHIBIT')
        session_token = auth_client.performLogin(
            "Username:Password", "root:root")
        auth_client = env.setup_auth_client(self._test_workspace,
                                            session_token=session_token)

        auth_client.addPermission(Permission.SUPERUSER, "root", False, "")

        # Set announcement message.
        su_config_client = env.setup_config_client(self._test_workspace,
                                                   session_token=session_token)

        su_config_client.setNotificationBannerText(
            convert.to_b64('Test announcement msg!'))

        codechecker_cfg = self._test_cfg['codechecker_cfg']

        # Check if the message shows up in login.
        login_env = codechecker_cfg['check_env'].copy()
        login_env['CC_PASSWORD'] = 'root'
        login_cmd = [env.codechecker_cmd(), 'cmd', 'login', 'root',
                     '--url', env.parts_to_url(codechecker_cfg),
                     '--verbose', 'debug']
        login_out = subprocess.run(
            login_cmd,
            env=login_env,
            encoding="utf-8",
            errors="ignore",
            capture_output=True,
            check=False)
        self.assertEqual(login_out.returncode, 0,
                         login_out.stdout + login_out.stderr)
        self.assertIn("Announcement: Test announcement msg!",
                      login_out.stdout + login_out.stderr)

        # Check if the message shows up in store.
        test_dir = os.path.dirname(os.path.realpath(__file__))
        report_file = os.path.join(test_dir, 'clang-5.0-trunk.plist')
        store_cmd = [env.codechecker_cmd(), 'store', '--name', 'auth',
                     '--url', env.parts_to_url(codechecker_cfg),
                     '--verbose', 'debug',
                     report_file]
        store_out = subprocess.run(
            store_cmd,
            env=codechecker_cfg['check_env'],
            encoding="utf-8",
            errors="ignore",
            capture_output=True,
            check=False)
        self.assertIn("Announcement: Test announcement msg!",
                      store_out.stdout + store_out.stderr)

        # Check if the message shows up in diff (remote run vs remote run).
        diff_cmd = [env.codechecker_cmd(), 'cmd', 'diff',
                    '--url', env.parts_to_url(codechecker_cfg),
                    '--basename', 'auth',
                    '--newname', 'auth',
                    '--unresolved',
                    '--verbose', 'debug']
        diff_out = subprocess.run(
            diff_cmd,
            env=codechecker_cfg['check_env'],
            encoding="utf-8",
            errors="ignore",
            capture_output=True,
            check=False)
        self.assertIn("Announcement: Test announcement msg!",
                      diff_out.stdout + diff_out.stderr)
