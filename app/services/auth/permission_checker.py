import logging
from fastapi import HTTPException, Request
from typing import List, Optional, Literal, Set
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.auth.auth_service import (
    get_token_from_request,
    get_user_from_token,
    check_assets_is_admin,
    get_assets_role,
    get_assets_capabilities,
    get_assets_is_admin,
    get_assets_types,
)
from app.database.assets import get_asset_type_by_id
from app.database.zup.crud_zup_departments import get_hierarchy_departments
from app.models.sap.SapDepartment import SapDepartment
from app.models.zup.department import ZupDepartment

logger = logging.getLogger(__name__)

WITHOUT_TYPE_EN_NAME = "without_type"

# ==============================================================================
# 0. РОЛИ, CAPABILITIES И SCOPE (точно по ТЗ)
# ==============================================================================

class Role:
    VIEWER = "VIEWER"
    ADMIN = "ADMIN"
    INVENTORY_COMMISSION = "INVENTORY_COMMISSION"
    ASSET_RESPONSIBLE = "ASSET_RESPONSIBLE"
    ASSETS_MANAGER = "ASSETS_MANAGER"


class Capability:
    """Capabilities сопоставлены с assets.permissions из токена."""
    VIEW_ASSETS = "ASSET_READ"
    EDIT_ASSETS = "ASSET_WRITE"
    VIEW_INVENTORY = "INVENTORY_VIEW"
    CREATE_INVENTORY = "INVENTORY_RUN"  # создание/проведение/завершение
    DELETE_INVENTORY = "DELETE_INVENTORY"  # удаление


class DepartmentScope:
    ALL = "all"
    OWN_DEPARTMENT_FULL = "own_department_full"  # свой деп + ВСЕ отделы + ВСЕ группы
    OWN_HIERARCHY = "own_hierarchy"  # деп + отдел + группа
    OWN_DEPARTMENT = "own_department"  # только деп


ALL_ROLES = {Role.VIEWER, Role.ADMIN, Role.INVENTORY_COMMISSION,
             Role.ASSET_RESPONSIBLE, Role.ASSETS_MANAGER}

# Матрица capabilities (СТРОГО по ТЗ)
ROLE_CAPABILITIES: dict = {
    # Наблюдатель: только смотреть активы. НЕ видит инвентаризацию.
    Role.VIEWER: {
        Capability.VIEW_ASSETS,
    },
    # Инвентаризационная комиссия: инвентаризации + просмотр активов
    Role.INVENTORY_COMMISSION: {
        Capability.VIEW_ASSETS,
        Capability.VIEW_INVENTORY,
        Capability.CREATE_INVENTORY,
    },
    # Ответственный за актив: любые действия с активами + просмотр инвентаризаций
    Role.ASSET_RESPONSIBLE: {
        Capability.VIEW_ASSETS,
        Capability.EDIT_ASSETS,
        Capability.VIEW_INVENTORY,
    },
    # Руководитель активов: всё
    Role.ASSETS_MANAGER: {
        Capability.VIEW_ASSETS,
        Capability.EDIT_ASSETS,
        Capability.VIEW_INVENTORY,
        Capability.CREATE_INVENTORY,
    },
    # Админ: всё
    Role.ADMIN: {
        Capability.VIEW_ASSETS,
        Capability.EDIT_ASSETS,
        Capability.VIEW_INVENTORY,
        Capability.CREATE_INVENTORY,
        Capability.DELETE_INVENTORY
    },
}

# Матрица scope видимости департаментов
ROLE_DEPARTMENT_SCOPE: dict = {
    Role.VIEWER: DepartmentScope.OWN_HIERARCHY,
    Role.ASSET_RESPONSIBLE: DepartmentScope.OWN_HIERARCHY,
    Role.ASSETS_MANAGER: DepartmentScope.OWN_DEPARTMENT_FULL,
    Role.INVENTORY_COMMISSION: DepartmentScope.ALL,
    Role.ADMIN: DepartmentScope.ALL,
}


# ==============================================================================
# 1. ИЗВЛЕЧЕНИЕ РОЛИ И CAPABILITIES
# ==============================================================================

def _get_user_role(token: str) -> Optional[str]:
    """Роль из assets.role. Fallback: assets_is_admin → ADMIN."""
    role = get_assets_role(token)
    if role and role in ALL_ROLES:
        return role
    if get_assets_is_admin(token) or check_assets_is_admin(token):
        return Role.ADMIN
    return None


def _get_user_capabilities(token: str) -> Set[str]:
    """Capabilities по роли. Fallback — прямой маппинг из assets.permissions."""
    role = _get_user_role(token)
    if role and role in ROLE_CAPABILITIES:
        return ROLE_CAPABILITIES[role]

    # Если роль неизвестна — берём capabilities напрямую из токена
    caps = set()
    for cap in get_assets_capabilities(token):
        if cap in {Capability.VIEW_ASSETS, Capability.EDIT_ASSETS,
                   Capability.VIEW_INVENTORY, Capability.CREATE_INVENTORY}:
            caps.add(cap)
    return caps


async def _collect_department_with_descendants(
        db: AsyncSession,
        department_guid: str,
) -> Set[str]:
    """
    Собирает short_name самого департамента и ВСЕХ его дочерних узлов
    (отделы, группы и deeper) рекурсивно вниз по дереву ZupDepartment.

    Используется для scope OWN_DEPARTMENT_FULL (ASSETS_MANAGER).
    """
    short_names: Set[str] = set()
    visited: Set[str] = set()
    current_level: List[str] = [department_guid]

    while current_level:
        # Защита от циклов и пустых guid
        current_level = [g for g in current_level if g and g not in visited]
        if not current_level:
            break
        visited.update(current_level)

        # Забираем узлы текущего уровня
        result = await db.execute(
            select(ZupDepartment).where(ZupDepartment.guid.in_(current_level))
        )
        nodes = result.scalars().all()
        for node in nodes:
            if node.short_name:
                short_names.add(str(node.short_name).strip().upper())

        # Следующий уровень — все дети текущих узлов
        children_result = await db.execute(
            select(ZupDepartment.guid).where(
                ZupDepartment.parent_guid.in_(current_level)
            )
        )
        current_level = [row[0] for row in children_result.all()]

    return short_names

async def has_capability(request: Request, capability: str) -> bool:
    """Есть ли у пользователя требуемая capability."""
    token = await get_token_from_request(request)
    return capability in _get_user_capabilities(token)


async def get_department_scope(request: Request) -> str:
    """Scope видимости департаментов по роли."""
    token = await get_token_from_request(request)
    role = _get_user_role(token)
    if role and role in ROLE_DEPARTMENT_SCOPE:
        return ROLE_DEPARTMENT_SCOPE[role]
    return DepartmentScope.OWN_HIERARCHY


def require_capability(capability: str):
    """FastAPI-зависимость: требует capability по матрице ролей."""
    async def dependency(request: Request):
        if not await has_capability(request, capability):
            raise HTTPException(
                status_code=403,
                detail=f"Нет права '{capability}' (роль не допускает это действие)"
            )
        token = await get_token_from_request(request)
        return get_user_from_token(token)
    return dependency


# ==============================================================================
# 2. ПРАВА НА ТИПЫ АКТИВОВ
# ==============================================================================

async def check_asset_permission(
        db: AsyncSession,
        request: Request,
        asset_type_id: Optional[int],
        action: Literal["read", "write"]
) -> None:
    """Проверяет право на тип актива через asset_type_id."""
    if asset_type_id is None or asset_type_id == 0:
        return
    asset_type = await get_asset_type_by_id(db, asset_type_id)
    if not asset_type:
        raise HTTPException(status_code=404, detail="Тип актива не найден")
    has_perm = await check_permission(request, asset_type.en_name, action)
    if not has_perm:
        raise HTTPException(
            status_code=403,
            detail=f"Нет права '{action}' на тип актива '{asset_type.en_name}'"
        )


async def check_permission(
        request: Request,
        resource: str,
        action: Literal["read", "write"]
) -> bool:
    """Проверяет право на тип актива из assets.types."""
    try:
        token = await get_token_from_request(request)
        if get_assets_is_admin(token) or check_assets_is_admin(token):
            return True
        if resource and resource.strip().lower() == WITHOUT_TYPE_EN_NAME.lower():
            return True
        types_perms = get_assets_types(token)
        if not types_perms:
            logger.warning("Права на типы активов не найдены в токене (assets.types)")
            return False
        resource_perms = types_perms.get(resource, {})
        has_permission = resource_perms.get(action, False)
        if not has_permission:
            user_data = get_user_from_token(token)
            logger.debug(f"Пользователь {user_data.login} не имеет права {action} на тип '{resource}'")
        return has_permission
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Ошибка проверки прав на тип актива: {e}")
        return False


async def check_any_permission(request: Request, action: Literal["read", "write"]) -> bool:
    """Проверяет наличие права на ЛЮБОЙ тип актива."""
    try:
        token = await get_token_from_request(request)
        if get_assets_is_admin(token) or check_assets_is_admin(token):
            return True
        types_perms = get_assets_types(token)
        if not types_perms:
            return False
        for resource, perms in types_perms.items():
            if resource == "users":
                continue
            if resource.strip().lower() == WITHOUT_TYPE_EN_NAME.lower():
                continue
            if perms.get(action, False):
                return True
        return False
    except Exception as e:
        logger.error(f"Ошибка проверки любых прав на типы: {e}")
        return False


async def get_accessible_asset_types(request: Request) -> List[str]:
    """Список типов активов с правом read."""
    token = await get_token_from_request(request)
    if get_assets_is_admin(token) or check_assets_is_admin(token):
        return ["*"]
    types_perms = get_assets_types(token)
    if not types_perms:
        return []
    accessible = [
        r for r, p in types_perms.items()
        if r != "users" and p.get("read", False)
    ]
    if WITHOUT_TYPE_EN_NAME not in accessible:
        accessible.append(WITHOUT_TYPE_EN_NAME)
    return accessible


# ==============================================================================
# 3. ПРАВА НА ДЕПАРТАМЕНТЫ (через иерархию + SapDepartment, с учётом scope)
# ==============================================================================

async def get_permitted_department_identifiers(
        db: AsyncSession,
        department_guid: Optional[str] = None,
        fallback_short_name: Optional[str] = None
) -> Set[str]:
    """
    Возвращает допустимые идентификаторы (department_code И short_name)
    на основе иерархии подразделения пользователя.

    Args:
        db: Сессия БД
        department_guid: GUID подразделения сотрудника (обычно группы) — ПРИОРИТЕТ
        fallback_short_name: Короткое имя департамента из токена (fallback)
    """
    # Получаем иерархию департаментов
    hierarchy = None
    if department_guid:
        hierarchy = await get_hierarchy_departments(db, guid=department_guid)
    elif fallback_short_name:
        hierarchy = await get_hierarchy_departments(db, short_name=fallback_short_name)

    if not hierarchy:
        logger.warning(f"Иерархия не найдена для guid={department_guid}, short_name={fallback_short_name}")
        return set()

    # Собираем short_name из всех уровней иерархии
    short_names = set()
    for level in [hierarchy.society, hierarchy.department, hierarchy.division, hierarchy.group]:
        if level and hasattr(level, "short_name") and level.short_name:
            short_names.add(str(level.short_name).strip().upper())

    if not short_names:
        return set()

    # Ищем department_code в SapDepartment по short_name
    query = select(SapDepartment.department_code).where(
        func.upper(SapDepartment.department_shortname).in_(list(short_names))
    )
    result = await db.execute(query)

    permitted: Set[str] = set()
    for row in result.all():
        if row[0] and str(row[0]).strip():
            permitted.add(str(row[0]).strip().upper())

    # Fallback: сами short_name как идентификаторы
    permitted.update(short_names)
    logger.debug(f"Разрешенные идентификаторы: {permitted}")
    return permitted


async def get_permitted_department_identifiers_by_request(
        db: AsyncSession,
        request: Request,
        current_user=None
) -> Set[str]:
    """
    Возвращает допустимые идентификаторы (department_code И short_name)
    в зависимости от scope роли пользователя.
    """
    # 1. Определяем scope видимости по роли из токена
    scope = await get_department_scope(request)

    # ADMIN и INVENTORY_COMMISSION (scope == ALL) видят все департаменты
    if scope == DepartmentScope.ALL:
        return {"*"}

    token = await get_token_from_request(request)

    # 2. Извлекаем department_guid из current_user (Employee.department_guid = GUID группы)
    department_guid = None
    if current_user and hasattr(current_user, "department_guid"):
        department_guid = current_user.department_guid

    # Fallback на short_name из токена
    fallback_short_name = None
    try:
        user_data = get_user_from_token(token)
        fallback_short_name = user_data.department
    except Exception:
        pass

    if not department_guid and not fallback_short_name:
        return set()

    # 3. Получаем иерархию департаментов из ZUP/1C
    hierarchy = None
    if department_guid:
        hierarchy = await get_hierarchy_departments(db, guid=department_guid)
    elif fallback_short_name:
        hierarchy = await get_hierarchy_departments(db, short_name=fallback_short_name)

    if not hierarchy:
        logger.warning(f"Иерархия не найдена для guid={department_guid}, short_name={fallback_short_name}")
        return set()

    # 4. Собираем short_name в зависимости от scope
    if scope == DepartmentScope.OWN_DEPARTMENT_FULL:
        # ASSETS_MANAGER: свой департамент + ВСЕ отделы + ВСЕ группы под ним
        if not hierarchy.department or not getattr(hierarchy.department, "guid", None):
            logger.warning("OWN_DEPARTMENT_FULL: департамент в иерархии не определён")
            return set()

        short_names = await _collect_department_with_descendants(
            db=db,
            department_guid=hierarchy.department.guid,
        )
    else:
        if scope == DepartmentScope.OWN_DEPARTMENT:
            # Только сам департамент (без отдела и группы)
            levels = [hierarchy.department]
        else:
            # OWN_HIERARCHY (VIEWER, ASSET_RESPONSIBLE): департамент + свой отдел + своя группа
            levels = [hierarchy.department, hierarchy.division, hierarchy.group]

        short_names = set()
        for level in levels:
            if level and getattr(level, "short_name", None):
                short_names.add(str(level.short_name).strip().upper())

    if not short_names:
        return set()

    # 5. Ищем department_code в SapDepartment по short_name (регистронезависимо)
    query = select(SapDepartment.department_code).where(
        func.upper(SapDepartment.department_shortname).in_(list(short_names))
    )
    result = await db.execute(query)

    permitted: Set[str] = set()
    for row in result.all():
        if row[0] and str(row[0]).strip():
            permitted.add(str(row[0]).strip().upper())

    # Fallback: сами short_name как идентификаторы
    permitted.update(short_names)

    try:
        user_data = get_user_from_token(token)
        logger.debug(f"Разрешенные идентификаторы ({scope}) для {user_data.login}: {permitted}")
    except Exception:
        pass

    return permitted


async def resolve_cost_center_filter(
        db: AsyncSession,
        request: Request,
        requested_codes: Optional[str],
        action: Literal["read", "write"] = "read",
        current_user=None
) -> Optional[str]:
    """
    Фильтрует запрошенные коды департаментов по правам пользователя (с учётом scope роли).
    """
    scope = await get_department_scope(request)

    # Админы и инвентаризационная комиссия видят всё
    if scope == DepartmentScope.ALL:
        return requested_codes

    permitted = await get_permitted_department_identifiers_by_request(
        db=db,
        request=request,
        current_user=current_user,
    )

    if not permitted:
        return "__NO_ACCESS__"

    if "*" in permitted:
        return requested_codes

    requested_set = set()
    if requested_codes:
        requested_set = {c.strip().upper() for c in str(requested_codes).split(';') if c.strip()}

    if requested_set:
        allowed = requested_set.intersection(permitted)
        if not allowed:
            return "__NO_ACCESS__"
        return ";".join(sorted(allowed))
    return ";".join(sorted(permitted))

async def check_cost_center_permission(
        db: AsyncSession,
        request: Request,
        cost_center_code: Optional[str],
        action: Literal["read", "write"]
) -> None:
    """Строгая проверка: 403 если нет прав ни на один из запрошенных кодов."""
    if not cost_center_code or not str(cost_center_code).strip():
        return
    permitted = await get_permitted_department_identifiers(db, request)
    if "*" in permitted:
        return
    if not permitted:
        raise HTTPException(status_code=403, detail="Права департаментов не найдены")
    target = {c.strip().upper() for c in str(cost_center_code).split(';') if c.strip()}
    if not (target & permitted):
        action_ru = "чтение" if action == "read" else "изменение/создание"
        raise HTTPException(
            status_code=403,
            detail=f"Нет права на {action_ru} активов для департаментов: '{cost_center_code}'"
        )


# ==============================================================================
# 4. СТАРЫЕ ЗАВИСИМОСТИ (совместимость)
# ==============================================================================

def require_permission(resource: Optional[str] = None, action: Literal["read", "write"] = "read"):
    """Зависимость для проверки права на тип актива."""
    async def dependency(request: Request):
        if resource is None:
            if not await check_any_permission(request, action):
                raise HTTPException(status_code=403, detail=f"Нет права '{action}' ни на один тип актива")
        else:
            if not await check_permission(request, resource, action):
                raise HTTPException(status_code=403, detail=f"Нет права '{action}' на ресурс '{resource}'")
        token = await get_token_from_request(request)
        return get_user_from_token(token)
    return dependency


def require_any_permission(action: Literal["read", "write"], resources: Optional[List[str]] = None):
    """Проверяет наличие права на ЛЮБОЙ из указанных ресурсов."""
    async def dependency(request: Request):
        token = await get_token_from_request(request)
        if get_assets_is_admin(token) or check_assets_is_admin(token):
            return get_user_from_token(token)
        types_perms = get_assets_types(token)
        if not types_perms:
            raise HTTPException(status_code=403, detail="Права на типы активов не найдены")
        check_resources = resources or [k for k in types_perms.keys() if k != "users"]
        for res in check_resources:
            if types_perms.get(res, {}).get(action, False):
                return get_user_from_token(token)
        raise HTTPException(status_code=403, detail=f"Нет права '{action}' ни на один из ресурсов")
    return dependency