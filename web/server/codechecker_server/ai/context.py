# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------
"""
Builds the ``ReportContext`` of a stored report from the database.
"""

import zlib

from sqlalchemy.orm import Session as SA_Session

from codechecker_api.python.DBAccess_v6.ttypes import \
    ExtendedReportDataType, ReportDetails, Severity

from codechecker_common.checker_labels import CheckerLabels
from codechecker_common.logger import get_logger

from ..database.run_db_model import File, FileContent, Report
from .explain import MacroExpansion, PathEvent, ReportContext

LOG = get_logger('server')


def checker_documentation(
    checker_labels: CheckerLabels,
    checker_name: str,
    analyzer_name: str
) -> str | None:
    """ The checker's labels, as documentation for the prompt. """
    try:
        labels = checker_labels.labels_of_checker(checker_name, analyzer_name)
    except Exception:
        LOG.debug("No labels found for checker '%s'.", checker_name)
        return None

    interesting = ('doc_url', 'guideline', 'profile', 'severity')
    selected = [f"{key}: {value}" for key, value in labels
                if key in interesting]

    return "\n".join(selected) if selected else None


def get_file_contents(
    session: SA_Session,
    file_ids: set[int]
) -> dict[str, str]:
    """ The decoded content of each file of ``file_ids`` by path. """
    if not file_ids:
        return {}

    rows = session \
        .query(File.filepath, FileContent.content) \
        .join(FileContent, File.content_hash == FileContent.content_hash) \
        .filter(File.id.in_(file_ids))

    return {path: zlib.decompress(content).decode('utf-8', errors='ignore')
            for path, content in rows}


def build_report_context(
    session: SA_Session,
    report: Report,
    source_file: File | None,
    details: ReportDetails | None,
    checker_labels: CheckerLabels
) -> ReportContext:
    """ Everything the model is told about ``report``. """
    path_events = details.pathEvents if details else []
    macros = [data for data in (details.extendedData if details else [])
              if data.type == ExtendedReportDataType.MACRO]

    file_ids = {event.fileId for event in path_events}
    if source_file:
        file_ids.add(source_file.id)
    contents = get_file_contents(session, file_ids)

    file_path = source_file.filepath if source_file else 'unknown'
    checker_name = report.checker.checker_name
    analyzer_name = report.checker.analyzer_name

    return ReportContext(
        checker_name=checker_name,
        checker_message=report.checker_message,
        file_path=file_path,
        line=report.line,
        column=report.column,
        analyzer_name=analyzer_name,
        severity=Severity._VALUES_TO_NAMES.get(report.checker.severity),
        file_content=contents.pop(file_path, None),
        checker_documentation=checker_documentation(
            checker_labels, checker_name, analyzer_name),
        path_events=[PathEvent(file_path=event.filePath,
                               line=event.startLine,
                               message=event.msg)
                     for event in path_events],
        path_files=contents,
        macro_expansions=[MacroExpansion(file_path=data.filePath,
                                         line=data.startLine,
                                         text=data.message)
                          for data in macros])
