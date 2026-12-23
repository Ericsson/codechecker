# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------

import argparse
import os
import unittest
from unittest import mock
from codechecker_analyzer.analyzers.clangsa import statistics
from codechecker_analyzer.analyzers.clangsa.analyzer import ClangSA
from codechecker_analyzer.analyzers.gcc.analyzer import Gcc
from codechecker_analyzer.analyzers.gcc.config_handler import \
    GccConfigHandler
from codechecker_analyzer.buildlog import log_parser
from codechecker_analyzer.cli import analyze
from libtest.cmd_line import create_analyze_argparse


def create_analyzer_sa(args=None, command="g++ -o main main.cpp"):
    parser = argparse.ArgumentParser()
    analyze.add_arguments_to_parser(parser)
    cfg_handler = ClangSA.construct_config_handler(
        create_analyze_argparse(args))

    action = {
        'file': 'main.cpp',
        'command': command,
        'directory': '/'}
    build_action = log_parser.parse_options(action)

    return ClangSA(cfg_handler, build_action)


def create_result_handler(analyzer):
    """
    Create result handler for construct_analyzer_cmd call.
    """

    build_action = analyzer.buildaction

    rh = analyzer.construct_result_handler(
        build_action,
        build_action.directory,
        None)

    rh.analyzed_source_file = build_action.source

    return rh


class AnalyzerCommandClangSATest(unittest.TestCase):
    def test_isystem_idirafter(self):
        """
        Test that the implicit include paths are added to the analyzer command
        with -idirafter.
        """
        analyzer = create_analyzer_sa(['--add-gcc-include-dirs-with-isystem'])

        result_handler = create_result_handler(analyzer)
        cmd = analyzer.construct_analyzer_cmd(result_handler)
        self.assertIn('-isystem', cmd)

        analyzer = create_analyzer_sa()

        result_handler = create_result_handler(analyzer)
        cmd = analyzer.construct_analyzer_cmd(result_handler)
        self.assertIn('-idirafter', cmd)

    def test_no_analyze_headers(self):
        """
        Test that the -analyzer-opt-analyze-headers flag is NOT present in the
        analyzer command.
        """
        analyzer = create_analyzer_sa()
        result_handler = create_result_handler(analyzer)
        cmd = analyzer.construct_analyzer_cmd(result_handler)
        self.assertNotIn('-analyzer-opt-analyze-headers', cmd)

    def test_no_duplicate_target_flag(self):
        """
        Regression test for
        https://github.com/Ericsson/codechecker/issues/1158

        When the original build command already specifies a target with
        the double-dash spelling (--target=...), an implicit fallback
        target (from querying the compiler's own default) must not also
        be appended - the analyzer command should contain the user's
        target flag exactly once, not a wrong/default one alongside it.
        """
        analyzer = create_analyzer_sa(
            command="g++ --target=aarch64-linux-gnu -o main main.cpp")
        result_handler = create_result_handler(analyzer)
        cmd = analyzer.construct_analyzer_cmd(result_handler)

        target_flags = [
            x for x in cmd if x.startswith(('-target', '--target'))]
        self.assertEqual(target_flags, ['--target=aarch64-linux-gnu'])

    def test_implicit_target_flag_still_added_when_missing(self):
        """
        Sanity check accompanying the regression test above: when the
        original build command has no target flag at all, the implicit
        default target should still be added exactly once.
        """
        analyzer = create_analyzer_sa(command="g++ -o main main.cpp")
        result_handler = create_result_handler(analyzer)
        cmd = analyzer.construct_analyzer_cmd(result_handler)

        target_flags = [
            x for x in cmd if x.startswith(('-target', '--target'))]
        self.assertEqual(len(target_flags), 1)

    def test_no_duplicate_std_flag_double_dash(self):
        """
        Regression test for
        https://github.com/Ericsson/codechecker/issues/4926

        When the original build command already specifies a standard
        version with the double-dash spelling (--std=...), the implicit
        default standard must not also be appended - the analyzer command
        should contain the user's flag exactly once, with no implicit
        '-std=...' added alongside it.
        """
        analyzer = create_analyzer_sa(
            command="g++ --std=c++23 -o main main.cpp")
        result_handler = create_result_handler(analyzer)
        cmd = analyzer.construct_analyzer_cmd(result_handler)

        std_flags = [x for x in cmd if x.startswith(('-std=', '--std='))]
        self.assertEqual(std_flags, ['--std=c++23'])

    def test_implicit_std_flag_still_added_when_missing(self):
        """
        Sanity check accompanying the regression test above: when the
        original build command has no standard-version flag at all, the
        implicit default standard should still be added exactly once.
        """
        analyzer = create_analyzer_sa(command="g++ -o main main.cpp")
        result_handler = create_result_handler(analyzer)
        cmd = analyzer.construct_analyzer_cmd(result_handler)

        std_flags = [x for x in cmd if x.startswith(('-std=', '--std='))]
        self.assertEqual(len(std_flags), 1)

    def test_mllvm_param_starting_with_x(self):
        """
        Regression test for
        https://github.com/Ericsson/codechecker/issues/3973

        The -x86-speculative-load-hardening parameter of -mllvm must not be
        turned into a "-x 86-speculative-load-hardening" language flag.
        """
        analyzer = create_analyzer_sa(
            command="g++ -mllvm -x86-speculative-load-hardening "
                    "-o main main.cpp")
        result_handler = create_result_handler(analyzer)
        cmd = analyzer.construct_analyzer_cmd(result_handler)

        self.assertNotIn('86-speculative-load-hardening', cmd)

        x_pos = cmd.index('-x')
        self.assertEqual(cmd[x_pos + 1], 'c++')

        mllvm_pos = cmd.index('-mllvm')
        self.assertEqual(cmd[mllvm_pos + 1],
                         '-x86-speculative-load-hardening')

    def assert_plugin_loaded(self, cmd, plugin):
        """
        Check that the plugin is loaded without referring to it by name. The
        name which a plugin registers itself with is not known by CodeChecker.
        """
        load_pos = cmd.index('-load')
        self.assertEqual(cmd[load_pos - 1:load_pos + 3],
                         ['-Xclang', '-load', '-Xclang', plugin])
        self.assertNotIn('-plugin', cmd)

    def test_checker_plugin_load(self):
        """
        Regression test for
        https://github.com/Ericsson/codechecker/issues/3593

        Checker plugins must be usable in the analyzer command regardless of
        the plugin name.
        """
        plugin = '/path/to/libmyplugin.so'
        analyzer = create_analyzer_sa()
        result_handler = create_result_handler(analyzer)

        with mock.patch.object(
                ClangSA, 'analyzer_plugins', return_value=[plugin]):
            cmd = analyzer.construct_analyzer_cmd(result_handler)

        self.assert_plugin_loaded(cmd, plugin)

    def test_checker_plugin_load_statistics(self):
        """
        Same as above for the command which collects the statistics.
        """
        plugin = '/path/to/libmyplugin.so'
        analyzer = create_analyzer_sa()

        with mock.patch.object(
                ClangSA, 'analyzer_plugins', return_value=[plugin]), \
            mock.patch.object(
                ClangSA, 'get_analyzer_checkers',
                return_value=[('statisticscollector.ReturnValueCheck', '')]):
            cmd, _ = statistics.build_stat_coll_cmd(
                analyzer.buildaction, analyzer.config_handler, 'main.cpp')

        self.assert_plugin_loaded(cmd, plugin)


class AnalyzerCommandGccTest(unittest.TestCase):
    def test_output_is_os_devnull(self):
        """
        The GCC analyzer must discard the object file through os.devnull, so
        that it also works on Windows, where /dev/null can't be created.
        """
        action = {
            'file': 'main.cpp',
            'command': 'g++ -o main main.cpp',
            'directory': '/'}
        build_action = log_parser.parse_options(action)
        analyzer = Gcc(GccConfigHandler(), build_action)

        with mock.patch.object(Gcc, 'analyzer_binary',
                               return_value='gcc'):
            cmd = analyzer.construct_analyzer_cmd(None)

        self.assertIn(f'-o{os.devnull}', cmd)
        with mock.patch('os.devnull', 'NUL'), \
                mock.patch.object(Gcc, 'analyzer_binary',
                                  return_value='gcc'):
            cmd = analyzer.construct_analyzer_cmd(None)
        self.assertIn('-oNUL', cmd)
