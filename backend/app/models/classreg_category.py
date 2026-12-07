from __future__ import annotations

from sqlalchemy import Boolean, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class ClassregCategory(Base, TimestampMixin):
    __tablename__ = "classreg_category"

    id: Mapped[int] = mapped_column(primary_key=True)
    webuntis_id: Mapped[int | None] = mapped_column(Integer, nullable=True, unique=True)
    name: Mapped[str] = mapped_column(String(50), unique=True)
    long_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    group_name: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # Steuert, ob Eintraege dieser Kategorie in Zaehler/Durchschnitte/Sortierung/Eskalation
    # einfliessen (siehe klassenbuch_kategorie_service.klassenbuch_zaehlt_bedingung). Anzeige und
    # Export zeigen weiterhin alle Eintraege.
    zaehlt: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    # Markiert die von AbsenzDash angelegte Sammelkategorie "(ohne Kategorie)" (webuntis_id NULL),
    # die der Kategorien-Sync nie anfasst.
    ist_systemkategorie: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
