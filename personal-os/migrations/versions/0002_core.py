from alembic import op
import sqlalchemy as sa
revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('goals', sa.Column('id',sa.String(36),primary_key=True),sa.Column('title',sa.String(200),nullable=False),sa.Column('description',sa.Text(),nullable=False),sa.Column('status',sa.String(20),nullable=False),sa.Column('target_date',sa.Date()),sa.Column('progress_mode',sa.String(20),nullable=False),sa.Column('current_value',sa.Float(),nullable=False),sa.Column('target_value',sa.Float(),nullable=False),sa.Column('unit',sa.String(40),nullable=False),sa.Column('created_at',sa.String(),nullable=False),sa.Column('updated_at',sa.String(),nullable=False),sa.Column('archived_at',sa.String()))
    op.create_table('notes',sa.Column('id',sa.String(36),primary_key=True),sa.Column('title',sa.String(200),nullable=False),sa.Column('body',sa.Text(),nullable=False),sa.Column('created_at',sa.String(),nullable=False),sa.Column('updated_at',sa.String(),nullable=False))
    op.create_table('settings',sa.Column('key',sa.String(40),primary_key=True),sa.Column('value',sa.JSON(),nullable=False))
    with op.batch_alter_table('tasks') as batch:
        batch.add_column(sa.Column('goal_id',sa.String(36),nullable=True))
        batch.create_foreign_key('fk_tasks_goal','goals',['goal_id'],['id'],ondelete='SET NULL')
        batch.create_index('ix_tasks_goal_id',['goal_id'])

def downgrade():
    with op.batch_alter_table('tasks') as batch:
        batch.drop_index('ix_tasks_goal_id')
        batch.drop_constraint('fk_tasks_goal',type_='foreignkey')
        batch.drop_column('goal_id')
    for table in ('settings','notes','goals'): op.drop_table(table)
