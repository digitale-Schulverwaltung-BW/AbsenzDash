"""add bereich abteilung_id and ausgeblendet columns

Bundle D: bereich wird verbindlich 1:1 aus abteilung abgeleitet (statt frei manuell
gepflegt), siehe docs/superpowers/specs/2026-08-05-bundle-d-bereiche-entschlacken-design.md.
Bestehende bereich/bereich_klasse/nutzer_bereich-Zeilen werden verworfen, der naechste
WebUntis-Sync-Lauf baut den Stand aus den aktuellen Abteilungen neu auf.

Revision ID: b8e759ca46a8
Revises: bc7ae769066b
Create Date: 2026-08-05 11:11:53.305840

"""
from alembic import op
import sqlalchemy as sa


revision = 'b8e759ca46a8'
down_revision = 'bc7ae769066b'
branch_labels = None
depends_on = None

# Manueller Vorbereitungsschritt (siehe app/core/migrations.py): wird weder beim Backend-Start
# noch per `alembic upgrade` ohne `-x bestaetigt=b8e759ca46a8` angewendet.
REQUIRES_MANUAL_STEP = """\
Diese Migration loescht ALLE Bereiche (DELETE FROM bereich) und per Cascade auch die
Zuordnungen Bereich-Klasse (bereich_klasse) und Bereichsleiter-Bereich (nutzer_bereich).
Die Bereiche baut der naechste WebUntis-Sync aus den Abteilungen neu auf -- die
Bereichsleiter-Zuordnungen gehen aber verloren und muessen von Hand neu eingetragen werden.

1. VOR der Migration die aktuellen Bereichsleiter-Zuordnungen notieren, z.B.:
   docker exec absenzdash-db psql -U absenzdash -d absenzdash -c "SELECT b.name AS bereich, n.name AS nutzer, n.email FROM nutzer_bereich nb JOIN nutzer n ON n.id = nb.nutzer_id JOIN bereich b ON b.id = nb.bereich_id ORDER BY b.name, n.name;"
2. Migration anwenden (Befehl siehe unten) und den naechsten WebUntis-Sync abwarten
   (oder manuell anstossen), damit die Bereiche neu angelegt sind.
3. Die Bereichsleiter in WordPress unter "Einstellungen -> AbsenzDash-Bereiche" den neuen
   Bereichen wieder zuordnen.
"""


def upgrade() -> None:
    op.execute("DELETE FROM bereich")
    op.add_column("bereich", sa.Column("abteilung_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_bereich_abteilung_id",
        "bereich",
        "abteilung",
        ["abteilung_id"],
        ["id"],
    )
    op.create_unique_constraint("uq_bereich_abteilung_id", "bereich", ["abteilung_id"])
    op.add_column(
        "bereich",
        sa.Column("ausgeblendet", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.alter_column("bereich", "ausgeblendet", server_default=None)


def downgrade() -> None:
    op.drop_constraint("uq_bereich_abteilung_id", "bereich", type_="unique")
    op.drop_constraint("fk_bereich_abteilung_id", "bereich", type_="foreignkey")
    op.drop_column("bereich", "abteilung_id")
    op.drop_column("bereich", "ausgeblendet")
