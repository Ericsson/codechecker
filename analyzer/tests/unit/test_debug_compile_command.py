# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------

"""Regression tests for preparing debug compilation databases."""

import json
from pathlib import Path
import shlex
import subprocess
import sys

from . import REPO_ROOT


def test_keep_relative_include_paths(tmp_path):
    """Relative includes still resolve from the relocated build directory."""
    sources_root = tmp_path / "sources root"
    working_dir = sources_root / "build"
    working_dir.mkdir(parents=True)
    (working_dir / "test.c").touch()
    compilation_db = tmp_path / "compile_commands.json"
    compilation_db.write_text(json.dumps([{
        "directory": "/build",
        "file": "test.c",
        "command": (
            "/usr/bin/cc -I./include -isystemlocal/headers -iquote ../quote "
            "-I/global -isystem '/global space' -c test.c -o obj/test.o"
        )
    }]), encoding="utf-8")

    script = Path(REPO_ROOT) / "scripts/debug_tools/prepare_compile_cmd.py"
    result = subprocess.run(
        [sys.executable, str(script), str(compilation_db),
         "--sources_root", str(sources_root)],
        cwd=tmp_path, capture_output=True, text=True, check=True)

    entry, = json.loads(result.stdout)
    assert entry["directory"] == str(working_dir)
    assert shlex.split(entry["command"]) == [
        "/usr/bin/cc", "-I./include", "-isystemlocal/headers",
        "-iquote", "../quote", f"-I{sources_root / 'global'}",
        "-isystem", str(sources_root / "global space"),
        "-c", "test.c", "-o", "obj/test.o"
    ]
    assert (working_dir / "obj").is_dir()
