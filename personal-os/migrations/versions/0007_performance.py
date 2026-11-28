"""Indexes for common dashboard/report queries. No existing rows are modified."""
from alembic import op
revision='0007'
down_revision='0006'
branch_labels=None
depends_on=None

INDEXES=[
    ('ix_tasks_status_due','tasks',['status','due_date']),
    ('ix_sessions_status_started','time_sessions',['status','started_at']),
    ('ix_study_result_track_section_date','study_results',['track_id','section','taken_on']),
    ('ix_project_items_project_stage','project_work_items',['project_id','stage']),
]
def upgrade():
    for name,table,cols in INDEXES:
        op.create_index(name,table,cols)
def downgrade():
    for name,table,_ in reversed(INDEXES):
        op.drop_index(name,table_name=table)
