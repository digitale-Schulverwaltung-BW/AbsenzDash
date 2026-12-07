from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.models.classreg_category import ClassregCategory
from app.services.klassenbuch_kategorie_service import (
    SYSTEMKATEGORIE_LONG_NAME,
    SYSTEMKATEGORIE_NAME,
    get_or_create_systemkategorie,
)
from app.services.webuntis_kategorie_sync import sync_kategorien


@pytest.mark.asyncio
async def test_sync_kategorien_creates_categories_with_group_name(db_session):
    client = AsyncMock()
    client.call.side_effect = [
        [{"id": 1, "name": "stören", "longName": "Störung des Unterrichts", "groupId": 10}],
        [{"id": 10, "name": "Störung"}],
    ]

    await sync_kategorien(client, db_session)

    result = await db_session.execute(select(ClassregCategory).where(ClassregCategory.name == "stören"))
    kategorie = result.scalar_one()
    assert kategorie.long_name == "Störung des Unterrichts"
    assert kategorie.group_name == "Störung"
    assert client.call.await_args_list[0].args == ("getClassregCategories", {})
    assert client.call.await_args_list[1].args == ("getClassregCategoryGroups", {})


@pytest.mark.asyncio
async def test_sync_kategorien_updates_existing_category(db_session):
    existing = ClassregCategory(webuntis_id=1, name="stören", long_name="alt", group_name=None)
    db_session.add(existing)
    await db_session.commit()

    client = AsyncMock()
    client.call.side_effect = [
        [{"id": 1, "name": "stören", "longName": "neu", "groupId": None}],
        [],
    ]

    await sync_kategorien(client, db_session)

    result = await db_session.execute(select(ClassregCategory).where(ClassregCategory.name == "stören"))
    kategorie = result.scalar_one()
    assert kategorie.long_name == "neu"
    assert kategorie.group_name is None


@pytest.mark.asyncio
async def test_sync_kategorien_laesst_systemkategorie_unveraendert(db_session):
    system = await get_or_create_systemkategorie(db_session)
    system.zaehlt = False
    await db_session.commit()

    client = AsyncMock()
    client.call.side_effect = [
        [{"id": 1, "name": "stören", "longName": "Störung", "groupId": None}],
        [],
    ]

    await sync_kategorien(client, db_session)

    db_session.expire_all()
    kategorien = (await db_session.execute(select(ClassregCategory).order_by(ClassregCategory.id))).scalars().all()
    assert len(kategorien) == 2
    system = kategorien[0]
    assert (system.name, system.long_name, system.webuntis_id, system.group_name) == (
        SYSTEMKATEGORIE_NAME, SYSTEMKATEGORIE_LONG_NAME, None, None
    )
    assert system.ist_systemkategorie is True
    assert system.zaehlt is False
    assert kategorien[1].name == "stören"
    assert kategorien[1].ist_systemkategorie is False


@pytest.mark.asyncio
async def test_sync_kategorien_neue_kategorie_zaehlt_bestehende_einstellung_bleibt(db_session):
    db_session.add(ClassregCategory(webuntis_id=1, name="Lob", zaehlt=False))
    await db_session.commit()

    client = AsyncMock()
    client.call.side_effect = [
        [{"id": 1, "name": "Lob", "groupId": None}, {"id": 2, "name": "stören", "groupId": None}],
        [],
    ]

    await sync_kategorien(client, db_session)

    db_session.expire_all()
    zaehlt_by_name = dict((await db_session.execute(select(ClassregCategory.name, ClassregCategory.zaehlt))).all())
    assert zaehlt_by_name == {"Lob": False, "stören": True}
