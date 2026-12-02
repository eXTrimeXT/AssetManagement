import base64
import logging
import re
from datetime import datetime, date

from fastapi import APIRouter, Depends, HTTPException, status, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Optional, Literal
from app.database.connection import get_db
from app.database.assets.crud_asset import (
    create_asset,
    get_asset_by_id,
    update_asset,
    delete_asset,
    get_asset_children,
    bulk_enrich_assets
)
from app.services.auth.auth_service import require_authorized_user
from app.services.auth.permission_checker import require_capability, Capability, check_asset_permission, resolve_cost_center_filter
from app.services.assets.asset_list_service import get_assets_list_with_sap
from app.schemas.assets.AssetSchemas import AssetCreate, AssetUpdate, AssetResponse, AssetShortResponse, QRCodeRequest
from app.schemas.PaginationResponse import PaginatedResponse

# for QR-code
import qrcode

logger = logging.getLogger(__name__)
router_assets = APIRouter(prefix="/assets", tags=["Assets"])


def parse_service_period_range(period_str: Optional[str]) -> tuple[Optional[date], Optional[date]]:
    """Парсит строку диапазона дат вида '15-10-2026 — 23-10-2026' или '15-10-2026 - 23-10-2026'"""
    if not period_str:
        return None, None

    # Разделяем по дефису в формате запроса
    period_str = period_str.replace("+%E2%80%94+", " — ").replace(" - ", " — ")
    parts = re.split(r' — ', period_str.strip()) # 06-10-2026 — 16-10-2026

    if len(parts) == 1:
        try:
            start_date = datetime.strptime(parts[0].strip(), "%d-%m-%Y").date()
            end_date = start_date
            logger.info(f"Дата является одним днём: start={start_date}")
            return start_date, end_date
        except ValueError as e:
            logger.warning(f"Не удалось распарсить диапазон дат '{period_str}': {e}")
            return None, None

    if len(parts) == 2:
        try:
            start_date = datetime.strptime(parts[0].strip(), "%d-%m-%Y").date()
            end_date = datetime.strptime(parts[1].strip(), "%d-%m-%Y").date()
            logger.info(f"Успешно распарсен диапазон дат: start={start_date}, end={end_date}")
            return start_date, end_date
        except ValueError as e:
            logger.warning(f"Не удалось распарсить диапазон дат '{period_str}': {e}")
            return None, None

    logger.warning(f"Неверный формат диапазона дат: '{period_str}' (ожидается 2 части, разделенные тире)")
    return None, None


# Создание (VIEWER [x], ASSET_RESPONSIBLE/ASSETS_MANAGER/ADMIN [+] )
@router_assets.post(
    "/",
    response_model=AssetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Создание актива / Create Asset",
    description=(
            "RU: Создает новый актив в системе. Выполняет проверку прав доступа на запись (write) для указанного типа актива.\n\n"
            "EN: Creates a new asset in the system. Performs a write permission check for the specified asset type."
    )
)
async def create_asset_endpoint(
        request: Request,
        data: AssetCreate,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.EDIT_ASSETS))
):
    """Создать актив. Проверка права write на тип актива."""
    await check_asset_permission(db, request, data.asset_type_id, "write")
    return await create_asset(db, data, current_user.employee_id)

# @router_assets.get(
#     "/",
#     response_model=PaginatedResponse[AssetResponse],
#     summary="Получение списка активов / Get Assets List",
#     description=(
#             "RU: Возвращает пагинированный список активов с объединением данных из локальной базы данных и системы SAP. "
#             "Поддерживает расширенную фильтрацию по названию, статусу, инвентарному и серийному номерам, сотрудникам, "
#             "центрам затрат (MVZ), датам технического обслуживания и режимам поиска.\n\n"
#             "EN: Returns a paginated list of assets merging data from the local database and the SAP system. "
#             "Supports advanced filtering by name, status, inventory and serial numbers, employees, "
#             "cost centers (MVZ), service dates, and search modes."
#     )
# )
# async def get_assets(
#         page: int = Query(1, ge=1, description="Номер страницы (начинается с 1)"),
#         page_size: int = Query(100, ge=1, le=100, description="Размер страницы"),
#         name: Optional[str] = Query(None, description="Поиск по названию актива"),
#         asset_id: Optional[int] = Query(None, description="Поиск по asset_id (one Local DB)"),
#         material_id: Optional[str] = Query(None, description="Поиск по material_id (one SAP)"),
#         inventory_id: Optional[str] = Query(None, description="Инвентарный номер"),
#         serial_number: Optional[str] = Query(None, description="Серийный номер"),
#         asset_status: Optional[str] = Query(None, description="Статус актива"),
#         model_id: Optional[int] = Query(None, description="ID модели"),
#         asset_type_id: Optional[int] = Query(None, description="ID типа актива"),
#         parent_id: Optional[int] = Query(None, description="ID родительского актива"),
#         employee_id: Optional[str] = Query(None, description="Табельный номер сотрудника"),
#         only_my: Optional[bool] = Query(False, description="Показать только мои активы? (employee_id игнорируется)"),
#         search_mode: Literal["ALL", "NULLS", "NOT_NULLS"] = Query("ALL", description="Режим поиска SAP: all, not_nulls, nulls"),
#         is_sap: Literal["all", "local", "merge", "sap"] = Query("all", description="Режим отображения активов: all, local, merge, sap"),
#         is_write_off_date: Literal["ALL", "NULLS", "NOT_NULLS"] = Query("ALL", description="Фильтр по списанным активам: ALL, NULLS = НЕ списанные, NOT_NULLS = списанные"),
#
#         # Фильтры по MVZ:
#         cost_center_shortname_from: Optional[str] = Query(None, description="Ответственный департамент (short_name)"),
#         cost_center_shortname_from_mode: Literal["ALL", "NULLS", "NOT_NULLS"] = Query("ALL"),
#         cost_center_code_from: Optional[str] = Query(None, description="Код ответственного департамента"),
#         cost_center_code_from_search_mode: Literal["ALL", "NULLS", "NOT_NULLS"] = Query("ALL", description="Режим поиска по cost_center_code_from"),
#
#         cost_center_shortname: Optional[str] = Query(None, description="Департамент владельца (short_name)"),
#         cost_center_shortname_mode: Literal["ALL", "NULLS", "NOT_NULLS"] = Query("ALL"),
#         cost_center_code: Optional[str] = Query(None, description="Код департамента владельца"),
#
#         # Фильтр по дате ТО:
#         service_period: Optional[str] = Query(None, description="Диапазон дат для next_service (например, '13-10-2026 - 23-10-2026')"),
#
#         material_class: Optional[str] = Query(None, description="Фильтр по классу актива"),
#
#         db: AsyncSession = Depends(get_db),
#         current_user=Depends(require_authorized_user),
# ):
#     if only_my:
#         employee_id = current_user.employee_id
#
#     # Парсим диапазон дат
#     next_service_start, next_service_end = parse_service_period_range(service_period)
#
#
#     result = await get_assets_list_with_sap(
#         db=db,
#         page=page,
#         page_size=page_size,
#         name=name,
#         asset_id=asset_id,
#         material_id=material_id,
#         inventory_id=inventory_id,
#         serial_number=serial_number,
#         asset_status=asset_status,
#         model_id=model_id,
#         asset_type_id=asset_type_id,
#         parent_id=parent_id,
#         search_mode=search_mode,
#         employee_id=employee_id,
#         only_my=only_my,
#         is_sap=is_sap,
#
#         # Фильтры по MVZ
#         cost_center_shortname_from=cost_center_shortname_from,
#         cost_center_shortname_from_mode=cost_center_shortname_from_mode,
#         cost_center_code_from=cost_center_code_from,
#         cost_center_code_from_search_mode=cost_center_code_from_search_mode,
#
#         cost_center_shortname=cost_center_shortname,
#         cost_center_shortname_mode=cost_center_shortname_mode,
#         cost_center_code=cost_center_code,
#
#         # Фильтр по датам обслуживания
#         next_service_start=next_service_start,
#         next_service_end=next_service_end,
#
#         # Фильтр по классу актива
#         material_class=material_class,
#         is_write_off_date=is_write_off_date
#     )
#
#     return PaginatedResponse(**result)

# Только просмотр (VIEWER [+], остальные [+] кроме INVENTORY_COMMISSION - [x] )
@router_assets.get(
    "/",
    response_model=PaginatedResponse[AssetResponse],
    summary="Получение списка активов / Get Assets List",
    description=(
            "RU: Возвращает пагинированный список активов с объединением данных из локальной базы данных и системы SAP. "
            "Поддерживает расширенную фильтрацию. АВТОМАТИЧЕСКИ фильтрует результаты по департаментам, "
            "на которые у пользователя есть права доступа.\n\n "
            "EN: Returns a paginated list of assets merging data from the local database and the SAP system. "
            "Automatically filters results by departments the user has access to."
    )
)
async def get_assets(
        request: Request,  # Добавлено для извлечения токена

        page: int = Query(1, ge=1, description="Номер страницы (начинается с 1)"),
        page_size: int = Query(100, ge=1, le=100, description="Размер страницы"),
        name: Optional[str] = Query(None, description="Поиск по названию актива"),
        asset_id: Optional[int] = Query(None, description="Поиск по asset_id (one Local DB)"),
        material_id: Optional[str] = Query(None, description="Поиск по material_id (one SAP)"),
        inventory_id: Optional[str] = Query(None, description="Инвентарный номер"),
        serial_number: Optional[str] = Query(None, description="Серийный номер"),
        asset_status: Optional[str] = Query(None, description="Статус актива"),
        model_id: Optional[int] = Query(None, description="ID модели"),
        asset_type_id: Optional[int] = Query(None, description="ID типа актива"),
        parent_id: Optional[int] = Query(None, description="ID родительского актива"),
        employee_id: Optional[str] = Query(None, description="Табельный номер сотрудника"),
        only_my: Optional[bool] = Query(False, description="Показать только мои активы? (employee_id игнорируется)"),
        search_mode: Literal["ALL", "NULLS", "NOT_NULLS"] = Query("ALL", description="Режим поиска SAP: all, not_nulls, nulls"),
        is_sap: Literal["all", "local", "merge", "sap"] = Query("all", description="Режим отображения активов: all, local, merge, sap"),
        is_write_off_date: Literal["ALL", "NULLS", "NOT_NULLS"] = Query("ALL", description="Фильтр по списанным активам: ALL, NULLS = НЕ списанные, NOT_NULLS = списанные"),

        # Фильтры по MVZ:
        cost_center_shortname_from: Optional[str] = Query(None, description="Ответственный департамент (short_name)"),
        cost_center_shortname_from_mode: Literal["ALL", "NULLS", "NOT_NULLS"] = Query("ALL"),
        cost_center_code_from: Optional[str] = Query(None, description="Код ответственного департамента"),
        cost_center_code_from_search_mode: Literal["ALL", "NULLS", "NOT_NULLS"] = Query("ALL", description="Режим поиска по cost_center_code_from"),
        cost_center_shortname: Optional[str] = Query(None, description="Департамент владельца (short_name)"),
        cost_center_shortname_mode: Literal["ALL", "NULLS", "NOT_NULLS"] = Query("ALL"),
        cost_center_code: Optional[str] = Query(None, description="Код департамента владельца"),

        # Фильтр по дате ТО:
        service_period: Optional[str] = Query(None, description="Диапазон дат для next_service (например, '13-10-2026 - 23-10-2026')"),
        material_class: Optional[str] = Query(None, description="Фильтр по классу актива"),

        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.VIEW_ASSETS))
):
    next_service_start, next_service_end = parse_service_period_range(service_period)

    # ==============================================================================
    # БЕЗОПАСНАЯ ФИЛЬТРАЦИЯ ПО ДЕПАРТАМЕНТАМ (COST CENTER)
    # ==============================================================================
    # По умолчанию пользователь видит только те активы, на департаменты которых у него есть права
    # (определяется через иерархию его департамента и таблицу SapDepartment).
    # Но есть исключение, если пользователь запрашивает только свои активы - то мы снимает ограничение по департаментам

    if only_my:
        employee_id = current_user.employee_id
        safe_cost_center_code_from = None
    else:
        safe_cost_center_code_from = await resolve_cost_center_filter(
            db=db,
            request=request,
            requested_codes=cost_center_code_from,
            action="read",
            # current_user=current_user
        )

    result = await get_assets_list_with_sap(
        db=db,
        page=page,
        page_size=page_size,
        name=name,
        asset_id=asset_id,
        material_id=material_id,
        inventory_id=inventory_id,
        serial_number=serial_number,
        asset_status=asset_status,
        model_id=model_id,
        asset_type_id=asset_type_id,
        parent_id=parent_id,
        search_mode=search_mode,
        employee_id=employee_id,
        only_my=only_my,
        is_sap=is_sap,

        # Передаем БЕЗОПАСНЫЕ, отфильтрованные по иерархии коды департаментов!
        cost_center_shortname_from=cost_center_shortname_from,
        cost_center_shortname_from_mode=cost_center_shortname_from_mode,
        cost_center_code_from=safe_cost_center_code_from,
        cost_center_code_from_search_mode=cost_center_code_from_search_mode,
        cost_center_shortname=cost_center_shortname,
        cost_center_shortname_mode=cost_center_shortname_mode,
        cost_center_code=cost_center_code,

        next_service_start=next_service_start,
        next_service_end=next_service_end,
        material_class=material_class,
        is_write_off_date=is_write_off_date
    )
    return PaginatedResponse(**result)

@router_assets.get(
    "/{asset_id}",
    response_model=AssetResponse,
    summary="Получение актива по ID / Get Asset by ID",
    description=(
            "RU: Возвращает подробную информацию об активе по его уникальному идентификатору. "
            "Проверяет наличие прав на чтение (read) для данного типа актива и обогащает данные актива.\n\n"
            "EN: Returns detailed information about an asset by its unique identifier. "
            "Checks for read permissions for the given asset type and enriches the asset data."
    )
)
async def get_asset(
        request: Request,
        asset_id: int,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user)
):
    obj = await get_asset_by_id(db, asset_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Актив не найден")

    # Проверка прав напрямую через asset_type_id
    await check_asset_permission(db, request, obj.asset_type_id, "read")

    await bulk_enrich_assets(db, [obj])
    
    return obj

# Редактирование (VIEWER [x], ASSET_RESPONSIBLE/ASSETS_MANAGER/ADMIN [+] )
@router_assets.patch(
    "/{asset_id}",
    response_model=AssetResponse,
    summary="Обновление данных актива / Update Asset",
    description=(
            "RU: Обновляет данные существующего актива по его ID. "
            "Проверяет наличие прав на запись (write) для типа актива (используется новый тип из запроса или существующий).\n\n"
            "EN: Updates the data of an existing asset by its ID. "
            "Checks for write permissions for the asset type (uses the new type from the request or the existing one)."
    )
)
async def update_asset_endpoint(
        request: Request,
        asset_id: int,
        data: AssetUpdate,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.EDIT_ASSETS))
):
    # Проверяем существование актива (но не блокируем, если его нет)
    obj = await get_asset_by_id(db, asset_id)

    # Проверка прав доступа (только если актив существует)
    if obj:
        final_asset_type_id = data.asset_type_id if data.asset_type_id is not None else obj.asset_type_id
        if final_asset_type_id:
            await check_asset_permission(db, request, final_asset_type_id, "write")

    # Обновляем или создаем актив
    updated = await update_asset(db, asset_id, data, current_user.employee_id)

    if not updated:
        raise HTTPException(status_code=404, detail="Не удалось создать или обновить актив")

    return updated

# Удаление (VIEWER [x], ASSET_RESPONSIBLE/ASSETS_MANAGER/ADMIN [+] )
@router_assets.delete(
    "/{asset_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Удаление актива / Delete Asset",
    description=(
            "RU: Удаляет актив из системы по его ID. "
            "Проверяет наличие прав на запись (write) для типа актива перед выполнением удаления.\n\n"
            "EN: Deletes an asset from the system by its ID. "
            "Checks for write permissions for the asset type before performing the deletion."
    )
)
async def delete_asset_endpoint(
        request: Request,
        asset_id: int,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.EDIT_ASSETS))
):
    obj = await get_asset_by_id(db, asset_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Актив не найден")

    # Проверка прав напрямую через asset_type_id
    await check_asset_permission(db, request, obj.asset_type_id, "write")

    success = await delete_asset(db, asset_id)
    if not success:
        raise HTTPException(status_code=404, detail="Актив не найден")

# Только просмотр (VIEWER [+], остальные [+] кроме INVENTORY_COMMISSION - [x] )
@router_assets.get(
    "/{asset_id}/children",
    response_model=List[AssetShortResponse],
    summary="Получение дочерних активов / Get Child Assets",
    description=(
            "RU: Возвращает список всех дочерних активов, связанных с указанным родительским активом через `parent_id`. "
            "Проверяет права на чтение (read) родительского актива.\n\n"
            "EN: Returns a list of all child assets associated with the specified parent asset via `parent_id`. "
            "Checks for read permissions on the parent asset."
    )
)
async def get_asset_children_endpoint(
        request: Request,
        asset_id: int,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.VIEW_ASSETS))
):
    """Получение всех детей актива через parent_id"""
    parent = await get_asset_by_id(db, asset_id)
    if not parent:
        raise HTTPException(status_code=404, detail="Актив не найден")

    # Проверка прав напрямую через asset_type_id родителя
    await check_asset_permission(db, request, parent.asset_type_id, "read")

    children = await get_asset_children(db, asset_id)
    return children


def wrap_text(text: str, max_length: int = 15, max_lines: int = 3) -> list:
    """Разбивает текст на строки по словам, не превышая max_length символов."""
    if not text:
        return [""]

    words = text.split()
    lines = []
    current_line = []
    current_length = 0

    for word in words:
        word_len = len(word)
        # Проверяем, поместится ли слово в текущую строку (+1 на пробел, если это не первое слово)
        if current_length + word_len + (1 if current_line else 0) <= max_length:
            current_line.append(word)
            current_length += word_len + (1 if current_line else 0)
        else:
            lines.append(" ".join(current_line))
            current_line = [word]
            current_length = word_len

    if current_line:
        lines.append(" ".join(current_line))

    # Обрезаем до максимального количества строк, чтобы не сломать верстку этикетки
    return lines[:max_lines]

@router_assets.post(
    "/generate-qr",
    summary="Генерация QR-кода для этикетки / Generate QR Code for Label",
    description=(
            "RU: Генерирует SVG-изображение этикетки (70x25 мм) с QR-кодом, инвентарным или серийным номерами, "
            "а также наименованием актива с автоматическим переносом строк. Возвращает изображение в формате Base64 Data URI.\n\n"
            "EN: Generates an SVG label image (70x25 mm) containing a QR code, inventory or serial numbers, "
            "and the asset name with automatic line wrapping. Returns the image as a Base64 Data URI."
    )
)
async def generate_qr_code(request: QRCodeRequest):
    qr_data = request.serial_number if request.serial_number else request.inventory_id

    # Генерация матрицы QR-кода (box_size=5 соответствует вашему примеру h 5 v 5)
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=6,
        border=0,
    )
    qr.add_data(qr_data)
    qr.make(fit=True)
    matrix = qr.get_matrix()

    paths = []
    for y, row in enumerate(matrix):
        for x, cell in enumerate(row):
            if cell:
                paths.append(f'M {x * 5} {y * 5} h 5 v 5 h -5 Z')

    qr_path_svg = f'<path d="{" ".join(paths)}" fill="black" />'

    # Обработка переноса наименования
    serial_display = request.serial_number if request.serial_number else "Не указан"
    name_lines = wrap_text(request.name, max_length=24, max_lines=3)

    # Генерируем SVG <text> теги для каждой строки названия.
    # Начальная Y = 55, шаг = +25 (55, 80, 105)
    name_svg_elements = []
    for i, line in enumerate(name_lines):
        y_pos = 35 + (i * 30)
        name_svg_elements.append(f'<text font-weight="bold" x="270" y="{y_pos}">{line}</text>')

    name_lines_svg = "\n        ".join(name_svg_elements)

    # SVG-шаблон
    svg_template = """<svg xmlns="http://www.w3.org/2000/svg" width="70mm" height="25mm" viewBox="0 0 827 295">
    <title>Этикетка 70×25</title>
    <g transform="scale(1.03375000 1.18000000)">
        <!-- Фон -->
        <rect width="100%" height="100%" fill="white" />
        <!-- Внешняя рамка -->
        <rect x="10" y="10" width="780" height="230" fill="none" stroke="black" stroke-width="2" />
        <!-- Вертикальные линии -->
        <!-- Линия после левой колонки -->
        <line x1="255" y1="10" x2="255" y2="240" stroke="black" stroke-width="2" />
        <!-- Линия перед QR-кодом -->
        <line x1="630" y1="10" x2="630" y2="240" stroke="black" stroke-width="2" />
        <!-- Горизонтальные линии -->
        <!-- Линия между "Наименование" и "Инвентарный номер" -->
        <line x1="10" y1="110" x2="630" y2="110" stroke="black" stroke-width="2" />
        <!-- Линия между "Инвентарный номер" и "Серийный номер" -->
        <line x1="10" y1="170" x2="630" y2="170" stroke="black" stroke-width="2" />
        
        <!-- Текст: Левая колонка -->
        <g font-family="Arial, sans-serif" font-weight="bold" font-size="28" fill="black">
            <!-- Наименование OC -->
            <text x="15" y="75">Fixed asset name</text>
            <!-- Инвентарный номер -->
            <text x="15" y="145">Inventory number</text>
            <!-- Серийный номер -->
            <text x="15" y="215">Serial number</text>
        </g>
        
        <!-- Текст: Средняя колонка (заполнители) -->
        <g font-family="Arial, sans-serif" font-size="26" fill="black">
            <!-- Наименование OC значение (динамический перенос) -->
            {name_lines}
            <!-- Инвентарный номер значение -->
            <text font-size="38" font-weight="bold" x="270" y="150">{inventory_id}</text>
            <!-- Серийный номер значение -->
            <text font-size="32" font-weight="bold" x="270" y="215">{serial_number}</text>
        </g>
        
        <g transform="translate(660, 70)">
            {qr_code_path}
        </g>

    </g>
</svg>"""

    # Сборка финального SVG
    final_svg = svg_template.format(
        qr_code_path=qr_path_svg,
        name_lines=name_lines_svg.replace('&', '&amp;'),
        inventory_id=request.inventory_id,
        serial_number=serial_display
    )

    # 7. Кодирование в Base64 для формата data URI
    svg_bytes = final_svg.encode('utf-8')
    base64_encoded = base64.b64encode(svg_bytes).decode('utf-8')
    data_uri = f"data:image/svg+xml;base64,{base64_encoded}"

    return Response(content=data_uri, media_type="image/svg+xml")