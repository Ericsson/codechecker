# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------
""" Test locations and separate diagnostics in analyzer-generated plist. """


from pathlib import Path
import plistlib
import tempfile
import unittest

from codechecker_report_converter.report.parser.plist import Parser


class MacroLocationTest(unittest.TestCase):
    """ Preserve the analyzer's recorded main location. """

    def test_diagnostics_at_same_expansion_location(self):
        # A macro argument may contain more than one diagnostic, for which
        # Clang can emit the same expansion location and report hash.
        location = {'file': 0, 'line': 5, 'col': 3}
        diagnostics = [
            {
                'check_name': 'core.DivideZero',
                'description': message,
                'issue_hash_content_of_line_in_context': 'fixture-hash',
                'location': location,
                'path': [],
            }
            for message in ('First diagnostic', 'Second diagnostic')
        ]
        with tempfile.TemporaryDirectory() as directory:
            result = Path(directory) / 'macros.plist'
            with result.open('wb') as stream:
                plistlib.dump({'files': ['source.c'],
                               'diagnostics': diagnostics}, stream)

            reports = Parser().get_reports(str(result))

        self.assertEqual(len(reports), 2)
        self.assertEqual([(r.line, r.column) for r in reports],
                         [(5, 3), (5, 3)])
        self.assertEqual([r.message for r in reports],
                         ['First diagnostic', 'Second diagnostic'])
        self.assertEqual([r.report_hash for r in reports],
                         ['fixture-hash', 'fixture-hash'])
