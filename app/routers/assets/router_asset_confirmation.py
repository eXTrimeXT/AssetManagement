import logging
from typing import Optional, Literal

from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.connection import get_db
from app.database.assets.crud_asset_confirmation import (
    create_confirmation_request,
    process_confirmation,
    get_confirmations_list,
    get_last_confirmation
)
from app.schemas.assets.AssetConfirmationSchemas import CreateConfirmationRequest, ConfirmAssetRequest, AssetConfirmationResponse
from app.services.auth.auth_service import require_authorized_user
from app.schemas.PaginationResponse import PaginatedResponse
from app.services.auth.permission_checker import require_capability, Capability

logger = logging.getLogger(__name__)

router_asset_confirmation = APIRouter(prefix="/asset-confirmations", tags=["Asset Confirmations"])

@router_asset_confirmation.post(
    "/request",
    status_code=status.HTTP_201_CREATED,
    summary="Создать заявку на подтверждение наличия актива / Create Asset Confirmation Request",
    description=(
            "RU: Создает заявку на подтверждение наличия активов. "
            "Если указан `employee_id` — создаются запросы на все активы, числящиеся за этим сотрудником. "
            "Если указан `asset_id` или `material_id` — создается запрос для всех текущих ответственных за этот актив. "
            "Требуется авторизация пользователя.\n\n"
            "EN: Creates a request for asset presence confirmation. "
            "If `employee_id` is specified, requests are created for all assets assigned to that employee. "
            "If `asset_id` or `material_id` is specified, a request is created for all current responsible persons for that asset. "
            "User authorization is required."
    )
)
async def endpoint_create_confirmation_request(
        request: CreateConfirmationRequest,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.EDIT_ASSETS))
):
    """
    Создает заявку на подтверждение.
    - Если указан employee_id: создает запросы на все активы, числящиеся за этим сотрудником.
    - Если указан asset_id или material_id: создает запрос для всех текущих ответственных за этот актив.
    """
    try:
        result = await create_confirmation_request(
            db=db,
            request=request,
            requested_by=current_user.employee_id
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception as e:
        logger.error(f"Ошибка при создании заявки на подтверждение: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Внутренняя ошибка сервера")


@router_asset_confirmation.post(
    "/confirm",
    status_code=status.HTTP_200_OK,
    summary="Подтвердить наличие актива / Confirm Asset Presence",
    description=(
            "RU: Подтверждает наличие актива. Актив идентифицируется по одному из вариантов: "
            "`asset_id` (прямой ID актива из локальной БД), `serial_number` (серийный номер), "
            "`inventory_id` (инвентарный номер) или их комбинации (поиск через OR). "
            "При статусе `not_found` или `damaged` обязательно указание комментария. "
            "Требуется авторизация пользователя.\n\n"
            "EN: Confirms the presence of an asset. The asset is identified by one of the following: "
            "`asset_id` (direct asset ID from the local DB), `serial_number`, `inventory_id`, "
            "or a combination of them (search via OR). "
            "A comment is required when the status is `not_found` or `damaged`. "
            "User authorization is required."
    )
)
async def endpoint_confirm_asset(
        request: ConfirmAssetRequest,
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.VIEW_ASSETS))
):
    """
    Подтверждает наличие актива.

    Актив идентифицируется по одному из вариантов:
    - `asset_id` — прямой ID актива из локальной БД
    - `serial_number` — серийный номер
    - `inventory_id` — инвентарный номер
    - комбинация `serial_number` и/или `inventory_id` (поиск через OR)
    """
    if request.status in ["not_found", "damaged"] and not request.comment:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Комментарий обязателен при статусе 'not_found' или 'damaged'"
        )

    try:
        result = await process_confirmation(
            db=db,
            request=request,
            current_user_employee_id=current_user.employee_id
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    except Exception as e:
        logger.error(f"Ошибка при подтверждении актива: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Внутренняя ошибка сервера")


@router_asset_confirmation.get(
    "/",
    response_model=PaginatedResponse,
    summary="Получить список запросов на подтверждение / Get Asset Confirmation Requests List",
    description=(
            "RU: Возвращает пагинированный список запросов на подтверждение наличия активов "
            "с поддержкой фильтрации по `asset_id`, статусу подтверждения (`pending`, `confirmed`, "
            "`not_found`, `damaged`), табельному номеру сотрудника и параметром `only_my` "
            "для отображения только подтверждений текущего пользователя. "
            "Данные обогащены названиями активов и ФИО сотрудников. Требуется авторизация.\n\n"
            "EN: Returns a paginated list of asset presence confirmation requests "
            "with filtering support by `asset_id`, confirmation status (`pending`, `confirmed`, "
            "`not_found`, `damaged`), employee ID, and the `only_my` parameter "
            "to display only the current user's confirmations. "
            "Data is enriched with asset names and employee full names. Authorization is required."
    )
)
async def endpoint_get_confirmations_list(
        asset_id: Optional[int] = Query(None, description="Фильтр по ID актива"),
        status_confirmation: Optional[Literal["pending", "confirmed", "not_found", "damaged"]] = Query(None, description="Фильтр по статусу"),
        only_my: Optional[bool] = Query(False, description="Показать только мои подтверждения"),
        employee_id: Optional[str] = Query(None, description="Фильтр по табельному номеру сотрудника"),
        page: int = Query(1, ge=1, description="Номер страницы (начинается с 1)"),
        page_size: int = Query(100, ge=1, le=200, description="Размер страницы"),
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.VIEW_ASSETS))
):
    """
    Возвращает список запросов на подтверждение с возможностью фильтрации и пагинацией.
    Данные обогащены названиями активов и ФИО сотрудников.
    """
    if only_my:
        employee_id = current_user.employee_id

    try:
        result = await get_confirmations_list(
            db=db,
            asset_id=asset_id,
            employee_id=employee_id,
            status=status_confirmation,
            page=page,
            page_size=page_size
        )
        return PaginatedResponse(**result)
    except Exception as e:
        logger.error(f"Ошибка при получении списка подтверждений: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Внутренняя ошибка сервера")


@router_asset_confirmation.get(
    "/last",
    response_model=Optional[AssetConfirmationResponse],
    summary="Получить последнюю запись о подтверждении / Get Last Asset Confirmation Record",
    description=(
            "RU: Возвращает последнюю запись о подтверждении наличия актива для текущего авторизованного пользователя. "
            "Полезные сценарии: отображение статуса последнего подтверждения на карточке актива (когда и кем), "
            "проверка, когда конкретный сотрудник последний раз подтверждал наличие актива. "
            "Если записей нет — возвращается `null`. Требуется авторизация.\n\n"
            "EN: Returns the latest asset presence confirmation record for the current authenticated user. "
            "Useful scenarios: displaying the latest confirmation status on the asset card (when and by whom), "
            "checking when a specific employee last confirmed the asset's presence. "
            "If no records exist, `null` is returned. Authorization is required."
    )
)
async def endpoint_get_last_confirmation(
        asset_id: int = Query(..., description="ID актива"),
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.VIEW_ASSETS))
):
    """
    Возвращает последнюю запись о подтверждении наличия актива.

    Полезные сценарии использования:
    - UI показывает на карточке актива статус последнего подтверждения (когда и кем).
    - Если указан employee_id — можно узнать, когда конкретный сотрудник последний раз
      подтверждал наличие актива.
    - Если записей нет — вернется null.
    """
    try:
        result = await get_last_confirmation(
            db=db,
            asset_id=asset_id,
            employee_id=current_user.employee_id
        )
        return result
    except Exception as e:
        logger.error(f"Ошибка при получении последней записи о подтверждении: {e}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Внутренняя ошибка сервера")