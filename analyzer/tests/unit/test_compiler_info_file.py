# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------
""" Test the explicit compiler metadata fallback. """


import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from codechecker_analyzer.buildlog.log_parser import ImplicitCompilerInfo


class CompilerInfoFileTest(unittest.TestCase):
    """ Explicit metadata must not require probing the compiler. """

    def test_explicit_metadata_requires_matching_compiler_key(self):
        compiler = '/synthetic/toolchain/armcc'
        metadata = {
            'compiler_includes': ['/synthetic/toolchain/include'],
            'compiler_standard': '-std=gnu99',
            'target': 'arm-none-eabi',
        }

        for matches in (True, False):
            with self.subTest(matches=matches):
                details = {
                    'compiler': compiler,
                    'lang': 'c',
                    'analyzer_options': [],
                }
                key = json.dumps([
                    compiler if matches else '/synthetic/other/armcc',
                    'c', []])
                with tempfile.TemporaryDirectory() as directory:
                    info_file = Path(directory) / 'compiler_info.json'
                    info_file.write_text(json.dumps({key: metadata}),
                                         encoding='utf-8')
                    with patch.object(ImplicitCompilerInfo,
                                      'compiler_info', {}):
                        with patch('subprocess.Popen',
                                   side_effect=AssertionError(
                                       'Unexpected compiler probe')) as probe:
                            ImplicitCompilerInfo.set(details, str(info_file))
                            probe.assert_not_called()

                for name, value in metadata.items():
                    if matches:
                        self.assertEqual(details[name], value)
                    else:
                        self.assertNotIn(name, details)
