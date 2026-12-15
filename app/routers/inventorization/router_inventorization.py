import math
import os
import tempfile
import uuid
from datetime import date
from typing import Optional, Literal, List

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile, File
from openpyxl import load_workbook
from sqlalchemy.ext.asyncio import AsyncSession
from starlette import status
from datetime import datetime

from app.database.connection import get_db
from app.schemas.inventorization.InventorizationSchemas import (
    InventorizationSessionResponse,
    CheckItemRequest,
    InventorizationItemResponse,
    InventorizationReportResponse,
    InventorizationDiscrepanciesResponse,
    InventorizationSessionObj,
    UpdateItemNoteRequest,
)
from app.database.inventorization.crud_inventory_creation_task import (
    create_inventory_creation_task,
    get_inventory_creation_task,
    get_latest_task_by_employee
)
from app.database.inventorization.crud_inventorization import (
    check_inventory_item,
    complete_inventory_session,
    get_inventory_sessions_list,
    get_inventory_items_by_session_id,
    get_inventory_session_by_id,
    get_inventorization_report,
    get_inventorization_discrepancies,
    delete_inventorization_session,
    export_inventory_session_to_excel,
    update_inventory_item_note,
    migrate_asset_type_name_to_separate_columns
)
from app.database.inventorization.creation_task_enricher import build_creation_task_response, build_creation_tasks_list_response
from app.services.auth.auth_service import require_authorized_user, get_token_from_request
from app.services.auth.permission_checker import require_capability, Capability, resolve_cost_center_filter, _get_user_role, Role
from app.scheduler.scheduler import async_scheduler
from app.scheduler.jobs.check_start_and_finish_inventorization import calculate_total_sessions, create_inventory_sessions_job, import_inventory_from_excel_job
from app.schemas.PaginationResponse import PaginatedResponse

import logging

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.connection import get_db
from app.models.inventorization.Inventorization import (
    InventorizationSession,
    InventorizationItem,
    InventorizationStatus,
)
from app.services.assets.asset_list_service import fetch_sap_materials

logger = logging.getLogger(__name__)

router_inventorization = APIRouter(prefix="/inventorization", tags=["Assets Inventorization"])


# Просмотр инвентаризаций — VIEWER [x], ASSET_RESPONSIBLE [+], остальные [+]
@router_inventorization.get(
    "/sessions/",
    summary="Получить список сессий инвентаризации с пагинацией и фильтрами",
    description=(
            "RU: Возвращает пагинированный список сессий инвентаризации с поддержкой "
            "фильтрации по статусу, департаментам, типам активов, классам материалов, "
            "имени создателя и диапазонам дат.\n\n"
            "Мультивыбор по департаментам, типам и классам передается через разделитель ';'. "
            "Пример: department_codes=RU01050020;RU01050021\n\n"
            "EN: Returns a paginated list of inventory sessions with filtering support. "
            "Multi-select for departments, types and classes uses ';' as separator."
    )
)
async def get_sessions(
        request: Request,
        page: int = Query(1, ge=1, description="Номер страницы (начинается с 1)"),
        page_size: int = Query(100, ge=1, le=200, description="Размер страницы"),
        session_id: int = Query(None, description="Поиск по id"),
        status: Optional[Literal["pending", "in_progress", "completed"]] = Query(
            None,
            description="Фильтр по статусу: pending (ожидает), in_progress (в работе), completed (завершена)"
        ),
        department_codes: Optional[str] = Query(
            None,
            description="Мультивыбор кодов департаментов через ';'. Пример: RU01050020;RU01050021"
        ),
        asset_type_ids: Optional[str] = Query(
            None,
            description="Мультивыбор ID типов активов через ';'. Пример: 1;2;3"
        ),
        material_classes: Optional[str] = Query(
            None,
            description="Мультивыбор кодов классов материалов через ';'. Пример: R1006000;R1011000"
        ),
        creator_name_like: Optional[str] = Query(
            None,
            description="Поиск по ФИО создателя (частичное совпадение)"
        ),
        start_date_from: Optional[date] = Query(
            None,
            description="Сессии, начавшиеся не раньше этой даты (YYYY-MM-DD)"
        ),
        start_date_to: Optional[date] = Query(
            None,
            description="Сессии, начавшиеся не позже этой даты (YYYY-MM-DD)"
        ),
        end_date_from: Optional[date] = Query(
            None,
            description="Сессии, заканчивающиеся не раньше этой даты (YYYY-MM-DD)"
        ),
        end_date_to: Optional[date] = Query(
            None,
            description="Сессии, заканчивающиеся не позже этой даты (YYYY-MM-DD)"
        ),
        serial_number: Optional[str] = Query(None, description="Серийный номер актива"),
        inventory_id: Optional[str] = Query(None, description="Инвентарный номер актива"),
        material_id: Optional[str] = Query(None, description="SAP-номер (material_id) актива"),
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.VIEW_INVENTORY))
):
    # Получаем роль текущего пользователя
    token = await get_token_from_request(request)
    current_user_role = _get_user_role(token)

    # === ФИЛЬТРАЦИЯ ДЕПАРТАМЕНТОВ ПО ПРАВАМ ПОЛЬЗОВАТЕЛЯ ===
    # resolve_cost_center_filter учитывает scope роли:
    # - ADMIN / INVENTORY_COMMISSION -> все департаменты
    # - VIEWER / ASSET_RESPONSIBLE / ASSETS_MANAGER -> только своя иерархия (деп + отдел + группа)
    filtered_codes = await resolve_cost_center_filter(
        db=db,
        request=request,
        requested_codes=department_codes,
        action="read",
        current_user=current_user
    )

    if filtered_codes == "NO_ACCESS":
        # У пользователя нет доступа ни к одному департаменту — возвращаем пустой список
        return PaginatedResponse(
            items=[],
            total=0,
            page=page,
            page_size=page_size,
            total_pages=0,
            has_next=False,
            has_previous=False,
        )

    # Парсим мультивыборные строки в списки
    dept_codes_list = None
    if filtered_codes:
        dept_codes_list = [c.strip().upper() for c in filtered_codes.split(";") if c.strip()]

    type_ids_list = None
    if asset_type_ids:
        try:
            type_ids_list = [int(t.strip()) for t in asset_type_ids.split(";") if t.strip()]
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="asset_type_ids должен содержать только числа, разделенные ';'"
            )

    classes_list = None
    if material_classes:
        classes_list = [c.strip() for c in material_classes.split(";") if c.strip()]

    result = await get_inventory_sessions_list(
        db=db,
        page=page,
        page_size=page_size,
        session_id=session_id,
        status=status,
        department_codes=dept_codes_list,
        asset_type_ids=type_ids_list,
        material_classes=classes_list,
        creator_name_like=creator_name_like,
        start_date_from=start_date_from,
        start_date_to=start_date_to,
        end_date_from=end_date_from,
        end_date_to=end_date_to,
        serial_number=serial_number,
        inventory_id=inventory_id,
        material_id=material_id,
        current_user_role=current_user_role
    )
    return PaginatedResponse(**result)


# Просмотр инвентаризаций — VIEWER [x], ASSET_RESPONSIBLE [+], остальные [+]
@router_inventorization.get(
    "/sessions/{session_id}/items/",
    response_model=PaginatedResponse[InventorizationItemResponse],
    summary="Получить позиции сессии инвентаризации / Get Inventory Session Items",
    description=(
            "RU: Возвращает пагинированный список позиций (активов) указанной сессии инвентаризации. "
            "Поддерживает фильтрацию по `material_id`, `name`, `serial_number`, `inventory_id` "
            "и параметр `is_checked` для отображения только проверенных или непроверенных активов. "
            "Требуется авторизация пользователя.\n\n"
            "EN: Returns a paginated list of items (assets) for the specified inventory session. "
            "Supports filtering by `material_id`, `name`, `serial_number`, `inventory_id`, "
            "and the `is_checked` parameter to display only checked or unchecked assets. "
            "User authorization is required."
    )
)
async def get_session_items(
        session_id: int,
        page: int = Query(1, ge=1, description="Номер страницы (начинается с 1)"),
        page_size: int = Query(100, ge=1, le=200, description="Размер страницы"),
        material_id: Optional[str] = Query(None, description="Поиск по номеру основного средства"),
        name: Optional[str] = Query(None, description="Поиск по имени"),
        serial_number: Optional[str] = Query(None, description="Поиск по серийному номеру"),
        inventory_id: Optional[str] = Query(None, description="Поиск по инвентарному номеру"),
        is_checked: Optional[Literal["all", "checked", "not_checked"]] = Query("all", description="Фильтр по проверенным активам"),
        is_hard_search: Optional[bool] = Query(False, description="Поиск по ilike или жесткий поиск. По умолчанию поиск по ilike"),
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.VIEW_INVENTORY))
):
    items, total = await get_inventory_items_by_session_id(
        db=db,
        session_id=session_id,
        page=page,
        page_size=page_size,
        material_id=material_id,
        name=name,
        serial_number=serial_number,
        inventory_id=inventory_id,
        is_checked=is_checked,
        is_hard_search=is_hard_search
    )
    total_pages = math.ceil(total / page_size) if total > 0 else 0
    return PaginatedResponse(
        items=list(items),
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
        has_next=page < total_pages,
        has_previous=page > 1,
    )


@router_inventorization.post(
    "/sessions/",
    summary="Запустить создание сессий инвентаризации (фоновая задача)",
)
async def start_session(
        request: Request,
        data: InventorizationSessionObj,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.CREATE_INVENTORY))
):
    if not data.obj:
        raise HTTPException(status_code=400, detail="Тело запроса пустое")

    if not data.obj.asset_type_ids and not data.obj.department_codes and not data.obj.material_classes:
        raise HTTPException(
            status_code=400,
            detail="Необходимо указать хотя бы один из параметров: asset_type_ids, department_codes или material_classes!"
        )

    if data.obj.start_date is None or data.obj.end_date is None:
        raise HTTPException(status_code=400, detail="Необходимо указать даты начала и окончания.")

    if data.obj.start_date > data.obj.end_date:
        raise HTTPException(status_code=400, detail="Дата начала не может быть позже даты окончания.")

    # === ФИЛЬТРАЦИЯ ДЕПАРТАМЕНТОВ ПО ПРАВАМ ПОЛЬЗОВАТЕЛЯ ===
    if data.obj.department_codes:
        requested_codes = ";".join(data.obj.department_codes)
        filtered_codes = await resolve_cost_center_filter(
            db=db,
            request=request,
            requested_codes=requested_codes,
            action="write",
            current_user=current_user
        )
        if filtered_codes == "NO_ACCESS":
            raise HTTPException(
                status_code=403,
                detail="Нет прав на создание инвентаризации для указанных департаментов"
            )
        # Обновляем список департаментов на отфильтрованный
        data.obj.department_codes = [c.strip().upper() for c in filtered_codes.split(";") if c.strip()]

    # Получаем роль текущего пользователя (создателя)
    token = await get_token_from_request(request)
    creator_role = _get_user_role(token)

    # Вычисляем общее количество сессий, которые будут созданы
    total_sessions = calculate_total_sessions(
        asset_type_ids=data.obj.asset_type_ids,
        department_codes=data.obj.department_codes,
        material_classes=data.obj.material_classes,
    )

    # Генерируем уникальный ID для задачи
    task_id = str(uuid.uuid4())

    # Создаём запись о задаче в БД
    await create_inventory_creation_task(
        db=db,
        task_id=task_id,
        employee_id=current_user.employee_id,
        total_sessions_to_create=total_sessions,
        parameters={
            "asset_type_ids": data.obj.asset_type_ids,
            "department_codes": data.obj.department_codes,
            "material_classes": data.obj.material_classes,
            "start_date": data.obj.start_date.isoformat() if data.obj.start_date else None,
            "end_date": data.obj.end_date.isoformat() if data.obj.end_date else None,
            "subject_to_inventory": data.obj.subject_to_inventory,
            "creator_role": creator_role,
        },
    )

    # Добавляем задачу в планировщик
    job_id = f"create_inventory_{task_id[:12]}"
    async_scheduler.add_job(
        create_inventory_sessions_job,
        trigger="date",
        run_date=datetime.now(),
        kwargs={
            "task_id": task_id,
            "asset_type_ids": data.obj.asset_type_ids,
            "department_codes": data.obj.department_codes,
            "material_classes": data.obj.material_classes,
            "creator_employee_id": current_user.employee_id,
            "start_date": data.obj.start_date,
            "end_date": data.obj.end_date,
            "subject_to_inventory": data.obj.subject_to_inventory,
            "creator_role": creator_role,
        },
        id=job_id,
        name=f"Create inventory sessions by {current_user.employee_id}",
        replace_existing=True,
    )

    return {
        "success": True,
        "message": "Создание сессий инвентаризации запущено в фоновом режиме.",
        "task_id": task_id,
        "total_sessions_to_create": total_sessions,
        "creator_employee_id": current_user.employee_id,
        "creator_role": creator_role,
    }


@router_inventorization.post(
    "/sessions/migrate-asset-type-name",
    summary="Миграция старого формата asset_type_name в отдельные столбцы",
    description=(
            "RU: Запускает миграцию существующих записей сессий инвентаризации. "
            "Заполняет новые столбцы `department_name`, `department_shortname`, `asset_type_display_name` "
            "на основе связанных данных из SapDepartment и AssetType. "
            "Доступно только администраторам (роль ADMIN).\n\n"
            "EN: Migrates existing inventory session records. "
            "Fills new columns based on related data from SapDepartment and AssetType. "
            "Only available to administrators (ADMIN role)."
    ),
)
async def migrate_asset_type_name(
        request: Request,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
):
    # Проверка роли ADMIN
    token = await get_token_from_request(request)
    role = _get_user_role(token)
    if role != Role.ADMIN:
        raise HTTPException(
            status_code=403,
            detail="Миграция доступна только администраторам (роль ADMIN)"
        )

    result = await migrate_asset_type_name_to_separate_columns(db=db)

    return {
        "success": True,
        "message": "Миграция завершена",
        "statistics": result,
    }

@router_inventorization.get(
    "/sessions/creation-tasks/{task_id}/status",
    summary="Получить статус задачи создания инвентаризации",
    description=(
            "RU: Возвращает текущий статус фоновой задачи создания сессий инвентаризации, "
            "включая прогресс в процентах и список уже созданных сессий.\n\n"
            "EN: Returns the current status of the background inventory creation task, "
            "including progress percentage and list of created sessions."
    ),
)
async def get_creation_task_status(
        task_id: str,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.VIEW_INVENTORY)),
):
    task = await get_inventory_creation_task(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Задача не найдена")

    # проверка доступа (можно оставить как было)
    if task.employee_id and task.employee_id != current_user.employee_id:
        pass  # admin can see all

    return await build_creation_task_response(db, task)


@router_inventorization.get(
    "/sessions/creation-tasks/latest",
    summary="Получить список последних задач создания инвентаризации текущего пользователя",
)
async def get_latest_creation_task(
        limit: int = Query(10, ge=1, le=100),
        is_completed: Optional[bool] = Query(True),
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.VIEW_INVENTORY)),
):
    tasks = await get_latest_task_by_employee(
        db=db,
        is_completed=is_completed,
        employee_id=current_user.employee_id,
        limit=limit,
    )

    if not tasks:
        raise HTTPException(status_code=404, detail="Задачи не найдены")

    return await build_creation_tasks_list_response(db, tasks)


# Проведение инвентаризации (VIEWER [x], ASSET_RESPONSIBLE [x], ASSETS_MANAGER/ADMIN/INVENTORY_COMMISSION [+] )
@router_inventorization.post(
    "/sessions/{session_id}/check",
    summary="Отметить актив как проверенный / Mark Asset as Checked",
    description=(
            "RU: Отмечает актив как проверенный в рамках указанной сессии инвентаризации. "
            "Актив идентифицируется по `asset_id` или `material_id`. "
            "Можно указать фактическое количество `quantity_fact` (не может быть меньше 0). "
            "Если сессия уже завершена (`status=completed`) — возвращается ошибка 400. "
            "Если актив не найден в сессии — возвращается ошибка 404. "
            "Требуется авторизация пользователя.\n\n"
            "EN: Marks an asset as checked within the specified inventory session. "
            "The asset is identified by `asset_id` or `material_id`. "
            "An optional actual quantity `quantity_fact` can be specified (must not be less than 0). "
            "If the session is already completed (`status=completed`), a 400 error is returned. "
            "If the asset is not found in the session, a 404 error is returned. "
            "User authorization is required."
    )
)
async def check_item(
        session_id: int,
        data: CheckItemRequest,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.CREATE_INVENTORY))
):
    # === ПРОВЕРКА: сессия не должна быть completed ===
    session = await get_inventory_session_by_id(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Сессия инвентаризации не найдена")
    if session.status == InventorizationStatus.COMPLETED:
        raise HTTPException(
            status_code=400,
            detail="Сессия уже завершена. Изменять items нельзя."
        )

    if data.quantity_fact is not None and data.quantity_fact < 0:
        raise HTTPException(
            status_code=400,
            detail="Количество не может быть меньше 0"
        )

    success = await check_inventory_item(
        db=db,
        session_id=session_id,
        asset_id=data.asset_id,       # <-- ПЕРЕДАЕМ asset_id (может быть None)
        material_id=data.material_id, # <-- ПЕРЕДАЕМ material_id (может быть None)
        checked_by=current_user.employee_id,
        quantity_fact=data.quantity_fact
    )

    if not success:
        raise HTTPException(status_code=404, detail="Актив не найден в этой сессии инвентаризации")

    return {"message": "success"}

@router_inventorization.patch(
    "/sessions/{session_id}/items/{inventorization_id}/note",
    summary="Обновить примечание к элементу инвентаризации / Update Inventory Item Note",
    description=(
            "RU: Обновляет примечание (note) для указанного элемента инвентаризации. "
            "Если сессия уже завершена (`status=completed`) — возвращается ошибка 400. "
            "Если элемент не найден в сессии — возвращается ошибка 404. "
            "Требуется авторизация пользователя.\n\n"
            "EN: Updates the note for the specified inventory item. "
            "If the session is already completed (`status=completed`), a 400 error is returned. "
            "If the item is not found in the session, a 404 error is returned. "
            "User authorization is required."
    )
)
async def update_item_note(
        session_id: int,
        inventorization_id: int,
        data: UpdateItemNoteRequest,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.CREATE_INVENTORY))
):
    # Проверка: сессия не должна быть completed
    session = await get_inventory_session_by_id(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Сессия инвентаризации не найдена")
    # if session.status == InventorizationStatus.COMPLETED:
    #     raise HTTPException(
    #         status_code=400,
    #         detail="Сессия уже завершена. Изменять элементы нельзя."
    #     )

    success = await update_inventory_item_note(
        db=db,
        session_id=session_id,
        inventorization_id=inventorization_id,
        note=data.note
    )

    if not success:
        raise HTTPException(
            status_code=404,
            detail="Элемент не найден в этой сессии инвентаризации"
        )

    return {"message": "Примечание успешно обновлено"}

# Завершение инвентаризации (VIEWER [x], ASSET_RESPONSIBLE [x], ASSETS_MANAGER/ADMIN/INVENTORY_COMMISSION [+] )
@router_inventorization.post(
    "/sessions/{session_id}/complete",
    response_model=InventorizationSessionResponse,
    summary="Завершить сессию инвентаризации / Complete Inventory Session",
    description=(
            "RU: Завершает сессию инвентаризации, устанавливая статус `completed`. "
            "После завершения изменение позиций (items) становится невозможным. "
            "Если сессия уже завершена — возвращается ошибка 400. "
            "Если сессия не найдена — возвращается ошибка 404. "
            "Требуется авторизация пользователя.\n\n"
            "EN: Completes an inventory session by setting the status to `completed`. "
            "After completion, modifying items is no longer possible. "
            "If the session is already completed, a 400 error is returned. "
            "If the session is not found, a 404 error is returned. "
            "User authorization is required."
    )
)
async def complete_session(
        session_id: int,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.CREATE_INVENTORY))
):
    # === ПРОВЕРКА: нельзя завершить уже завершенную сессию ===
    session = await get_inventory_session_by_id(db, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Сессия инвентаризации не найдена")
    if session.status == InventorizationStatus.COMPLETED:
        raise HTTPException(
            status_code=400,
            detail="Сессия уже завершена."
        )
    session = await complete_inventory_session(db, session_id, closed_by=current_user.employee_id)
    if not session:
        raise HTTPException(status_code=404, detail="Сессия не найдена")
    return session


@router_inventorization.get(
    "/sessions/{session_id}/report",
    response_model=InventorizationReportResponse,
    summary="Получить отчёт по сессии инвентаризации / Get Inventory Session Report",
    description=(
            "RU: Возвращает сводный отчёт по указанной сессии инвентаризации: "
            "прогресс проверки, количество расхождений, излишков и недостач. "
            "Если сессия не найдена — возвращается ошибка 404. "
            "Требуется авторизация пользователя.\n\n"
            "EN: Returns a summary report for the specified inventory session: "
            "check progress, number of discrepancies, surpluses, and shortages. "
            "If the session is not found, a 404 error is returned. "
            "User authorization is required."
    )
)
async def get_session_report(
        session_id: int,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.VIEW_INVENTORY))
):
    """Сводный отчёт: прогресс, расхождения, излишки, недостачи."""
    report = await get_inventorization_report(db, session_id)
    if not report:
        raise HTTPException(status_code=404, detail="Сессия инвентаризации не найдена")
    return report


@router_inventorization.get(
    "/sessions/{session_id}/report/discrepancies",
    response_model=InventorizationDiscrepanciesResponse,
    summary="Получить список расхождений инвентаризации / Get Inventory Discrepancies List",
    description=(
            "RU: Возвращает детальный список расхождений по указанной сессии инвентаризации: "
            "недостачи, излишки и непроверенные активы. "
            "Если сессия не найдена — возвращается ошибка 404. "
            "Требуется авторизация пользователя.\n\n"
            "EN: Returns a detailed list of discrepancies for the specified inventory session: "
            "shortages, surpluses, and unchecked assets. "
            "If the session is not found, a 404 error is returned. "
            "User authorization is required."
    )
)
async def get_session_discrepancies(
        session_id: int,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
):
    """Список расхождений: недостачи, излишки, непроверенные."""
    result = await get_inventorization_discrepancies(db, session_id)
    if not result:
        raise HTTPException(status_code=404, detail="Сессия инвентаризации не найдена")
    return result


# Удаление инвентаризации (ADMIN [+])
@router_inventorization.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_200_OK,
    summary="Удалить сессию инвентаризации / Delete Inventory Session",
    description=(
            "RU: Удаляет все позиции (items) указанной сессии инвентаризации, "
            "а затем удаляет саму сессию. Если сессия не найдена — возвращается ошибка 404. "
            "Требуется авторизация пользователя.\n\n"
            "EN: Deletes all items of the specified inventory session, "
            "and then deletes the session itself. If the session is not found, a 404 error is returned. "
            "User authorization is required."
    )
)
async def delete_status(
        session_id: int,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.DELETE_INVENTORY))
):
    """Удалить все элементы из сессии и удалить саму сессию инвентаризации"""
    db_status = await delete_inventorization_session(db, session_id)
    if not db_status:
        raise HTTPException(status_code=404, detail="Сессия инвентаризации не найдена")
    return {"message": "success"}


@router_inventorization.get(
    "/sessions/{session_id}/export/excel",
    summary="Экспорт сессии инвентаризации в Excel / Export Inventory Session to Excel",
    description=(
            "RU: Экспортирует данные указанной сессии инвентаризации в файл формата Excel (`.xlsx`) "
            "и возвращает его для скачивания. Если сессия не найдена или данные некорректны — "
            "возвращается ошибка 404. Авторизация не требуется (публичный эндпоинт для скачивания).\n\n"
            "EN: Exports the data of the specified inventory session to an Excel (`.xlsx`) file "
            "and returns it for download. If the session is not found or the data is invalid, "
            "a 404 error is returned. Authorization is not required (public endpoint for download)."
    )
)
async def export_session_to_excel(
        session_id: int,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user)
):
    """Скачать сессию инвентаризации в формате Excel."""
    try:
        return await export_inventory_session_to_excel(db, session_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router_inventorization.post(
    "/sessions/import-from-excel",
    summary="Импорт сессий инвентаризации из Excel (фоновая задача)",
    description=(
            "RU: Принимает Excel-файл и запускает фоновое создание сессий инвентаризации "
            "по листам (МЮ, не МЮ, Выгрузка RDC и т.д.).\n\n"
            "Из листа берутся:\n"
            "- колонка **A** «Основное средство» → номер ОС (inventory_number);\n"
            "- колонка **L** «Ответственное МВЗ» → cost_center_code_from.\n\n"
            "Активы берутся ТОЛЬКО из SAP. Возвращает `task_id` для отслеживания прогресса "
            "через `GET /inventorization/sessions/creation-tasks/{task_id}/status`."
    ),
)
async def import_sessions_from_excel(
        request: Request,
        file: UploadFile = File(..., description="Excel-файл (.xlsx)"),
        start_date: Optional[datetime] = Query(None, description="Дата начала"),
        end_date: Optional[datetime] = Query(None, description="Дата окончания"),
        subject_to_inventory: bool = Query(True, description="Подлежит инвентаризации"),
        sheet_names: Optional[str] = Query(
            None,
            description="Список листов через ';'. По умолчанию — все. Пример: 'МЮ;не МЮ;Выгрузка RDC'",
        ),
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.CREATE_INVENTORY)),
):
    if not file.filename or not file.filename.lower().endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=400, detail="Ожидается Excel-файл (.xlsx)")

    contents = await file.read()
    if not contents:
        raise HTTPException(status_code=400, detail="Файл пуст")

    # Валидация дат
    if (start_date and not end_date) or (not start_date and end_date):
        raise HTTPException(
            status_code=400,
            detail="Укажите обе даты (start_date и end_date) или ни одну",
        )
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=400, detail="start_date > end_date")

    # Парсим фильтр листов
    sheet_filter: Optional[List[str]] = None
    if sheet_names:
        sheet_filter = [s.strip() for s in sheet_names.split(";") if s.strip()]

    # Сохраняем файл во временную папку
    task_id = str(uuid.uuid4())
    tmp_dir = tempfile.gettempdir()
    file_path = os.path.join(tmp_dir, f"inventory_import_{task_id}.xlsx")
    try:
        with open(file_path, "wb") as f:
            f.write(contents)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Не удалось сохранить файл: {e}")

    # Считаем листы (синхронно, быстро)
    try:
        wb = load_workbook(file_path, data_only=True, read_only=True)
        all_sheets = wb.sheetnames
        target_sheets = (
            [s for s in sheet_filter if s in all_sheets] if sheet_filter else all_sheets
        )
        wb.close()
    except Exception as e:
        os.remove(file_path)
        raise HTTPException(status_code=400, detail=f"Не удалось открыть Excel: {e}")

    if not target_sheets:
        os.remove(file_path)
        raise HTTPException(
            status_code=400,
            detail=f"В файле нет нужных листов: {sheet_filter or all_sheets}",
        )

    total_sessions = len(target_sheets)

    # Создаём задачу
    await create_inventory_creation_task(
        db=db,
        task_id=task_id,
        employee_id=current_user.employee_id,
        total_sessions_to_create=total_sessions,
        parameters={
            "type": "excel_import",
            "file_name": file.filename,
            "sheet_names": target_sheets,
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            "subject_to_inventory": subject_to_inventory,
        },
    )

    # Ставим job в планировщик
    job_id = f"import_inventory_excel_{task_id[:12]}"
    async_scheduler.add_job(
        import_inventory_from_excel_job,
        trigger="date",
        run_date=datetime.now(),
        kwargs={
            "task_id": task_id,
            "file_path": file_path,
            "creator_employee_id": current_user.employee_id,
            "start_date": start_date,
            "end_date": end_date,
            "subject_to_inventory": subject_to_inventory,
            "sheet_names": target_sheets,
        },
        id=job_id,
        name=f"Import inventory from Excel by {current_user.employee_id}",
        replace_existing=True,
    )

    return {
        "success": True,
        "message": "Импорт сессий из Excel запущен в фоновом режиме.",
        "task_id": task_id,
        "total_sessions_to_create": total_sessions,
        "creator_employee_id": current_user.employee_id,
        "file_name": file.filename,
        "sheet_names": target_sheets,
    }



# ---------- Схемы ----------
class CreateSessionByMaterialIdsRequest(BaseModel):
    material_ids: List[str] = Field(
        ...,
        min_length=1,
        description="Список material_id (номеров ОС) для включения в сессию",
    )
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    subject_to_inventory: bool = False
    session_name: Optional[str] = Field(
        default=None,
        description="Произвольное имя сессии (по умолчанию — 'Импорт по material_id')",
    )


class CreateSessionByMaterialIdsResponse(BaseModel):
    session_id: int
    status: str
    created_items: int
    not_found: List[str]
    message: str


# ---------- Эндпоинт ----------

@router_inventorization.post(
    "/sessions/by-material-ids",
    response_model=CreateSessionByMaterialIdsResponse,
)
async def create_session_by_material_ids(
        payload: CreateSessionByMaterialIdsRequest,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.EDIT_ASSETS)),
):
    """
    Создаёт ОДНУ сессию инвентаризации по списку material_id.

    Алгоритм:
    1. Уникализируем material_id.
    2. Ищем каждый material_id в SAP (батчами по 50, с fallback поштучно).
    3. Создаём InventorizationSession + InventorizationItem'ы только для найденных.
    4. Возвращаем session_id, количество созданных items и список ненайденных.
    """
    # 1. Уникализация
    material_ids = list(dict.fromkeys(
        str(m).strip() for m in payload.material_ids if str(m).strip()
    ))
    if not material_ids:
        raise HTTPException(status_code=400, detail="Список material_ids пуст")

    logger.info(
        f"[BY-MATERIAL-IDS] Старт. Уникальных material_id: {len(material_ids)}, "
        f"user={current_user.employee_id}"
    )

    # 2. Поиск в SAP
    subject_mode = "NOT_NULLS" if payload.subject_to_inventory else "ALL"
    found_items: List[dict] = []
    found_mids: set = set()
    not_found: List[str] = []

    BATCH_SIZE = 50
    for i in range(0, len(material_ids), BATCH_SIZE):
        batch = material_ids[i:i + BATCH_SIZE]
        batch_param = ";".join(batch)

        try:
            sap_response = await fetch_sap_materials(
                offset=0,
                page_size=1000,
                material_id=batch_param,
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
                is_write_off_date="NULLS",
            )
            batch_items = []
            if sap_response.get("success") and "response" in sap_response:
                batch_items = sap_response["response"].get("data") or []

            if batch_items:
                for sap_item in batch_items:
                    mid = str(sap_item.get("material_id", "")).strip()
                    if mid and mid not in found_mids:
                        found_mids.add(mid)
                        found_items.append(sap_item)
            else:
                # fallback: поштучно
                for mid in batch:
                    try:
                        single = await fetch_sap_materials(
                            offset=0,
                            page_size=10,
                            material_id=mid,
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
                            is_write_off_date="NULLS",
                        )
                        if single.get("success") and "response" in single:
                            for sap_item in (single["response"].get("data") or []):
                                if mid not in found_mids:
                                    found_mids.add(mid)
                                    found_items.append(sap_item)
                    except Exception as e:
                        logger.warning(f"[BY-MATERIAL-IDS] Ошибка поиска {mid}: {e}")
        except Exception as e:
            logger.error(
                f"[BY-MATERIAL-IDS] Ошибка батча {i // BATCH_SIZE + 1}: {e}",
                exc_info=True,
            )

    not_found = [m for m in material_ids if m not in found_mids]

    if not found_items:
        raise HTTPException(
            status_code=404,
            detail=f"Ни один material_id не найден в SAP. Не найдено: {len(not_found)}",
        )

    # 3. Создаём сессию
    now = datetime.now()
    if payload.start_date and payload.end_date:
        if payload.end_date <= now:
            status = InventorizationStatus.COMPLETED
        elif payload.start_date <= now:
            status = InventorizationStatus.IN_PROGRESS
        else:
            status = InventorizationStatus.PENDING
    else:
        status = InventorizationStatus.IN_PROGRESS

    session_name = (
            payload.session_name
            or f"Импорт по material_id ({len(found_items)} шт.)"
    )[:500]

    session = InventorizationSession(
        asset_type_id=None,
        asset_type_name=session_name,
        asset_type_en_name="material_ids_import",
        asset_type_display_name=session_name,
        subject_to_inventory=payload.subject_to_inventory,
        status=status,
        created_by=current_user.employee_id,
        start_date=payload.start_date,
        end_date=payload.end_date,
    )
    db.add(session)
    await db.flush()

    # 4. Items
    seen_keys: set = set()
    items_to_add: List[InventorizationItem] = []

    for sap_item in found_items:
        mat_id = str(sap_item.get("material_id", "")).strip() or None
        inv_num = str(sap_item.get("inventory_number", "")).strip() or None
        key = (mat_id, inv_num)
        if key in seen_keys:
            continue
        seen_keys.add(key)

        raw_serial = (
                sap_item.get("long_serial_number")
                or sap_item.get("serial_number")
        )
        clean_serial = raw_serial.strip() if isinstance(raw_serial, str) else raw_serial

        items_to_add.append(
            InventorizationItem(
                session_id=session.session_id,
                asset_id=None,
                material_id=mat_id,
                asset_name=sap_item.get("base_material_name"),
                is_checked=False,
                serial_number=clean_serial or None,
                inventory_id=inv_num,
                quantity=int(sap_item.get("quantity", 1))
                if sap_item.get("quantity")
                else 1,
                quantity_fact=None,
            )
        )

    db.add_all(items_to_add)
    await db.commit()
    await db.refresh(session)

    logger.info(
        f"[BY-MATERIAL-IDS] Сессия #{session.session_id} создана. "
        f"Items: {len(items_to_add)}, не найдено: {len(not_found)}"
    )

    return CreateSessionByMaterialIdsResponse(
        session_id=session.session_id,
        status=session.status,
        created_items=len(items_to_add),
        not_found=not_found,
        message=f"Сессия #{session.session_id} создана с {len(items_to_add)} активами",
    )