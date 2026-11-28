from alembic import op
import sqlalchemy as sa
revision='0003'
down_revision='0002'
branch_labels=None
depends_on=None

def upgrade():
    with op.batch_alter_table('tasks') as b:
        b.add_column(sa.Column('estimated_minutes',sa.Integer(),nullable=False,server_default='30'))
        b.add_column(sa.Column('manual_priority',sa.Boolean(),nullable=False,server_default=sa.false()))
        b.add_column(sa.Column('weakness_score',sa.Integer(),nullable=True))
        b.add_column(sa.Column('dependency_score',sa.Integer(),nullable=True))
    op.create_table('calendar_events',
        sa.Column('id',sa.String(36),primary_key=True),sa.Column('title',sa.String(200),nullable=False),
        sa.Column('description',sa.Text(),nullable=False),sa.Column('start_at',sa.String(32),nullable=False),
        sa.Column('end_at',sa.String(32),nullable=False),sa.Column('created_at',sa.String(),nullable=False))
    op.create_index('ix_calendar_start','calendar_events',['start_at'])
    op.create_table('plan_blocks',
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('task_id',sa.String(36),sa.ForeignKey('tasks.id',ondelete='CASCADE'),nullable=False),
        sa.Column('start_at',sa.String(32),nullable=False),sa.Column('end_at',sa.String(32),nullable=False),
        sa.Column('created_at',sa.String(),nullable=False))
    op.create_index('ix_plan_blocks_start','plan_blocks',['start_at'])
    op.create_table('time_sessions',
        sa.Column('id',sa.String(36),primary_key=True),
        sa.Column('task_id',sa.String(36),sa.ForeignKey('tasks.id',ondelete='SET NULL')),
        sa.Column('category',sa.String(24),nullable=False),
        sa.Column('source',sa.String(12),nullable=False),
        sa.Column('status',sa.String(12),nullable=False),
        sa.Column('started_at',sa.String(32),nullable=False),
        sa.Column('ended_at',sa.String(32)),
        sa.Column('paused_at',sa.String(32)),
        sa.Column('paused_seconds',sa.Integer(),nullable=False,server_default='0'),
        sa.Column('duration_seconds',sa.Integer()),
        sa.Column('created_at',sa.String(),nullable=False))
    op.create_index('ix_time_sessions_started','time_sessions',['started_at'])
    op.create_table('activity_intervals',
        sa.Column('id',sa.String(36),primary_key=True),sa.Column('app_name',sa.String(120),nullable=False),
        sa.Column('started_at',sa.String(32),nullable=False),sa.Column('ended_at',sa.String(32),nullable=False),
        sa.Column('duration_seconds',sa.Integer(),nullable=False))
    op.create_index('ix_activity_started','activity_intervals',['started_at'])

def downgrade():
    for table, idx in [('activity_intervals','ix_activity_started'),('time_sessions','ix_time_sessions_started'),('plan_blocks','ix_plan_blocks_start'),('calendar_events','ix_calendar_start')]:
        op.drop_index(idx,table_name=table)
        op.drop_table(table)
    with op.batch_alter_table('tasks') as b:
        for name in ('dependency_score','weakness_score','manual_priority','estimated_minutes'):b.drop_column(name)
