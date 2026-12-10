import logging
from datetime import datetime
from typing import Optional

from sqlalchemy import update, select, func, distinct
from app.database.connection import async_session
from app.database.crud_notifications import notify_inventory_started
from app.models.assets.AssetAssignment import AssetAssignment
from app.models.inventorization.Inventorization import InventorizationSession, InventorizationStatus, InventorizationItem

logger = logging.getLogger(__name__)

async def check_inventorization_dates():
    """
    Периодическая задача для автоматического изменения статуса сессий инвентаризации.
    ЗАЩИТНАЯ ПРОВЕРКА: Использует func.now() для сравнения времени НА СТОРОНЕ БД.
    """
    logger.info("[INVENTORY SCHEDULER] Запуск проверки дат инвентаризации...")
    try:
        async with async_session() as db:
            updated_start = 0
            updated_end = 0

            # Переводим сессии в IN_PROGRESS, если наступила дата начала
            stmt_start = (
                update(InventorizationSession)
                .where(
                    InventorizationSession.status == InventorizationStatus.PENDING,
                    InventorizationSession.start_date.isnot(None),
                    InventorizationSession.start_date <= func.now()
                )
                .values(status=InventorizationStatus.IN_PROGRESS)
            )
            result_start = await db.execute(stmt_start)
            updated_start = result_start.rowcount

            # Переводим сессии в COMPLETED, если наступила дата окончания
            stmt_end = (
                update(InventorizationSession)
                .where(
                    InventorizationSession.status == InventorizationStatus.IN_PROGRESS,
                    InventorizationSession.end_date.isnot(None),
                    InventorizationSession.end_date <= func.now()
                )
                .values(status=InventorizationStatus.COMPLETED)
            )
            result_end = await db.execute(stmt_end)
            updated_end = result_end.rowcount

            if updated_start > 0 or updated_end > 0:
                await db.commit()
                logger.info(
                    f"[INVENTORY SCHEDULER] Автоматически обновлены статусы: "
                    f"начато={updated_start}, завершено={updated_end}"
                )
            else:
                logger.debug("[INVENTORY SCHEDULER] Нет сессий, требующих изменения статуса.")

    except Exception as e:
        logger.error(f"[INVENTORY SCHEDULER] Ошибка при проверке дат инвентаризации: {e}", exc_info=True)

async def start_inventory_session_job(session_id: int):
    """
    Задача для автоматического запуска сессии инвентаризации в указанное время.
    Вызывается APScheduler'ом через DateTrigger или периодически.
    """
    logger.info(f"[INVENTORY SCHEDULER] Запуск задачи start_inventory_session_job для session_id={session_id}")
    try:
        async with async_session() as db:
            # Проверяем, что сессия существует и все еще в статусе PENDING
            stmt = select(InventorizationSession).where(
                InventorizationSession.session_id == session_id,
                InventorizationSession.status == InventorizationStatus.PENDING
            )
            result = await db.execute(stmt)
            session = result.scalar_one_or_none()

            if not session:
                logger.warning(f"[INVENTORY SCHEDULER] Сессия {session_id} не найдена или уже не в статусе PENDING")
                return

            # Меняем статус на IN_PROGRESS
            session.status = InventorizationStatus.IN_PROGRESS

            # ОТПРАВКА УВЕДОМЛЕНИЙ О НАЧАЛЕ
            # Находим все asset_id для этой сессии (игнорируем виртуальные SAP, у которых asset_id is None)
            items_stmt = select(InventorizationItem.asset_id).where(
                InventorizationItem.session_id == session_id,
                InventorizationItem.asset_id.isnot(None)
            )
            items_result = await db.execute(items_stmt)
            asset_ids = [row[0] for row in items_result.all()]

            if asset_ids:
                # Находим уникальных ответственных сотрудников для этих активов
                employees_stmt = select(distinct(AssetAssignment.employee_id)).where(
                    AssetAssignment.asset_id.in_(asset_ids),
                    AssetAssignment.end_date.is_(None)  # Только активные назначения
                )
                employees_result = await db.execute(employees_stmt)
                responsible_employees = [row[0] for row in employees_result.all()]

                # Отправляем уведомления
                for emp_id in responsible_employees:
                    await notify_inventory_started(
                        db=db,
                        employee_id=emp_id,
                        session_id=session_id,
                        initiator_id=session.created_by,  # Инициатором считается создатель сессии
                    )
                logger.info(f"[INVENTORY SCHEDULER] Отправлено {len(responsible_employees)} уведомлений о начале инвентаризации {session_id}")

            # Сохраняем изменения
            await db.commit()
            logger.info(f"[INVENTORY SCHEDULER] Сессия {session_id} автоматически переведена в статус IN_PROGRESS")

    except Exception as e:
        logger.error(f"[INVENTORY SCHEDULER] Ошибка при запуске сессии {session_id}: {e}", exc_info=True)


async def complete_inventory_session_job(session_id: int):
    logger.info(f"[INVENTORY SCHEDULER] Запуск задачи complete_inventory_session_job для session_id={session_id}")
    try:
        async with async_session() as db:
            stmt = select(InventorizationSession).where(
                InventorizationSession.session_id == session_id,
                InventorizationSession.status == InventorizationStatus.IN_PROGRESS
            )
            result = await db.execute(stmt)
            session = result.scalar_one_or_none()

            if not session:
                logger.warning(f"[INVENTORY SCHEDULER] Сессия {session_id} не найдена или уже не в статусе IN_PROGRESS")
                return

            session.status = InventorizationStatus.COMPLETED
            await db.commit()
            logger.info(f"[INVENTORY SCHEDULER] Сессия {session_id} автоматически переведена в статус COMPLETED")
    except Exception as e:
        logger.error(f"[INVENTORY SCHEDULER] Ошибка при завершении сессии {session_id}: {e}", exc_info=True)


# def calculate_total_sessions(
#         asset_type_ids: Optional[list],
#         department_codes: Optional[list],
#         material_classes: Optional[list],
# ) -> int:
#     """Вычисляет общее количество сессий, которые будут созданы (декартово произведение)."""
#     depts = department_codes if department_codes else [None]
#     classes = material_classes if material_classes else []
#     types = asset_type_ids if asset_type_ids else []
#
#     total = 0
#     for _ in depts:
#         if classes and types:
#             total += len(classes) * len(types)
#         else:
#             total += len(classes) + len(types) if (classes or types) else 1
#     return total


def calculate_total_sessions(
        asset_type_ids: Optional[list],
        department_codes: Optional[list],
        material_classes: Optional[list],
) -> int:
    """
    Вычисляет общее количество сессий.
    Логика: одна сессия на каждый департамент (классы и типы объединяются в сессию).
    Если департаменты не указаны — одна общая сессия.
    """
    depts = department_codes if department_codes else [None]
    return len(depts)

async def create_inventory_sessions_job(
        task_id: str,
        asset_type_ids: list = None,
        department_codes: list = None,
        material_classes: list = None,
        creator_employee_id: str = None,
        creator_role: str = None,
        start_date: datetime = None,
        end_date: datetime = None,
        subject_to_inventory: bool = False
):
    """
    Фоновая задача для создания сессий инвентаризации.
    Обновляет статус задачи в БД по мере выполнения.
    """
    from app.database.inventorization.crud_inventory_creation_task import update_task_status
    from app.database.inventorization.crud_inventorization import create_inventory_sessions

    logger.info(
        f"[INVENTORY BACKGROUND] Запуск фонового создания сессий. "
        f"task_id={task_id}, creator={creator_employee_id}, role={creator_role}"
    )

    try:
        # Обновляем статус на processing
        async with async_session() as db:
            await update_task_status(db=db, task_id=task_id, status=InventorizationStatus.IN_PROGRESS)

        # Выполняем создание сессий
        async with async_session() as db:
            result = await create_inventory_sessions(
                db=db,
                asset_type_ids=asset_type_ids,
                department_codes=department_codes,
                material_classes=material_classes,
                creator_employee_id=creator_employee_id,
                creator_role=creator_role,
                start_date=start_date,
                end_date=end_date,
                task_id=task_id,
                subject_to_inventory=subject_to_inventory
            )
            # Собираем ID созданных сессий
            created_session_ids = [s.session_id for s in result if s and s.session_id]

            # Обновляем статус на completed
            await update_task_status(
                db=db,
                task_id=task_id,
                status=InventorizationStatus.COMPLETED,
                created_session_ids=created_session_ids,
            )

            if result:
                logger.info(
                    f"[INVENTORY BACKGROUND] Успешно создано {len(result)} сессий "
                    f"пользователем {creator_employee_id} (роль: {creator_role})"
                )
            else:
                logger.warning(
                    f"[INVENTORY BACKGROUND] Не удалось создать ни одной сессии "
                    f"(creator={creator_employee_id})"
                )

    except Exception as e:
        logger.error(
            f"[INVENTORY BACKGROUND] Критическая ошибка при создании сессий: {e}",
            exc_info=True
        )
        try:
            async with async_session() as db:
                await update_task_status(
                    db=db,
                    task_id=task_id,
                    status=InventorizationStatus.ERROR,
                    error_message=str(e),
                )
        except Exception as update_err:
            logger.error(f"[INVENTORY BACKGROUND] Не удалось обновить статус задачи: {update_err}")

async def import_inventory_from_excel_job(
        task_id: str,
        file_path: str,
        creator_employee_id: str,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        subject_to_inventory: bool = True,
        sheet_names: Optional[list] = None,
):
    """
    Фоновая задача импорта сессий инвентаризации из Excel.
    Обновляет статус задачи в БД (InventoryCreationTask) по мере выполнения.
    """
    import os
    from app.database.inventorization.crud_inventory_creation_task import update_task_status
    from app.database.inventorization.crud_inventorization import import_inventory_from_excel

    logger.info(
        f"[EXCEL IMPORT JOB] Старт. task_id={task_id}, file={file_path}"
    )

    try:
        # Статус → in_progress
        async with async_session() as db:
            await update_task_status(
                db=db, task_id=task_id, status=InventorizationStatus.IN_PROGRESS
            )

        # Импорт
        async with async_session() as db:
            result = await import_inventory_from_excel(
                db=db,
                file_path=file_path,
                creator_employee_id=creator_employee_id,
                task_id=task_id,
                start_date=start_date,
                end_date=end_date,
                subject_to_inventory=subject_to_inventory,
                sheet_names_filter=sheet_names,
            )
            created_session_ids = [s.session_id for s in result if s and s.session_id]

            await update_task_status(
                db=db,
                task_id=task_id,
                status=InventorizationStatus.COMPLETED,
                created_session_ids=created_session_ids,
            )

        logger.info(
            f"[EXCEL IMPORT JOB] Завершено. Создано сессий: {len(created_session_ids)}"
        )

    except Exception as e:
        logger.error(
            f"[EXCEL IMPORT JOB] Ошибка: {e}", exc_info=True
        )
        try:
            async with async_session() as db:
                await update_task_status(
                    db=db,
                    task_id=task_id,
                    status=InventorizationStatus.ERROR,
                    error_message=str(e),
                )
        except Exception as update_err:
            logger.error(f"[EXCEL IMPORT JOB] Не удалось обновить статус: {update_err}")

    finally:
        # Удаляем временный файл
        try:
            if os.path.exists(file_path):
                os.remove(file_path)
                logger.debug(f"[EXCEL IMPORT JOB] Временный файл удалён: {file_path}")
        except Exception as e:
            logger.warning(f"[EXCEL IMPORT JOB] Не удалось удалить файл: {e}")