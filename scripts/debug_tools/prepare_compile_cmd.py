#!/usr/bin/env python3
# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------


import argparse
import json
import os
import re
import shlex

import failure_lib as lib


JOINED_PATH_OPTION = re.compile(
    r'(-I|-F|-idirafter|-iquote|-isystem|-isysroot|-imacros|-include|'
    r'--include|-iprefix|-iwithprefix|-iwithprefixbefore|--sysroot=|-o)(/.*)')


def relocate_command(command, relocate_path, working_dir):
    """Relocate absolute paths without changing relative arguments."""
    argv = shlex.split(command)
    for i in range(1, len(argv)):
        arg = argv[i]
        output = argv[i - 1] == '-o'
        if os.path.isabs(arg):
            arg = argv[i] = relocate_path(arg)
        else:
            joined = JOINED_PATH_OPTION.fullmatch(arg)
            if joined:
                option, path = joined.groups()
                arg = relocate_path(path)
                argv[i] = option + arg
                output = option == '-o'

        if output:
            output_dir = os.path.dirname(os.path.join(working_dir, arg))
            os.makedirs(output_dir, exist_ok=True)

    return shlex.join(argv)


def exists_in_source_root(entry, sources_root):
    """
    Returns true if the given file in the compile commands really available
    in the sources-root dir
    """
    if os.path.isabs(entry['file']):
        real_path = os.path.join(
            sources_root,
            entry['file'].lstrip(os.path.sep))
        return os.path.exists(real_path)

    real_path = os.path.join(
        sources_root,
        entry['directory'].lstrip(
            os.path.sep),
        entry['file'])
    return os.path.exists(real_path)


def prepare(compile_command_json, sources_root):
    """
    Read a compile cmd json file and change all paths with a prefix
    (sources_root).  Returns the modified json data.
    """
    json_data = lib.load_json_file(compile_command_json)
    result_json = []
    sources_root_abs = os.path.abspath(sources_root)
    relocate_path = lib.IncludePathModifier(sources_root_abs)
    for entry in json_data:
        if not exists_in_source_root(entry, sources_root):
            continue

        entry['directory'] = relocate_path(entry['directory'])

        try:
            # This directory may not have been collected by the "failed log
            # collectory" script if it is empty. However the existence of this
            # directory is necessary for analysis.
            os.makedirs(entry['directory'])
        except OSError:
            pass

        entry['command'] = relocate_command(
            entry['command'], relocate_path, entry['directory'])

        if os.path.isabs(entry['file']):
            entry['file'] = relocate_path(entry['file'])

        result_json.append(entry)
    return result_json


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Prepare compile cmd json '
                                     'to execute in local environmennt.')
    parser.add_argument('compile_command_json')
    parser.add_argument('--sources_root', default='./sources-root')
    args = parser.parse_args()

    print(
        json.dumps(
            prepare(
                args.compile_command_json,
                args.sources_root),
            indent=4))
