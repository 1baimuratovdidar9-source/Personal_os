"""Encrypted note store. Does not modify existing user tables or rows."""
from alembic import op
import sqlalchemy as sa

revision='0008'
down_revision='0007'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('vault_notes',
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('title',sa.String(200),nullable=False),
        sa.Column('salt',sa.LargeBinary(),nullable=False),
        sa.Column('nonce',sa.LargeBinary(),nullable=False),
        sa.Column('ciphertext',sa.LargeBinary(),nullable=False),
        sa.Column('created_at',sa.String(),nullable=True),
        sa.Column('updated_at',sa.String(),nullable=True),
    )

def downgrade():
    op.drop_table('vault_notes')
