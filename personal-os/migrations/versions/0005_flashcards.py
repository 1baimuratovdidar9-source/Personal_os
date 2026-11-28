from alembic import op
import sqlalchemy as sa
revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('flashcard_decks',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('track_id', sa.String(36), sa.ForeignKey('study_tracks.id', ondelete='SET NULL')),
        sa.Column('created_at', sa.String(), nullable=False))
    op.create_index('ix_flashcard_decks_track_id', 'flashcard_decks', ['track_id'])
    op.create_table('flashcards',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('deck_id', sa.String(36), sa.ForeignKey('flashcard_decks.id', ondelete='CASCADE'), nullable=False),
        sa.Column('front', sa.Text(), nullable=False), sa.Column('back', sa.Text(), nullable=False),
        sa.Column('note', sa.Text(), nullable=False), sa.Column('due_on', sa.String(10), nullable=False),
        sa.Column('interval_days', sa.Integer(), nullable=False), sa.Column('ease', sa.Float(), nullable=False),
        sa.Column('repetitions', sa.Integer(), nullable=False), sa.Column('lapses', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.String(), nullable=False), sa.Column('updated_at', sa.String(), nullable=False))
    op.create_index('ix_flashcards_deck_id', 'flashcards', ['deck_id'])
    op.create_index('ix_flashcards_due_on', 'flashcards', ['due_on'])
    op.create_table('flashcard_reviews',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('card_id', sa.String(36), sa.ForeignKey('flashcards.id', ondelete='CASCADE'), nullable=False),
        sa.Column('rating', sa.String(10), nullable=False), sa.Column('reviewed_on', sa.String(), nullable=False),
        sa.Column('local_day', sa.String(10), nullable=False),
        sa.Column('old_interval_days', sa.Integer(), nullable=False), sa.Column('new_interval_days', sa.Integer(), nullable=False))
    op.create_index('ix_flashcard_reviews_card_id', 'flashcard_reviews', ['card_id'])
    op.create_index('ix_flashcard_reviews_local_day', 'flashcard_reviews', ['local_day'])

def downgrade():
    op.drop_index('ix_flashcard_reviews_local_day', table_name='flashcard_reviews')
    op.drop_index('ix_flashcard_reviews_card_id', table_name='flashcard_reviews')
    op.drop_table('flashcard_reviews')
    op.drop_index('ix_flashcards_due_on', table_name='flashcards')
    op.drop_index('ix_flashcards_deck_id', table_name='flashcards')
    op.drop_table('flashcards')
    op.drop_index('ix_flashcard_decks_track_id', table_name='flashcard_decks')
    op.drop_table('flashcard_decks')
