import logging
from typing import Optional, List
from datetime import datetime
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.inventorization.InventoryCreationTask import InventoryCreationTask
from app.models.inventorization.Inventorization import InventorizationStatus

logger = logging.getLogger(__name__)


async def create_inventory_creation_task(
        db: AsyncSession,
        task_id: str,
        employee_id: str,
        total_sessions_to_create: int,
        parameters: dict,
) -> InventoryCreationTask:
    """Создать новую задачу создания инвентаризации."""
    task = InventoryCreationTask(
        task_id=task_id,
        employee_id=employee_id,
        status=InventorizationStatus.PENDING,
        total_sessions_to_create=total_sessions_to_create,
        created_sessions_count=0,
        empty_sessions_count=0,
        created_session_ids=[],
        parameters=parameters,
    )
    db.add(task)
    await db.commit()
    await db.refresh(task)
    return task


async def update_task_status(
        db: AsyncSession,
        task_id: str,
        status: str,
        created_sessions_count: Optional[int] = None,
        empty_sessions_count: Optional[int] = None,
        created_session_ids: Optional[List[int]] = None,
        error_message: Optional[str] = None,
) -> None:
    """Обновить статус и прогресс задачи."""
    values = {"status": status, "updated_at": datetime.now()}

    if created_sessions_count is not None:
        values["created_sessions_count"] = created_sessions_count
    if empty_sessions_count is not None:
        values["empty_sessions_count"] = empty_sessions_count
    if created_session_ids is not None:
        values["created_session_ids"] = created_session_ids
    if error_message is not None:
        values["error_message"] = error_message

    await db.execute(
        update(InventoryCreationTask)
        .where(InventoryCreationTask.task_id == task_id)
        .values(**values)
    )
    await db.commit()


async def increment_task_progress(
        db: AsyncSession,
        task_id: str,
        session_id: Optional[int] = None,
        failed: bool = False,
) -> None:
    """Увеличить счётчик созданных/проваленных сессий."""
    task_result = await db.execute(
        select(InventoryCreationTask).where(InventoryCreationTask.task_id == task_id)
    )
    task = task_result.scalar_one_or_none()
    if not task:
        return

    if failed:
        task.empty_sessions_count = (task.empty_sessions_count or 0) + 1
    else:
        task.created_sessions_count = (task.created_sessions_count or 0) + 1
        if session_id is not None:
            current_ids = task.created_session_ids or []
            current_ids.append(session_id)
            task.created_session_ids = current_ids

    task.updated_at = datetime.now()
    await db.commit()


async def get_inventory_creation_task(
        db: AsyncSession,
        task_id: str,
) -> Optional[InventoryCreationTask]:
    """Получить задачу по ID."""
    result = await db.execute(
        select(InventoryCreationTask).where(InventoryCreationTask.task_id == task_id)
    )
    return result.scalar_one_or_none()


async def get_latest_task_by_employee(
        db: AsyncSession,
        employee_id: str,
) -> Optional[InventoryCreationTask]:
    """Получить последнюю задачу сотрудника."""
    result = await db.execute(
        select(InventoryCreationTask)
        .where(InventoryCreationTask.employee_id == employee_id)
        .order_by(InventoryCreationTask.created_at.desc())
        .limit(1)
    )
    return result.scalars().first()