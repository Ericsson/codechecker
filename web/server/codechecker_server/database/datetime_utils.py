# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------
"""
Helpers for the dates stored in the databases.

Dates are stored as naive datetimes in UTC, so they do not depend on the
timezone of the server that wrote them.
"""
import calendar
from datetime import datetime, timezone


def utc_now() -> datetime:
    """ Return the current time as a naive UTC datetime. """
    return datetime.now(timezone.utc).replace(tzinfo=None)


def utc_from_timestamp(timestamp: int | float | None) -> datetime | None:
    """ Convert a POSIX timestamp to a naive UTC datetime. """
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, timezone.utc) \
        .replace(tzinfo=None)


def utc_to_timestamp(date: datetime | None) -> int | None:
    """ Convert a naive UTC datetime to a POSIX timestamp. """
    if date is None:
        return None
    return calendar.timegm(date.utctimetuple())
