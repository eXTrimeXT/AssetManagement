from typing import List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.inventorization.SyncActionLog import SyncActionLog
from app.database.inventorization.crud_inventorization import get_inventory_session_by_id
from app.models.inventorization.Inventorization import InventorizationStatus, InventorizationItem
from app.models.inventorization.SyncActionLog import SyncActionLogStatus
from app.database.inventorization.crud_inventorization import is_checked_item


async def sync_inventory_session_batch(
        db: AsyncSession,
        session_id: int,
        employee_id: str,
        actions: List[dict],
) -> dict:
    """
    Обработка батча действий синхронизации с оффлайн-устройства.

    Логика:
    1. Проверяем статус сессии (если completed - отказываем всем действиям)
    2. Для каждого действия проверяем идемпотентность (client_action_id)
    3. Если действие новое - применяем его (обновляем InventorizationItem)
    4. Возвращаем результат: processed, failed, already_synced
    5. Возвращаем агрегированное состояние сессии
    """
    # === 1. Проверяем сессию ===
    session = await get_inventory_session_by_id(db, session_id)
    if not session:
        raise ValueError("Сессия не найдена")

    if session.status == InventorizationStatus.COMPLETED:
        # Сессия закрыта - все действия отклоняем
        return {
            "status": "error",
            "session_status": "completed",
            "processed": [],
            "failed": [{"client_action_id": a["client_action_id"], "reason": "SESSION_CLOSED"} for a in actions],
            "already_synced": [],
            "updated_session_state": None,
        }

    processed_ids = []
    failed_actions = []
    already_synced_ids = []

    # === 2. Обрабатываем каждое действие ===
    for action in actions:
        client_action_id = action["client_action_id"]
        material_id = action["material_id"]
        asset_id = action.get("asset_id")
        quantity_fact = action["quantity_fact"]
        timestamp = action["timestamp"]

        # Проверяем идемпотентность
        existing_log = await db.execute(
            select(SyncActionLog).where(SyncActionLog.client_action_id == client_action_id)
        )
        if existing_log.scalar_one_or_none():
            already_synced_ids.append(client_action_id)
            continue

        # Ищем элемент в сессии
        item_query = select(InventorizationItem).where(
            InventorizationItem.session_id == session_id,
            InventorizationItem.material_id == material_id,
            )
        if asset_id:
            item_query = item_query.where(InventorizationItem.inventorization_id == asset_id)

        item_result = await db.execute(item_query)
        item = item_result.scalar_one_or_none()

        if not item:
            failed_actions.append({
                "client_action_id": client_action_id,
                "reason": "ASSET_NOT_IN_SESSION",
            })
            # Логируем неудачу
            db.add(SyncActionLog(
                client_action_id=client_action_id,
                session_id=session_id,
                employee_id=employee_id,
                material_id=material_id,
                asset_id=asset_id,
                quantity_fact=quantity_fact,
                timestamp=timestamp,
                status=SyncActionLogStatus.FAILED,
                error_message="ASSET_NOT_IN_SESSION",
            ))
            continue

        if item and is_checked_item(item):
            failed_actions.append({
                "client_action_id": client_action_id,
                "reason": "ASSET_IS_CHECKED",
            })
            # Логируем неудачу
            db.add(SyncActionLog(
                client_action_id=client_action_id,
                session_id=session_id,
                employee_id=employee_id,
                material_id=material_id,
                asset_id=asset_id,
                quantity_fact=quantity_fact,
                timestamp=timestamp,
                status=SyncActionLogStatus.FAILED,
                error_message="ASSET_IS_CHECKED",
            ))
            continue

        # Применяем действие: обновляем количество и отмечаем как проверенное
        item.quantity_fact = quantity_fact
        item.is_checked = True
        item.checked_by = employee_id

        # Логируем успех
        db.add(SyncActionLog(
            client_action_id=client_action_id,
            session_id=session_id,
            employee_id=employee_id,
            material_id=material_id,
            asset_id=asset_id,
            quantity_fact=quantity_fact,
            timestamp=timestamp,
            status=SyncActionLogStatus.SUCCESS,
        ))

        processed_ids.append(client_action_id)

    await db.commit()

    # === 3. Формируем агрегированное состояние сессии ===
    # Перечитываем сессию для актуальных данных
    await db.refresh(session)

    items_result = await db.execute(
        select(InventorizationItem).where(InventorizationItem.session_id == session_id)
    )
    all_items = items_result.scalars().all()

    total_items = len(all_items)
    checked_items = sum(1 for item in all_items if item.is_checked)

    updated_session_state = {
        "total_items": total_items,
        "checked_items": checked_items,
        "progress_percent": round((checked_items / total_items * 100) if total_items > 0 else 0, 2),
    }

    # Определяем общий статус
    if failed_actions and processed_ids:
        status = "partial_success"
    elif failed_actions and not processed_ids:
        status = "error"
    else:
        status = "success"

    return {
        "status": status,
        "session_status": session.status,
        "processed": processed_ids,
        "failed": failed_actions,
        "already_synced": already_synced_ids,
        "updated_session_state": updated_session_state,
    }