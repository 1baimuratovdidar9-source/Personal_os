from alembic import op
import sqlalchemy as sa
revision='0004'
down_revision='0003'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('study_tracks',sa.Column('id',sa.String(36),primary_key=True),sa.Column('title',sa.String(200),nullable=False),sa.Column('kind',sa.String(20),nullable=False),sa.Column('description',sa.Text(),nullable=False),sa.Column('target_score',sa.Float()),sa.Column('created_at',sa.String(),nullable=False))
    op.create_table('study_results',sa.Column('id',sa.String(36),primary_key=True),sa.Column('track_id',sa.String(36),sa.ForeignKey('study_tracks.id',ondelete='CASCADE'),nullable=False),sa.Column('section',sa.String(80),nullable=False),sa.Column('score',sa.Float(),nullable=False),sa.Column('max_score',sa.Float()),sa.Column('taken_on',sa.String(10),nullable=False),sa.Column('notes',sa.Text(),nullable=False),sa.Column('created_at',sa.String(),nullable=False))
    op.create_index('ix_study_results_track_id','study_results',['track_id'])
    op.create_table('knowledge_folders',sa.Column('id',sa.String(36),primary_key=True),sa.Column('title',sa.String(200),nullable=False),sa.Column('parent_id',sa.String(36),sa.ForeignKey('knowledge_folders.id',ondelete='RESTRICT')),sa.Column('created_at',sa.String(),nullable=False))
    op.create_table('knowledge_pages',sa.Column('id',sa.String(36),primary_key=True),sa.Column('title',sa.String(200),nullable=False),sa.Column('body',sa.Text(),nullable=False),sa.Column('tags_json',sa.Text(),nullable=False),sa.Column('folder_id',sa.String(36),sa.ForeignKey('knowledge_folders.id',ondelete='SET NULL')),sa.Column('created_at',sa.String(),nullable=False),sa.Column('updated_at',sa.String(),nullable=False))

def downgrade():
    op.drop_table('knowledge_pages');op.drop_table('knowledge_folders');op.drop_index('ix_study_results_track_id',table_name='study_results');op.drop_table('study_results');op.drop_table('study_tracks')
