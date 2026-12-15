# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------


import glob
import os
import shlex
import shutil
import signal
import sys
import traceback
import zipfile

from functools import lru_cache
from threading import Timer
from typing import Any, NamedTuple

import multiprocess  # type: ignore

from codechecker_common.logger import get_logger
from codechecker_common.process import kill_process_tree
from codechecker_common.review_status_handler import ReviewStatusHandler

from codechecker_statistics_collector.collectors.special_return_value import \
    SpecialReturnValueCollector

from . import analysis_cache, analyzer_context, gcc_toolchain

from .analyzers import analyzer_types
from .analyzers.clangsa.analyzer import ClangSA
from .analyzers.config_handler import CheckerState
from tu_collector import tu_collector

LOG = get_logger('analyzer')


def print_analyzer_statistic_summary(metadata_analyzers, status, msg=None):
    """
    Print analyzer statistic summary for the given status code with the given
    section heading message.
    """
    has_status = False
    for _, analyzer in metadata_analyzers.items():
        if analyzer.get('analyzer_statistics', {}).get(status):
            has_status = True
            break

    if has_status and msg:
        LOG.info(msg)

    for analyzer_type, analyzer in metadata_analyzers.items():
        res = analyzer.get('analyzer_statistics', {}).get(status)
        if res:
            LOG.info("  %s: %s", analyzer_type, res)


def worker_result_handler(results, metadata_tool, output_path,
                          cache_enabled=False):
    """ Print the analysis summary. """
    skipped_num = 0
    reanalyzed_num = 0
    cache_hit_num = 0
    analyzed_num = 0
    metadata_analyzers = metadata_tool['analyzers']
    for res, skipped, reanalyzed, analyzer_type, _, sources, cache_hit \
            in results:
        statistics = metadata_analyzers[analyzer_type]['analyzer_statistics']
        if skipped:
            skipped_num += 1
        else:
            analyzed_num += 1
            if cache_hit:
                cache_hit_num += 1
            if reanalyzed:
                reanalyzed_num += 1

            if res == 0:
                statistics['successful'] += 1
                statistics['successful_sources'].append(sources)
            else:
                statistics['failed'] += 1
                statistics['failed_sources'].append(sources)

    LOG.info("----==== Summary ====----")
    print_analyzer_statistic_summary(metadata_analyzers,
                                     'successful',
                                     'Successfully analyzed')

    print_analyzer_statistic_summary(metadata_analyzers,
                                     'failed',
                                     'Failed to analyze')

    if reanalyzed_num:
        LOG.info("Reanalyzed compilation commands: %d", reanalyzed_num)
    if cache_enabled:
        LOG.info("Fetched from analysis cache: %d / %d",
                 cache_hit_num, analyzed_num)
    if skipped_num:
        LOG.info("Skipped compilation commands: %d", skipped_num)

    metadata_tool['skipped'] = skipped_num

    # check() created the result .plist files and additional, per-analysis
    # meta information in forms of .plist.source files.
    # We now soak these files into the metadata dict, as they are not needed
    # as loose files on the disk... but synchronizing LARGE dicts between
    # threads would be more error prone.
    source_map = {}
    for f in glob.glob(os.path.join(output_path, "*.source")):
        with open(f, 'r', encoding="utf-8", errors="ignore") as sfile:
            source_map[f[:-7]] = sfile.read().strip()
        os.remove(f)

    for f in glob.glob(os.path.join(output_path, 'failed', "*.error")):
        err_file, _ = os.path.splitext(f)
        plist_file = os.path.basename(err_file) + ".plist"
        plist_file = os.path.join(output_path, plist_file)
        metadata_tool['result_source_files'].pop(plist_file, None)

    metadata_tool['result_source_files'].update(source_map)


# Progress reporting.
PROGRESS_CHECKED_NUM: Any = None
PROGRESS_ACTIONS: Any = None

# Analysis cache access of the worker process (None if caching is off).
CACHE_SESSION: analysis_cache.CacheSession | None = None


def init_worker(checked_num, action_num, cache_settings=None):
    global PROGRESS_CHECKED_NUM, PROGRESS_ACTIONS, CACHE_SESSION
    PROGRESS_CHECKED_NUM = checked_num
    PROGRESS_ACTIONS = action_num
    CACHE_SESSION = analysis_cache.CacheSession(cache_settings) \
        if cache_settings else None


class CacheKey(NamedTuple):
    """ The analysis cache key of an action and its components. """
    key: str
    invocation_key: str
    preprocessed_key: str
    binary_key: str


def log_cache_key(operation: str, cache_key: CacheKey, source: str):
    """
    Log the components of the cache key in debug_analyzer (and debug) mode.
    """
    LOG.debug_analyzer("Analysis cache %s: %s\n"
                       "  analysis_key: %s\n"
                       "  invocation_key: %s\n"
                       "  preprocessed_key: %s\n"
                       "  binary_key: %s",
                       operation, source, cache_key.key,
                       cache_key.invocation_key, cache_key.preprocessed_key,
                       cache_key.binary_key)


def get_cache_key(source_analyzer, rh, analyzer_cmd) -> CacheKey | None:
    """
    Compute the analysis cache key of the action. Returns None if the
    action must be analyzed without the cache (caching is off, the analyzer
    does not support it, CTU analysis is active, preprocessing failed).
    """
    if CACHE_SESSION is None or CACHE_SESSION.disabled or not analyzer_cmd:
        return None

    settings = CACHE_SESSION.settings
    binary_key = settings.binary_keys.get(source_analyzer.ANALYZER_NAME)
    if not binary_key:
        return None

    # The CTU analysis result depends on other TUs which are not part of
    # the cache key.
    if isinstance(source_analyzer, ClangSA) and \
            source_analyzer.is_ctu_available() and \
            source_analyzer.is_ctu_enabled():
        return None

    invocation = source_analyzer.analysis_invocation_string(
        analyzer_cmd, settings.source_root)
    invocation_key = source_analyzer.analysis_invocation_key(
        analyzer_cmd, settings.source_root)
    preprocess_cmd = source_analyzer.construct_preprocess_cmd(rh)
    if not invocation_key or not preprocess_cmd:
        return None

    env = analyzer_context.get_context().get_env_for_bin(preprocess_cmd[0])
    preprocessed = analysis_cache.preprocessed_source(
        preprocess_cmd, rh.buildaction.directory, env, settings.source_root)
    if preprocessed is None:
        LOG.debug("Preprocessing of %s failed, it is analyzed without the "
                  "analysis cache.", rh.buildaction.source)
        return None
    preprocessed_key = analysis_cache.hash_bytes(preprocessed)

    if settings.debug_dir:
        analysis_cache.write_debug_file(
            analysis_cache.debug_file_path(settings.debug_dir,
                                           rh.analyzer_result_file),
            preprocessed, invocation,
            settings.binary_versions.get(source_analyzer.ANALYZER_NAME, b''))

    return CacheKey(
        analysis_cache.compute_analysis_key(
            invocation_key, preprocessed_key, binary_key),
        invocation_key, preprocessed_key, binary_key)


def fetch_from_cache(cache_key: CacheKey, rh, analyzer_cmd) -> bool:
    """
    Read the cached result of the action and fill the result handler as if
    the analyzer was run successfully. Returns True on cache hit.
    """
    if CACHE_SESSION is None:
        return False

    log_cache_key("read", cache_key, rh.buildaction.source)
    entry = CACHE_SESSION.read(cache_key.key)
    if entry is None:
        return False

    if not analysis_cache.safe_write_file(CACHE_SESSION.settings.report_dir,
                                          rh.analyzer_result_file,
                                          entry.result):
        return False

    rh.analyzer_cmd = analyzer_cmd
    rh.analyzer_returncode = 0
    rh.analyzer_stdout = entry.stdout
    rh.analyzer_stderr = entry.stderr
    return True


def store_to_cache(cache_key: CacheKey, rh):
    """ Store the raw (not post-processed) analyzer outputs. """
    if CACHE_SESSION is None:
        return

    try:
        with open(rh.analyzer_result_file, 'rb') as f:
            result = f.read()
    except OSError as ex:
        LOG.debug("Analysis result is not cached, failed to read %s: %s",
                  rh.analyzer_result_file, ex)
        return

    log_cache_key("write", cache_key, rh.buildaction.source)
    CACHE_SESSION.write(cache_key.key, result, rh.analyzer_stdout,
                        rh.analyzer_stderr,
                        os.path.basename(rh.buildaction.source))


def save_output(base_file_name, out, err):
    try:
        if out:
            with open(base_file_name + ".stdout.txt", 'w',
                      encoding="utf-8", errors="ignore") as outf:
                outf.write(out)

        if err:
            with open(base_file_name + ".stderr.txt", 'w',
                      encoding="utf-8", errors="ignore") as outf:
                outf.write(err)
    except IOError as ioerr:
        LOG.debug("Failed to save analyzer output")
        LOG.debug(ioerr)


def save_metadata(result_file, analyzer_result_file, analyzed_source_file):
    """
    Save some extra information next to the plist, .source
    acting as an extra metadata file.
    """
    with open(result_file + ".source", 'w',
              encoding="utf-8", errors="ignore") as orig:
        orig.write(analyzed_source_file.replace(r'\ ', ' ') + "\n")

    if os.path.exists(analyzer_result_file) and \
            not os.path.exists(result_file):
        os.rename(analyzer_result_file, result_file)


def prepare_check(action, analyzer_config, output_dir,
                  skip_handlers, statistics_data, disable_ctu=False):
    """ Construct the source analyzer and result handler. """
    # Create a source analyzer.
    source_analyzer = \
        analyzer_types.construct_analyzer(action, analyzer_config)

    if disable_ctu:
        # WARNING! can be called only on ClangSA
        # Needs to be called before construct_analyzer_cmd
        source_analyzer.disable_ctu()

    if action.analyzer_type == ClangSA.ANALYZER_NAME and \
       statistics_data:
        # WARNING! Statistical checkers are only supported by Clang
        # Static Analyzer right now.
        stats_dir = statistics_data['stats_out_dir']

        # WARNING Because both statistical checkers use the same config
        # directory it is enough to add it only once. This might change later.
        # Configuration arguments should be added before the checkers are
        # enabled.
        stats_cfg = \
            SpecialReturnValueCollector.checker_analyze_cfg(stats_dir)

        if os.path.exists(SpecialReturnValueCollector.stats_file(stats_dir)):
            source_analyzer.add_checker_config(stats_cfg)
        else:
            LOG.debug('No checker statistics file was found for %s',
                      SpecialReturnValueCollector.checker_analyze)

    # Source is the currently analyzed source file
    # there can be more in one buildaction.
    source_analyzer.source_file = action.source

    # The result handler for analysis is an empty result handler
    # which only returns metadata, but can't process the results.
    rh = source_analyzer.construct_result_handler(action,
                                                  output_dir,
                                                  skip_handlers)

    return source_analyzer, rh


def handle_success(
    rh, result_file, result_base, filter_handlers,
    rs_handler: ReviewStatusHandler,
    capture_analysis_output, success_dir
):
    """
    Result postprocessing is required if the analysis was
    successful (mainly clang tidy output conversion is done).

    Skipping reports for header files is done here too.
    """
    if capture_analysis_output:
        save_output(os.path.join(success_dir, result_base),
                    rh.analyzer_stdout, rh.analyzer_stderr)

    rh.postprocess_result(filter_handlers, rs_handler)

    # Generated reports will be handled separately at store.

    save_metadata(result_file, rh.analyzer_result_file,
                  rh.analyzed_source_file)


def handle_reproducer(source_analyzer, rh, zip_file, actions_map):
    """
    If the analysis fails a debug zip is packed together which contains
    build, analysis information and source files to be able to
    reproduce the failed analysis.
    """
    other_files = set()
    action = rh.buildaction

    try:
        LOG.debug("Fetching other dependent files from analyzer output...")
        other_files.update(
            source_analyzer.get_analyzer_mentioned_files(
                rh.analyzer_stdout))

        other_files.update(
            source_analyzer.get_analyzer_mentioned_files(
                rh.analyzer_stderr))
    except Exception as ex:
        LOG.debug("Couldn't generate list of other files "
                  "from analyzer output:")
        LOG.debug(str(ex))

    LOG.debug("Collecting debug data")

    buildactions: list[tu_collector.CompileAction] = [{
        'file': action.source,
        'command': action.original_command,
        'directory': action.directory}]

    for of in other_files:
        mentioned_file = os.path.abspath(os.path.join(action.directory, of))
        key = mentioned_file, action.target
        mentioned_file_action = actions_map.get(key)
        if mentioned_file_action is not None:
            buildactions.append({
                'file': mentioned_file_action.source,
                'command': mentioned_file_action.original_command,
                'directory': mentioned_file_action.directory})
        else:
            LOG.debug("Could not find %s in build actions.", key)

    tu_collector.zip_tu_files(zip_file, buildactions)

    # TODO: What about the dependencies of the other_files?
    tu_collector.add_sources_to_zip(
        zip_file,
        [os.path.join(action.directory, path) for path in other_files])

    with zipfile.ZipFile(zip_file, 'a') as archive:
        LOG.debug("[ZIP] Writing analyzer STDOUT to /stdout")
        archive.writestr("stdout", rh.analyzer_stdout)

        LOG.debug("[ZIP] Writing analyzer STDERR to /stderr")
        archive.writestr("stderr", rh.analyzer_stderr)

        LOG.debug("[ZIP] Writing extra information...")
        archive.writestr("build-action", action.original_command)
        archive.writestr(
            "analyzer-command",
            ' '.join([shlex.quote(x) for x in rh.analyzer_cmd]),
            )
        archive.writestr("return-code", str(rh.analyzer_returncode))

        toolchain = gcc_toolchain.toolchain_in_args(
            shlex.split(action.original_command))
        if toolchain:
            archive.writestr("gcc-toolchain-path", toolchain)

        compiler_info_file = os.path.join(rh.workspace, 'compiler_info.json')
        if os.path.exists(compiler_info_file):
            archive.write(compiler_info_file, "compiler_info.json")

    LOG.debug("ZIP file written at '%s'", zip_file)


def handle_failure(
    source_analyzer, rh, result_base, skip_handlers,
    rs_handler: ReviewStatusHandler
):
    """
    The result post-processing and the cleanup of the old plist files is done
    here as a preparatory step for `handle_reproducer`.
    """

    # In case of compiler errors the error message still needs to be collected
    # from the standard output by this postprocess phase so we can present them
    # as CodeChecker reports.
    checks = source_analyzer.config_handler.checks()
    state = checks.get('clang-diagnostic-error', (CheckerState.ENABLED, ''))[0]
    if state == CheckerState.ENABLED:
        rh.postprocess_result(skip_handlers, rs_handler)

    # Remove the plist file from a previous successful analysis of this
    # source file so stale results are not stored.
    plist_file = result_base + ".plist"
    if os.path.exists(plist_file):
        os.remove(plist_file)


def setup_process_timeout(proc, timeout,
                          failure_callback=None):
    """
    Setup a timeout on a process. After `timeout` seconds, the process is
    killed by `signal_at_timeout` signal.

    :param proc: The subprocess.Process object representing the process to
      attach the watcher to.
    :param timeout: The timeout the process is allowed to run for, in seconds.
      This timeout is counted down some moments after calling
      setup_process_timeout(), and due to OS scheduling, might not be exact.
    :param failure_callback: An optional function which is called when the
      process is killed by the timeout. This is called with no arguments
      passed.

    :return: A function is returned which should be called when the client code
      (usually via subprocess.Process.wait() or
      subprocess.Process.communicate())) figures out that the called process
      has terminated. (See below for what this called function returns.)
    """

    # The watch dict encapsulated the captured variables for the timeout watch.
    watch = {'pid': proc.pid,
             'timer': None,  # Will be created later.
             'counting': False,
             'killed': False}

    def __kill():
        """
        Helper function to execute the killing of a hung process.
        """
        LOG.debug("Process %s has ran for too long, killing it!",
                  watch['pid'])
        watch['counting'] = False
        watch['killed'] = True
        kill_process_tree(watch['pid'], True)

        if failure_callback:
            failure_callback()

    timer = Timer(timeout, __kill)
    watch['timer'] = timer

    LOG.debug("Setup timeout of %s for PID %s", proc.pid, timeout)
    timer.start()
    watch['counting'] = True

    def __cleanup_timeout():
        """
        Stops the timer associated with the timeout watch if the process
        finished within the grace period.

        Due to race conditions and the possibility of the OS, or another
        process also using signals to kill the watched process in particular,
        it is possible that checking subprocess.Process.returncode on the
        watched process is not enough to see if the timeout watched killed it,
        or something else.

        (Note: returncode is -N where N is the signal's value, but only on Unix
        systems!)

        It is safe to call this function multiple times to check for the result
        of the watching.

        :return: Whether or not the process was killed by the watcher. If this
          is False, the process could have finished gracefully, or could have
          been destroyed by other means.
        """
        if watch['counting'] and not watch['killed'] and watch['timer']:
            watch['timer'].cancel()
            watch['timer'] = None
            watch['counting'] = False

        return watch['killed']

    return __cleanup_timeout


def collect_ctu_involved_files(result_handler, source_analyzer, output_dir):
    """
    This function collects the list of source files involved by CTU analysis.
    The list of files are written to output_dir.
    """
    if source_analyzer.ANALYZER_NAME != ClangSA.ANALYZER_NAME:
        return

    involved_files = set()

    involved_files.update(source_analyzer.get_analyzer_mentioned_files(
        result_handler.analyzer_stdout))
    involved_files.update(source_analyzer.get_analyzer_mentioned_files(
        result_handler.analyzer_stderr))

    out = os.path.join(output_dir, result_handler.analyzer_action_str)

    if involved_files:
        with open(out, 'w', encoding='utf-8', errors='ignore') as f:
            f.write('\n'.join(involved_files))
    elif os.path.exists(out):
        os.remove(out)


def check(check_data):
    """
    Invoke clang with an action which called by processes.
    Different analyzer object belongs to for each build action.

    skiplist handler is None if no skip file was configured.
    """
    actions_map, action, analyzer_config, \
        output_dir, skip_handlers, filter_handlers, \
        rs_handler, quiet_output_on_stdout, \
        capture_analysis_output, generate_reproducer, analysis_timeout, \
        ctu_reanalyze_on_failure, \
        output_dirs, statistics_data = check_data

    failed_dir = output_dirs["failed"]
    success_dir = output_dirs["success"]
    reproducer_dir = output_dirs["reproducer"]

    try:
        # If one analysis fails the check fails.
        return_codes = 0
        reanalyzed = False
        cache_hit = False

        result_file = ''

        if analyzer_config is None:
            raise ValueError("Analyzer configuration is missing.")

        source_analyzer, rh = prepare_check(action, analyzer_config,
                                            output_dir,
                                            skip_handlers, statistics_data)

        reanalyzed = os.path.exists(rh.analyzer_result_file)

        # Construct the analyzer cmd.
        analyzer_cmd = source_analyzer.construct_analyzer_cmd(rh)

        # The analyzer invocation calls __create_timeout as a callback
        # when the analyzer starts. This callback creates the timeout
        # watcher over the analyzer process, which in turn returns a
        # function, that can later be used to check if the analyzer quit
        # because we killed it due to a timeout.
        #
        # We need to capture the "function pointer" returned by
        # setup_process_timeout as reference, so that we may call it
        # later. To work around scoping issues, we use a list here so the
        # "function pointer" is captured by reference.
        timeout_cleanup = [lambda: False]

        if analysis_timeout and analysis_timeout > 0:
            def __create_timeout(analyzer_process):
                """
                Once the analyzer process is started, this method is
                called. Set up a timeout for the analysis.
                """
                timeout_cleanup[0] = setup_process_timeout(
                    analyzer_process, analysis_timeout)
        else:
            def __create_timeout(_):
                # If no timeout is given by the client, this callback
                # shouldn't do anything.
                pass

        result_file_exists = os.path.exists(rh.analyzer_result_file)

        cache_key = get_cache_key(source_analyzer, rh, analyzer_cmd)
        if cache_key:
            LOG.debug_analyzer("Fetching from cache key:%s\n", cache_key)
            cache_hit = fetch_from_cache(cache_key, rh, analyzer_cmd)
            LOG.debug_analyzer("Cache hit:%s", cache_hit)

        if not cache_hit:
            # Fills up the result handler with the analyzer information.
            source_analyzer.analyze(analyzer_cmd, rh, __create_timeout)

        # If execution reaches this line, the analyzer process has quit.
        if not cache_hit and timeout_cleanup[0]():
            LOG.warning("Analyzer ran too long, exceeding time limit "
                        "of %d seconds.", analysis_timeout)
            LOG.warning("Considering this analysis as failed...")
            rh.analyzer_returncode = -1
            rh.analyzer_stderr = \
                ">>> CodeChecker: Analysis timed out after " \
                f"{analysis_timeout} seconds. <<<\n{rh.analyzer_stderr}"

        # Cache the raw analyzer output, before post-processing changes it.
        if cache_key and not cache_hit and rh.analyzer_returncode == 0:
            LOG.debug_analyzer("Storing to cache key: %s\n", cache_key)
            store_to_cache(cache_key, rh)

        source_analyzer.post_analyze(rh)

        # If source file contains escaped spaces ("\ " tokens), then
        # clangSA writes the plist file with removing this escape
        # sequence, whereas clang-tidy does not. We rewrite the file
        # names to contain no escape sequences for every analyzer.
        result_file = rh.analyzer_result_file.replace(r'\ ', ' ')
        result_base = os.path.basename(result_file)

        ctu_active = isinstance(source_analyzer, ClangSA) and \
            source_analyzer.is_ctu_available() and \
            source_analyzer.is_ctu_enabled()

        zip_suffix = '_CTU' if ctu_active else ''

        failure_type = "_unknown"
        if rh.analyzer_returncode == 1:
            failure_type = "_compile_error"
        elif rh.analyzer_returncode == 254:
            failure_type = "_crash"
        elif rh.analyzer_returncode == 0:
            failure_type = ""

        zip_file = result_base + zip_suffix + failure_type + '.zip'
        failed_zip_file = os.path.join(failed_dir, zip_file)
        reproducer_zip_file = os.path.join(reproducer_dir, zip_file)

        return_codes = rh.analyzer_returncode

        source_file_name = os.path.basename(action.source)

        # Remove the previously generated .zip files.
        if os.path.exists(failed_zip_file):
            os.remove(failed_zip_file)
        if os.path.exists(reproducer_zip_file):
            os.remove(reproducer_zip_file)

        def handle_analysis_result(success, zip_file=zip_file):
            """
            Post-analysis actions. On success, stores reports; on failure,
            collects debug files. Reproducer zips go to reproducer_dir;
            failure zips go to failed_dir. --generate-reproducer forces
            reproducer_dir regardless of outcome.
            """
            if success:
                handle_success(rh, result_file, result_base,
                               filter_handlers, rs_handler,
                               capture_analysis_output, success_dir)
            else:
                handle_failure(
                    source_analyzer, rh, result_base, skip_handlers, rs_handler
                )

            if success and not generate_reproducer:
                return

            output_dir_for_zips = reproducer_dir if generate_reproducer \
                else failed_dir

            handle_reproducer(source_analyzer, rh,
                              os.path.join(output_dir_for_zips, zip_file),
                              actions_map)

        if rh.analyzer_returncode == 0:
            handle_analysis_result(success=True)
            LOG.info("[%d/%d] %s analyzed %s successfully%s.",
                     PROGRESS_CHECKED_NUM.value, PROGRESS_ACTIONS.value,
                     action.analyzer_type, source_file_name,
                     " (fetched from the analysis cache)" if cache_hit
                     else "")

            if result_file_exists:
                LOG.debug("Previous analysis results in '%s' has been "
                          "overwritten.", rh.analyzer_result_file)
        else:
            LOG.error("Analyzing %s with %s %s failed!",
                      source_file_name,
                      action.analyzer_type,
                      "CTU" if ctu_active else "")

            if not quiet_output_on_stdout:
                LOG.error("\n%s", rh.analyzer_stdout)
                LOG.error("\n%s", rh.analyzer_stderr)

            handle_analysis_result(success=False)

            if ctu_active and ctu_reanalyze_on_failure:
                LOG.error("Try to reanalyze without CTU")
                # Try to reanalyze with CTU disabled.
                source_analyzer, rh = \
                    prepare_check(action, analyzer_config,
                                  output_dir,
                                  skip_handlers, statistics_data,
                                  True)
                reanalyzed = os.path.exists(rh.analyzer_result_file)

                # Construct the analyzer cmd.
                analyzer_cmd = source_analyzer.construct_analyzer_cmd(rh)

                # Fills up the result handler with
                # the analyzer information.
                source_analyzer.analyze(analyzer_cmd, rh)

                return_codes = rh.analyzer_returncode
                if rh.analyzer_returncode == 0:
                    handle_analysis_result(success=True)

                    LOG.info("[%d/%d] %s analyzed %s without"
                             " CTU successfully.",
                             PROGRESS_CHECKED_NUM.value,
                             PROGRESS_ACTIONS.value,
                             action.analyzer_type,
                             source_file_name)

                    if result_file_exists:
                        LOG.debug("Previous analysis results in '%s' has "
                                  "been overwritten.",
                                  rh.analyzer_result_file)

                else:
                    LOG.error("Analyzing '%s' with %s without CTU failed.",
                              source_file_name, action.analyzer_type)

                    handle_analysis_result(success=False,
                                           zip_file=result_base + '.zip')

        collect_ctu_involved_files(rh, source_analyzer,
                                   output_dirs['ctu_connections'])

        if not quiet_output_on_stdout:
            if rh.analyzer_returncode:
                LOG.error('\n%s', rh.analyzer_stdout)
                LOG.error('\n%s', rh.analyzer_stderr)
            else:
                LOG.debug_analyzer('\n%s', rh.analyzer_stdout)
                LOG.debug_analyzer('\n%s', rh.analyzer_stderr)

        PROGRESS_CHECKED_NUM.value += 1

        return return_codes, False, reanalyzed, action.analyzer_type, \
            result_file, action.source, cache_hit

    except Exception as e:
        LOG.debug(str(e))
        traceback.print_exc(file=sys.stdout)
        return 1, False, reanalyzed, action.analyzer_type, None, \
            action.source, False


def skip_cpp(compile_actions, skip_handlers):
    """If there is no skiplist handler there was no skip list file in
       the command line.
       C++ file skipping is handled here.
    """

    if not skip_handlers:
        return compile_actions, []

    analyze = []
    skip = []
    for compile_action in compile_actions:

        if skip_handlers and skip_handlers.should_skip(compile_action.source):
            skip.append(compile_action)
        else:
            analyze.append(compile_action)

    return analyze, skip


def start_workers(actions_map, actions, analyzer_config_map,
                  jobs, output_path, skip_handlers, filter_handlers,
                  rs_handler: ReviewStatusHandler, metadata_tool,
                  quiet_analyze, capture_analysis_output, generate_reproducer,
                  timeout, ctu_reanalyze_on_failure, statistics_data, manager,
                  compile_cmd_count, cache_settings=None):
    """
    Start the workers in the process pool.
    For every build action there is worker which makes the analysis.
    """
    # Handle SIGINT to stop this script running.
    def signal_handler(signum, _):
        try:
            pool.terminate()
            pool.join()
            manager.shutdown()
        except Exception as e:
            LOG.error("Failed to clean up after the pool!:\n")
            LOG.error(e)
            raise
        finally:
            sys.exit(128 + signum)

    actions, skipped_actions = skip_cpp(actions, skip_handlers)
    # Start checking parallel.
    checked_var = multiprocess.Value('i', 1)
    actions_num = multiprocess.Value('i', len(actions))
    pool = multiprocess.Pool(jobs,
                             initializer=init_worker,
                             initargs=(checked_var, actions_num,
                                       cache_settings))
    signal.signal(signal.SIGINT, signal_handler)

    # If the analysis has failed, we help debugging.
    failed_dir = os.path.join(output_path, "failed")
    if not os.path.exists(failed_dir):
        os.makedirs(failed_dir)

    # Analysis was successful processing results.
    success_dir = os.path.join(output_path, "success")
    if not os.path.exists(success_dir):
        os.makedirs(success_dir)

    # Similar to failed dir, but generated both in case of success and failure.
    reproducer_dir = os.path.join(output_path, "reproducer")
    if not os.path.exists(reproducer_dir) and generate_reproducer:
        os.makedirs(reproducer_dir)

    # Cppcheck raw output directory.
    cppcheck_dir = os.path.join(output_path, "cppcheck")
    if not os.path.exists(cppcheck_dir):
        os.makedirs(cppcheck_dir)

    # Collect what other TUs were involved during CTU analysis.
    ctu_connections_dir = os.path.join(output_path, "ctu_connections")
    if not os.path.exists(ctu_connections_dir):
        os.makedirs(ctu_connections_dir)

    output_dirs = {'success': success_dir,
                   'failed': failed_dir,
                   'reproducer': reproducer_dir,
                   'ctu_connections': ctu_connections_dir}

    @lru_cache
    def __analyzer_config_map_get(analyzer_type):
        """
        analyzer_config_map is not a Dict, but multiprocess.managers.DictProxy,
        so caching is necessary.
        """
        return analyzer_config_map.get(analyzer_type)

    analyzed_actions = [(actions_map,
                         build_action,
                         __analyzer_config_map_get(build_action.analyzer_type),
                         output_path,
                         skip_handlers,
                         filter_handlers,
                         rs_handler,
                         quiet_analyze,
                         capture_analysis_output,
                         generate_reproducer,
                         timeout,
                         ctu_reanalyze_on_failure,
                         output_dirs,
                         statistics_data)
                        for build_action in actions]

    if analyzed_actions:
        try:

            # Workaround, equivalent of map.
            # The main script does not get signal
            # while map or map_async function is running.
            # It is a python bug, this does not happen if a timeout is
            # specified, then receive the interrupt immediately.

            # FIXME: Ensure all shared data structures are wrapped in manager
            #        proxy objects before passing them to other processes via
            #        map_async.
            #        Note that even deep-copying is known to be insufficient.
            timeout = 3155760 if sys.platform == 'win32' else 31557600
            pool.map_async(check,
                           analyzed_actions,
                           1,
                           callback=lambda results: worker_result_handler(
                               results, metadata_tool, output_path,
                               cache_settings is not None)
                           ).get(timeout)

            pool.close()
        except Exception:
            pool.terminate()
            raise
        finally:
            pool.join()
    else:
        pool.close()
        pool.join()
        LOG.info("----==== Summary ====----")

    for skp in skipped_actions:
        LOG.debug("%s is skipped", skp.source)

    LOG.info("Total analyzed compilation commands: %d",
             compile_cmd_count.analyze)
    # Some compile commands are skipped during log processing, if nothing
    # is skipped there for pre-analysis step, files will be skipped only
    # during analysis.
    if skipped_actions or compile_cmd_count.skipped:
        LOG.info("Skipped compilation commands: %d",
                 compile_cmd_count.skipped + len(skipped_actions))

    LOG.info("----=================----")
    if not os.listdir(success_dir):
        shutil.rmtree(success_dir)

    if not os.listdir(failed_dir):
        shutil.rmtree(failed_dir)
