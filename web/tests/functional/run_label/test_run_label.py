#
# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------

"""Functional tests for run label management and filtering."""

import json
import os
import shutil
import subprocess
import sys
import unittest

from libtest import codechecker
from libtest import env
from libtest import project


class TestRunLabel(unittest.TestCase):
    """
    Functional tests for run label management and filtering via the
    'CodeChecker cmd' subcommands.
    """

    @classmethod
    def setup_class(cls):
        """
        Initialize the test workspace, connect to the test server, and
        store two sample runs with synthetic plist reports.
        """
        cls.test_workspace = env.get_workspace('run_label')
        os.environ['TEST_WORKSPACE'] = cls.test_workspace

        test_project = 'cpp'
        project_info = project.get_info(test_project)

        cls.project_dir = os.path.join(cls.test_workspace, 'test_proj')
        shutil.copytree(project.path(test_project), cls.project_dir)
        project_info['project_path'] = cls.project_dir

        test_config = {'test_project': project_info}
        test_env = env.test_env(cls.test_workspace)

        cls.codechecker_cfg = {
            'suppress_file': None,
            'skip_list_file': None,
            'check_env': test_env,
            'workspace': cls.test_workspace,
            'checkers': [],
            'analyzers': ['clangsa']
        }

        server_access = codechecker.start_or_get_server()
        server_access['viewer_product'] = 'run_label'
        codechecker.add_test_package_product(
            server_access, cls.test_workspace)

        cls.codechecker_cfg.update(server_access)

        report_dir = os.path.join(cls.test_workspace, 'reports')
        os.makedirs(report_dir, exist_ok=True)
        cls.codechecker_cfg['reportdir'] = report_dir

        src_file = os.path.join(cls.project_dir, 'divide_zero.cpp')
        plist_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>files</key>
  <array><string>{src_file}</string></array>
  <key>diagnostics</key>
  <array>
    <dict>
      <key>location</key>
      <dict>
        <key>line</key><integer>18</integer>
        <key>col</key><integer>13</integer>
        <key>file</key><integer>0</integer>
      </dict>
      <key>check_name</key><string>core.DivideZero</string>
      <key>description</key><string>Division by zero</string>
      <key>category</key><string>Logic error</string>
      <key>type</key><string>Division by zero</string>
      <key>issue_hash_content_of_line_in_context</key>
      <string>test_hash_12345</string>
      <key>path</key><array/>
    </dict>
  </array>
</dict>
</plist>
"""
        with open(os.path.join(report_dir, 'report.plist'), 'w',
                  encoding='utf-8') as f:
            f.write(plist_content)

        cls.run1 = "run_alpha"
        cls.run2 = "run_beta"

        for run_name in [cls.run1, cls.run2]:
            cls.codechecker_cfg['run_name'] = run_name
            ret = codechecker.store(cls.codechecker_cfg, run_name)
            if ret:
                sys.exit(1)

        test_config['codechecker_cfg'] = cls.codechecker_cfg
        env.export_test_cfg(cls.test_workspace, test_config)

        cls.product_url = env.parts_to_url(cls.codechecker_cfg)

    def _run_cc_cmd(self, args):
        """
        Helper method to execute 'CodeChecker cmd' commands and return
        the exit code, stdout, and stderr.
        """
        cmd = [
            env.codechecker_cmd(), 'cmd',
            *args,
            '--url', self.product_url
        ]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding='utf-8'
        )
        out, err = proc.communicate()
        return proc.returncode, out, err

    def test_add_list_remove_label(self):
        """
        Test adding a label to runs using glob matching, listing all labels,
        and removing the label from a specific run or glob pattern.
        """
        rc, _, err = self._run_cc_cmd(
            ['run-label', 'add', 'v1.0', '-n', 'run_*'])
        self.assertEqual(rc, 0, msg=f"Failed to add label: {err}")

        rc, out, err = self._run_cc_cmd(['run-label', 'list', '-o', 'json'])
        self.assertEqual(rc, 0, msg=f"Failed to list labels: {err}")
        labels = json.loads(out)
        self.assertIn('v1.0', labels)

        rc, _, err = self._run_cc_cmd(
            ['run-label', 'remove', 'v1.0', '-n', self.run2])
        self.assertEqual(rc, 0, msg=f"Failed to remove label: {err}")

        rc, out, err = self._run_cc_cmd(
            ['runs', '--label', 'v1.0', '-o', 'json'])
        self.assertEqual(rc, 0, msg=f"Failed to filter runs: {err}")
        runs = json.loads(out)
        run_names = [list(r.keys())[0] for r in runs]

        self.assertIn(self.run1, run_names)
        self.assertNotIn(self.run2, run_names)

        rc, _, err = self._run_cc_cmd(
            ['run-label', 'remove', 'v1.0', '-n', 'run_*'])
        self.assertEqual(
            rc, 0, msg=f"Failed to remove label with glob filter: {err}")

    def test_label_name_whitespace_validation(self):
        """
        Test that label names containing whitespaces are rejected when
        adding or removing labels.
        """
        rc, _, _ = self._run_cc_cmd(
            ['run-label', 'add', 'invalid label', '-n', self.run1])
        self.assertNotEqual(
            rc, 0, msg="Label with whitespace should fail on add.")

        rc, _, _ = self._run_cc_cmd(
            ['run-label', 'remove', 'invalid\tlabel', '-n', self.run1])
        self.assertNotEqual(
            rc, 0, msg="Label with tab should fail on remove.")

    def test_label_special_characters(self):
        """
        Test that alphanumeric and special characters (without whitespaces)
        are supported in label names.
        """
        special_label = "release_v2.0-rc1+build#42"
        rc, _, err = self._run_cc_cmd(
            ['run-label', 'add', special_label, '-n', self.run1])
        self.assertEqual(
            rc, 0, msg=f"Special characters should be allowed: {err}")

        rc, out, err = self._run_cc_cmd(
            ['runs', '--label', special_label, '-o', 'json'])
        self.assertEqual(rc, 0, msg=err)
        runs = json.loads(out)
        run_names = [list(r.keys())[0] for r in runs]
        self.assertEqual(run_names, [self.run1])

        rc, _, err = self._run_cc_cmd(
            ['run-label', 'remove', special_label, '-n', self.run1])
        self.assertEqual(rc, 0, msg=err)

    def test_runs_wildcard_filtering(self):
        """
        Test filtering runs with 'CodeChecker cmd runs --label' using '*'
        wildcards.
        """
        rc, _, err = self._run_cc_cmd(
            ['run-label', 'add', 'release-2026-q4', '-n', self.run1])
        self.assertEqual(rc, 0, msg=err)

        rc, _, err = self._run_cc_cmd(
            ['run-label', 'add', 'dev-2026-q4', '-n', self.run2])
        self.assertEqual(rc, 0, msg=err)

        rc, out, err = self._run_cc_cmd(
            ['runs', '--label', 'release-*', '-o', 'json'])
        self.assertEqual(rc, 0, msg=err)
        runs = json.loads(out)
        run_names = [list(r.keys())[0] for r in runs]

        self.assertIn(self.run1, run_names)
        self.assertNotIn(self.run2, run_names)

        rc, out, err = self._run_cc_cmd(
            ['runs', '--label', '*-2026-*', '-o', 'json'])
        self.assertEqual(rc, 0, msg=err)
        runs = json.loads(out)
        run_names = [list(r.keys())[0] for r in runs]

        self.assertIn(self.run1, run_names)
        self.assertIn(self.run2, run_names)

        rc, _, err = self._run_cc_cmd(
            ['run-label', 'remove', 'release-2026-q4', '-n', self.run1])
        self.assertEqual(rc, 0, msg=err)

        rc, _, err = self._run_cc_cmd(
            ['run-label', 'remove', 'dev-2026-q4', '-n', self.run2])
        self.assertEqual(rc, 0, msg=err)

    def test_results_filter_by_multiple_labels_and_logic(self):
        """
        Test filtering reports via 'CodeChecker cmd results --run-label'.
        Only reports belonging to runs that have ALL specified labels must
        be returned, and wildcards must be rejected.
        """
        rc, _, err = self._run_cc_cmd(
            ['run-label', 'add', 'nightly', '-n', self.run1])
        self.assertEqual(rc, 0, msg=err)

        rc, _, err = self._run_cc_cmd(
            ['run-label', 'add', 'verified', '-n', self.run1])
        self.assertEqual(rc, 0, msg=err)

        rc, _, err = self._run_cc_cmd(
            ['run-label', 'add', 'nightly', '-n', self.run2])
        self.assertEqual(rc, 0, msg=err)

        rc, out, err = self._run_cc_cmd([
            'results', '--run-label', 'nightly', 'verified', '-o', 'json'
        ])
        self.assertEqual(
            rc, 0, msg=f"Failed to query results by labels: {err}")
        reports = json.loads(out)
        self.assertGreater(
            len(reports), 0, msg="Expected reports from run_alpha.")

        report_run_names = {report['runName'] for report in reports}
        self.assertIn(self.run1, report_run_names)
        self.assertNotIn(
            self.run2,
            report_run_names,
            msg="Reports from runs missing any of the specified labels "
                "must not be returned."
        )

        rc, _, _ = self._run_cc_cmd(
            ['results', '--run-label', 'night*'])
        self.assertNotEqual(
            rc, 0, msg="Wildcards should not be allowed in '--run-label'.")

        rc, _, err = self._run_cc_cmd(
            ['run-label', 'remove', 'nightly', '-n', 'run_*'])
        self.assertEqual(rc, 0, msg=err)

        rc, _, err = self._run_cc_cmd(
            ['run-label', 'remove', 'verified', '-n', self.run1])
        self.assertEqual(rc, 0, msg=err)

    def test_list_run_labels(self):
        """
        Test listing existing run labels via 'CodeChecker cmd run-label list'.
        """
        label_name = 'sprint-42'
        unused_label = 'never-added-label'

        rc, out_initial, err_initial = self._run_cc_cmd(
            ['run-label', 'list', '-o', 'json'])
        self.assertEqual(rc, 0, msg=f"Failed to list labels: {err_initial}")
        self.assertNotIn(unused_label, json.loads(out_initial))

        rc, _, err = self._run_cc_cmd(
            ['run-label', 'add', label_name, '-n', self.run1])
        self.assertEqual(rc, 0, msg=f"Failed to add label: {err}")

        rc, out, err = self._run_cc_cmd(['run-label', 'list', '-o', 'json'])
        self.assertEqual(rc, 0, msg=f"Failed to list labels: {err}")
        labels = json.loads(out)
        self.assertIn(label_name, labels)

        rc, out_default, err_default = self._run_cc_cmd(['run-label', 'list'])
        self.assertEqual(
            rc, 0,
            msg=f"Failed to list labels (default format): {err_default}")
        self.assertIn(label_name, out_default)

        rc, _, err = self._run_cc_cmd(
            ['run-label', 'remove', label_name, '-n', self.run1])
        self.assertEqual(rc, 0, msg=f"Failed to remove label: {err}")
