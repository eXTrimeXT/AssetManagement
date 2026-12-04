from typing import List
from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession
from app.database.connection import get_db
from app.database.permissions.crud_permissions_department import get_available_departments_for_user
from app.services.auth.auth_service import require_authorized_user
from app.services.auth.permission_checker import require_capability, Capability
from app.schemas.permissions.DepartmentPermissionsResponse import DepartmentPermissionsResponse

router_permissions = APIRouter(prefix="/permissions", tags=["Permissions"])

@router_permissions.get(
    "/departments/available",
    response_model=List[DepartmentPermissionsResponse],
    summary="Получить список доступных департаментов текущего пользователя",
    description=(
            "RU: Возвращает список департаментов, к которым у авторизованного пользователя есть доступ. "
            "Проверка прав осуществляется через permission_checker на основе роли пользователя.\n\n"
            "- ADMIN и INVENTORY_COMMISSION видят ВСЕ департаменты.\n"
            "- VIEWER, ASSET_RESPONSIBLE, ASSETS_MANAGER видят свою иерархию (департамент + отдел + группа)."
    )
)
async def get_available_departments(
        request: Request,  # <-- Передаём request для определения роли и scope
        db: AsyncSession = Depends(get_db),
        current_user=Depends(require_authorized_user),
        _cap=Depends(require_capability(Capability.VIEW_ASSETS))
):
    # Вызываем CRUD-функцию с request
    departments = await get_available_departments_for_user(
        db=db,
        request=request,
        current_user=current_user
    )

    return departments