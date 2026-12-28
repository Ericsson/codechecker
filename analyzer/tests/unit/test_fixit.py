"""Tests for parallel fixit grouping."""

from codechecker_analyzer.cli.fixit import group_fixits


def test_independent_files():
    sheets = [
        ("a.yaml", {"a.cpp"}),
        ("b.yaml", {"b.cpp"})
    ]

    groups = group_fixits(sheets)

    assert len(groups) == 2


def test_shared_file():
    sheets = [
        ("a.yaml", {"a.cpp", "header.h"}),
        ("b.yaml", {"b.cpp", "header.h"})
    ]

    groups = group_fixits(sheets)

    assert len(groups) == 1
    assert set(groups[0]) == {"a.yaml", "b.yaml"}


def test_overlapping_groups():
    sheets = [
        ("a.yaml", {"a.cpp"}),
        ("b.yaml", {"b.cpp"}),
        ("c.yaml", {"a.cpp", "b.cpp"})
    ]

    groups = group_fixits(sheets)

    assert len(groups) == 1
    assert set(groups[0]) == {
        "a.yaml", "b.yaml", "c.yaml"
    }


def test_multiple_diagnostics():
    from codechecker_analyzer.cli.fixit import get_replacement_files
    import os

    content = {
        "Diagnostics": [
            {
                "DiagnosticMessage": {
                    "Replacements": [{"FilePath": "/tmp/a.cpp"}]
                }
            },
            {
                "DiagnosticMessage": {
                    "Replacements": [{"FilePath": "/tmp/b.cpp"}]
                }
            }
        ]
    }

    assert get_replacement_files(content) == {
        os.path.realpath("/tmp/a.cpp"),
        os.path.realpath("/tmp/b.cpp")
    }
