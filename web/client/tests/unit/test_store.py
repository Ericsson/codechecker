# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------
"""
Unit tests for parsing the analyzer result files before storing them.
"""


import os
import shutil
import tempfile
import unittest

from codechecker_client.cli import store


VALID_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple Computer//DTD PLIST 1.0//EN"
"http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
 <key>files</key>
 <array>
  <string>main.cpp</string>
 </array>
 <key>diagnostics</key>
 <array>
  <dict>
   <key>description</key><string>Division by zero</string>
   <key>check_name</key><string>core.DivideZero</string>
   <key>issue_hash_content_of_line_in_context</key><string>1234</string>
   <key>location</key>
   <dict>
    <key>line</key><integer>3</integer>
    <key>col</key><integer>5</integer>
    <key>file</key><integer>0</integer>
   </dict>
   <key>path</key><array></array>
  </dict>
 </array>
</dict>
</plist>
"""

# Same as above, but without the "files" section.
NO_FILES_PLIST = VALID_PLIST.replace("""
 <key>files</key>
 <array>
  <string>main.cpp</string>
 </array>""", "")


class ParseAnalyzerResultFilesTest(unittest.TestCase):
    """ Test parsing the analyzer result files during store. """

    def setUp(self):
        self._tmp_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self._tmp_dir)

    def _write(self, file_name, content):
        path = os.path.join(self._tmp_dir, file_name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(content)
        return path

    def test_valid_files(self):
        """ Reports are returned for valid plist files. """
        valid = self._write('valid.plist', VALID_PLIST)

        result = store.parse_analyzer_result_files([valid], None, jobs=1)

        self.assertEqual(len(result[valid]), 1)

    def test_no_files_section_stops_store(self):
        """
        Nothing is stored if a plist file has no 'files' section, even if the
        other files are valid.
        """
        valid = self._write('valid.plist', VALID_PLIST)
        no_files = self._write('no_files.plist', NO_FILES_PLIST)

        with self.assertRaises(SystemExit) as ctx:
            store.parse_analyzer_result_files([valid, no_files], None, jobs=1)

        self.assertEqual(ctx.exception.code, 1)

    def test_invalid_plist_stops_store(self):
        """ Nothing is stored if a plist file can not be parsed. """
        broken = self._write('broken.plist', VALID_PLIST[:200])

        with self.assertRaises(SystemExit):
            store.parse_analyzer_result_files([broken], None, jobs=1)
