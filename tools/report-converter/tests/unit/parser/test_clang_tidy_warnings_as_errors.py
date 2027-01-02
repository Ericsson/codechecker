# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------

import unittest

from codechecker_report_converter.analyzers.clang_tidy.parser import Parser


class ClangTidyWarningsAsErrorsTest(unittest.TestCase):
    def test_warnings_as_errors_mark_is_not_a_checker(self):
        output = "\n".join([
            (
                "a.cpp:2:7: error: do not use C-style arrays "
                "[modernize-avoid-c-arrays,-warnings-as-errors]"
            ),
            "  int a[3];",
            "      ^",
            (
                "a.cpp:5:10: error: use nullptr "
                "[modernize-use-nullptr,-warnings-as-errors]"
            ),
            "int *q = 0;",
            "         ^",
            "",
        ])
        reports = Parser().get_reports_from_iter(
            output.splitlines(keepends=True)
        )
        self.assertEqual(
            [report.checker_name for report in reports],
            ["modernize-avoid-c-arrays", "modernize-use-nullptr"],
        )

    def test_aliases_still_emit_one_report_each(self):
        output = "\n".join([
            (
                "a.cpp:1:1: error: something "
                "[cert-err09-cpp,cert-err61-cpp,-warnings-as-errors]"
            ),
            "int x;",
            "^",
            "",
        ])
        reports = Parser().get_reports_from_iter(
            output.splitlines(keepends=True)
        )
        self.assertEqual(
            [report.checker_name for report in reports],
            ["cert-err09-cpp", "cert-err61-cpp"],
        )
