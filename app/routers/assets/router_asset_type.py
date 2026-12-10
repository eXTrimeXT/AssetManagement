import logging
from fastapi import APIRouter, Depends, HTTPException, status, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Optional
from app.database.connection import get_db
from app.database.assets.crud_asset_type import (
    create_asset_type, get_asset_type_by_id, get_asset_types_list,
    update_asset_type, delete_asset_type
)
from app.schemas.assets.AssetTypeSchemas import AssetTypeCreate, AssetTypeUpdate, AssetTypeResponse
from app.services.auth.auth_service import require_authorized_user, get_token_from_request
from app.services.auth.permission_checker import check_permission, require_capability, Capability
from app.services.auth.auth_service import check_assets_is_admin

logger = logging.getLogger(__name__)
router_asset_types = APIRouter(prefix="/assets-types", tags=["Asset Types"])

@router_asset_types.post(
    "/",
    response_model=AssetTypeResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Создать тип актива / Create Asset Type",
    description=(
            "RU: Создает новый тип актива в системе. Проверяет наличие права на запись (`write`) "
            "для создаваемого типа актива (ключом права является `en_name`). "
            "При отсутствии прав возвращается ошибка 403. "
            "Требуется авторизация пользователя.\n\n"
            "EN: Creates a new asset type in the system. Checks for write permission (`write`) "
            "for the asset type being created (the permission key is `en_name`). "
            "If permissions are missing, a 403 error is returned. "
            "User authorization is required."
    )
)
async def create_asset_type_endpoint(
        data: AssetTypeCreate,
        request: Request,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.EDIT_ASSETS))
):
    """
    Создать тип актива.
    Проверяем право write на конкретный тип (data.en_name).
    """
    # Проверяем право write на тип актива (en_name = ключ в permissions)
    has_perm = await check_permission(request, data.en_name, "write")
    if not has_perm:
        raise HTTPException(
            status_code=403,
            detail=f"Нет права 'write' на тип актива '{data.en_name}'"
        )

    return await create_asset_type(db, data, current_user.employee_id)


@router_asset_types.get(
    "/",
    response_model=List[AssetTypeResponse],
    summary="Получить список типов активов / Get Asset Types List",
    description=(
            "RU: Возвращает список типов активов с поддержкой пагинации (`skip`, `limit`) "
            "и фильтрации по `name` и `en_name`. Для администраторов активов "
            "(`check_assets_is_admin`) возвращаются все типы. Для остальных пользователей "
            "список фильтруется на основе права `read` для каждого типа (по `en_name`). "
            "Требуется авторизация пользователя.\n\n"
            "EN: Returns a list of asset types with pagination support (`skip`, `limit`) "
            "and filtering by `name` and `en_name`. For asset administrators "
            "(`check_assets_is_admin`), all types are returned. For other users, "
            "the list is filtered based on the `read` permission for each type (by `en_name`). "
            "User authorization is required."
    )
)
async def get_asset_types(
        request: Request,
        skip: int = Query(0, ge=0),
        limit: int = Query(50, ge=1, le=100),
        name: Optional[str] = Query(None),
        en_name: Optional[str] = Query(None),
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.VIEW_ASSETS))
):
    """
    Получить список типов активов.
    Возвращает только те типы, на которые у пользователя есть право read.
    """
    # Получаем все типы с учётом фильтров
    all_types = await get_asset_types_list(db, skip, limit, name, en_name)
    token = await get_token_from_request(request)

    # Исключение для админов активов: доступ ко всем типам
    if check_assets_is_admin(token):
        logger.debug(f"{token} имеем права админа!")
        return all_types

    # Фильтруем по правам read
    accessible_types = []
    for asset_type in all_types:
        # Проверяем право read на конкретный тип (en_name = ключ в permissions)
        has_perm = await check_permission(request, asset_type.en_name, "read")
        if has_perm:
            accessible_types.append(asset_type)
            # logger.debug(f"Есть право read на {asset_type.en_name}")
    return accessible_types


@router_asset_types.get(
    "/{asset_type_id}",
    response_model=AssetTypeResponse,
    summary="Получить тип актива по ID / Get Asset Type by ID",
    description=(
            "RU: Возвращает информацию о типе актива по его уникальному идентификатору `asset_type_id`. "
            "Проверяет наличие права на чтение (`read`) для данного типа (по `en_name`). "
            "Если тип не найден — возвращается ошибка 404, при отсутствии прав — 403. "
            "Требуется авторизация пользователя.\n\n"
            "EN: Returns information about an asset type by its unique identifier `asset_type_id`. "
            "Checks for read permission (`read`) for the given type (by `en_name`). "
            "If the type is not found, a 404 error is returned; if permissions are missing, a 403 error is returned. "
            "User authorization is required."
    )
)
async def get_asset_type(
        asset_type_id: int,
        request: Request,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.VIEW_ASSETS))
):
    obj = await get_asset_type_by_id(db, asset_type_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Тип актива не найден")

    # Проверяем право read на конкретный тип
    has_perm = await check_permission(request, obj.en_name, "read")
    if not has_perm:
        raise HTTPException(
            status_code=403,
            detail=f"Нет права 'read' на тип актива '{obj.en_name}'"
        )
    return obj


@router_asset_types.patch(
    "/{asset_type_id}",
    response_model=AssetTypeResponse,
    summary="Обновить тип актива / Update Asset Type",
    description=(
            "RU: Обновляет данные существующего типа актива по его `asset_type_id`. "
            "Проверяет наличие права на запись (`write`) для типа актива — "
            "используется новый `en_name` из запроса, если он указан, иначе — текущий. "
            "Если тип не найден — возвращается ошибка 404, при отсутствии прав — 403. "
            "Требуется авторизация пользователя.\n\n"
            "EN: Updates the data of an existing asset type by its `asset_type_id`. "
            "Checks for write permission (`write`) for the asset type — "
            "uses the new `en_name` from the request if provided, otherwise the current one. "
            "If the type is not found, a 404 error is returned; if permissions are missing, a 403 error is returned. "
            "User authorization is required."
    )
)
async def update_asset_type_endpoint(
        asset_type_id: int,
        data: AssetTypeUpdate,
        request: Request,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.EDIT_ASSETS))
):
    """
    Обновить тип актива.
    Проверяем право write на тип (старый или новый en_name).
    """
    # Получаем текущий объект для определения en_name
    obj = await get_asset_type_by_id(db, asset_type_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Тип актива не найден")

    # Определяем en_name для проверки (новый или старый)
    check_en_name = data.en_name if data.en_name else obj.en_name

    has_perm = await check_permission(request, check_en_name, "write")
    if not has_perm:
        raise HTTPException(
            status_code=403,
            detail=f"Нет права 'write' на тип актива '{check_en_name}'"
        )

    updated = await update_asset_type(db, asset_type_id, data)
    return updated

@router_asset_types.delete(
    "/{asset_type_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Удалить тип актива / Delete Asset Type",
    description=(
            "RU: Удаляет тип актива по его `asset_type_id`. "
            "Перед удалением проверяется наличие права на запись (`write`) для данного типа (по `en_name`). "
            "Если тип не найден — возвращается ошибка 404, при отсутствии прав — 403. "
            "При успешном удалении возвращается статус 204 (No Content). "
            "Требуется авторизация пользователя.\n\n"
            "EN: Deletes an asset type by its `asset_type_id`. "
            "Before deletion, write permission (`write`) is checked for the given type (by `en_name`). "
            "If the type is not found, a 404 error is returned; if permissions are missing, a 403 error is returned. "
            "On successful deletion, a 204 (No Content) status is returned. "
            "User authorization is required."
    )
)
async def delete_asset_type_endpoint(
        asset_type_id: int,
        request: Request,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.EDIT_ASSETS))
):
    """
    Удалить тип актива.
    Проверяем право write на тип.
    """
    obj = await get_asset_type_by_id(db, asset_type_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Тип актива не найден")

    has_perm = await check_permission(request, obj.en_name, "write")
    if not has_perm:
        raise HTTPException(
            status_code=403,
            detail=f"Нет права 'write' на тип актива '{obj.en_name}'"
        )

    success = await delete_asset_type(db, asset_type_id)
    if not success:
        raise HTTPException(status_code=404, detail="Тип актива не найден")