"""Local-first unified modules; all existing tables and records are preserved.

All new models are loaded at migration time; no old tables are rewritten.
"""
from alembic import op
from app.modules.projects.models import Project, WorkItem, Milestone
from app.modules.habits.models import Habit, HabitEntry
from app.modules.finance.models import Account, Transaction, Budget, Saving
from app.modules.automation.models import AutomationRule, AutomationRun, Notification
revision='0006'
down_revision='0005'
branch_labels=None
depends_on=None
TABLES=[Project.__table__,WorkItem.__table__,Milestone.__table__,Habit.__table__,HabitEntry.__table__,Account.__table__,Transaction.__table__,Budget.__table__,Saving.__table__,AutomationRule.__table__,AutomationRun.__table__,Notification.__table__]
def upgrade():
    bind=op.get_bind()
    for table in TABLES:table.create(bind=bind,checkfirst=False)
def downgrade():
    bind=op.get_bind()
    for table in reversed(TABLES):table.drop(bind=bind,checkfirst=False)
