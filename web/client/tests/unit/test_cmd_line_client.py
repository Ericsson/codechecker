import io
import json
import unittest
from types import SimpleNamespace
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from codechecker_client import cmd_line_client


class Args(SimpleNamespace):
    def __contains__(self, key):
        return hasattr(self, key)


class DummyRun:
    def __init__(self, runId, name="r"):
        self.runId = runId
        self.name = name
        self.resultCount = 0
        self.analyzerStatistics = {}
        self.runDate = ""
        self.versionTag = ""
        self.duration = 0
        self.description = ""
        self.codeCheckerVersion = ""


class DummyCheckerCfg:
    def __init__(self, enabled):
        self.enabled = enabled


def make_analysis_info(checkers_dict):
    checkers = {}
    for analyzer, ckrs in checkers_dict.items():
        checkers[analyzer] = {name: DummyCheckerCfg(en) for name, en in ckrs.items()}
    return SimpleNamespace(checkers=checkers)


class ListRunsEnabledCheckersTest(unittest.TestCase):
    def setUp(self):
        cmd_line_client.LOG = SimpleNamespace(error=Mock(), warning=Mock(), info=Mock())

    @patch("codechecker_client.cmd_line_client.init_logger")
    @patch("codechecker_client.cmd_line_client.setup_client")
    @patch("codechecker_client.cmd_line_client.get_run_data")
    def test_enabled_checkers_json(self, get_run_data, setup_client, init_logger):
        client = Mock()
        setup_client.return_value = client
        get_run_data.return_value = [DummyRun(1)]

        client.getAnalysisInfo.return_value = [
            make_analysis_info({"clangsa": {"a": True}})
        ]
        client.getAnalysisStatistics.return_value = {
            "clangsa": SimpleNamespace(
                version="1",
                failed=0,
                successful=1,
                failedFilePaths=[],
            )
        }

        args = Args(
            product_url="dummy",
            sort_type="name",
            sort_order="asc",
            output_format="json",
            details=True
        )

        buf = io.StringIO()
        with redirect_stdout(buf):
            cmd_line_client.handle_list_runs(args)

        data = json.loads(buf.getvalue())
        self.assertEqual(len(data), 1)
        run_entry = data[0]
        self.assertEqual(len(run_entry), 1)
        _, run_data = next(iter(run_entry.items()))
        self.assertIn("analyzerStatistics", run_data)
        self.assertIn("clangsa", run_data["analyzerStatistics"])
        stats = run_data["analyzerStatistics"]["clangsa"]
        self.assertIn("enabledCheckers", stats)
        self.assertEqual(stats["enabledCheckers"], ["a"])


class SourceLineContentsTest(unittest.TestCase):
    def test_requests_unique_source_lines(self):
        client = Mock()
        reports = [
            cmd_line_client.ttypes.ReportData(fileId=1, line=5),
            cmd_line_client.ttypes.ReportData(fileId=1, line=5),
            cmd_line_client.ttypes.ReportData(fileId=1, line=6),
        ]

        result = cmd_line_client.get_source_line_contents(client, reports)

        client.getLinesInSourceFileContents.assert_called_once_with(
            [cmd_line_client.ttypes.LinesInFilesRequested(
                fileId=1, lines={5, 6})],
            cmd_line_client.ttypes.Encoding.BASE64)
        self.assertIs(result,
                      client.getLinesInSourceFileContents.return_value)

    def test_missing_source_line_reports_error_before_request(self):
        client = Mock()
        reports = [
            cmd_line_client.ttypes.ReportData(fileId=1, line=5),
            cmd_line_client.ttypes.ReportData(
                fileId=1, line=None, reportId=42, runId=7),
        ]

        with patch.object(cmd_line_client, 'LOG') as log:
            with self.assertRaises(SystemExit) as exc:
                cmd_line_client.get_source_line_contents(client, reports)

        self.assertEqual(exc.exception.code, 1)
        log.error.assert_called_once_with(
            "Report %s in run %s has no source line number. "
            "Cannot retrieve its source line contents.", 42, 7)
        client.getLinesInSourceFileContents.assert_not_called()
