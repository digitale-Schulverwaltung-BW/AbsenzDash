from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_schulleitung
from app.core.config import settings
from app.core.database import get_db
from app.integrations.webuntis_client import WebUntisClient, WebUntisError
from app.models.audit_log import AuditLog
from app.models.nutzer import Nutzer
from app.schemas.admin import (
    AbteilungOut,
    ThresholdCoverageOut,
    BereichIn,
    BereichOut,
    ExcuseStatusIn,
    ExcuseStatusOut,
    HistorieImportPreviewOut,
    HistorieImportResultOut,
    KlassenbuchKategorieIn,
    KlassenbuchKategorieOut,
    KlassendienstTypIn,
    KlassendienstTypOut,
    MeasureTypeIn,
    MeasureTypeOut,
    SyncNowOut,
    SyncSettingsIn,
    SyncSettingsOut,
    SyncStatusOut,
    TestEmailOut,
    ThresholdRuleIn,
    ThresholdRuleOut,
    WebUntisDienstOptionenOut,
    WebUntisTeacherOut,
)
from app.services import (
    bereich_service,
    excuse_status_service,
    klassenbuch_kategorie_service,
    klassendienst_typ_service,
    mailer,
    measure_type_service,
    schuljahr_historie_import_service,
    sync_lauf_service,
    sync_settings_service,
    threshold_rule_service,
    webuntis_teacher_service,
)
from app.services.sync_orchestrator import SyncAlreadyRunningError, starte_manuellen_sync

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_schulleitung)])


@router.get("/abteilungen")
async def get_abteilungen(db: Annotated[AsyncSession, Depends(get_db)]) -> list[AbteilungOut]:
    return await bereich_service.list_abteilungen(db)


@router.get("/bereiche")
async def get_bereiche(db: Annotated[AsyncSession, Depends(get_db)]) -> list[BereichOut]:
    return await bereich_service.list_bereiche(db)


@router.put("/bereiche")
async def put_bereiche(
    nutzer: Annotated[Nutzer, Depends(require_schulleitung)],
    db: Annotated[AsyncSession, Depends(get_db)],
    payload: list[BereichIn],
) -> list[BereichOut]:
    return await bereich_service.update_bereiche(db, payload, nutzer.id)


@router.get("/threshold-rules")
async def get_threshold_rules(db: Annotated[AsyncSession, Depends(get_db)]) -> list[ThresholdRuleOut]:
    return await threshold_rule_service.list_rules(db)


@router.get("/threshold-rules/coverage")
async def get_threshold_rules_coverage(db: Annotated[AsyncSession, Depends(get_db)]) -> list[ThresholdCoverageOut]:
    return await threshold_rule_service.coverage(db)


@router.put("/threshold-rules")
async def put_threshold_rules(
    nutzer: Annotated[Nutzer, Depends(require_schulleitung)],
    db: Annotated[AsyncSession, Depends(get_db)],
    payload: list[ThresholdRuleIn],
) -> list[ThresholdRuleOut]:
    return await threshold_rule_service.replace_rules(db, payload, nutzer.id)


@router.get("/measure-types")
async def get_measure_types(db: Annotated[AsyncSession, Depends(get_db)]) -> list[MeasureTypeOut]:
    return await measure_type_service.list_measure_types(db)


@router.put("/measure-types")
async def put_measure_types(
    nutzer: Annotated[Nutzer, Depends(require_schulleitung)],
    db: Annotated[AsyncSession, Depends(get_db)],
    payload: list[MeasureTypeIn],
) -> list[MeasureTypeOut]:
    return await measure_type_service.replace_measure_types(db, payload, nutzer.id)


@router.get("/klassendienst-typen")
async def get_klassendienst_typen(db: Annotated[AsyncSession, Depends(get_db)]) -> list[KlassendienstTypOut]:
    return await klassendienst_typ_service.list_klassendienst_typen(db)


@router.put("/klassendienst-typen")
async def put_klassendienst_typen(
    nutzer: Annotated[Nutzer, Depends(require_schulleitung)],
    db: Annotated[AsyncSession, Depends(get_db)],
    payload: list[KlassendienstTypIn],
) -> list[KlassendienstTypOut]:
    return await klassendienst_typ_service.replace_klassendienst_typen(db, payload, nutzer.id)


@router.get("/klassendienst-typen/webuntis-optionen")
async def get_klassendienst_webuntis_optionen() -> WebUntisDienstOptionenOut:
    return await klassendienst_typ_service.load_webuntis_optionen()


@router.get("/excuse-statuses")
async def get_excuse_statuses(db: Annotated[AsyncSession, Depends(get_db)]) -> list[ExcuseStatusOut]:
    return await excuse_status_service.list_excuse_statuses(db)


@router.put("/excuse-statuses")
async def put_excuse_statuses(
    nutzer: Annotated[Nutzer, Depends(require_schulleitung)],
    db: Annotated[AsyncSession, Depends(get_db)],
    payload: list[ExcuseStatusIn],
) -> list[ExcuseStatusOut]:
    return await excuse_status_service.replace_excuse_statuses(db, payload, nutzer.id)


@router.get("/klassenbuch-kategorien")
async def get_klassenbuch_kategorien(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[KlassenbuchKategorieOut]:
    return await klassenbuch_kategorie_service.list_kategorien(db)


@router.put("/klassenbuch-kategorien")
async def put_klassenbuch_kategorien(
    nutzer: Annotated[Nutzer, Depends(require_schulleitung)],
    db: Annotated[AsyncSession, Depends(get_db)],
    payload: list[KlassenbuchKategorieIn],
) -> list[KlassenbuchKategorieOut]:
    """Setzt nur `zaehlt` je Kategorie. Wirkt auf Anzeige/Uebersicht sofort, auf Zaehlerstaende und
    Eskalationsstufen erst ab dem naechsten Sync-Lauf."""
    return await klassenbuch_kategorie_service.update_zaehlt(db, payload, nutzer.id)


@router.get("/webuntis-teachers")
async def get_webuntis_teachers() -> list[WebUntisTeacherOut]:
    try:
        async with WebUntisClient(settings) as client:
            return await webuntis_teacher_service.list_teachers(client)
    except WebUntisError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"WebUntis nicht erreichbar: {exc}")


@router.get("/sync-settings")
async def get_sync_settings(db: Annotated[AsyncSession, Depends(get_db)]) -> SyncSettingsOut:
    return await sync_settings_service.get_sync_settings(db)


@router.put("/sync-settings")
async def put_sync_settings(
    request: Request,
    nutzer: Annotated[Nutzer, Depends(require_schulleitung)],
    db: Annotated[AsyncSession, Depends(get_db)],
    payload: SyncSettingsIn,
) -> SyncSettingsOut:
    scheduler = request.app.state.scheduler
    return await sync_settings_service.update_sync_settings(db, scheduler, payload.sync_interval_cron, nutzer.id)


@router.post("/sync-now", status_code=status.HTTP_202_ACCEPTED)
async def post_sync_now(
    nutzer: Annotated[Nutzer, Depends(require_schulleitung)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SyncNowOut:
    """Startet den Sync im Hintergrund und antwortet sofort (202). Ergebnis und Fortschritt stehen
    in der Tabelle sync_lauf und werden ueber GET /admin/sync-status abgefragt."""
    nutzer_id = nutzer.id
    try:
        lauf_id = await starte_manuellen_sync(nutzer_id)
    except SyncAlreadyRunningError:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ein Sync-Lauf ist bereits aktiv, bitte spaeter erneut versuchen.")
    db.add(
        AuditLog(
            user_id=nutzer_id,
            aktion="admin_sync_now_triggered",
            resource_typ="einstellung",
            details={"status": "gestartet", "lauf_id": lauf_id},
        )
    )
    await db.commit()
    return SyncNowOut(status="gestartet", lauf_id=lauf_id)


@router.get("/sync-status")
async def get_sync_status(db: Annotated[AsyncSession, Depends(get_db)]) -> SyncStatusOut:
    return await sync_lauf_service.get_sync_status(db)


@router.post("/test-email")
async def post_test_email(
    nutzer: Annotated[Nutzer, Depends(require_schulleitung)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TestEmailOut:
    # Empfaenger kommt bewusst aus dem authentifizierten Nutzer (nicht aus dem Request-Body) --
    # der Endpunkt darf nicht als beliebiger Mail-Relay missbraucht werden koennen.
    empfaenger = nutzer.email
    try:
        await mailer.send_email(
            settings,
            [empfaenger],
            "AbsenzDash Test-E-Mail",
            "Diese Test-E-Mail bestaetigt, dass die SMTP-Konfiguration von AbsenzDash funktioniert.",
        )
    except (OSError, ValueError) as exc:
        logger.exception("Versand der Test-E-Mail fehlgeschlagen")
        db.add(
            AuditLog(
                user_id=nutzer.id,
                aktion="admin_test_email_sent",
                resource_typ="einstellung",
                details={"status": "fehler", "empfaenger": empfaenger},
            )
        )
        await db.commit()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Versand fehlgeschlagen. Details siehe Server-Log.")

    db.add(
        AuditLog(
            user_id=nutzer.id,
            aktion="admin_test_email_sent",
            resource_typ="einstellung",
            details={"status": "ok", "empfaenger": empfaenger},
        )
    )
    await db.commit()
    return TestEmailOut(status="ok", empfaenger=empfaenger)


@router.post("/schuljahr-historie-import/preview")
async def post_schuljahr_historie_import_preview(
    db: Annotated[AsyncSession, Depends(get_db)],
    schuljahr_id: Annotated[int, Form()],
    file: Annotated[UploadFile, File()],
) -> HistorieImportPreviewOut:
    return await schuljahr_historie_import_service.preview_import(db, schuljahr_id, file)


@router.post("/schuljahr-historie-import")
async def post_schuljahr_historie_import(
    nutzer: Annotated[Nutzer, Depends(require_schulleitung)],
    db: Annotated[AsyncSession, Depends(get_db)],
    schuljahr_id: Annotated[int, Form()],
    file: Annotated[UploadFile, File()],
) -> HistorieImportResultOut:
    return await schuljahr_historie_import_service.commit_import(db, schuljahr_id, file, nutzer.id)
