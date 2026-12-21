# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------

""" Tests for the plain text output conversion. """

import io
import os
import tempfile
import unittest

from codechecker_report_converter.report import File, Report
from codechecker_report_converter.report.output import plaintext


class SourceCommentHandlerStub:
    """ Review status handler stub without any source code comment. """

    def source_comment(self, _report):
        return None


class TestFormatMainReport(unittest.TestCase):
    """ The caret of the main report must be printed under the column. """

    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp_dir.cleanup)

    def create_source_file(self, content: str) -> str:
        """ Write the given content into a file and return its path. """
        file_path = os.path.join(self._tmp_dir.name, 'main.cpp')
        with open(file_path, 'w', encoding='utf-8', newline='') as file:
            file.write(content)

        return file_path

    def main_report_of(self, content: str, line: int, column: int) -> str:
        """ Return the formatted main report for the given source content. """
        report = Report(
            File(self.create_source_file(content)),
            line=line,
            column=column,
            message='Division by zero.',
            checker_name='core.DivideZero',
            severity='HIGH',
            report_hash='0123456789abcdef')

        return plaintext.format_main_report(report)

    def test_caret_is_printed_on_its_own_line(self):
        """ The caret starts a new line if the source line has a newline. """
        main_report = self.main_report_of('int a = 0;\n  int b = 1;\n', 2, 3)

        self.assertEqual(main_report, '  int b = 1;\n  ^')

    def test_caret_is_printed_on_its_own_line_without_trailing_newline(self):
        """
        The caret starts a new line also when the reported line is the last
        line of the file and the file doesn't end with a newline.
        """
        main_report = self.main_report_of('int a = 0;\n  int b = 1;', 2, 3)

        self.assertEqual(main_report, '  int b = 1;\n  ^')

    def test_caret_position_is_kept_after_tabulators(self):
        """ A tabulator is printed as two spaces and the caret is aligned. """
        main_report = self.main_report_of('int a = 0;\n\tint b = 1;\n', 2, 3)

        self.assertEqual(main_report, '  int b = 1;\n   ^')

    def test_no_main_report_for_a_missing_source_line(self):
        """ There is no main report if the source line can not be read. """
        main_report = self.main_report_of('int a = 0;\n', 5, 1)

        self.assertEqual(main_report, '')


class TestConvert(unittest.TestCase):
    """ The printed report blocks of the plain text conversion. """

    def setUp(self):
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp_dir.cleanup)

    def test_caret_is_printed_on_its_own_line(self):
        """
        The report block of a report on the last line of a file without a
        trailing newline keeps the caret on its own line.
        """
        file_path = os.path.join(self._tmp_dir.name, 'main.cpp')
        with open(file_path, 'w', encoding='utf-8', newline='') as file:
            file.write('int a = 0;\n  int b = 1;')

        # The source file must not be newer than the analysis result,
        # otherwise the content of it is considered as changed.
        result_file_path = os.path.join(self._tmp_dir.name, 'main.plist')
        with open(result_file_path, 'w', encoding='utf-8') as file:
            file.write('')

        report = Report(
            File(file_path),
            line=2,
            column=3,
            message='Division by zero.',
            checker_name='core.DivideZero',
            severity='HIGH',
            report_hash='0123456789abcdef',
            analyzer_result_file_path=result_file_path)

        output = io.StringIO()
        plaintext.convert(
            SourceCommentHandlerStub(),
            {file_path: [report]},
            output=output)

        self.assertEqual(
            output.getvalue(),
            f"[HIGH] {file_path}:2:3: Division by zero. "
            f"[core.DivideZero]\n"
            f"  int b = 1;\n"
            f"  ^\n"
            f"\n"
            f"Found 1 defect(s) in main.cpp\n\n")
