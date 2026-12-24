import io
import re
import asyncio
from datetime import datetime, date
from typing import Optional, Sequence, Tuple, List, Dict, Any
from openpyxl import load_workbook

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
from app.services.auth.permission_checker import Role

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
        is_get_full: bool = False,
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
        current_user_role: Optional[str] = None,
        is_hard_search: Optional[bool] = False,
) -> dict:
    from sqlalchemy.orm import aliased

    CreatorEmployee = aliased(Employee, name="creator_emp")
    ClosedByEmployee = aliased(Employee, name="closed_by_emp")

    query = (
        select(
            InventorizationSession,
            func.concat_ws(
                ' ', CreatorEmployee.last_name, CreatorEmployee.first_name, CreatorEmployee.middle_name,
            ).label("creator_full_name"),
            func.concat_ws(
                ' ', ClosedByEmployee.last_name, ClosedByEmployee.first_name, ClosedByEmployee.middle_name,
            ).label("closed_by_full_name"),
        )
        .outerjoin(CreatorEmployee, InventorizationSession.created_by == CreatorEmployee.employee_id)
        .outerjoin(ClosedByEmployee, InventorizationSession.closed_by == ClosedByEmployee.employee_id)
    )

    # === ФИЛЬТР ПО РОЛИ СОЗДАТЕЛЯ В ЗАВИСИМОСТИ ОТ РОЛИ ТЕКУЩЕГО ПОЛЬЗОВАТЕЛЯ ===
    if current_user_role:
        if current_user_role == Role.ADMIN:
            pass  # ADMIN видит все сессии
        elif current_user_role == Role.INVENTORY_COMMISSION:
            # INVENTORY_COMMISSION видит только сессии, созданные INVENTORY_COMMISSION
            query = query.where(InventorizationSession.created_by_role == Role.INVENTORY_COMMISSION)
        elif current_user_role == Role.ASSETS_MANAGER:
            # ASSETS_MANAGER видит только сессии, созданные ASSETS_MANAGER
            query = query.where(InventorizationSession.created_by_role == Role.ASSETS_MANAGER)
        elif current_user_role == Role.ASSET_RESPONSIBLE:
            # ASSET_RESPONSIBLE видит как MANAGER (только сессии ASSETS_MANAGER)
            query = query.where(InventorizationSession.created_by_role == Role.ASSETS_MANAGER)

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
            if is_hard_search:
                item_exists_query = item_exists_query.where(InventorizationItem.serial_number == serial_number)
            else:
                item_exists_query = item_exists_query.where(
                    InventorizationItem.serial_number.ilike(f"%{serial_number}%"))
        if inventory_id:
            if is_hard_search:
                item_exists_query = item_exists_query.where(InventorizationItem.inventory_id == inventory_id)
            else:
                item_exists_query = item_exists_query.where(InventorizationItem.inventory_id.ilike(f"%{inventory_id}%"))
        if material_id:
            if is_hard_search:
                item_exists_query = item_exists_query.where(InventorizationItem.material_id == material_id)
            else:
                item_exists_query = item_exists_query.where(InventorizationItem.material_id.ilike(f"%{material_id}%"))

        query = query.where(item_exists_query.exists())

    count_query = select(func.count()).select_from(query.subquery())
    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    offset = (page - 1) * page_size
    query = (
        query
        .order_by(InventorizationSession.session_id.desc())
    )

    if not is_get_full:
        query = query.offset(offset).limit(page_size)

    result = await db.execute(query)
    rows = result.all()

    # === НОВОЕ: ЗАГРУЖАЕМ ДЕПАРТАМЕНТЫ ОДНИМ ЗАПРОСОМ ===
    all_codes: set[str] = set()
    for row in rows:
        session = row[0]
        if session.department_codes:
            for code in session.department_codes.split(","):
                c = code.strip().upper()
                if c:
                    all_codes.add(c)

    departments_map: Dict[str, dict] = {}
    if all_codes:
        dept_result = await db.execute(
            select(SapDepartment).where(SapDepartment.department_code.in_(all_codes))
        )
        for dept in dept_result.scalars().all():
            departments_map[dept.department_code] = {
                "name": dept.department_name,
                "shortname": dept.department_shortname,
            }

    # === НОВОЕ: Загружаем классы материалов ОДНИМ запросом ===
    all_class_codes: set[str] = set()
    for row in rows:
        session = row[0]
        if session.material_class_code:
            # В БД код может быть: "R1001000" или "R1001000,R1004000,..."
            for code in session.material_class_code.split(","):
                c = code.strip()
                if c:
                    all_class_codes.add(c)

    material_classes_map: Dict[str, dict] = {}
    if all_class_codes:
        mc_result = await db.execute(
            select(SapMaterialClass).where(SapMaterialClass.material_class.in_(all_class_codes))
        )
        for mc in mc_result.scalars().all():
            material_classes_map[mc.material_class] = {
                "name": mc.material_class_name,
                "shortname": mc.material_class_short,
            }

    # === НОВОЕ: Загружаем ТИПЫ АКТИВОВ одним запросом ===
    all_type_ids: set[int] = set()
    for row in rows:
        session = row[0]
        # из нового поля asset_type_ids (",".join)
        if session.asset_type_ids:
            for tid in session.asset_type_ids.split(","):
                tid = tid.strip()
                if tid:
                    try:
                        all_type_ids.add(int(tid))
                    except ValueError:
                        pass
        # fallback: если поле пустое, но есть asset_type_id (одно)
        elif session.asset_type_id is not None:
            all_type_ids.add(session.asset_type_id)

    asset_types_map: Dict[int, dict] = {}
    if all_type_ids:
        at_result = await db.execute(
            select(AssetType).where(AssetType.asset_type_id.in_(all_type_ids))
        )
        for at in at_result.scalars().all():
            asset_types_map[at.asset_type_id] = {
                "name": at.name,
                "name_en": at.en_name,
            }

    status_map = {
        "pending": "Ожидает начала",
        "in_progress": "В работе",
        "completed": "Завершена",
    }
    sessions_data = []
    for row in rows:
        session = row[0]
        creator_full_name = row[1]
        closed_by_full_name = row[2]

        # === НОВОЕ: СПИСОК ДЕПАРТАМЕНТОВ ===
        departments_list: List[dict] = []
        if session.department_codes:
            for code in session.department_codes.split(","):
                c = code.strip().upper()
                if not c:
                    continue
                info = departments_map.get(c, {})
                departments_list.append({
                    "code": c,
                    "name": info.get("name"),
                    "shortname": info.get("shortname"),
                })

        # === НОВОЕ: Список классов материалов ===
        material_classes_list: List[dict] = []
        if session.material_class_code:
            for code in session.material_class_code.split(","):
                c = code.strip()
                if not c:
                    continue
                info = material_classes_map.get(c, {})
                material_classes_list.append({
                    "code": c,
                    "name": info.get("name"),
                    "shortname": info.get("shortname"),
                    "display": info.get("name") or info.get("shortname") or c,
                })

        # === НОВОЕ: Список типов активов ===
        asset_types_list: List[dict] = []
        type_ids_raw = session.asset_type_ids
        if not type_ids_raw and session.asset_type_id is not None:
            type_ids_raw = str(session.asset_type_id)

        if type_ids_raw:
            for tid_str in type_ids_raw.split(","):
                tid_str = tid_str.strip()
                if not tid_str:
                    continue
                try:
                    tid_int = int(tid_str)
                except ValueError:
                    continue
                info = asset_types_map.get(tid_int, {})
                asset_types_list.append({
                    "id": tid_int,
                    "code": tid_str,
                    "name": info.get("name"),
                    "name_en": info.get("name_en"),
                    "display": info.get("name") or info.get("name_en") or tid_str,
                })

        sessions_data.append({
            "session_id": session.session_id,
            "asset_type_id": session.asset_type_id,

            # === старые поля (для обратной совместимости) ===
            "department_codes": session.department_codes,
            "department_name": session.department_name,
            "department_shortname": session.department_shortname,

            # === НОВОЕ: полный список ===
            "departments": departments_list,

            # === НОВОЕ ===
            "material_classes": material_classes_list,
            "material_classes_count": len(material_classes_list),
            "material_class_display": ", ".join(
                (m.get("name") or m.get("code")) for m in material_classes_list
            ) if material_classes_list else None,

            # === НОВОЕ ===
            "asset_types": asset_types_list,
            "asset_types_count": len(asset_types_list),
            "asset_type_display": ", ".join(
                t.get("display") or t.get("code") for t in asset_types_list
            ) if asset_types_list else None,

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
            "closed_by": session.closed_by,
            "closed_by_full_name": closed_by_full_name,
            "subject_to_inventory": session.subject_to_inventory,
        })

    if not is_get_full:
        total_pages = (total + page_size - 1) // page_size if total > 0 else 0
    else:
        total_pages = 1
        page_size = total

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
        is_get_full: bool = False,
        material_id: Optional[str] = None,
        name: Optional[str] = None,
        serial_number: Optional[str] = None,
        inventory_id: Optional[str] = None,
        is_checked: Optional[str] = None,
        is_hard_search: Optional[bool] = False
) -> Tuple[Sequence[InventorizationItem], int]:
    """Получить элементы сессии инвентаризации с пагинацией. Возвращает (items, total_count)"""

    conditions = [InventorizationItem.session_id == session_id]

    if material_id:
        if is_hard_search:
            conditions.append(InventorizationItem.material_id == material_id)
        else:
            conditions.append(InventorizationItem.material_id.ilike(f"%{material_id}%"))
    if name:
        conditions.append(InventorizationItem.asset_name.ilike(f"%{name}%"))
    if serial_number:
        if is_hard_search:
            conditions.append(InventorizationItem.serial_number == serial_number)
        else:
            conditions.append(InventorizationItem.serial_number.ilike(f"%{serial_number}%"))
    if inventory_id:
        if is_hard_search:
            conditions.append(InventorizationItem.inventory_id == inventory_id)
        else:
            conditions.append(InventorizationItem.inventory_id.ilike(f"%{inventory_id}%"))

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
    # offset = (page - 1) * page_size
    # items_query = (
    #     select(InventorizationItem)
    #     .where(*conditions)
    #     .options(
    #         # === ДОБАВЛЕНО: Явная загрузка данных сотрудника ===
    #         selectinload(InventorizationItem.checked_employee)
    #     )
    #     .order_by(InventorizationItem.inventorization_id) # Добавляем порядок для стабильной пагинации
    #     .offset(offset)
    #     .limit(page_size)
    # )

    offset = (page - 1) * page_size
    items_query = (
        select(InventorizationItem)
        .where(*conditions)
        .options(
            # === ДОБАВЛЕНО: Явная загрузка данных сотрудника ===
            selectinload(InventorizationItem.checked_employee)
        )
        .order_by(InventorizationItem.inventorization_id)  # Добавляем порядок для стабильной пагинации
    )

    if not is_get_full:
        items_query = items_query.offset(offset).limit(page_size)

    items_result = await db.execute(items_query)
    items = items_result.scalars().all()

    return items, total


# Создание сессий
async def create_inventory_sessions(
        db: AsyncSession,
        asset_type_ids: Optional[List[int]] = None,
        department_codes: Optional[List[str]] = None,
        material_classes: Optional[List[str]] = None,
        creator_employee_id: Optional[str] = None,
        creator_role: Optional[str] = None,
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
            creator_role=creator_role,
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


async def _create_single_inventory_session(
        db: AsyncSession,
        asset_type_ids: Optional[List[int]],
        department_code: Optional[str],
        material_classes: Optional[List[str]],
        creator_employee_id: Optional[str],
        creator_role: Optional[str],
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
    asset_type_ids_value: Optional[str] = None  # ← НОВОЕ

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
        # Все ID через запятую
        asset_type_ids_value = ",".join(str(at_id) for at_id in asset_type_ids)

        if len(asset_type_ids) == 1:
            at_result = await db.execute(
                select(AssetType).where(AssetType.asset_type_id == asset_type_ids[0])
            )
            at = at_result.scalar_one_or_none()
            if at:
                asset_type_display_name_value = at.name
                asset_type_en_name = at.en_name or "unknown_type"
        else:
            # Несколько типов — display name "Типов: N"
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
            sap_material_class_param = ";".join(material_classes) if material_classes else None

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
                    material_class=sap_material_class_param,  # ← все классы через ';'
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
        asset_type_ids=asset_type_ids_value,
        department_codes=department_code,
        department_name=department_name_value,
        department_shortname=department_shortname_value,
        material_class_name=material_class_name_value,
        material_class_code=material_class_code_value,
        asset_type_display_name=asset_type_display_name_value,
        asset_type_name=session_asset_type_name,
        asset_type_en_name=asset_type_en_name,
        status=initial_status,
        created_by=creator_employee_id,
        created_by_role=creator_role,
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
        checked_by: str = None,  # Сделал без дефолта, так как он обязателен из роутера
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

    if item and item.is_checked == False:
        item.is_checked = True
        item.quantity_fact = quantity_fact
        item.checked_by = checked_by
        item.checked_at = datetime.now()
        await db.commit()
        return True
    elif item and item.is_checked == True:
        raise ValueError("Данный актив уже проверен!")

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


async def complete_inventory_session(db: AsyncSession, session_id: int, closed_by: str) -> Optional[
    InventorizationSession]:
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
            .values(quantity=item.quantity_fact, updated_by=closed_by)
        )

    # Меняем статус сессии
    session.status = InventorizationStatus.COMPLETED
    session.end_date = datetime.now()
    session.closed_by = closed_by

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
            initiator_id=closed_by,
        )

    if not responsible_employees:
        logger.debug(f"Ответственные не найдены для сессии {session.session_id}. Уведомляем создателя.")
        await notify_inventory_completed(
            db=db,
            employee_id=closed_by,
            session_id=session.session_id,
            initiator_id=closed_by,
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


async def _get_mvz_map_for_items(
        items: List,
        subject_to_inventory: Optional[bool] = None,
        batch_size: int = 1000,
        max_concurrent: int = 5,
        retries: int = 2,
        page_size: int = 1000,
) -> Dict[str, Dict[str, Optional[str]]]:
    """
    Для каждого item с material_id запрашивает SAP и возвращает:
    {material_id: {"code": ..., "name": ..., "shortname": ..., "found": bool}}

    - Уникальные material_id (кэш по ключу — не дёргаем SAP повторно).
    - Batch-запросы: по `batch_size` material_id в одном запросе
      (`material_id=id1; id2; ...`) — ускоряет в ~50 раз.
    - Параллельные батчи (max_concurrent — одновременно не более N).
    - Fallback: если батч вернул пусто — поштучно по каждому material_id
      (на случай, если SAP не поддерживает `;` для `material_id`).
    - Retry на сетевые ошибки / пустой ответ.

    Параметры:
    - subject_to_inventory:
        * None  → "ALL"      (не фильтровать)
        * True  → "NOT_NULLS" (только с галочкой инвентаризации)
        * False → "NULLS"    (только без галочки)
    - batch_size: сколько material_id в одном SAP-запросе (50 — безопасно).
    - max_concurrent: сколько батчей параллельно (5 — безопасно для SAP).
    - retries: число повторов при ошибке/пустом ответе.
    - page_size: сколько записей запрашивать за раз (должно быть >= batch_size).
    """
    from app.services.assets.asset_list_service import fetch_sap_materials

    # === 1. Уникальные material_id ===
    unique_material_ids: List[str] = []
    seen: set = set()
    for item in items:
        raw = getattr(item, "material_id", None)
        if not raw:
            continue
        mid = str(raw).strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        unique_material_ids.append(mid)

    mvz_map: Dict[str, Dict[str, Optional[str]]] = {}
    if not unique_material_ids:
        logger.info("[EXCEL EXPORT] Нет material_id — МВЗ не запрашиваем")
        return mvz_map

    # === 2. subject_mode ===
    if subject_to_inventory is None:
        subject_mode = "ALL"
    elif subject_to_inventory:
        subject_mode = "NOT_NULLS"
    else:
        subject_mode = "NULLS"

    logger.info(
        f"[EXCEL EXPORT] Запрос МВЗ для {len(unique_material_ids)} уник. material_id "
        f"(batch_size={batch_size}, parallel={max_concurrent}, subject_mode={subject_mode})"
    )

    # === 3. Разбиваем на батчи ===
    batches: List[List[str]] = [
        unique_material_ids[i:i + batch_size]
        for i in range(0, len(unique_material_ids), batch_size)
    ]

    # === 4. Ограничитель параллельности + счётчики ===
    semaphore = asyncio.Semaphore(max_concurrent)
    processed_batches = 0
    found_count = 0
    progress_lock = asyncio.Lock()

    async def _log_progress():
        nonlocal processed_batches
        async with progress_lock:
            processed_batches += 1
            if processed_batches % 5 == 0 or processed_batches == len(batches):
                logger.info(
                    f"[EXCEL EXPORT] МВЗ (батчи): обработано "
                    f"{processed_batches}/{len(batches)}, найдено {found_count}"
                )

    async def _parse_response(sap_response, expected_ids: List[str]) -> Dict[str, Dict[str, Optional[str]]]:
        """Парсит SAP-ответ и возвращает {material_id: mvz_info} для найденных."""
        result: Dict[str, Dict[str, Optional[str]]] = {}
        data = (sap_response.get("response") or {}).get("data") or []
        expected_set = set(expected_ids)
        for sap_item in data:
            mid = str(sap_item.get("material_id", "")).strip()
            if mid in expected_set and mid not in result:
                result[mid] = {
                    # Ответственное МВЗ (уже есть)
                    "code": sap_item.get("cost_center_code_from"),
                    "name": sap_item.get("cost_center_name_from"),
                    "shortname": sap_item.get("cost_center_shortname_from"),

                    # МВЗ Пользователя (НОВОЕ)
                    "user_code": sap_item.get("cost_center_code"),
                    "user_name": sap_item.get("cost_center_name"),
                    "user_shortname": sap_item.get("cost_center_shortname"),

                    "found": True,
                }
        return result

    async def _fetch_one(mid: str, mode: str) -> dict[str, bool | Any] | dict[str, bool | None]:
        """Поштучный запрос (fallback)."""
        try:
            sap_response = await fetch_sap_materials(
                offset=0,
                page_size=10,
                material_id=mid,
            )
            data = (sap_response.get("response") or {}).get("data") or []
            if data:
                sap_item = data[0]
                return {
                    "code": sap_item.get("cost_center_code_from"),
                    "name": sap_item.get("cost_center_name_from"),
                    "shortname": sap_item.get("cost_center_shortname_from"),

                    # МВЗ Пользователя (НОВОЕ)
                    "user_code": sap_item.get("cost_center_code"),
                    "user_name": sap_item.get("cost_center_name"),
                    "user_shortname": sap_item.get("cost_center_shortname"),

                    "found": True,
                }
        except Exception as e:
            logger.warning(f"[EXCEL EXPORT] fallback ошибка material_id={mid}: {e}")
        return {"code": None, "name": None, "shortname": None, "found": False}

    async def _fetch_batch(batch: List[str]) -> Dict[str, Dict[str, Optional[str]]]:
        """Один batch-запрос к SAP с fallback на поштучно и ретраями."""
        nonlocal found_count

        async with semaphore:
            batch_param = ";".join(batch)
            last_error: Optional[str] = None

            for attempt in range(1, retries + 2):  # 1 + retries
                try:
                    sap_response = await fetch_sap_materials(
                        offset=0,
                        page_size=max(page_size, len(batch)),
                        material_id=batch_param,
                    )

                    if not sap_response.get("success"):
                        last_error = f"success=false, response={sap_response}"
                        if attempt <= retries:
                            await asyncio.sleep(0.3 * attempt)
                            continue
                        break

                    batch_map = await _parse_response(sap_response, batch)

                    if batch_map:
                        async with progress_lock:
                            found_count += len(batch_map)
                        await _log_progress()
                        return batch_map

                    # === Батч вернул пусто — fallback поштучно ===
                    logger.debug(
                        f"[EXCEL EXPORT] Батч (n={len(batch)}) вернул пусто, "
                        f"fallback на поштучный поиск"
                    )
                    break

                except Exception as e:
                    last_error = str(e)
                    logger.warning(
                        f"[EXCEL EXPORT] Ошибка batch (n={len(batch)}) "
                        f"(попытка {attempt}/{retries + 1}): {e}"
                    )
                    if attempt <= retries:
                        await asyncio.sleep(0.3 * attempt)
                        continue
                    break

            # === FALLBACK: поштучно (параллельно, тоже через semaphore? нет — уже в нём) ===
            batch_map: Dict[str, Dict[str, Optional[str]]] = {}
            for mid in batch:
                single = await _fetch_one(mid, subject_mode)
                batch_map[mid] = single

            async with progress_lock:
                found_count += sum(1 for v in batch_map.values() if v.get("found"))
            await _log_progress()
            return batch_map

    # === 5. Параллельные батчи ===
    batch_results = await asyncio.gather(
        *[_fetch_batch(b) for b in batches],
        return_exceptions=False,
    )

    # === 6. Объединяем результаты ===
    for b_map in batch_results:
        mvz_map.update(b_map)

    # === 7. Итоговая статистика ===
    found_total = sum(1 for v in mvz_map.values() if v.get("found"))
    not_found = [mid for mid, v in mvz_map.items() if not v.get("found")]

    logger.info(
        f"[EXCEL EXPORT] МВЗ: найдено {found_total}/{len(unique_material_ids)} "
        f"(батчей: {len(batches)})"
    )
    if not_found:
        preview = ", ".join(not_found[:10])
        suffix = "" if len(not_found) <= 10 else f" ... (+{len(not_found) - 10})"
        logger.warning(
            f"[EXCEL EXPORT] Не найдено МВЗ для {len(not_found)} material_id: "
            f"{preview}{suffix}"
        )

    return mvz_map


async def export_inventory_session_to_excel(
        db: AsyncSession,
        session_id: int
) -> StreamingResponse:
    """
    Экспортирует сессию инвентаризации в Excel-файл.

    Особенности:
    - Подтягивает МВЗ (название + код) из SAP по каждому `material_id`
      через параллельные запросы (`_get_mvz_map_for_items`).
    - Включает автофильтр по всем колонкам (включая «МВЗ» и «Код МВЗ»).
    - Фиксирует шапку при скролле (`freeze_panes`).
    - Подсвечивает пустые «МВЗ» красным (если `material_id` есть, но SAP не вернул).
    - Создаёт отдельный лист «Без МВЗ» со списком активов, для которых
      не удалось получить МВЗ (быстрый контроль).
    """
    from openpyxl.utils import get_column_letter
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import PatternFill

    session = await get_inventory_session_by_id(db, session_id)
    if not session:
        raise ValueError("Сессия не найдена")

    # === 1. Получаем все элементы сессии ===
    result = await db.execute(
        select(InventorizationItem)
        .where(InventorizationItem.session_id == session_id)
        .options(selectinload(InventorizationItem.checked_employee))
        .order_by(InventorizationItem.inventorization_id)
    )
    items = result.scalars().all()

    # === 2. Сводная статистика ===
    total_assets = len(items)
    checked_assets = sum(1 for item in items if item.is_checked)
    dept_codes_str = session.department_codes if session.department_codes else "Не указаны"

    # === 3. Получаем МВЗ по material_id (параллельно, с кэшем) ===
    mvz_map = await _get_mvz_map_for_items(
        items=items,
        subject_to_inventory=session.subject_to_inventory,
    )

    # === 4. Статус на русском ===
    ru_status = InventorizationStatus.get_ru_label(session.status)

    # === 5. Создаём Excel ===
    wb = Workbook()
    ws = wb.active
    ws.title = "Инвентаризация"

    # === Заголовок с информацией о сессии ===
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

    # === Статистика ===
    ws['A9'] = "Коды департаментов:"
    ws['B9'] = dept_codes_str
    ws['A10'] = "Всего активов в сессии:"
    ws['B10'] = total_assets
    ws['A11'] = "Проверено активов:"
    ws['B11'] = checked_assets

    # === 6. Заголовки таблицы ===
    headers = [
        "ID",
        "ID актива / Material ID",
        "Название актива",
        "Серийный номер",
        "Инвентарный номер",
        "Учетное кол-во",
        "Фактическое кол-во",
        "Проверено",
        "Проверил",
        "Разница",
        "Время проверки",
        "МВЗ",
        "Код МВЗ",
        "МВЗ Пользователь",
        "Код МВЗ Пользователь",
    ]

    start_row = 13  # строка, с которой начинается таблица (шапка)
    for col, header in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=col, value=header)
        cell.font = cell.font.copy(bold=True)
        cell.fill = cell.fill.copy(fgColor="D3D3D3")

    # === 7. Данные элементов ===
    for idx, item in enumerate(items, start=start_row + 1):
        ws.cell(row=idx, column=1, value=item.inventorization_id)
        ws.cell(
            row=idx, column=2,
            value=item.asset_id if item.asset_id else f"SAP ({item.material_id})",
        )
        ws.cell(row=idx, column=3, value=item.asset_name)
        ws.cell(row=idx, column=4, value=item.serial_number or "")
        ws.cell(row=idx, column=5, value=item.inventory_id or "")
        ws.cell(row=idx, column=6, value=item.quantity)
        ws.cell(
            row=idx, column=7,
            value=item.quantity_fact if item.quantity_fact is not None else "",
        )
        ws.cell(row=idx, column=8, value="Да" if item.is_checked else "Нет")

        # Проверяющий сотрудник
        checked_by_name = ""
        if item.checked_employee:
            checked_by_name = " ".join(
                p for p in [
                    item.checked_employee.last_name,
                    item.checked_employee.first_name,
                    item.checked_employee.middle_name,
                ] if p
            )
        elif item.checked_by:
            checked_by_name = item.checked_by
        ws.cell(row=idx, column=9, value=checked_by_name)

        # Разница
        if item.quantity_fact is not None and item.quantity is not None:
            ws.cell(row=idx, column=10, value=item.quantity_fact - item.quantity)
        else:
            ws.cell(row=idx, column=10, value="")

        # Форматируем время проверки в читаемый вид (если есть)
        checked_at_str = item.checked_at.strftime("%Y-%m-%d %H:%M:%S") if item.checked_at else ""
        ws.cell(row=idx, column=11, value=checked_at_str)

        # === МВЗ ===
        mvz_info = mvz_map.get(str(item.material_id).strip(), {}) if item.material_id else {}
        mvz_name_from = mvz_info.get("name") or ""
        mvz_code_from = mvz_info.get("code") or ""

        mvz_name = mvz_info.get("user_name") or ""
        mvz_code = mvz_info.get("user_code") or ""

        # Ответственное МВЗ
        ws.cell(row=idx, column=12, value=mvz_name_from)
        ws.cell(row=idx, column=13, value=mvz_code_from)

        # МВЗ Пользователь
        ws.cell(row=idx, column=14, value=mvz_name)
        ws.cell(row=idx, column=15, value=mvz_code)

    # === 8. Автофильтр + фиксация шапки ===
    last_row = start_row + len(items)
    last_col = len(headers)
    ws.auto_filter.ref = f"A{start_row}:{get_column_letter(last_col)}{last_row}"
    ws.freeze_panes = f"A{start_row + 1}"

    # === 9. Подсветка пустых МВЗ красным (только если material_id есть, но SAP не вернул) ===
    empty_mvz_fill = PatternFill(
        start_color="FFC7CE",
        end_color="FFC7CE",
        fill_type="solid",
    )
    # Ответственный МВЗ
    ws.conditional_formatting.add(
        f"L{start_row + 1}:L{last_row}", # K - 11-я колонка (МВЗ)
        CellIsRule(operator="equal", formula=['""'], fill=empty_mvz_fill),
    )

    ws.conditional_formatting.add(
    f"M{start_row + 1}:M{last_row}", # L = 12-я колонка (Код МВЗ)
    CellIsRule(operator="equal", formula=['""'], fill=empty_mvz_fill),
    )

    # МВЗ Пользователь
    ws.conditional_formatting.add(
        f"N{start_row + 1}:N{last_row}", # K - 13-я колонка (МВЗ Пользователь)
        CellIsRule(operator="equal", formula=['""'], fill=empty_mvz_fill),
    )

    ws.conditional_formatting.add(
        f"O{start_row + 1}:O{last_row}", # L = 14-я колонка (Код МВЗ Пользователь)
        CellIsRule(operator="equal", formula=['""'], fill=empty_mvz_fill),
    )

    # === 10. Автоматическая ширина колонок ===
    for column in ws.columns:
        max_length = 0
        column_letter = column[0].column_letter
        for cell in column:
            try:
                if cell.value is not None and len(str(cell.value)) > max_length:
                    max_length = len(str(cell.value))
            except Exception:
                pass
        adjusted_width = min(max_length + 2, 50)
        ws.column_dimensions[column_letter].width = adjusted_width

    # === 11. Лист «Без МВЗ» — только те, для кого не удалось получить МВЗ ===
    missing_items = []
    for item in items:
        if not item.material_id:
            continue
        mvz_info = mvz_map.get(str(item.material_id).strip(), {})
        if not mvz_info.get("code"):
            missing_items.append(item)

    if missing_items:
        ws_missing = wb.create_sheet("Без МВЗ")
        headers_missing = [
            "ID",
            "Material ID",
            "Название актива",
            "Инв. номер",
            "МВЗ (название)",
            "Код МВЗ",
        ]
        for col, h in enumerate(headers_missing, start=1):
            c = ws_missing.cell(row=1, column=col, value=h)
            c.font = c.font.copy(bold=True)
            c.fill = c.fill.copy(fgColor="FFC7CE")

        r = 2
        for item in missing_items:
            mvz_info = mvz_map.get(str(item.material_id).strip(), {})
            ws_missing.cell(row=r, column=1, value=item.inventorization_id)
            ws_missing.cell(row=r, column=2, value=item.material_id)
            ws_missing.cell(row=r, column=3, value=item.asset_name)
            ws_missing.cell(row=r, column=4, value=item.inventory_id or "")
            ws_missing.cell(row=r, column=5, value=mvz_info.get("name") or "")
            ws_missing.cell(row=r, column=6, value=mvz_info.get("code") or "")
            r += 1

        # Автофильтр + фиксация на листе «Без МВЗ»
        ws_missing.freeze_panes = "A2"
        ws_missing.auto_filter.ref = f"A1:F{max(r - 1, 1)}"

        # Ширина колонок на листе «Без МВЗ»
        for column in ws_missing.columns:
            max_length = 0
            column_letter = column[0].column_letter
            for cell in column:
                try:
                    if cell.value is not None and len(str(cell.value)) > max_length:
                        max_length = len(str(cell.value))
                except Exception:
                    pass
            ws_missing.column_dimensions[column_letter].width = min(max_length + 2, 50)

    # === 12. Сохраняем в буфер ===
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    filename = f"inventory_session_{session_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ИМПОРТ СЕССИЙ ИЗ EXCEL
async def import_inventory_from_excel(
        db: AsyncSession,
        file_path: str,
        creator_employee_id: str,
        task_id: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        subject_to_inventory: bool = True,
        sheet_names_filter: Optional[List[str]] = None,
) -> List[InventorizationSession]:
    """
    Импорт сессий инвентаризации из Excel-файла.

    - Одна сессия на каждый лист (МЮ, не МЮ, Выгрузка RDC...).
    - Из листа берём: колонка A (Основное средство → номер ОС), колонка L (Ответственное МВЗ → cost_center_code_from).
    - Колонка K (МВЗ владельца → cost_center_code) НЕ используется.
    - Активы берутся ТОЛЬКО из SAP по inventory_number.
    - Прогресс пишется в InventoryCreationTask через increment_task_progress.
    """
    logger.info(
        f"[EXCEL IMPORT] Старт. task_id={task_id}, creator={creator_employee_id}, "
        f"file={file_path}"
    )

    created_sessions_data: List[InventorizationSession] = []

    # Вспомогательная функция обновления прогресса (через отдельную сессию БД)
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
            logger.warning(f"[EXCEL IMPORT] Не удалось обновить прогресс {task_id}: {e}")

    # Открываем Excel
    wb = load_workbook(file_path, data_only=True, read_only=True)

    # Фильтр листов
    target_sheets = sheet_names_filter if sheet_names_filter else wb.sheetnames
    target_sheets = [s for s in target_sheets if s in wb.sheetnames]

    if not target_sheets:
        wb.close()
        logger.warning(f"[EXCEL IMPORT] Нет подходящих листов")
        return []

    try:
        for sheet_name in target_sheets:
            try:
                ws = wb[sheet_name]
                session_data = await _create_session_from_excel_sheet(
                    db=db,
                    ws=ws,
                    sheet_name=sheet_name,
                    creator_employee_id=creator_employee_id,
                    start_date=start_date,
                    end_date=end_date,
                    subject_to_inventory=subject_to_inventory,
                )
                if session_data is not None:
                    created_sessions_data.append(session_data)
                    await _update_progress(session_id=session_data.session_id)
                else:
                    await _update_progress(failed=True)
            except Exception as e:
                logger.error(
                    f"[EXCEL IMPORT] Ошибка на листе '{sheet_name}': {e}",
                    exc_info=True,
                )
                await _update_progress(failed=True)
    finally:
        wb.close()

    logger.info(
        f"[EXCEL IMPORT] Завершено. Создано сессий: {len(created_sessions_data)}"
    )
    return created_sessions_data


async def _create_session_from_excel_sheet(
        db: AsyncSession,
        ws,
        sheet_name: str,
        creator_employee_id: str,
        start_date: Optional[datetime],
        end_date: Optional[datetime],
        subject_to_inventory: bool,
) -> Optional[InventorizationSession]:
    """Создаёт одну сессию по листу Excel."""
    from app.scheduler.jobs.check_start_and_finish_inventorization import (
        start_inventory_session_job,
        complete_inventory_session_job,
    )

    # === 1. ПАРСИНГ ЛИСТА ===
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        logger.debug(f"[EXCEL IMPORT] Лист '{sheet_name}' пуст")
        return None

    # Ищем строку-заголовок
    header_idx = None
    header = None
    for i, row in enumerate(rows[:5]):  # заголовок обычно в первых 5 строках
        row_str = [str(c).strip() if c is not None else "" for c in row]
        if any("Основное средство" in c for c in row_str) or any("ОС число" in c for c in row_str) or any(
                "Asset" in c for c in row_str):
            header_idx = i
            header = row_str
            break

    if header_idx is None:
        logger.warning(f"[EXCEL IMPORT] Лист '{sheet_name}': не найден заголовок")
        return None

    def _find_col(*names) -> Optional[int]:
        for name in names:
            for idx, h in enumerate(header):
                if name.lower() in h.lower():
                    return idx
        return None

    col_asset = _find_col("Основное средство", "ОС число", "Asset")
    col_mvz_from = _find_col("Ответственное МВЗ", "Resp. Cost Center")

    if col_asset is None:
        logger.warning(f"[EXCEL IMPORT] Лист '{sheet_name}': нет колонки 'Основное средство'")
        return None

    if col_mvz_from is None:
        logger.warning(f"[EXCEL IMPORT] Лист '{sheet_name}': нет колонки 'Ответственное МВЗ'")
        return None

    # Собираем: {asset_num → {mvz_from}}
    assets_data: Dict[str, dict] = {}
    for row in rows[header_idx + 1:]:
        if not row or col_asset >= len(row):
            continue
        raw = row[col_asset]
        if raw is None:
            continue
        asset_num = str(raw).strip()
        if not asset_num or not asset_num.isdigit():
            continue

        mvz_from = None
        if col_mvz_from < len(row) and row[col_mvz_from]:
            mvz_from = str(row[col_mvz_from]).strip()

        assets_data[asset_num] = {"mvz_from": mvz_from}

    if not assets_data:
        logger.debug(f"[EXCEL IMPORT] Лист '{sheet_name}': нет номеров ОС")
        return None

    logger.info(
        f"[EXCEL IMPORT] Лист '{sheet_name}': уникальных номеров ОС = {len(assets_data)}"
    )

    # === 2. ПОИСК В SAP ===
    sap_items, not_found = await _fetch_sap_assets_by_inventory_numbers(
        asset_nums=list(assets_data.keys()),
        subject_to_inventory=subject_to_inventory,
    )

    logger.info(
        f"[EXCEL IMPORT] Лист '{sheet_name}': найдено в SAP = {len(sap_items)}, "
        f"не найдено = {len(not_found)}"
    )

    if not sap_items:
        logger.warning(f"[EXCEL IMPORT] Лист '{sheet_name}': ни один актив не найден в SAP")
        return None

    # === 3. ФОРМИРУЕМ ДАННЫЕ ДЛЯ СЕССИИ ===
    # Уникальные cost_center_code_from
    unique_mvz_from: List[str] = []
    seen = set()
    for item in sap_items:
        orig_num = item.get("original_num")
        mvz = assets_data.get(orig_num, {}).get("mvz_from")
        if mvz and mvz not in seen:
            seen.add(mvz)
            unique_mvz_from.append(mvz)

    # department_codes — уникальные через запятую, обрезаем до 255
    department_codes_str = ",".join(unique_mvz_from)[:255] if unique_mvz_from else None

    # Имя департамента — по первому коду
    department_name_value: Optional[str] = None
    department_shortname_value: Optional[str] = None
    if unique_mvz_from:
        first_code = unique_mvz_from[0].strip().upper()
        dept_result = await db.execute(
            select(SapDepartment).where(SapDepartment.department_code == first_code)
        )
        dept = dept_result.scalar_one_or_none()
        if dept:
            department_name_value = dept.department_name
            department_shortname_value = dept.department_shortname

    # Краткое имя сессии (≤500 символов)
    short_parts = [f"Excel: {sheet_name}"]
    if unique_mvz_from:
        short_parts.append(f"МВЗ: {len(unique_mvz_from)}")
    short_parts.append(f"Активов: {len(sap_items)}")
    session_asset_type_name = " | ".join(short_parts)[:500]

    asset_type_en_name = f"excel_{sheet_name.lower().replace(' ', '_')}"[:100]
    asset_type_display_name_value = f"Excel: {sheet_name}"[:500]

    initial_status = determine_inventory_status(start_date, end_date)

    # === 4. СОЗДАЁМ СЕССИЮ ===
    session = InventorizationSession(
        asset_type_id=None,
        department_codes=department_codes_str,
        department_name=department_name_value,
        department_shortname=department_shortname_value,
        material_class_name=None,
        material_class_code=None,
        asset_type_display_name=asset_type_display_name_value,
        asset_type_name=session_asset_type_name,
        asset_type_en_name=asset_type_en_name,
        subject_to_inventory=subject_to_inventory,
        status=initial_status,
        created_by=creator_employee_id,
        start_date=start_date,
        end_date=end_date,
    )
    db.add(session)
    await db.flush()

    # === 5. СОЗДАЁМ ITEMS ===
    items: List[InventorizationItem] = []
    seen_keys: set = set()

    for found in sap_items:
        sap_item = found["sap_item"]
        mat_id = str(sap_item.get("material_id", "")).strip() or None
        inv_num = str(sap_item.get("inventory_number", "")).strip() or None

        key = (mat_id, inv_num)
        if key in seen_keys:
            continue
        seen_keys.add(key)

        raw_serial = sap_item.get("long_serial_number") or sap_item.get("serial_number")
        clean_serial = raw_serial.strip() if isinstance(raw_serial, str) else raw_serial

        items.append(InventorizationItem(
            session_id=session.session_id,
            asset_id=None,
            material_id=mat_id,
            asset_name=sap_item.get("base_material_name"),
            is_checked=False,
            serial_number=clean_serial or None,
            inventory_id=inv_num,
            quantity=int(sap_item.get("quantity", 1)) if sap_item.get("quantity") else 1,
            quantity_fact=None,
        ))

    db.add_all(items)
    await db.flush()

    # === 6. ПЛАНИРОВЩИК ===
    now = datetime.now()
    if start_date and start_date > now and initial_status == InventorizationStatus.PENDING:
        async_scheduler.add_job(
            start_inventory_session_job,
            trigger=DateTrigger(run_date=start_date),
            args=[session.session_id],
            id=f"inventory_start_{session.session_id}",
            replace_existing=True,
            name=f"Start inventory session {session.session_id}",
        )
    if end_date and end_date > now:
        async_scheduler.add_job(
            complete_inventory_session_job,
            trigger=DateTrigger(run_date=end_date),
            args=[session.session_id],
            id=f"inventory_end_{session.session_id}",
            replace_existing=True,
            name=f"Complete inventory session {session.session_id}",
        )

    await db.commit()
    await db.refresh(session)

    logger.info(
        f"[EXCEL IMPORT] Лист '{sheet_name}': сессия #{session.session_id} "
        f"создана с {len(items)} активами"
    )
    return session


async def _fetch_sap_assets_by_inventory_numbers(
        asset_nums: List[str],
        subject_to_inventory: bool = True,
) -> tuple[List[dict], List[str]]:
    """
    Ищет активы в SAP по списку номеров ОС (inventory_number).
    Возвращает (найденные SAP-элементы с original_num, ненайденные номера).
    """
    subject_mode = "NOT_NULLS" if subject_to_inventory else "ALL"
    found: List[dict] = []
    found_nums: set = set()

    # === ОДИН файл с датой ===
    from datetime import datetime as _dt
    import csv as _csv
    import os as _os

    reports_dir = _os.path.join("reports", "excel_import")
    _os.makedirs(reports_dir, exist_ok=True)
    date_str = _dt.now().strftime("%Y%m%d_%H%M%S")
    not_found_file = _os.path.join(reports_dir, f"not_found_sap_{date_str}.csv")

    def _write_not_found(nums: set[str]):
        """Дописывает не найденные в CSV (один файл на запуск функции)."""
        if not nums:
            return
        try:
            file_exists = _os.path.isfile(not_found_file)
            with open(not_found_file, "a", encoding="utf-8-sig", newline="") as f:
                writer = _csv.writer(f, delimiter=";")
                if not file_exists:
                    writer.writerow(["material_id", "reason", "checked_at"])
                checked_at = _dt.now().isoformat(timespec="seconds")
                for num in sorted(nums):
                    writer.writerow([num, "not_found_in_sap", checked_at])
        except Exception as e:
            logger.error(f"[EXCEL IMPORT] Не удалось записать CSV: {e}", exc_info=True)

    BATCH_SIZE = 50
    for i in range(0, len(asset_nums), BATCH_SIZE):
        batch = asset_nums[i:i + BATCH_SIZE]
        found_in_batch: set[str] = set()  # ← локально на батч

        batch_param = ";".join(batch)
        try:
            sap_response = await fetch_sap_materials(
                offset=0, page_size=1000, material_id=None, search_mode="ALL",
                base_material_name_like=None, inventory_number=batch_param,
                serial_number=None, employee_id=None,
                cost_center_code_from=None, cost_center_code_from_search_mode="ALL",
                cost_center_shortname_from=None, cost_center_code=None,
                cost_center_shortname=None, material_class=None,
                subject_to_inventory=subject_mode, is_write_off_date="NULLS",
            )
            items = []
            if sap_response.get("success") and "response" in sap_response:
                items = sap_response["response"].get("data") or []

            if items:
                for sap_item in items:
                    inv_num = str(sap_item.get("inventory_number", "")).strip()
                    orig = None
                    for num in batch:
                        if (num == inv_num
                                or f"0{num}" == inv_num
                                or num.lstrip("0") == inv_num.lstrip("0")):
                            orig = num
                            break
                    if orig and orig not in found_nums:
                        found_nums.add(orig)
                        found_in_batch.add(orig)
                        found.append({"sap_item": sap_item, "original_num": orig})
            else:
                # === FALLBACK: поштучно (только если батч пуст) ===
                logger.debug(
                    f"[EXCEL IMPORT] Батч {i // BATCH_SIZE + 1} пуст, "
                    f"fallback на поштучный поиск ({len(batch)} шт.)"
                )
                for num in batch:
                    normalized_num = f"0{num}" if len(num) == 11 else num
                    try:
                        single_response = await fetch_sap_materials(
                            offset=0,
                            page_size=10,
                            material_id=normalized_num,
                            search_mode="ALL",
                            base_material_name_like=None,
                            inventory_number=None,
                            serial_number=None,
                            employee_id=None,
                            cost_center_code_from=None,
                            cost_center_code_from_search_mode="ALL",
                            cost_center_shortname_from=None,
                            cost_center_code=None,
                            cost_center_shortname=None,
                            material_class=None,
                            subject_to_inventory=subject_mode,
                        )
                        if single_response.get("success") and "response" in single_response:
                            single_items = single_response["response"].get("data") or []
                            for sap_item in single_items:
                                if num not in found_nums:
                                    found_nums.add(num)
                                    found_in_batch.add(num)
                                    found.append({"sap_item": sap_item, "original_num": num})
                    except Exception as e:
                        logger.warning(f"[EXCEL IMPORT] Ошибка поиска {num}: {e}")
        except Exception as e:
            logger.error(f"[EXCEL IMPORT] Ошибка батча {i // BATCH_SIZE + 1}: {e}", exc_info=True)

        # === ВЫЧИСЛЯЕМ НЕ НАЙДЕННЫЕ — ПОСЛЕ fallback ===
        not_found_in_batch = set(batch) - found_in_batch
        if not_found_in_batch:
            for num in sorted(not_found_in_batch):
                logger.warning(f"[EXCEL IMPORT] Актив не найден в SAP: inventory_id={num}")
            _write_not_found(not_found_in_batch)

    if _os.path.isfile(not_found_file):
        logger.info(f"[EXCEL IMPORT] Файл с не найденными: {not_found_file}")

    not_found = [num for num in asset_nums if num not in found_nums]
    return found, not_found
