"""
Обогащение параметров задачи создания инвентаризации:
- asset_type_ids -> {id, name, name_en}
- department_codes -> {code, name, shortname}
- material_classes -> {code, name, shortname}

Используется в:
- GET /sessions/creation-tasks/{task_id}/status
- GET /sessions/creation-tasks/latest
"""
import logging
from typing import Optional, List, Dict, Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.assets.AssetType import AssetType
from app.models.sap.SapDepartment import SapDepartment
from app.models.sap.SapMaterialClass import SapMaterialClass
from app.schemas.inventorization.InventorizationTasks import (
    InventorizationTaskParameters,
    TaskAssetTypeItem,
    TaskDepartmentItem,
    TaskMaterialClassItem,
    InventorizationCreationTaskResponse,
)
from app.models.inventorization.InventoryCreationTask import InventoryCreationTask

logger = logging.getLogger(__name__)


async def _load_asset_types_map(
        db: AsyncSession,
        ids: List[int],
) -> Dict[int, AssetType]:
    """Загружает типы активов одним запросом."""
    if not ids:
        return {}
    result = await db.execute(
        select(AssetType).where(AssetType.asset_type_id.in_(ids))
    )
    return {at.asset_type_id: at for at in result.scalars().all()}


async def _load_departments_map(
        db: AsyncSession,
        codes: List[str],
) -> Dict[str, SapDepartment]:
    """Загружает департаменты одним запросом."""
    if not codes:
        return {}
    result = await db.execute(
        select(SapDepartment).where(SapDepartment.department_code.in_(codes))
    )
    return {d.department_code: d for d in result.scalars().all()}


async def _load_material_classes_map(
        db: AsyncSession,
        codes: List[str],
) -> Dict[str, SapMaterialClass]:
    """Загружает классы материалов одним запросом."""
    if not codes:
        return {}
    result = await db.execute(
        select(SapMaterialClass).where(SapMaterialClass.material_class.in_(codes))
    )
    return {mc.material_class: mc for mc in result.scalars().all()}


async def enrich_task_parameters(
        db: AsyncSession,
        raw_parameters: Optional[Dict[str, Any]],
) -> Optional[InventorizationTaskParameters]:
    """
    Обогащает «сырые» параметры задачи:
    - asset_type_ids: [1, 2] -> [{id: 1, name: "Компьютеры", ...}, ...]
    - department_codes: ["RU...", ...] -> [{code, name, shortname}, ...]
    - material_classes: ["R...", ...] -> [{code, name, shortname}, ...]
    """
    if not raw_parameters:
        return None

    # === RAW ===
    raw_type_ids: List[int] = raw_parameters.get("asset_type_ids") or []
    raw_dep_codes: List[str] = raw_parameters.get("department_codes") or []
    raw_class_codes: List[str] = raw_parameters.get("material_classes") or []

    # Нормализация: int для типов, str для кодов
    type_ids = []
    for tid in raw_type_ids:
        try:
            type_ids.append(int(tid))
        except (ValueError, TypeError):
            pass
    dep_codes = [str(c).strip().upper() for c in raw_dep_codes if c and str(c).strip()]
    class_codes = [str(c).strip() for c in raw_class_codes if c and str(c).strip()]

    # === Загрузка (3 запроса) ===
    try:
        asset_types_map = await _load_asset_types_map(db, type_ids)
        departments_map = await _load_departments_map(db, dep_codes)
        material_classes_map = await _load_material_classes_map(db, class_codes)
    except Exception as e:
        logger.error(f"[TASK ENRICH] Ошибка загрузки справочников: {e}", exc_info=True)
        asset_types_map, departments_map, material_classes_map = {}, {}, {}

    # === Обогащение: типы ===
    asset_types_items: List[TaskAssetTypeItem] = []
    for tid in type_ids:
        at = asset_types_map.get(tid)
        name = at.name if at else None
        name_en = at.en_name if at else None
        asset_types_items.append(TaskAssetTypeItem(
            id=tid,
            name=name,
            name_en=name_en,
            display=name or name_en or str(tid),
        ))

    # === Обогащение: департаменты ===
    department_items: List[TaskDepartmentItem] = []
    for code in dep_codes:
        dept = departments_map.get(code)
        name = dept.department_name if dept else None
        shortname = dept.department_shortname if dept else None
        department_items.append(TaskDepartmentItem(
            code=code,
            name=name,
            shortname=shortname,
            display=shortname or name or code,
        ))

    # === Обогащение: классы материалов ===
    material_classes_items: List[TaskMaterialClassItem] = []
    for code in class_codes:
        mc = material_classes_map.get(code)
        name = mc.material_class_name if mc else None
        shortname = mc.material_class_short if mc else None
        material_classes_items.append(TaskMaterialClassItem(
            code=code,
            name=name,
            shortname=shortname,
            display=name or shortname or code,
        ))

    return InventorizationTaskParameters(
        # RAW
        asset_type_ids_raw=type_ids or None,
        department_codes_raw=dep_codes or None,
        material_classes_raw=class_codes or None,
        # Обогащённые
        asset_types=asset_types_items or None,
        departments=department_items or None,
        material_classes=material_classes_items or None,
        # Остальное — как есть
        start_date=raw_parameters.get("start_date"),
        end_date=raw_parameters.get("end_date"),
        subject_to_inventory=raw_parameters.get("subject_to_inventory"),
        creator_role=raw_parameters.get("creator_role"),
        type=raw_parameters.get("type"),
        file_name=raw_parameters.get("file_name"),
        sheet_names=raw_parameters.get("sheet_names"),
    )


async def build_creation_task_response(
        db: AsyncSession,
        task: InventoryCreationTask,
) -> InventorizationCreationTaskResponse:
    """Собирает обогащённый ответ для одной задачи."""
    # Прогресс
    progress_percent = 0.0
    if task.total_sessions_to_create and task.total_sessions_to_create > 0:
        processed = (task.created_sessions_count or 0) + (task.empty_sessions_count or 0)
        progress_percent = round((processed / task.total_sessions_to_create) * 100, 2)

    # Обогащённые параметры
    enriched_params = await enrich_task_parameters(db, task.parameters)

    return InventorizationCreationTaskResponse(
        task_id=task.task_id,
        employee_id=task.employee_id,
        status=task.status,
        total_sessions_to_create=task.total_sessions_to_create or 0,
        created_sessions_count=task.created_sessions_count or 0,
        empty_sessions_count=task.empty_sessions_count or 0,
        progress_percent=progress_percent,
        created_session_ids=task.created_session_ids or [],
        error_message=task.error_message,
        parameters=enriched_params,
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


async def build_creation_tasks_list_response(
        db: AsyncSession,
        tasks: List[InventoryCreationTask],
) -> List[InventorizationCreationTaskResponse]:
    """Собирает обогащённые ответы для списка задач."""
    return [await build_creation_task_response(db, t) for t in tasks]