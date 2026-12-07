"""classreg_category: zaehlt, ist_systemkategorie, Sammelkategorie "(ohne Kategorie)"

Klassenbuch-Eintraege ohne categoryId werden nicht mehr verworfen, sondern der Systemkategorie
"(ohne Kategorie)" zugeordnet; pro Kategorie steuert zaehlt, ob deren Eintraege in Zaehler
einfliessen (docs/superpowers/plans/2026-12-03-klassenbuch-kategorien-zaehlen.md).

Revision ID: 8ac96a584652
Revises: b7c2e5f10a94
Create Date: 2026-12-07 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = '8ac96a584652'
down_revision = 'b7c2e5f10a94'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'classreg_category',
        sa.Column('zaehlt', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    )
    op.add_column(
        'classreg_category',
        sa.Column('ist_systemkategorie', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    )
    # Idempotent: nur anlegen, wenn noch keine Systemkategorie existiert.
    op.execute(
        """
        INSERT INTO classreg_category (webuntis_id, name, long_name, group_name, zaehlt, ist_systemkategorie)
        SELECT NULL, '(ohne Kategorie)', 'Klassenbuch-Eintrag ohne Kategorie in WebUntis', NULL, true, true
        WHERE NOT EXISTS (SELECT 1 FROM classreg_category WHERE ist_systemkategorie)
        """
    )


def downgrade() -> None:
    # Eintraege der Systemkategorie loeschen (FK, kategorie_id NOT NULL) - sie sind aus WebUntis
    # wiederherstellbar; der alte Sync verwirft solche Eintraege ohnehin.
    op.execute(
        """
        DELETE FROM klassenbuch_eintrag
        WHERE kategorie_id IN (SELECT id FROM classreg_category WHERE ist_systemkategorie)
        """
    )
    op.execute("DELETE FROM classreg_category WHERE ist_systemkategorie")
    op.drop_column('classreg_category', 'ist_systemkategorie')
    op.drop_column('classreg_category', 'zaehlt')
