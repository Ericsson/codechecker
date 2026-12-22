# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------
"""
Convert stored dates between the server's local time and UTC.

Older servers stored naive datetimes in their local timezone. These helpers
are used by the database migrations that convert them to UTC, so their
behaviour must not change once a migration that uses them is released.

The source timezone is the timezone of the migrating process (TZ), or the
IANA timezone in the CC_DB_SOURCE_TIMEZONE environment variable if it is
set. The UTC offset is applied per row date, so values on both sides of a DST
change are converted correctly. Local times that happen twice when the clocks
go back are assumed to be the first (summer time) occurrence.

Every table is converted by a single UPDATE statement. A CASE expression
picks the fixed offset of each DST period based on the original value, so no
value is shifted twice and no rows are processed in Python.
"""
from datetime import datetime, timedelta, timezone
import logging
import os
from typing import Callable, Iterable
from zoneinfo import ZoneInfo

import sqlalchemy as sa


SOURCE_TIMEZONE_VAR = 'CC_DB_SOURCE_TIMEZONE'

_DAY = timedelta(days=1)
_SECOND = timedelta(seconds=1)

# Offsets in seconds, and periods as (start, offset) pairs, where start is
# the first moment of the period, or None for the first period.
OffsetFunc = Callable[[datetime], int]
Periods = list[tuple[datetime | None, int]]


def _source_zone() -> ZoneInfo | None:
    """ The timezone set in CC_DB_SOURCE_TIMEZONE, or None for local. """
    name = os.environ.get(SOURCE_TIMEZONE_VAR)
    return ZoneInfo(name) if name else None


def _source_zone_name() -> str:
    zone = _source_zone()
    if zone:
        return str(zone)
    return f"the local timezone of the migration (TZ={os.environ.get('TZ')})"


def _local_offset_func() -> OffsetFunc:
    """ Offset of a naive local time in the source timezone. """
    zone = _source_zone()
    if zone:
        return lambda dt: int(
            dt.replace(tzinfo=zone).utcoffset().total_seconds())
    return lambda dt: int(dt.astimezone().utcoffset().total_seconds())


def _utc_offset_func() -> OffsetFunc:
    """ Offset of the source timezone at a naive UTC time. """
    zone = _source_zone()
    return lambda dt: int(dt.replace(tzinfo=timezone.utc)
                          .astimezone(zone).utcoffset().total_seconds())


def _periods(low: datetime, high: datetime, offset_at: OffsetFunc) -> Periods:
    """
    Split [low, high] into periods with a fixed offset. The start of each
    period is found to the second.
    """
    current = low.replace(microsecond=0)
    offset = offset_at(current)
    periods: Periods = [(None, offset)]

    while current < high:
        following = current + _DAY
        if offset_at(following) == offset:
            current = following
            continue

        # The offset changes in (current, following]. Find the first second
        # with a different offset.
        before, after = current, following
        while after - before > _SECOND:
            middle = before + timedelta(
                seconds=(after - before) // _SECOND // 2)
            if offset_at(middle) == offset:
                before = middle
            else:
                after = middle

        offset = offset_at(after)
        periods.append((after, offset))
        current = after

    return periods


def _shift(dialect: str, column, seconds: int):
    """ Expression that adds 'seconds' to a datetime column. """
    if dialect == 'sqlite':
        # SQLite stores datetimes as text. Its date functions round the
        # fraction of the second to milliseconds, so only the whole seconds
        # are shifted, and the fraction, which a shift of whole seconds does
        # not change, is appended unchanged.
        return sa.func.strftime('%Y-%m-%d %H:%M:%S',
                                sa.func.substr(column, 1, 19),
                                f'{seconds:+d} seconds') \
            .op('||')(sa.func.substr(column, 20))
    return column + sa.literal_column(f"INTERVAL '{int(seconds)} seconds'")


def _before(dialect: str, column, boundary: datetime):
    """ Expression that is true if the column is earlier than boundary. """
    if dialect == 'sqlite':
        # Compare the whole seconds as text, so values stored with and
        # without a fraction compare the same way. Boundaries are whole
        # seconds.
        return sa.func.substr(column, 1, 19) < \
            boundary.strftime('%Y-%m-%d %H:%M:%S')
    return column < sa.literal(boundary, sa.DateTime())


def _converted(dialect: str, column, periods: Periods, sign: int):
    if len(periods) == 1:
        return _shift(dialect, column, sign * periods[0][1])

    whens = [(_before(dialect, column, start),
              _shift(dialect, column, sign * offset))
             for (_, offset), (start, _) in zip(periods, periods[1:])]
    return sa.case(*whens,
                   else_=_shift(dialect, column, sign * periods[-1][1]))


def _convert(connection, table_name: str, column_names: Iterable[str],
             offset_at: OffsetFunc, sign: int,
             log: logging.Logger | None):
    column_names = list(column_names)
    columns = {name: sa.column(name, sa.DateTime()) for name in column_names}
    table = sa.table(table_name, *columns.values())
    dialect = connection.dialect.name

    bounds = connection.execute(sa.select(
        *[f(columns[name]) for name in column_names
          for f in (sa.func.min, sa.func.max)])).one()

    values = {}
    for i, name in enumerate(column_names):
        low, high = bounds[2 * i], bounds[2 * i + 1]
        if low is None:
            continue
        periods = _periods(low, high, offset_at)
        if all(offset == 0 for _, offset in periods):
            continue
        if log:
            log.info("Converting %s.%s in %d period(s) with UTC offsets %s.",
                     table_name, name, len(periods),
                     sorted({offset for _, offset in periods}))
        values[name] = _converted(dialect, columns[name], periods, sign)

    if values:
        connection.execute(sa.update(table).values(values))


def convert_columns_to_utc(connection, table_name: str,
                           column_names: Iterable[str],
                           log: logging.Logger | None = None):
    """
    Convert the naive local datetimes in the given columns of a table to
    naive UTC datetimes.
    """
    if log:
        log.info("Converting dates in '%s' from %s to UTC.",
                 table_name, _source_zone_name())
    _convert(connection, table_name, column_names, _local_offset_func(), -1,
             log)


def convert_columns_from_utc(connection, table_name: str,
                             column_names: Iterable[str],
                             log: logging.Logger | None = None):
    """
    Convert the naive UTC datetimes in the given columns of a table to naive
    local datetimes. This is the inverse of convert_columns_to_utc().
    """
    if log:
        log.info("Converting dates in '%s' from UTC to %s.",
                 table_name, _source_zone_name())
    _convert(connection, table_name, column_names, _utc_offset_func(), 1,
             log)
