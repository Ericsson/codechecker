"""
Convert dates to UTC

Revision ID: c74301cddb82
Revises:     57f54912b62f
Create Date: 2026-11-29 03:32:44.797257
"""

from logging import getLogger

from alembic import op

from codechecker_server.database.utc_migration import \
    convert_columns_from_utc, convert_columns_to_utc


# Revision identifiers, used by Alembic.
revision = 'c74301cddb82'
down_revision = '57f54912b62f'
branch_labels = None
depends_on = None


# The columns that older servers stored in their local timezone.
COLUMNS = {
    'runs': ['date'],
    'run_locks': ['locked_at'],
    'run_histories': ['time'],
    'reports': ['detected_at', 'fixed_at', 'review_status_date'],
    'comments': ['created_at'],
    'review_statuses': ['date'],
    'cleanup_plans': ['due_date', 'closed_at'],
}


def upgrade():
    LOG = getLogger("migration/report")
    conn = op.get_bind()
    for table, columns in COLUMNS.items():
        convert_columns_to_utc(conn, table, columns, LOG)


def downgrade():
    LOG = getLogger("migration/report")
    conn = op.get_bind()
    for table, columns in COLUMNS.items():
        convert_columns_from_utc(conn, table, columns, LOG)
