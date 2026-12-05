"""
Convert dates to UTC

Revision ID: 7e755697ecf0
Revises:     635389f535cd
Create Date: 2026-11-29 03:32:44.797257
"""

from logging import getLogger

from alembic import op

from codechecker_server.database.utc_migration import \
    convert_columns_from_utc, convert_columns_to_utc


# Revision identifiers, used by Alembic.
revision = '7e755697ecf0'
down_revision = '635389f535cd'
branch_labels = None
depends_on = None


# The columns that older servers stored in their local timezone. The dates of
# background_tasks were already stored in UTC.
COLUMNS = {
    'products': ['latest_storage_date'],
    'auth_sessions': ['last_access'],
    'personal_access_tokens': ['creation_date', 'last_access', 'expiration'],
    'oauth_sessions': ['expires_at'],
    'oauth_tokens': ['expires_at'],
}


def upgrade():
    LOG = getLogger("migration/config")
    conn = op.get_bind()
    for table, columns in COLUMNS.items():
        convert_columns_to_utc(conn, table, columns, LOG)


def downgrade():
    LOG = getLogger("migration/config")
    conn = op.get_bind()
    for table, columns in COLUMNS.items():
        convert_columns_from_utc(conn, table, columns, LOG)
