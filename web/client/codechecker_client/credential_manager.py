# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------
"""
Handles the management of stored user credentials and currently known session
tokens.
"""

import json
import os
import re
import stat
import threading
import sys

import portalocker

from codechecker_common.logger import get_logger
from codechecker_common.util import load_json

from codechecker_web.shared.env import check_file_owner_rw, \
    get_password_file, get_session_file
from codechecker_web.shared.version import SESSION_COOKIE_NAME as _SCN

LOG = get_logger('system')
SESSION_COOKIE_NAME = _SCN


def simplify_credentials(credentials):
    """ Replace the key of the entries with host:port values.

    Returns a new dictionary from the credentials where the key will be
    replaced by 'host:port' values so protocols and product names will be
    removed if these are given.
    """
    host_entry_pattern = re.compile(
        r'^(?P<protocol>http[s]?://)*(?P<host>[^:\/\s]+):*(?P<port>\d+)*'
        r'/*(?P<product>\w+)*$')

    ret = {}
    for host_entry, auth_string in credentials.items():
        match = host_entry_pattern.match(host_entry)
        if not match:
            LOG.warning("Not a valid host entry: %s.", host_entry)
            continue

        host = match.group('host')
        port = match.group('port')
        host_port = f'{host}:{port}' if port else host

        ret[host_port] = auth_string

    return ret


class UserCredentials:

    def __init__(self):
        LOG.debug("Loading clientside session config.")

        # Check whether user's configuration exists.
        session_cfg_file = get_password_file()
        LOG.info("Checking local passwords or tokens in %s", session_cfg_file)

        scfg_dict = {}

        user_home = os.path.expanduser("~")
        mistyped_cfg_file = os.path.join(user_home,
                                         ".codechecker.password.json")

        if os.path.exists(session_cfg_file):
            check_file_owner_rw(session_cfg_file)
            scfg_dict = load_json(session_cfg_file, {})
            scfg_dict['credentials'] = \
                simplify_credentials(scfg_dict['credentials'])
            if not scfg_dict['credentials']:
                LOG.info("No saved tokens.")
            else:
                LOG.debug("Tokens or passwords were found for these hosts:")
                for k, v in scfg_dict['credentials'].items():
                    # The first ':' separates the user name from the
                    # password; every further ':' belongs to the password.
                    if ':' not in v:
                        LOG.error("Invalid credentials for host '%s' in "
                                  "'%s'. Expected format: "
                                  "'username:password'.",
                                  k, session_cfg_file)
                        sys.exit(1)
                    user, _ = v.split(":", 1)
                    LOG.debug("  user '%s' host '%s'", user, k)
        elif os.path.exists(mistyped_cfg_file):
            LOG.warning("Typo in file name! Rename '%s' to '%s'.",
                        mistyped_cfg_file, session_cfg_file)
        else:
            LOG.info("Password file not found.")

        if not scfg_dict.get('credentials'):
            scfg_dict['credentials'] = {}

        self.__save = scfg_dict
        # Serializes the token updates of the threads of this process.
        self.__lock = threading.Lock()
        self.__autologin = scfg_dict.get('client_autologin', True)
        # Check and load token storage for user.
        self.token_file = get_session_file()
        LOG.info("Checking for local valid sessions.")

        with open(self.token_file, 'a+',
                  encoding="utf-8", errors="ignore") as f:
            f.seek(0)
            try:
                portalocker.lock(f, portalocker.LOCK_EX)

                token_dict = json.loads(f.read())

                check_file_owner_rw(self.token_file)

                self.__tokens = token_dict.get('tokens', {})
                LOG.debug("Found session information for these hosts:")
                for k, _ in self.__tokens.items():
                    LOG.debug("  %s", k)
            except json.JSONDecodeError:
                json.dump({'tokens': {}}, f)
                os.chmod(self.token_file, stat.S_IRUSR | stat.S_IWUSR)

                self.__tokens = {}
            finally:
                portalocker.unlock(f)

    def is_autologin_enabled(self):
        return self.__autologin

    def get_token(self, host, port):
        return self.__tokens.get(f"{host}:{port}")

    def get_auth_string(self, host, port):
        ret = self.__save['credentials'].get(f'{host}:{port}')
        if not ret:
            ret = self.__save['credentials'].get(host)
        if not ret:
            ret = self.__save['credentials'].get(f'*:{port}')
        if not ret:
            ret = self.__save['credentials'].get('*')

        return ret

    def save_token(self, host, port, token, destroy=False):
        """
        Save the session token of the server (or remove it if destroy is
        True).

        The session file is shared by every CodeChecker process of the user
        (e.g. the analysis workers or parallel commands). The file is updated
        under an exclusive lock, and this change is merged into its current
        content, so the tokens saved by other processes in the meantime are
        kept. The file is not truncated before the lock is acquired, and the
        content is written to the disk before the lock is released.
        """
        key = f'{host}:{port}'

        with self.__lock, open(self.token_file, 'a+',
                               encoding="utf-8", errors="ignore") as scfg:
            portalocker.lock(scfg, portalocker.LOCK_EX)
            try:
                scfg.seek(0)
                try:
                    tokens = json.loads(scfg.read()).get('tokens', {})
                except (json.JSONDecodeError, AttributeError):
                    tokens = {}

                if destroy:
                    tokens.pop(key, None)
                else:
                    tokens[key] = token

                # In 'a+' mode every write goes to the end of the file, which
                # is the beginning after the truncation.
                scfg.truncate(0)
                json.dump({'tokens': tokens}, scfg, indent=2, sort_keys=True)
                scfg.flush()
                os.fsync(scfg.fileno())
            finally:
                portalocker.unlock(scfg)

            # The tokens of the other servers are refreshed from the file.
            self.__tokens = tokens


USER_CREDENTIALS = UserCredentials()
