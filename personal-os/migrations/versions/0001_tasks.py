from alembic import op
import sqlalchemy as sa
revision = '0001'
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('tasks', sa.Column('id',sa.String(36),primary_key=True),sa.Column('title',sa.String(200),nullable=False),sa.Column('description',sa.Text(),nullable=False),sa.Column('status',sa.String(20),nullable=False),sa.Column('priority',sa.Integer(),nullable=False),sa.Column('due_date',sa.Date()),sa.Column('created_at',sa.String(),nullable=False),sa.Column('updated_at',sa.String(),nullable=False),sa.Column('completed_at',sa.String()),sa.Column('archived_at',sa.String()))
    op.create_index('ix_tasks_status','tasks',['status'])
    op.create_index('ix_tasks_due_date','tasks',['due_date'])
def downgrade():
    op.drop_table('tasks')
