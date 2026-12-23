"""
New table for product requests

Revision ID: a1b2c3d4e5f6
Revises:     635389f535cd
Create Date: 2026-12-23 13:20:00.000000
"""

from alembic import op
import sqlalchemy as sa


# Revision identifiers, used by Alembic.
revision = 'a1b2c3d4e5f6'
down_revision = '635389f535cd'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'requests',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_name', sa.String(), nullable=False),
        sa.Column('contact_email', sa.String(), nullable=False),
        sa.Column('endpoint', sa.String(), nullable=False),
        sa.Column(
            'request_type',
            sa.Enum(
                'NEW_PRODUCT',
                'PRODUCT_REMOVAL',
                name='product_request_type'
            ),
            nullable=False,
        ),
        sa.Column(
            'status',
            sa.Enum(
                'NEW',
                'APPROVED',
                'REJECTED',
                name='product_request_status'
            ),
            server_default='NEW',
            nullable=False,
        ),
        sa.Column('approver', sa.String(), nullable=True),
        sa.Column('request_date', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_requests')),
    )


def downgrade():
    op.drop_table('requests')
    sa.Enum(name='product_request_status').drop(op.get_bind(), checkfirst=True)
    sa.Enum(name='product_request_type').drop(op.get_bind(), checkfirst=True)
