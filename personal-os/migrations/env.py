import sqlite3
from alembic import context
from sqlalchemy import create_engine
from app.core.db import Base, database_path
from app.modules.tasks import models
from app.modules.goals import models as goal_models
from app.modules.notes import models as note_models
from app.modules.settings import models as setting_models
from app.modules.calendar import models as calendar_models
from app.modules.time_tracker import models as time_models
from app.modules.education import models as education_models
from app.modules.knowledge import models as knowledge_models
from app.modules.flashcards import models as flashcard_models
cfg = context.config
path = cfg.attributes.get('db_path', database_path())
engine = create_engine('sqlite://', creator=lambda: sqlite3.connect(path))
with engine.connect() as conn:
    context.configure(connection=conn, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()

from app.modules.flashcards import models as flashcard_models

from app.modules.projects import models as projects_models
from app.modules.habits import models as habits_models
from app.modules.finance import models as finance_models
from app.modules.automation import models as automation_models

from app.modules.vault import models as vault_models
