import math
from datetime import date
from typing import List, Optional, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from starlette import status
from datetime import datetime
from app.scheduler.scheduler import async_scheduler
from app.scheduler.jobs.check_start_and_finish_inventorization import create_inventory_sessions_job
import uuid

from app.database.connection import get_db
from app.schemas.inventorization.InventorizationSchemas import (
    InventorizationSessionResponse,
    CheckItemRequest,
    InventorizationItemResponse,
    InventorizationReportResponse,
    InventorizationDiscrepanciesResponse,
    InventorizationSessionObj,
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
)
from app.services.auth.auth_service import require_authorized_user
from app.schemas.PaginationResponse import PaginatedResponse
from app.services.auth.permission_checker import require_capability, Capability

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
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.VIEW_INVENTORY))
):
    # Парсим мультивыборные строки в списки
    dept_codes_list = None
    if department_codes:
        dept_codes_list = [c.strip().upper() for c in department_codes.split(";") if c.strip()]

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
        is_checked=is_checked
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

# Создание инвентаризации (VIEWER [x], ASSET_RESPONSIBLE [x], ASSETS_MANAGER/ADMIN/INVENTORY_COMMISSION [+] )
@router_inventorization.post(
    "/sessions/",
    summary="Запустить создание сессий инвентаризации (фоновая задача)",
    description=(
            "RU: Запускает фоновую задачу создания одной или нескольких сессий инвентаризации "
            "на основе указанных параметров. Возвращает ID задачи для отслеживания. "
            "Требуется авторизация пользователя.\n\n"
            "EN: Starts a background task for creating inventory sessions. "
            "Returns a job ID for tracking. User authorization is required."
    )
)
async def start_session(
        data: InventorizationSessionObj,
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.CREATE_INVENTORY))
):
    if not data.obj:
        raise HTTPException(status_code=400, detail="Тело запроса пустое")

    # Валидация параметров (те же проверки, что и в CRUD)
    if not data.obj.asset_type_ids and not data.obj.department_codes and not data.obj.material_classes:
        raise HTTPException(
            status_code=400,
            detail="Необходимо указать хотя бы один из параметров: asset_type_ids, department_codes или material_classes!"
        )

    if data.obj.start_date is None or data.obj.end_date is None:
        raise HTTPException(
            status_code=400,
            detail="Необходимо указать как дату начала, так и дату окончания сессии."
        )

    if data.obj.start_date > data.obj.end_date:
        raise HTTPException(
            status_code=400,
            detail=f"Дата начала ({data.obj.start_date}) не может быть позже даты окончания ({data.obj.end_date})."
        )

    # Генерируем уникальный ID для задачи
    job_id = f"create_inventory_{uuid.uuid4().hex[:12]}"

    # Добавляем задачу в планировщик для немедленного выполнения
    async_scheduler.add_job(
        create_inventory_sessions_job,
        trigger="date",  # Однократный запуск
        run_date=datetime.now(),
        kwargs={
            "asset_type_ids": data.obj.asset_type_ids,
            "department_codes": data.obj.department_codes,
            "material_classes": data.obj.material_classes,
            "creator_employee_id": current_user.employee_id,
            "start_date": data.obj.start_date,
            "end_date": data.obj.end_date,
        },
        id=job_id,
        name=f"Create inventory sessions by {current_user.employee_id}",
        replace_existing=True,
    )

    return {
        "success": True,
        "message": "Создание сессий инвентаризации запущено в фоновом режиме. Результаты будут доступны в списке сессий после завершения.",
        "job_id": job_id,
        "creator_employee_id": current_user.employee_id,
    }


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
    if session.status == "completed":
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
    if session.status == "completed":
        raise HTTPException(
            status_code=400,
            detail="Сессия уже завершена."
        )
    session = await complete_inventory_session(db, session_id, updated_by=current_user.employee_id)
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


# Удаление инвентаризации (VIEWER [x], ASSET_RESPONSIBLE [x], ASSETS_MANAGER/ADMIN/INVENTORY_COMMISSION [+] )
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
        _cap=Depends(require_capability(Capability.CREATE_INVENTORY))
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