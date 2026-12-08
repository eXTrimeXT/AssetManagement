import io
import re
from datetime import datetime, date
from typing import Optional, Sequence, Tuple, List

import logging

from openpyxl import Workbook
from sqlalchemy import select, update, distinct, func, delete, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from fastapi.responses import StreamingResponse

from apscheduler.triggers.date import DateTrigger
from app.scheduler.scheduler import async_scheduler

from app.models.zup.employee import Employee
from app.models.inventorization.Inventorization import InventorizationSession, InventorizationItem
from app.models.assets.Asset import Asset
from app.models.assets.AssetType import AssetType
from app.models.assets.AssetAssignment import AssetAssignment
from app.models.inventorization.Inventorization import InventorizationStatus
from app.models.sap.SapDepartment import SapDepartment
from app.models.sap.SapMaterialClass import SapMaterialClass
from app.database.crud_notifications import notify_inventory_started, notify_inventory_completed
from app.database.connection import async_session
from app.database.inventorization.crud_inventory_creation_task import increment_task_progress
from app.services.assets.asset_list_service import fetch_sap_materials, WITHOUT_TYPE_ASSET_ID, SearchMode

logger = logging.getLogger(__name__)

def determine_inventory_status(start_date: Optional[datetime], end_date: Optional[datetime]) -> str:
    """
    Определяет актуальный статус сессии на основе дат.
    Использует локальный часовой пояс для корректного сравнения.
    """
    # Получаем текущее время
    now = datetime.now()

    # Если дата окончания уже наступила или прошла, сессия завершена
    if end_date and end_date <= now:
        return InventorizationStatus.COMPLETED

    # Если дата начала уже наступила или прошла, сессия в работе
    if start_date and start_date <= now:
        return InventorizationStatus.IN_PROGRESS

    # Иначе она в ожидании
    return InventorizationStatus.PENDING

async def get_inventory_session_by_id(db: AsyncSession, session_id: int) -> Optional[InventorizationSession]:
    result = await db.execute(
        select(InventorizationSession)
        .options(selectinload(InventorizationSession.items))
        .where(InventorizationSession.session_id == session_id)
    )
    return result.scalar_one_or_none()

async def get_inventory_sessions_list(
        db: AsyncSession,
        page: int = 1,
        page_size: int = 100,
        session_id: Optional[int] = None,
        status: Optional[str] = None,
        department_codes: Optional[List[str]] = None,
        asset_type_ids: Optional[List[int]] = None,
        material_classes: Optional[List[str]] = None,
        creator_name_like: Optional[str] = None,
        start_date_from: Optional[date] = None,
        start_date_to: Optional[date] = None,
        end_date_from: Optional[date] = None,
        end_date_to: Optional[date] = None,
        # === НОВЫЕ ПАРАМЕТРЫ ДЛЯ ПОИСКА ПО АКТИВАМ ===
        serial_number: Optional[str] = None,
        inventory_id: Optional[str] = None,
        material_id: Optional[str] = None,
) -> dict:
    query = (
        select(
            InventorizationSession,
            func.concat_ws(
                ' ',
                Employee.last_name,
                Employee.first_name,
                Employee.middle_name
            ).label('creator_full_name')
        )
        .outerjoin(Employee, InventorizationSession.created_by == Employee.employee_id)
    )

    if session_id:
        query = query.where(InventorizationSession.session_id == session_id)
    if status:
        query = query.where(InventorizationSession.status == status)
    if department_codes:
        query = query.where(InventorizationSession.department_codes.in_(department_codes))
    if asset_type_ids:
        query = query.where(InventorizationSession.asset_type_id.in_(asset_type_ids))
    if material_classes:
        class_conditions = [
            InventorizationSession.asset_type_name.ilike(f"%{mc}%")
            for mc in material_classes
        ]
        query = query.where(or_(*class_conditions))
    if creator_name_like:
        search_pattern = f"%{creator_name_like}%"
        query = query.where(
            or_(
                Employee.last_name.ilike(search_pattern),
                Employee.first_name.ilike(search_pattern),
                Employee.middle_name.ilike(search_pattern),
                func.concat_ws(' ', Employee.last_name, Employee.first_name, Employee.middle_name).ilike(search_pattern)
            )
        )
    if start_date_from:
        query = query.where(InventorizationSession.start_date >= start_date_from)
    if start_date_to:
        query = query.where(InventorizationSession.start_date <= start_date_to)
    if end_date_from:
        query = query.where(InventorizationSession.end_date >= end_date_from)
    if end_date_to:
        query = query.where(InventorizationSession.end_date <= end_date_to)

    # === НОВАЯ ЛОГИКА: ФИЛЬТРАЦИЯ ПО АКТИВАМ ЧЕРЕЗ EXISTS ===
    # Используем EXISTS, чтобы избежать дублирования строк сессий при JOIN и не сломать пагинацию
    if serial_number or inventory_id or material_id:
        item_exists_query = select(InventorizationItem.session_id).where(
            InventorizationItem.session_id == InventorizationSession.session_id
        )
        if serial_number:
            item_exists_query = item_exists_query.where(InventorizationItem.serial_number.ilike(f"%{serial_number}%"))
        if inventory_id:
            item_exists_query = item_exists_query.where(InventorizationItem.inventory_id.ilike(f"%{inventory_id}%"))
        if material_id:
            item_exists_query = item_exists_query.where(InventorizationItem.material_id.ilike(f"%{material_id}%"))

        query = query.where(item_exists_query.exists())

    count_query = select(func.count()).select_from(query.subquery())
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    offset = (page - 1) * page_size
    query = (
        query
        .order_by(InventorizationSession.session_id.desc())
        .offset(offset)
        .limit(page_size)
    )
    result = await db.execute(query)
    rows = result.all()

    status_map = {
        "pending": "Ожидает начала",
        "in_progress": "В работе",
        "completed": "Завершена"
    }
    sessions_data = []
    for row in rows:
        session = row[0]
        creator_full_name = row[1]
        sessions_data.append({
            "session_id": session.session_id,
            "asset_type_id": session.asset_type_id,
            "department_codes": session.department_codes,
            "department_name": session.department_name,
            "department_shortname": session.department_shortname,
            "material_class_name": session.material_class_name,
            "material_class_code": session.material_class_code,
            "asset_type_display_name": session.asset_type_display_name,
            "asset_type_name": session.asset_type_name,
            "asset_type_en_name": session.asset_type_en_name,
            "status": session.status,
            "status_ru": status_map.get(session.status, "Неизвестно"),
            "created_at": session.created_at,
            "start_date": session.start_date,
            "end_date": session.end_date,
            "created_by": session.created_by,
            "created_by_full_name": creator_full_name,
            "subject_to_inventory": session.subject_to_inventory,
        })
    total_pages = (total + page_size - 1) // page_size if total > 0 else 0
    return {
        "items": sessions_data,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "has_next": page < total_pages,
        "has_previous": page > 1,
    }

async def get_inventory_items_by_session_id(
        db: AsyncSession,
        session_id: int,
        page: int = 1,
        page_size: int = 100,
        material_id: Optional[str] = None,
        name: Optional[str] = None,
        serial_number: Optional[str] = None,
        inventory_id: Optional[str] = None,
        is_checked: Optional[str] = None,
) -> Tuple[Sequence[InventorizationItem], int]:
    """Получить элементы сессии инвентаризации с пагинацией. Возвращает (items, total_count)"""

    conditions = [InventorizationItem.session_id == session_id]

    if material_id:
        conditions.append(InventorizationItem.material_id == material_id)
    if name:
        conditions.append(InventorizationItem.asset_name.ilike(f"%{name}%"))
    if serial_number:
        conditions.append(InventorizationItem.serial_number == serial_number)
    if inventory_id:
        conditions.append(InventorizationItem.inventory_id == inventory_id)

    if is_checked == "checked":
        conditions.append(InventorizationItem.is_checked == True)
    elif is_checked == "not_checked":
        conditions.append(InventorizationItem.is_checked == False)

    # Получаем общее количество записей для этой сессии
    count_query = select(func.count(InventorizationItem.inventorization_id)).where(
        *conditions
    )
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    # Получаем пагинированный список элементов
    offset = (page - 1) * page_size
    items_query = (
        select(InventorizationItem)
        .where(*conditions)
        .options(
            # === ДОБАВЛЕНО: Явная загрузка данных сотрудника ===
            selectinload(InventorizationItem.checked_employee)
        )
        .order_by(InventorizationItem.inventorization_id) # Добавляем порядок для стабильной пагинации
        .offset(offset)
        .limit(page_size)
    )
    items_result = await db.execute(items_query)
    items = items_result.scalars().all()

    return items, total

# Создание сессий
# async def create_inventory_sessions(
#         db: AsyncSession,
#         asset_type_ids: Optional[List[int]] = None,
#         department_codes: Optional[List[str]] = None,
#         material_classes: Optional[List[str]] = None,
#         creator_employee_id: Optional[str] = None,
#         start_date: Optional[datetime] = None,
#         end_date: Optional[datetime] = None,
#         task_id: Optional[str] = None,
# ) -> List[InventorizationSession]:
#     if not asset_type_ids and not department_codes and not material_classes:
#         raise ValueError("Необходимо указать хотя бы один из параметров!")
#
#     created_sessions_data = []
#     depts = department_codes if department_codes else [None]
#     classes = material_classes if material_classes else []
#     types = asset_type_ids if asset_type_ids else []
#
#     # Вспомогательная функция для обновления прогресса через отдельную сессию БД
#     async def _update_progress(session_id: Optional[int] = None, failed: bool = False):
#         if not task_id:
#             return
#         try:
#             async with async_session() as progress_db:
#                 await increment_task_progress(
#                     db=progress_db,
#                     task_id=task_id,
#                     session_id=session_id,
#                     failed=failed,
#                 )
#         except Exception as e:
#             logger.warning(f"[INVENTORY] Не удалось обновить прогресс задачи {task_id}: {e}")
#
#     for dept in depts:
#         if classes and types:
#             logger.debug("Создаем сессии для каждого класса и типа")
#             for mc in classes:
#                 for at_id in types:
#                     session_data = await _create_single_inventory_session(
#                         db=db,
#                         asset_type_id=at_id,
#                         department_code=dept,
#                         material_class=mc,
#                         creator_employee_id=creator_employee_id,
#                         start_date=start_date,
#                         end_date=end_date,
#                     )
#                     if session_data is not None:
#                         created_sessions_data.append(session_data)
#                         await _update_progress(session_id=session_data.session_id)
#                     else:
#                         await _update_progress(failed=True)
#         else:
#             logger.debug("Создаем сессии для каждого класса или типа по отдельности")
#             for mc in classes:
#                 session_data = await _create_single_inventory_session(
#                     db=db,
#                     asset_type_id=None,
#                     department_code=dept,
#                     material_class=mc,
#                     creator_employee_id=creator_employee_id,
#                     start_date=start_date,
#                     end_date=end_date,
#                 )
#                 if session_data is not None:
#                     created_sessions_data.append(session_data)
#                     await _update_progress(session_id=session_data.session_id)
#                 else:
#                     await _update_progress(failed=True)
#
#             for at_id in types:
#                 session_data = await _create_single_inventory_session(
#                     db=db,
#                     asset_type_id=at_id,
#                     department_code=dept,
#                     material_class=None,
#                     creator_employee_id=creator_employee_id,
#                     start_date=start_date,
#                     end_date=end_date,
#                 )
#                 if session_data is not None:
#                     created_sessions_data.append(session_data)
#                     await _update_progress(session_id=session_data.session_id)
#                 else:
#                     await _update_progress(failed=True)
#
#             if not classes and not types:
#                 logger.debug("Создаем одну сессию только по департаменту")
#                 session_data = await _create_single_inventory_session(
#                     db=db,
#                     asset_type_id=None,
#                     department_code=dept,
#                     material_class=None,
#                     creator_employee_id=creator_employee_id,
#                     start_date=start_date,
#                     end_date=end_date,
#                 )
#                 if session_data is not None:
#                     created_sessions_data.append(session_data)
#                     await _update_progress(session_id=session_data.session_id)
#                 else:
#                     await _update_progress(failed=True)
#
#     return created_sessions_data
#
# # Создание одной конкретной сессии
# async def _create_single_inventory_session(
#         db: AsyncSession,
#         asset_type_id: Optional[int],
#         department_code: Optional[str],
#         material_class: Optional[str],
#         creator_employee_id: Optional[str],
#         start_date: Optional[datetime],
#         end_date: Optional[datetime],
# ) -> Optional[InventorizationSession]:
#     # === ЛОКАЛЬНЫЙ ИМПОРТ для разрыва циклической зависимости ===
#     from app.scheduler.jobs.check_start_and_finish_inventorization import (
#         start_inventory_session_job,
#         complete_inventory_session_job
#     )
#
#     # === 1. СБОР ОТДЕЛЬНЫХ КОМПОНЕНТ ИМЕНИ ===
#     department_name_value: Optional[str] = None
#     department_shortname_value: Optional[str] = None
#     material_class_name_value: Optional[str] = None
#     material_class_code_value: Optional[str] = None
#     asset_type_display_name_value: Optional[str] = None
#     asset_type_en_name = "combined_or_none"
#
#     name_parts = []  # для обратной совместимости (старое поле asset_type_name)
#
#     if department_code:
#         sap_department_result = await db.execute(
#             select(SapDepartment).where(SapDepartment.department_code == department_code)
#         )
#         sap_department = sap_department_result.scalar_one_or_none()
#         if sap_department:
#             department_name_value = sap_department.department_name
#             department_shortname_value = sap_department.department_shortname
#             name_parts.append(f"Департамент: {sap_department.department_name}")
#         name_parts.append(f"Код департамента: {department_code}")
#         if sap_department and sap_department.department_shortname:
#             name_parts.append(f"Аббревиатура департамента: {sap_department.department_shortname}")
#
#     if material_class:
#         sap_material_class_result = await db.execute(
#             select(SapMaterialClass).where(SapMaterialClass.material_class == material_class)
#         )
#         sap_material_class = sap_material_class_result.scalar_one_or_none()
#         if sap_material_class:
#             material_class_name_value = sap_material_class.material_class_name
#             name_parts.append(f"Класс: {sap_material_class.material_class_name}")
#         material_class_code_value = material_class
#         name_parts.append(f"Код класса: {material_class}")
#
#     if asset_type_id is not None:
#         asset_type_result = await db.execute(
#             select(AssetType).where(AssetType.asset_type_id == asset_type_id)
#         )
#         asset_type = asset_type_result.scalar_one_or_none()
#         if asset_type:
#             asset_type_display_name_value = asset_type.name
#             asset_type_en_name = asset_type.en_name
#             name_parts.append(f"Тип: {asset_type.name}")
#         else:
#             name_parts.append(f"Тип ID: {asset_type_id}")
#             asset_type_en_name = "unknown_type"
#
#     # Для обратной совместимости
#     session_asset_type_name = " | ".join(name_parts) if name_parts else "Общая инвентаризация"
#     initial_status = determine_inventory_status(start_date, end_date)
#
#     # === 2. СБОР АКТИВОВ (без изменений) ===
#     query = select(Asset)
#     conditions = []
#     if asset_type_id is not None:
#         conditions.append(Asset.asset_type_id == asset_type_id)
#     if department_code:
#         codes_list = [code.strip().upper() for code in department_code.split(',') if code.strip()]
#         if codes_list:
#             conditions.append(Asset.cost_center_code_from.in_(codes_list))
#     if material_class:
#         conditions.append(Asset.material_class == material_class)
#     if conditions:
#         query = query.where(*conditions)
#     else:
#         query = query.where(False)
#
#     result = await db.execute(query)
#     assets = result.scalars().all()
#
#     # === 3. СБОР SAP-АКТИВОВ (без изменений) ===
#     sap_items_to_add = []
#     should_fetch_sap = (asset_type_id is None or asset_type_id == WITHOUT_TYPE_ASSET_ID) and (department_code or material_class)
#     if should_fetch_sap:
#         try:
#             sap_cost_center_code_from = department_code.replace(',', ';') if department_code else None
#             all_sap_items = []
#             offset = 0
#             limit = 1000
#             total_sap_items = float('inf')
#             while offset < total_sap_items:
#                 sap_response = await fetch_sap_materials(
#                     offset=offset, page_size=limit, material_id=None, search_mode="ALL",
#                     base_material_name_like=None, inventory_number=None, serial_number=None, employee_id=None,
#                     cost_center_code_from=sap_cost_center_code_from, cost_center_code_from_search_mode="ALL",
#                     cost_center_shortname_from=None, cost_center_code=None, cost_center_shortname=None,
#                     material_class=material_class, is_write_off_date="NULLS", subject_to_inventory="NOT_NULLS"
#                 )
#                 if not sap_response.get("success") or "response" not in sap_response:
#                     break
#                 response_data = sap_response["response"]
#                 current_batch = response_data.get("data", [])
#                 total_sap_items = response_data.get("total", 0)
#                 all_sap_items.extend(current_batch)
#                 offset += limit
#                 if len(current_batch) < limit:
#                     break
#             # if all_sap_items:
#             #     local_inv_ids = {asset.inventory_id.strip().lower() for asset in assets if asset.inventory_id}
#             #     local_mat_ids = {asset.material_id.strip().lower() for asset in assets if asset.material_id}
#             #     for sap_item in all_sap_items:
#             #         inv_num = str(sap_item.get("inventory_number", "")).strip().lower()
#             #         mat_id = str(sap_item.get("material_id", "")).strip().lower()
#             #         if inv_num and inv_num in local_inv_ids:
#             #             continue
#             #         if mat_id and mat_id in local_mat_ids:
#             #             continue
#             #         raw_serial = sap_item.get("long_serial_number") or sap_item.get("serial_number")
#             #         clean_serial = raw_serial.strip() if isinstance(raw_serial, str) else raw_serial
#             #         final_serial = clean_serial if clean_serial else None
#             #         sap_items_to_add.append(
#             #             InventorizationItem(
#             #                 session_id=0,
#             #                 asset_id=None,
#             #                 material_id=sap_item.get("material_id"),
#             #                 asset_name=sap_item.get("base_material_name"),
#             #                 is_checked=False,
#             #                 serial_number=final_serial,
#             #                 inventory_id=sap_item.get("inventory_number"),
#             #                 quantity=int(sap_item.get("quantity", 1)) if sap_item.get("quantity") else 1,
#             #                 quantity_fact=None,
#             #             )
#             #         )
#             if all_sap_items:
#                 local_inv_ids = {asset.inventory_id.strip().lower() for asset in assets if asset.inventory_id}
#                 local_mat_ids = {asset.material_id.strip().lower() for asset in assets if asset.material_id}
#
#                 seen_sap_keys = set()  # <-- ДОБАВЛЕНО: дедупликация внутри SAP
#                 for sap_item in all_sap_items:
#                     inv_num = str(sap_item.get("inventory_number", "")).strip().lower()
#                     mat_id = str(sap_item.get("material_id", "")).strip().lower()
#
#                     # Пропуск дубликатов, уже полученных из локальных активов
#                     if inv_num and inv_num in local_inv_ids:
#                         continue
#                     if mat_id and mat_id in local_mat_ids:
#                         continue
#
#                     raw_serial = sap_item.get("long_serial_number") or sap_item.get("serial_number")
#                     clean_serial = raw_serial.strip() if isinstance(raw_serial, str) else raw_serial
#                     final_serial = clean_serial if clean_serial else None
#
#                     # Пропуск дубликатов, уже полученных из SAP
#                     # sap_key = (mat_id, inv_num)
#                     sap_key = (mat_id, inv_num, final_serial)
#                     if sap_key in seen_sap_keys:
#                         continue
#                     seen_sap_keys.add(sap_key)
#
#                     # raw_serial = sap_item.get("long_serial_number") or sap_item.get("serial_number")
#                     # clean_serial = raw_serial.strip() if isinstance(raw_serial, str) else raw_serial
#                     # final_serial = clean_serial if clean_serial else None
#                     sap_items_to_add.append(
#                         InventorizationItem(
#                             session_id=0,
#                             asset_id=None,
#                             material_id=sap_item.get("material_id"),
#                             asset_name=sap_item.get("base_material_name"),
#                             is_checked=False,
#                             serial_number=final_serial,
#                             inventory_id=sap_item.get("inventory_number"),
#                             quantity=int(sap_item.get("quantity", 1)) if sap_item.get("quantity") else 1,
#                             quantity_fact=None,
#                         )
#                     )
#         except Exception as e:
#             logger.error(f"[SAP INVENTORY] Ошибка при запросе SAP-активов: {e}", exc_info=True)
#
#     items = [
#         InventorizationItem(
#             session_id=0,
#             asset_id=asset.asset_id,
#             material_id=asset.material_id,
#             asset_name=asset.name,
#             is_checked=False,
#             serial_number=asset.serial_number,
#             inventory_id=asset.inventory_id,
#             quantity=asset.quantity,
#             quantity_fact=None,
#         )
#         for asset in assets
#     ]
#     items.extend(sap_items_to_add)
#
#     if not items:
#         logger.debug(
#             f"[INVENTORY] Пропуск создания сессии (dept={department_code}, class={material_class}, type={asset_type_id}): нет активов."
#         )
#         return None
#
#     # === 4. СОЗДАНИЕ СЕССИИ С НОВЫМИ ПОЛЯМИ ===
#     session = InventorizationSession(
#         asset_type_id=asset_type_id,
#         department_codes=department_code,
#         # Новые отдельные столбцы
#         department_name=department_name_value,
#         department_shortname=department_shortname_value,
#         material_class_name=material_class_name_value,
#         material_class_code=material_class_code_value,
#         asset_type_display_name=asset_type_display_name_value,
#         # Старое поле для обратной совместимости
#         asset_type_name=session_asset_type_name,
#         asset_type_en_name=asset_type_en_name,
#         status=initial_status,
#         created_by=creator_employee_id,
#         start_date=start_date,
#         end_date=end_date
#     )
#     db.add(session)
#     await db.flush()
#
#     for item in items:
#         item.session_id = session.session_id
#     db.add_all(items)
#     await db.flush()
#
#     # === 5. УВЕДОМЛЕНИЯ И ПЛАНИРОВЩИК (без изменений) ===
#     asset_ids = [item.asset_id for item in items if item.asset_id is not None]
#     if asset_ids and initial_status == InventorizationStatus.IN_PROGRESS:
#         employees_result = await db.execute(
#             select(distinct(AssetAssignment.employee_id)).where(
#                 AssetAssignment.asset_id.in_(asset_ids),
#                 AssetAssignment.end_date.is_(None)
#             )
#         )
#         responsible_employees = [row[0] for row in employees_result.all()]
#         for emp_id in responsible_employees:
#             await notify_inventory_started(
#                 db=db,
#                 employee_id=emp_id,
#                 session_id=session.session_id,
#                 initiator_id=creator_employee_id,
#             )
#
#     now = datetime.now()
#     if start_date and start_date > now and initial_status == InventorizationStatus.PENDING:
#         job_id_start = f"inventory_start_{session.session_id}"
#         async_scheduler.add_job(
#             start_inventory_session_job,
#             trigger=DateTrigger(run_date=start_date),
#             args=[session.session_id],
#             id=job_id_start,
#             replace_existing=True,
#             name=f"Start inventory session {session.session_id}"
#         )
#     if end_date and end_date > now:
#         job_id_end = f"inventory_end_{session.session_id}"
#         async_scheduler.add_job(
#             complete_inventory_session_job,
#             trigger=DateTrigger(run_date=end_date),
#             args=[session.session_id],
#             id=job_id_end,
#             replace_existing=True,
#             name=f"Complete inventory session {session.session_id}"
#         )
#
#     await db.commit()
#     await db.refresh(session)
#     return session

async def create_inventory_sessions(
        db: AsyncSession,
        asset_type_ids: Optional[List[int]] = None,
        department_codes: Optional[List[str]] = None,
        material_classes: Optional[List[str]] = None,
        creator_employee_id: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        task_id: Optional[str] = None,
        subject_to_inventory: Optional[bool] = False
) -> List[InventorizationSession]:
    if not asset_type_ids and not department_codes and not material_classes:
        raise ValueError("Необходимо указать хотя бы один из параметров!")

    created_sessions_data = []
    depts = department_codes if department_codes else [None]

    async def _update_progress(session_id: Optional[int] = None, failed: bool = False):
        if not task_id:
            return
        try:
            async with async_session() as progress_db:
                await increment_task_progress(
                    db=progress_db,
                    task_id=task_id,
                    session_id=session_id,
                    failed=failed,
                )
        except Exception as e:
            logger.warning(f"[INVENTORY] Не удалось обновить прогресс задачи {task_id}: {e}")

    for dept in depts:
        session_data = await _create_single_inventory_session(
            db=db,
            asset_type_ids=asset_type_ids,
            department_code=dept,
            material_classes=material_classes,
            creator_employee_id=creator_employee_id,
            start_date=start_date,
            end_date=end_date,
            subject_to_inventory=subject_to_inventory
        )
        if session_data is not None:
            created_sessions_data.append(session_data)
            await _update_progress(session_id=session_data.session_id)
        else:
            await _update_progress(failed=True)

    return created_sessions_data

# async def _create_single_inventory_session(
#         db: AsyncSession,
#         asset_type_ids: Optional[List[int]],
#         department_code: Optional[str],
#         material_classes: Optional[List[str]],
#         creator_employee_id: Optional[str],
#         start_date: Optional[datetime],
#         end_date: Optional[datetime],
# ) -> Optional[InventorizationSession]:
#     # === ЛОКАЛЬНЫЙ ИМПОРТ для разрыва циклической зависимости ===
#     from app.scheduler.jobs.check_start_and_finish_inventorization import (
#         start_inventory_session_job,
#         complete_inventory_session_job
#     )
#
#     # === 1. ФОРМИРОВАНИЕ ИМЕНИ СЕССИИ ===
#     name_parts = []
#     if department_code:
#         sap_department_result = await db.execute(
#             select(SapDepartment).where(SapDepartment.department_code == department_code)
#         )
#         sap_department = sap_department_result.scalar_one_or_none()
#         if sap_department:
#             name_parts.append(f"Департамент: {sap_department.department_name}")
#         name_parts.append(f"Код департамента: {department_code}")
#         if sap_department and sap_department.department_shortname:
#             name_parts.append(f"Аббревиатура департамента: {sap_department.department_shortname}")
#
#     if material_classes:
#         for mc in material_classes:
#             sap_material_class_result = await db.execute(
#                 select(SapMaterialClass).where(SapMaterialClass.material_class == mc)
#             )
#             sap_material_class = sap_material_class_result.scalar_one_or_none()
#             if sap_material_class:
#                 name_parts.append(f"Класс: {sap_material_class.material_class_name}")
#             name_parts.append(f"Код класса: {mc}")
#
#     asset_type_en_name = "combined_or_none"
#     if asset_type_ids:
#         for at_id in asset_type_ids:
#             asset_type_result = await db.execute(
#                 select(AssetType).where(AssetType.asset_type_id == at_id)
#             )
#             asset_type = asset_type_result.scalar_one_or_none()
#             if asset_type:
#                 name_parts.append(f"Тип: {asset_type.name}")
#                 asset_type_en_name = asset_type.en_name
#             else:
#                 name_parts.append(f"Тип ID: {at_id}")
#                 asset_type_en_name = "unknown_type"
#
#     session_asset_type_name = " | ".join(name_parts) if name_parts else "Общая инвентаризация"
#     initial_status = determine_inventory_status(start_date, end_date)
#
#     # === 2. СБОР ЛОКАЛЬНЫХ АКТИВОВ ===
#     query = select(Asset)
#     conditions = []
#     if asset_type_ids:
#         conditions.append(Asset.asset_type_id.in_(asset_type_ids))
#     if department_code:
#         codes_list = [code.strip().upper() for code in department_code.split(',') if code.strip()]
#         if codes_list:
#             conditions.append(Asset.cost_center_code_from.in_(codes_list))
#     if material_classes:
#         conditions.append(Asset.material_class.in_(material_classes))
#
#     if conditions:
#         query = query.where(*conditions)
#     else:
#         query = query.where(False)
#
#     result = await db.execute(query)
#     assets = result.scalars().all()
#
#     # === 3. СБОР SAP-АКТИВОВ ===
#     sap_items_to_add = []
#     # Если есть asset_type_ids и они не содержат 0 (Без типа) — SAP не запрашиваем
#     has_without_type = not asset_type_ids or 0 in asset_type_ids
#     should_fetch_sap = has_without_type and (department_code or material_classes)
#
#     if should_fetch_sap:
#         try:
#             sap_cost_center_code_from = department_code.replace(',', ';') if department_code else None
#             all_sap_items = []
#             offset = 0
#             limit = 1000
#             total_sap_items = float('inf')
#
#             # Если классов несколько — делаем запрос без фильтра по классу и фильтруем локально
#             # sap_material_class = material_classes[0] if material_classes and len(material_classes) == 1 else None
#             sap_material_class = "; ".join(material_classes) if material_classes else None
#
#             while offset < total_sap_items:
#                 sap_response = await fetch_sap_materials(
#                     offset=offset, page_size=limit, material_id=None, search_mode="ALL",
#                     base_material_name_like=None, inventory_number=None, serial_number=None, employee_id=None,
#                     cost_center_code_from=sap_cost_center_code_from, cost_center_code_from_search_mode="ALL",
#                     cost_center_shortname_from=None, cost_center_code=None, cost_center_shortname=None,
#                     material_class=sap_material_class, subject_to_inventory="NOT_NULLS"
#                 )
#                 if not sap_response.get("success") or "response" not in sap_response:
#                     break
#                 response_data = sap_response["response"]
#                 current_batch = response_data.get("data", [])
#                 total_sap_items = response_data.get("total", 0)
#                 all_sap_items.extend(current_batch)
#                 offset += limit
#                 if len(current_batch) < limit:
#                     break
#
#             if all_sap_items:
#                 local_inv_ids = {asset.inventory_id.strip().lower() for asset in assets if asset.inventory_id}
#                 local_mat_ids = {asset.material_id.strip().lower() for asset in assets if asset.material_id}
#                 seen_sap_keys = set()
#
#                 for sap_item in all_sap_items:
#                     # Если классов несколько — фильтруем локально по material_class из SAP
#                     if material_classes and len(material_classes) > 1:
#                         sap_mc = str(sap_item.get("material_class", "")).strip()
#                         if sap_mc and sap_mc not in material_classes:
#                             continue
#
#                     inv_num = str(sap_item.get("inventory_number", "")).strip().lower()
#                     mat_id = str(sap_item.get("material_id", "")).strip().lower()
#
#                     if inv_num and inv_num in local_inv_ids:
#                         continue
#                     if mat_id and mat_id in local_mat_ids:
#                         continue
#
#                     sap_key = (mat_id, inv_num)
#                     if sap_key in seen_sap_keys:
#                         continue
#                     seen_sap_keys.add(sap_key)
#
#                     raw_serial = sap_item.get("long_serial_number") or sap_item.get("serial_number")
#                     clean_serial = raw_serial.strip() if isinstance(raw_serial, str) else raw_serial
#                     final_serial = clean_serial if clean_serial else None
#
#                     sap_items_to_add.append(
#                         InventorizationItem(
#                             session_id=0,
#                             asset_id=None,
#                             material_id=sap_item.get("material_id"),
#                             asset_name=sap_item.get("base_material_name"),
#                             is_checked=False,
#                             serial_number=final_serial,
#                             inventory_id=sap_item.get("inventory_number"),
#                             quantity=int(sap_item.get("quantity", 1)) if sap_item.get("quantity") else 1,
#                             quantity_fact=None,
#                         )
#                     )
#         except Exception as e:
#             logger.error(f"[SAP INVENTORY] Ошибка при запросе SAP-активов: {e}", exc_info=True)
#
#     # === 4. ИТОГОВЫЙ СПИСОК ЭЛЕМЕНТОВ ===
#     items = [
#         InventorizationItem(
#             session_id=0,
#             asset_id=asset.asset_id,
#             material_id=asset.material_id,
#             asset_name=asset.name,
#             is_checked=False,
#             serial_number=asset.serial_number,
#             inventory_id=asset.inventory_id,
#             quantity=asset.quantity,
#             quantity_fact=None,
#         )
#         for asset in assets
#     ]
#     items.extend(sap_items_to_add)
#
#     if not items:
#         logger.debug(
#             f"[INVENTORY] Пропуск создания сессии (dept={department_code}, classes={material_classes}, types={asset_type_ids}): нет активов."
#         )
#         return None
#
#     # === 5. СОЗДАНИЕ СЕССИИ ===
#     # asset_type_id в модели — одно значение. Если типов несколько — сохраняем None (или первый)
#     session_asset_type_id = asset_type_ids[0] if asset_type_ids and len(asset_type_ids) == 1 else None
#
#     session = InventorizationSession(
#         asset_type_id=session_asset_type_id,
#         department_codes=department_code,
#         asset_type_name="session_asset_type_name",
#         asset_type_en_name="asset_type_en_name",
#         status=initial_status,
#         created_by=creator_employee_id,
#         start_date=start_date,
#         end_date=end_date
#     )
#     db.add(session)
#     await db.flush()
#
#     for item in items:
#         item.session_id = session.session_id
#     db.add_all(items)
#     await db.flush()
#
#     # === 6. УВЕДОМЛЕНИЯ И ПЛАНИРОВЩИК ===
#     asset_ids = [item.asset_id for item in items if item.asset_id is not None]
#     if asset_ids and initial_status == InventorizationStatus.IN_PROGRESS:
#         employees_result = await db.execute(
#             select(distinct(AssetAssignment.employee_id)).where(
#                 AssetAssignment.asset_id.in_(asset_ids),
#                 AssetAssignment.end_date.is_(None)
#             )
#         )
#         responsible_employees = [row[0] for row in employees_result.all()]
#         for emp_id in responsible_employees:
#             await notify_inventory_started(
#                 db=db,
#                 employee_id=emp_id,
#                 session_id=session.session_id,
#                 initiator_id=creator_employee_id,
#             )
#
#     now = datetime.now()
#     if start_date and start_date > now and initial_status == InventorizationStatus.PENDING:
#         job_id_start = f"inventory_start_{session.session_id}"
#         async_scheduler.add_job(
#             start_inventory_session_job,
#             trigger=DateTrigger(run_date=start_date),
#             args=[session.session_id],
#             id=job_id_start,
#             replace_existing=True,
#             name=f"Start inventory session {session.session_id}"
#         )
#     if end_date and end_date > now:
#         job_id_end = f"inventory_end_{session.session_id}"
#         async_scheduler.add_job(
#             complete_inventory_session_job,
#             trigger=DateTrigger(run_date=end_date),
#             args=[session.session_id],
#             id=job_id_end,
#             replace_existing=True,
#             name=f"Complete inventory session {session.session_id}"
#         )
#
#     await db.commit()
#     await db.refresh(session)
#     return session

async def _create_single_inventory_session(
        db: AsyncSession,
        asset_type_ids: Optional[List[int]],
        department_code: Optional[str],
        material_classes: Optional[List[str]],
        creator_employee_id: Optional[str],
        start_date: Optional[datetime],
        end_date: Optional[datetime],
        subject_to_inventory: Optional[bool] = False
) -> Optional[InventorizationSession]:
    from app.scheduler.jobs.check_start_and_finish_inventorization import (
        start_inventory_session_job,
        complete_inventory_session_job
    )

    # === 1. СБОР ОТДЕЛЬНЫХ КОЛОНОК ===
    department_name_value: Optional[str] = None
    department_shortname_value: Optional[str] = None
    material_class_name_value: Optional[str] = None
    material_class_code_value: Optional[str] = None
    asset_type_display_name_value: Optional[str] = None
    asset_type_en_name = "combined_or_none"

    if department_code:
        sap_department_result = await db.execute(
            select(SapDepartment).where(SapDepartment.department_code == department_code)
        )
        sap_department = sap_department_result.scalar_one_or_none()
        if sap_department:
            department_name_value = sap_department.department_name
            department_shortname_value = sap_department.department_shortname

    # material_class_code/name — только если ОДИН класс
    if material_classes:
        if len(material_classes) == 1:
            material_class_code_value = material_classes[0]
            mc_result = await db.execute(
                select(SapMaterialClass).where(
                    SapMaterialClass.material_class == material_classes[0]
                )
            )
            mc = mc_result.scalar_one_or_none()
            if mc:
                material_class_name_value = mc.material_class_name
        else:
            # Несколько классов — код через запятую (обрезаем до 500)
            material_class_code_value = ",".join(material_classes)[:500]
            material_class_name_value = None

    if asset_type_ids:
        if len(asset_type_ids) == 1:
            at_result = await db.execute(
                select(AssetType).where(AssetType.asset_type_id == asset_type_ids[0])
            )
            at = at_result.scalar_one_or_none()
            if at:
                asset_type_display_name_value = at.name
                asset_type_en_name = at.en_name or "unknown_type"
        else:
            asset_type_display_name_value = f"Типов: {len(asset_type_ids)}"
            asset_type_en_name = "combined"

    # === 2. КРАТКОЕ ИМЯ (<=500) ===
    short_parts = []
    if department_code:
        short_parts.append(f"Департамент: {department_shortname_value or department_code}")
    if material_classes:
        short_parts.append(f"Классов: {len(material_classes)}")
    if asset_type_ids:
        short_parts.append(f"Типов: {len(asset_type_ids)}")
    session_asset_type_name = " | ".join(short_parts) if short_parts else "Общая инвентаризация"
    # Например: "Департамент: M&U | Классов: 23"  →  ~30 символов

    initial_status = determine_inventory_status(start_date, end_date)

    # === 3. ЛОКАЛЬНЫЕ АКТИВЫ ===
    query = select(Asset)
    conditions = []
    if asset_type_ids:
        conditions.append(Asset.asset_type_id.in_(asset_type_ids))
    if department_code:
        codes_list = [c.strip().upper() for c in department_code.split(',') if c.strip()]
        if codes_list:
            conditions.append(Asset.cost_center_code_from.in_(codes_list))
    if material_classes:
        conditions.append(Asset.material_class.in_(material_classes))

    if conditions:
        query = query.where(*conditions)
    else:
        query = query.where(False)

    result = await db.execute(query)
    assets = result.scalars().all()

    # === 4. SAP-АКТИВЫ — ОДИН запрос с фильтром по ВСЕМ классам через ';' ===
    sap_items_to_add: List[InventorizationItem] = []
    has_without_type = not asset_type_ids or WITHOUT_TYPE_ASSET_ID in asset_type_ids
    should_fetch_sap = has_without_type and (department_code or material_classes)

    param_subject_to_inventory: SearchMode = "ALL"
    if subject_to_inventory:
        param_subject_to_inventory = "NOT_NULLS"

    if should_fetch_sap:
        try:
            sap_cost_center_code_from = department_code.replace(',', ';') if department_code else None
            # ВАЖНО: все классы через ';' — SAP вернёт только их
            sap_material_class_param = "; ".join(material_classes) if material_classes else None

            all_sap_items: List[dict] = []
            offset = 0
            limit = 1000
            total_sap_items = float('inf')

            while offset < total_sap_items:
                sap_response = await fetch_sap_materials(
                    offset=offset, page_size=limit,
                    material_id=None, search_mode="ALL",
                    base_material_name_like=None,
                    inventory_number=None,
                    serial_number=None,
                    employee_id=None,
                    cost_center_code_from=sap_cost_center_code_from,
                    cost_center_code_from_search_mode="ALL",
                    cost_center_shortname_from=None,
                    cost_center_code=None,
                    cost_center_shortname=None,
                    material_class=sap_material_class_param, # ← все классы через ';'
                    is_write_off_date="NULLS",
                    subject_to_inventory=param_subject_to_inventory,
                )
                if not sap_response.get("success") or "response" not in sap_response:
                    break
                rd = sap_response["response"]
                batch = rd.get("data", [])
                total_sap_items = rd.get("total", 0)
                all_sap_items.extend(batch)
                offset += limit
                if len(batch) < limit:
                    break

            if all_sap_items:
                local_inv_ids = {a.inventory_id.strip().lower() for a in assets if a.inventory_id}
                local_mat_ids = {a.material_id.strip().lower() for a in assets if a.material_id}
                seen_sap_keys = set()

                for sap_item in all_sap_items:
                    # СТРОГИЙ фильтр по классам (пустой/None/чужой — отбрасываем)
                    if material_classes:
                        sap_mc = str(sap_item.get("material_class") or "").strip()
                        if sap_mc not in material_classes:
                            continue

                    inv_num = str(sap_item.get("inventory_number", "")).strip().lower()
                    mat_id = str(sap_item.get("material_id", "")).strip().lower()

                    if inv_num and inv_num in local_inv_ids:
                        continue
                    if mat_id and mat_id in local_mat_ids:
                        continue

                    sap_key = (mat_id, inv_num)
                    if sap_key in seen_sap_keys:
                        continue
                    seen_sap_keys.add(sap_key)

                    raw_serial = sap_item.get("long_serial_number") or sap_item.get("serial_number")
                    clean_serial = raw_serial.strip() if isinstance(raw_serial, str) else raw_serial
                    final_serial = clean_serial if clean_serial else None

                    sap_items_to_add.append(
                        InventorizationItem(
                            session_id=0,
                            asset_id=None,
                            material_id=sap_item.get("material_id"),
                            asset_name=sap_item.get("base_material_name"),
                            is_checked=False,
                            serial_number=final_serial,
                            inventory_id=sap_item.get("inventory_number"),
                            quantity=int(sap_item.get("quantity", 1)) if sap_item.get("quantity") else 1,
                            quantity_fact=None,
                        )
                    )
        except Exception as e:
            logger.error(f"[SAP INVENTORY] Ошибка при запросе SAP-активов: {e}", exc_info=True)

    # === 5. ИТОГОВЫЙ СПИСОК ===
    items = [
        InventorizationItem(
            session_id=0,
            asset_id=a.asset_id,
            material_id=a.material_id,
            asset_name=a.name,
            is_checked=False,
            serial_number=a.serial_number,
            inventory_id=a.inventory_id,
            quantity=a.quantity,
            quantity_fact=None,
        )
        for a in assets
    ]
    items.extend(sap_items_to_add)

    if not items:
        logger.debug(
            f"[INVENTORY] Пропуск (dept={department_code}, classes={material_classes}, types={asset_type_ids}): нет активов."
        )
        return None

    # === 6. СОЗДАНИЕ СЕССИИ ===
    # asset_type_id — одно значение. Если типов несколько → None
    session_asset_type_id = asset_type_ids[0] if asset_type_ids and len(asset_type_ids) == 1 else None

    session = InventorizationSession(
        asset_type_id=session_asset_type_id,
        department_codes=department_code,
        department_name=department_name_value,
        department_shortname=department_shortname_value,
        material_class_name=material_class_name_value,
        material_class_code=material_class_code_value,
        asset_type_display_name=asset_type_display_name_value,
        asset_type_name=session_asset_type_name,     # БЕЗ кавычек, короткая строка
        asset_type_en_name=asset_type_en_name,       # БЕЗ кавычек
        status=initial_status,
        created_by=creator_employee_id,
        start_date=start_date,
        end_date=end_date,
        subject_to_inventory=subject_to_inventory
    )
    db.add(session)
    await db.flush()

    for item in items:
        item.session_id = session.session_id
    db.add_all(items)
    await db.flush()

    # === 7. УВЕДОМЛЕНИЯ И ПЛАНИРОВЩИК ===
    asset_ids = [i.asset_id for i in items if i.asset_id is not None]
    if asset_ids and initial_status == InventorizationStatus.IN_PROGRESS:
        employees_result = await db.execute(
            select(distinct(AssetAssignment.employee_id)).where(
                AssetAssignment.asset_id.in_(asset_ids),
                AssetAssignment.end_date.is_(None),
            )
        )
        for (emp_id,) in employees_result.all():
            await notify_inventory_started(
                db=db,
                employee_id=emp_id,
                session_id=session.session_id,
                initiator_id=creator_employee_id,
            )

    now = datetime.now()
    if start_date and start_date > now and initial_status == InventorizationStatus.PENDING:
        async_scheduler.add_job(
            start_inventory_session_job, trigger=DateTrigger(run_date=start_date),
            args=[session.session_id],
            id=f"inventory_start_{session.session_id}", replace_existing=True,
            name=f"Start inventory session {session.session_id}",
        )
    if end_date and end_date > now:
        async_scheduler.add_job(
            complete_inventory_session_job, trigger=DateTrigger(run_date=end_date),
            args=[session.session_id],
            id=f"inventory_end_{session.session_id}", replace_existing=True,
            name=f"Complete inventory session {session.session_id}",
        )

    await db.commit()
    await db.refresh(session)
    return session

async def migrate_asset_type_name_to_separate_columns(
        db: AsyncSession,
) -> dict:
    """
    Миграция старых записей InventorizationSession:
    заполняет новые столбцы department_name, department_shortname,
    material_class_name, material_class_code, asset_type_display_name
    на основе связанных данных и парсинга старого поля asset_type_name.
    """
    result = await db.execute(select(InventorizationSession))
    sessions = result.scalars().all()

    total = len(sessions)
    updated = 0
    skipped = 0
    errors = 0

    for session in sessions:
        try:
            # 1. Проверяем, есть ли вообще упоминание класса в старой строке
            has_class_in_old = session.asset_type_name and "Код класса:" in session.asset_type_name

            # 2. Условие пропуска: основные поля заполнены, И (если класс был в старой строке, то он тоже заполнен)
            if (
                    session.department_name
                    and session.department_shortname
                    and session.asset_type_display_name
                    and (not has_class_in_old or (session.material_class_code and session.material_class_name))
            ):
                skipped += 1
                continue

            changed = False

            # === 1. Заполняем department_name и department_shortname ===
            if session.department_codes and (not session.department_name or not session.department_shortname):
                first_code = session.department_codes.split(",")[0].strip().upper()
                if first_code:
                    dept_result = await db.execute(
                        select(SapDepartment).where(SapDepartment.department_code == first_code)
                    )
                    sap_dept = dept_result.scalar_one_or_none()
                    if sap_dept:
                        if not session.department_name:
                            session.department_name = sap_dept.department_name
                            changed = True
                        if not session.department_shortname:
                            session.department_shortname = sap_dept.department_shortname
                            changed = True

            # === 2. Заполняем material_class_name и material_class_code ===
            # Делаем это только если класс действительно присутствовал в старой строке
            if session.asset_type_name and has_class_in_old:
                # Пытаемся извлечь код класса, если его еще нет
                if not session.material_class_code:
                    code_match = re.search(r"Код класса:\s*([A-Za-z0-9]+)", session.asset_type_name)
                    if code_match:
                        session.material_class_code = code_match.group(1).strip()
                        changed = True

                # Если код класса есть (или только что извлекли), ищем название, если его нет
                if session.material_class_code and not session.material_class_name:
                    mc_result = await db.execute(
                        select(SapMaterialClass).where(
                            SapMaterialClass.material_class == session.material_class_code
                        )
                    )
                    sap_mc = mc_result.scalar_one_or_none()
                    if sap_mc:
                        session.material_class_name = sap_mc.material_class_name
                        changed = True

            # === 3. Заполняем asset_type_display_name ===
            if session.asset_type_id is not None and not session.asset_type_display_name:
                if session.asset_type_id == 0:
                    session.asset_type_display_name = "Без типа"
                    changed = True
                else:
                    at_result = await db.execute(
                        select(AssetType).where(AssetType.asset_type_id == session.asset_type_id)
                    )
                    asset_type = at_result.scalar_one_or_none()
                    if asset_type:
                        session.asset_type_display_name = asset_type.name
                        changed = True

            if changed:
                updated += 1
            else:
                skipped += 1

        except Exception as e:
            logger.error(f"[MIGRATION] Ошибка при обработке сессии {session.session_id}: {e}", exc_info=True)
            errors += 1

    await db.commit()

    logger.info(
        f"[MIGRATION] Завершена миграция asset_type_name: "
        f"всего={total}, обновлено={updated}, пропущено={skipped}, ошибок={errors}"
    )

    return {
        "total": total,
        "updated": updated,
        "skipped": skipped,
        "errors": errors,
    }

async def check_inventory_item(
        db: AsyncSession,
        session_id: int,
        asset_id: Optional[int] = None,
        material_id: Optional[str] = None,
        checked_by: str = None, # Сделал без дефолта, так как он обязателен из роутера
        quantity_fact: Optional[int] = None,
) -> bool:
    # quantity_fact не может быть меньше 0
    if quantity_fact is not None and quantity_fact < 0:
        raise ValueError("quantity_fact не может быть меньше 0")

    # должен быть указан хотя бы один идентификатор
    if asset_id is None and material_id is None:
        raise ValueError("Необходимо указать либо asset_id, либо material_id")

    # сессия не должна быть completed
    session = await get_inventory_session_by_id(db, session_id)
    if not session:
        return False
    if session.status == InventorizationStatus.COMPLETED:
        raise ValueError("Сессия уже завершена. Изменять items нельзя.")

    # Динамически формируем условия поиска
    conditions = [InventorizationItem.session_id == session_id]

    if asset_id is not None:
        conditions.append(InventorizationItem.asset_id == asset_id)
    elif material_id is not None:
        conditions.append(InventorizationItem.material_id == material_id)

    result = await db.execute(
        select(InventorizationItem).where(*conditions)
    )
    item = result.scalar_one_or_none()

    if item:
        item.is_checked = True
        item.quantity_fact = quantity_fact
        item.checked_by = checked_by
        await db.commit()
        return True

    return False

async def update_inventory_item_note(
        db: AsyncSession,
        session_id: int,
        inventorization_id: int,
        note: Optional[str],
) -> bool:
    """Обновить примечание к элементу инвентаризации."""
    result = await db.execute(
        select(InventorizationItem).where(
            InventorizationItem.inventorization_id == inventorization_id,
            InventorizationItem.session_id == session_id
        )
    )
    item = result.scalar_one_or_none()

    if not item:
        return False

    item.note = note
    await db.commit()
    return True

async def complete_inventory_session(db: AsyncSession, session_id: int, updated_by: str) -> Optional[InventorizationSession]:
    session = await get_inventory_session_by_id(db, session_id)
    if not session:
        raise ValueError("Сессия не найдена.")
    if session.status == InventorizationStatus.COMPLETED:
        raise ValueError("Сессия уже завершена.")

    # Обновляем количества в активах
    result = await db.execute(
        select(InventorizationItem).where(
            InventorizationItem.session_id == session_id,
            InventorizationItem.is_checked == True,
            InventorizationItem.quantity_fact.isnot(None)
        )
    )
    checked_items = result.scalars().all()

    for item in checked_items:
        await db.execute(
            update(Asset)
            .where(Asset.asset_id == item.asset_id)
            .values(quantity=item.quantity_fact, updated_by=updated_by)
        )

    # Меняем статус сессии
    session.status = InventorizationStatus.COMPLETED
    session.end_date = datetime.now()

    # Находим всех ответственных для уведомлений
    result_assets = await db.execute(
        select(InventorizationItem.asset_id).where(InventorizationItem.session_id == session_id)
    )
    asset_ids = [row[0] for row in result_assets.all()]

    responsible_employees = []
    if asset_ids:
        employees_result = await db.execute(
            select(distinct(AssetAssignment.employee_id)).where(
                AssetAssignment.asset_id.in_(asset_ids),
                AssetAssignment.end_date.is_(None)  # Только активные назначения
            )
        )
        responsible_employees = [row[0] for row in employees_result.all()]

    # Создаем уведомления (они пока только в состоянии flush)
    for emp_id in responsible_employees:
        await notify_inventory_completed(
            db=db,
            employee_id=emp_id,
            session_id=session_id,
            initiator_id=updated_by,
        )

    if not responsible_employees:
        logger.debug(f"Ответственные не найдены для сессии {session.session_id}. Уведомляем создателя.")
        await notify_inventory_completed(
            db=db,
            employee_id=updated_by,
            session_id=session.session_id,
            initiator_id=updated_by,
        )

    # Сохраняем и сессию, и созданные уведомления в БД!
    await db.commit()

    # Обновляем объект сессии для возврата
    await db.refresh(session)
    return session

async def get_inventorization_report(
        db: AsyncSession,
        session_id: int,
) -> Optional[dict]:
    """Получить сводный отчёт по сессии инвентаризации."""
    session = await get_inventory_session_by_id(db, session_id)
    if not session:
        return None

    result = await db.execute(
        select(InventorizationItem).where(
            InventorizationItem.session_id == session_id
        )
    )
    items = result.scalars().all()

    total = len(items)
    checked = sum(1 for i in items if i.is_checked)
    unchecked = total - checked

    matches = 0
    discrepancies = 0
    surplus = 0
    missing = 0

    for item in items:
        if not item.is_checked:
            continue
        if item.quantity_fact is None:
            continue

        if item.quantity == item.quantity_fact:
            matches += 1
        else:
            discrepancies += 1
            if item.quantity_fact > (item.quantity or 0):
                surplus += 1
            else:
                missing += 1

    progress = (checked / total * 100) if total > 0 else 0.0

    return {
        "session_id": session.session_id,
        "asset_type_id": session.asset_type_id,
        "asset_type_name": session.asset_type_name,
        "status": session.status,
        "created_at": session.created_at,
        "start_date": session.start_date,
        "end_date": session.end_date,
        "total_items": total,
        "checked_items": checked,
        "unchecked_items": unchecked,
        "progress_percent": round(progress, 2),
        "matches_count": matches,
        "discrepancies_count": discrepancies,
        "surplus_count": surplus,
        "missing_count": missing,
        "not_checked_count": unchecked,
    }

async def get_inventorization_discrepancies(
        db: AsyncSession,
        session_id: int,
) -> Optional[dict]:
    """Получить список расхождений по сессии."""
    session = await get_inventory_session_by_id(db, session_id)
    if not session:
        return None

    result = await db.execute(
        select(InventorizationItem).where(
            InventorizationItem.session_id == session_id
        )
    )
    items = result.scalars().all()

    discrepancies = []
    for item in items:
        # Пропускаем полностью совпадающие
        if item.is_checked and item.quantity == item.quantity_fact:
            continue

        # Определяем тип расхождения
        if not item.is_checked:
            discrepancy_type = "not_checked"
            difference = None
        elif item.quantity_fact is None:
            discrepancy_type = "not_checked"
            difference = None
        elif item.quantity_fact > (item.quantity or 0):
            discrepancy_type = "surplus"
            difference = item.quantity_fact - (item.quantity or 0)
        elif item.quantity_fact < (item.quantity or 0):
            discrepancy_type = "missing"
            difference = item.quantity_fact - (item.quantity or 0)
        else:
            continue

        discrepancies.append({
            "inventorization_id": item.inventorization_id,
            "asset_id": item.asset_id,
            "asset_name": item.asset_name,
            "serial_number": item.serial_number,
            "quantity": item.quantity,
            "quantity_fact": item.quantity_fact,
            "difference": difference,
            "discrepancy_type": discrepancy_type,
        })

    return {
        "session_id": session_id,
        "total_discrepancies": len(discrepancies),
        "items": discrepancies,
    }

async def delete_inventorization_session(db: AsyncSession, session_id: int) -> Optional[InventorizationSession]:
    obj = await get_inventory_session_by_id(db, session_id)
    if not obj:
        return None

    # Удаляем запланированные задачи из APScheduler
    job_id_start = f"inventory_start_{session_id}"
    job_id_end = f"inventory_end_{session_id}"

    if async_scheduler.get_job(job_id_start):
        async_scheduler.remove_job(job_id_start)
        logger.info(f"[INVENTORY SCHEDULER] Удалена задача запуска сессии {session_id}")

    if async_scheduler.get_job(job_id_end):
        async_scheduler.remove_job(job_id_end)
        logger.info(f"[INVENTORY SCHEDULER] Удалена задача завершения сессии {session_id}")


    # Сначала удаляем все связанные элементы (items)
    # Используем прямой DELETE-запрос для эффективности
    await db.execute(
        delete(InventorizationItem).where(InventorizationItem.session_id == session_id)
    )
    await db.delete(obj)
    await db.commit()
    return obj

async def export_inventory_session_to_excel(
        db: AsyncSession,
        session_id: int
) -> StreamingResponse:
    """Экспортировать сессию инвентаризации в Excel файл с расширенной статистикой."""
    session = await get_inventory_session_by_id(db, session_id)
    if not session:
        raise ValueError("Сессия не найдена")

    # Получаем все элементы сессии
    result = await db.execute(
        select(InventorizationItem)
        .where(InventorizationItem.session_id == session_id)
        .options(selectinload(InventorizationItem.checked_employee))
        .order_by(InventorizationItem.inventorization_id)
    )
    items = result.scalars().all()

    # Расчет сводной статистики
    total_assets = len(items)
    checked_assets = sum(1 for item in items if item.is_checked)
    dept_codes_str = session.department_codes if session.department_codes else "Не указаны"

    # Ru label for status
    ru_status = InventorizationStatus.get_ru_label(session.status)

    # Создаем Excel файл
    wb = Workbook()
    ws = wb.active
    ws.title = "Инвентаризация"

    # Заголовок с информацией о сессии
    ws['A1'] = "Сессия инвентаризации"
    ws['A1'].font = ws['A1'].font.copy(bold=True, size=14)

    ws['A3'] = "ID сессии:"
    ws['B3'] = session.session_id
    ws['A4'] = "Тип актива:"
    ws['B4'] = session.asset_type_name or "Не указан"
    ws['A5'] = "Статус:"
    ws['B5'] = ru_status
    ws['A6'] = "Дата создания:"
    ws['B6'] = session.created_at.strftime("%Y-%m-%d %H:%M:%S") if session.created_at else ""
    ws['A7'] = "Дата начала:"
    ws['B7'] = session.start_date.strftime("%Y-%m-%d %H:%M:%S") if session.start_date else ""
    ws['A8'] = "Дата окончания:"
    ws['B8'] = session.end_date.strftime("%Y-%m-%d %H:%M:%S") if session.end_date else ""

    # Добавляем строки со статистикой
    ws['A9'] = "Коды департаментов:"
    ws['B9'] = dept_codes_str
    ws['A10'] = "Всего активов в сессии:"
    ws['B10'] = total_assets
    ws['A11'] = "Проверено активов:"
    ws['B11'] = checked_assets

    # Заголовки таблицы (сдвинуты вниз на 3 строки, было 10, стало 13)
    headers = [
        "ID",
        "ID актива / Material ID",  # Немного уточнил название заголовка
        "Название актива",
        "Серийный номер",
        "Инвентарный номер",
        "Учетное кол-во",
        "Фактическое кол-во",
        "Проверено",
        "Проверил",
        "Разница"
    ]

    start_row = 13  # начало таблицы
    for col, header in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=col, value=header)
        cell.font = cell.font.copy(bold=True)
        cell.fill = cell.fill.copy(fgColor="D3D3D3")

    # Данные элементов
    for idx, item in enumerate(items, start=start_row + 1):
        ws.cell(row=idx, column=1, value=item.inventorization_id)
        # Красивый вывод: либо ID актива, либо пометка SAP + material_id
        ws.cell(row=idx, column=2, value=item.asset_id if item.asset_id else f"SAP ({item.material_id})")
        ws.cell(row=idx, column=3, value=item.asset_name)
        ws.cell(row=idx, column=4, value=item.serial_number or "")
        ws.cell(row=idx, column=5, value=item.inventory_id or "")
        ws.cell(row=idx, column=6, value=item.quantity)
        ws.cell(row=idx, column=7, value=item.quantity_fact if item.quantity_fact is not None else "")
        ws.cell(row=idx, column=8, value="Да" if item.is_checked else "Нет")

        # Проверяющий сотрудник
        checked_by_name = ""
        if item.checked_employee:
            checked_by_name = f"{item.checked_employee.last_name} {item.checked_employee.first_name} {item.checked_employee.middle_name or ''}".strip()
        elif item.checked_by:
            checked_by_name = item.checked_by
        ws.cell(row=idx, column=9, value=checked_by_name)

        # Разница
        if item.quantity_fact is not None and item.quantity is not None:
            difference = item.quantity_fact - item.quantity
            ws.cell(row=idx, column=10, value=difference)
        else:
            ws.cell(row=idx, column=10, value="")

    # Автоматическая ширина колонок
    for column in ws.columns:
        max_length = 0
        column_letter = column[0].column_letter
        for cell in column:
            try:
                if len(str(cell.value)) > max_length:
                    max_length = len(str(cell.value))
            except:
                pass
        adjusted_width = min(max_length + 2, 50)
        ws.column_dimensions[column_letter].width = adjusted_width

    # Сохраняем в буфер
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    # Формируем имя файла
    filename = f"inventory_session_{session_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )