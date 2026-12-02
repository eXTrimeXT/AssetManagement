# # import logging
# # from fastapi import HTTPException, Request
# # from typing import List, Optional, Literal
# # from sqlalchemy.ext.asyncio import AsyncSession
# #
# # from app.services.auth.auth_service import (
# #     get_user_permissions_from_token,
# #     get_token_from_request,
# #     get_user_from_token,
# #     check_assets_is_admin,
# #     get_departments_permission_from_token
# # )
# #
# # from app.database.assets import get_asset_type_by_id
# #
# # logger = logging.getLogger(__name__)
# #
# # # Тип актива "Без типа" — виртуальный, права на него не выдаются.
# # # Все авторизованные пользователи видят такие активы без проверки прав.
# # WITHOUT_TYPE_EN_NAME = "without_type"
# #
# # # Вспомогательная функция — проверка прав по asset_type_id напрямую
# # async def check_asset_permission(
# #         db: AsyncSession,
# #         request: Request,
# #         asset_type_id: int | None,
# #         action: str
# # ) -> None:
# #     """Проверка права на тип актива напрямую через asset_type_id."""
# #     if asset_type_id is None or asset_type_id == 0:
# #         return
# #     asset_type = await get_asset_type_by_id(db, asset_type_id)
# #     if not asset_type:
# #         raise HTTPException(status_code=404, detail="Тип актива не найден")
# #     has_perm = await check_permission(request, asset_type.en_name, action)
# #     if not has_perm:
# #         raise HTTPException(
# #             status_code=403,
# #             detail=f"Нет права '{action}' на тип актива '{asset_type.en_name}'"
# #         )
# #
# # async def check_cost_center_permission(
# #         request: Request,
# #         cost_center_code: Optional[str],
# #         action: Literal["read", "write"]
# # ) -> None:
# #     """
# #     Проверяет право на конкретный cost_center_code (department_code) из токена.
# #     Поддерживает множественные значения, разделенные точкой с запятой (напр. "RU1; RU2").
# #     Доступ разрешается, если у пользователя есть право хотя бы на один из указанных кодов.
# #     """
# #     if not cost_center_code or not str(cost_center_code).strip():
# #         return  # Если код не указан, пропускаем проверку (или можно raise HTTPException, если это обязательно)
# #
# #     token = await get_token_from_request(request)
# #
# #     # Админы имеют полный доступ
# #     if check_assets_is_admin(token):
# #         return
# #
# #     permissions = get_departments_permission_from_token(token)
# #     if not permissions:
# #         raise HTTPException(status_code=403, detail="Права департаментов не найдены в токене")
# #
# #     # Парсим входящий cost_center_code: разбиваем по ';' и чистим от пробелов
# #     # Пример: "RU1; RU2" -> ["RU1", "RU2"]
# #     target_codes = [code.strip().upper() for code in str(cost_center_code).split(';') if code.strip()]
# #
# #     if not target_codes:
# #         return
# #
# #     # Собираем множество (set) всех кодов департаментов, на которые у пользователя есть нужное право
# #     user_permitted_codes = set()
# #     for perm in permissions:
# #         perm_code = str(perm.get("department_code", "")).strip().upper()
# #         if perm.get(action, False) and perm_code:
# #             user_permitted_codes.add(perm_code)
# #
# #     # Проверяем пересечение множеств: есть ли хотя бы один код из target_codes в user_permitted_codes
# #     has_access = bool(set(target_codes) & user_permitted_codes)
# #
# #     if not has_access:
# #         action_ru = "чтение" if action == "read" else "изменение/создание"
# #         raise HTTPException(
# #             status_code=403,
# #             detail=f"Нет права на {action_ru} активов для департаментов: '{cost_center_code}'"
# #         )
# #
# # def _is_public_resource(resource: str | None) -> bool:
# #     """Ресурсы, доступные всем авторизованным пользователям без проверки прав."""
# #     if not resource:
# #         return False
# #     return resource.strip().lower() == WITHOUT_TYPE_EN_NAME.lower()
# #
# # async def check_permission(
# #         request: Request,
# #         resource: str,
# #         action: str
# # ) -> bool:
# #     """
# #     Проверяет наличие права на конкретный ресурс из JWT-токена.
# #
# #     Args:
# #         request: HTTP запрос
# #         resource: Название ресурса (например, "computer", "supplies")
# #         action: Действие ("read" или "write")
# #
# #     Returns:
# #         True если право есть, False если нет
# #     """
# #     try:
# #         token = await get_token_from_request(request)
# #
# #         # Проверяем права админа
# #         is_assets_admin = check_assets_is_admin(token)
# #         if is_assets_admin:
# #             return True
# #
# #         # "Без типа" — публичный ресурс, права не требуются
# #         if _is_public_resource(resource):
# #             return True
# #
# #         # Получаем права из токена
# #         permissions = get_user_permissions_from_token(token)
# #         if not permissions:
# #             logger.warning("Права не найдены в токене")
# #             return False
# #
# #         # Проверяем наличие права на конкретный ресурс
# #         resource_perms = permissions.get(resource, {})
# #         has_permission = resource_perms.get(action, False)
# #
# #         if not has_permission:
# #             user_data = get_user_from_token(token)
# #             logger.debug(f"Пользователь {user_data.login} не имеет права {action} на {resource}")
# #
# #         return has_permission
# #
# #     except Exception as e:
# #         logger.error(f"Ошибка проверки прав: {e}")
# #         return False
# #
# # async def check_any_permission(
# #         request: Request,
# #         action: str
# # ) -> bool:
# #     """
# #     Проверяет наличие права на ЛЮБОЙ тип актива из JWT-токена.
# #     Исключает 'users' из проверки.
# #     """
# #     try:
# #         token = await get_token_from_request(request)
# #
# #         # Проверяем права админа
# #         is_assets_admin = check_assets_is_admin(token)
# #         if is_assets_admin:
# #             return True
# #
# #         # Получаем права из токена
# #         permissions = get_user_permissions_from_token(token)
# #         if not permissions:
# #             return False
# #
# #         # Проверяем через цикл — есть ли право хотя бы на один тип (кроме users)
# #         for resource, perms in permissions.items():
# #             if resource == "users":
# #                 continue
# #             if _is_public_resource(resource):
# #                 continue  # "Без типа" не даёт права
# #             if perms.get(action, False):
# #                 return True
# #
# #         return False
# #
# #     except Exception as e:
# #         logger.error(f"Ошибка проверки прав: {e}")
# #         return False
# #
# # def require_permission(resource: str = None, action: str = "read"):
# #     """
# #     Зависимость для проверки права на ресурс.
# #     Если resource не указан — проверяет наличие права на ЛЮБОЙ тип актива.
# #     """
# #     async def dependency(request: Request):
# #         if resource is None:
# #             has_perm = await check_any_permission(request, action)
# #             if not has_perm:
# #                 raise HTTPException(
# #                     status_code=403,
# #                     detail=f"Нет права '{action}' ни на один тип актива"
# #                 )
# #         else:
# #             has_perm = await check_permission(request, resource, action)
# #             if not has_perm:
# #                 raise HTTPException(
# #                     status_code=403,
# #                     detail=f"Нет права '{action}' на ресурс '{resource}'"
# #                 )
# #
# #         # Возвращаем данные пользователя
# #         token = await get_token_from_request(request)
# #         user_data = get_user_from_token(token)
# #         return user_data
# #
# #     return dependency
# #
# # def require_any_permission(action: str, resources: List[str] = None):
# #     """
# #     Проверяет наличие права на ЛЮБОЙ из указанных ресурсов.
# #     """
# #     async def dependency(request: Request):
# #         token = await get_token_from_request(request)
# #         user_data = get_user_from_token(token)
# #
# #         # Проверяем права админа
# #         is_assets_admin = check_assets_is_admin(token)
# #         if is_assets_admin:
# #             return True
# #
# #         # # Получаем права из токена
# #         permissions = get_user_permissions_from_token(token)
# #         if not permissions:
# #             raise HTTPException(status_code=403, detail="Права не найдены")
# #
# #         if resources is None:
# #             check_resources = [k for k in permissions.keys() if k != "users"]
# #         else:
# #             check_resources = resources
# #
# #         for resource in check_resources:
# #             resource_perms = permissions.get(resource, {})
# #             if resource_perms.get(action, False):
# #                 return user_data
# #
# #         raise HTTPException(
# #             status_code=403,
# #             detail=f"Нет права '{action}' ни на один из ресурсов"
# #         )
# #
# #     return dependency
# #
# # async def get_accessible_asset_types(request: Request) -> List[str]:
# #     """
# #     Возвращает список типов активов, на которые у пользователя есть право read.
# #     """
# #     token = await get_token_from_request(request)
# #
# #     # Проверяем права админа
# #     is_assets_admin = check_assets_is_admin(token)
# #     if is_assets_admin:
# #         return ["*"]
# #
# #     # # Получаем права из токена
# #     permissions = get_user_permissions_from_token(token)
# #     if not permissions:
# #         return []
# #
# #     accessible_types = []
# #     for resource, perms in permissions.items():
# #         if resource == "users":
# #             continue
# #         if perms.get("read", False):
# #             accessible_types.append(resource)
# #
# #     # "Без типа" доступен всем авторизованным
# #     accessible_types.append(WITHOUT_TYPE_EN_NAME)
# #     return accessible_types
#
# import logging
# from fastapi import HTTPException, Request
# from typing import List, Optional, Literal, Set
# from sqlalchemy import select, func
# from sqlalchemy.ext.asyncio import AsyncSession
#
# from app.services.auth.auth_service import (
#     get_user_permissions_from_token,
#     get_token_from_request,
#     get_user_from_token,
#     check_assets_is_admin,
# )
# from app.database.assets import get_asset_type_by_id
# from app.database.zup.crud_zup_departments import get_hierarchy_departments
# from app.models.sap.SapDepartment import SapDepartment
#
# logger = logging.getLogger(__name__)
#
# WITHOUT_TYPE_EN_NAME = "without_type"
#
# # ==============================================================================
# # ЕДИНЫЙ МОДУЛЬ УПРАВЛЕНИЯ ПРАВАМИ (PERMISSION MANAGER)
# # ==============================================================================
#
# # -----------------------------------------------------------------------------
# # 1. ПРАВА НА ТИПЫ АКТИВОВ (Asset Type Permissions)
# # -----------------------------------------------------------------------------
#
# async def check_asset_permission(
#         db: AsyncSession,
#         request: Request,
#         asset_type_id: Optional[int],
#         action: Literal["read", "write"]
# ) -> None:
#     """Проверяет право на тип актива напрямую через asset_type_id."""
#     if asset_type_id is None or asset_type_id == 0:
#         return
#
#     asset_type = await get_asset_type_by_id(db, asset_type_id)
#     if not asset_type:
#         raise HTTPException(status_code=404, detail="Тип актива не найден")
#
#     has_perm = await check_permission(request, asset_type.en_name, action)
#     if not has_perm:
#         raise HTTPException(
#             status_code=403,
#             detail=f"Нет права '{action}' на тип актива '{asset_type.en_name}'"
#         )
#
#
# async def check_permission(
#         request: Request,
#         resource: str,
#         action: Literal["read", "write"]
# ) -> bool:
#     """Проверяет наличие права на конкретный ресурс из JWT-токена."""
#     try:
#         token = await get_token_from_request(request)
#
#         if check_assets_is_admin(token):
#             return True
#
#         if resource and resource.strip().lower() == WITHOUT_TYPE_EN_NAME.lower():
#             return True
#
#         permissions = get_user_permissions_from_token(token)
#         if not permissions:
#             logger.warning("Права не найдены в токене")
#             return False
#
#         resource_perms = permissions.get(resource, {})
#         has_permission = resource_perms.get(action, False)
#
#         if not has_permission:
#             try:
#                 user_data = get_user_from_token(token)
#                 logger.debug(f"Пользователь {user_data.login} не имеет права {action} на {resource}")
#             except Exception:
#                 pass
#
#         return has_permission
#
#     except HTTPException:
#         raise
#     except Exception as e:
#         logger.error(f"Ошибка проверки прав на ресурс: {e}")
#         return False
#
#
# # -----------------------------------------------------------------------------
# # 2. ПРАВА НА ДЕПАРТАМЕНТЫ (Cost Center / Department Permissions)
# # -----------------------------------------------------------------------------
#
# async def get_permitted_department_identifiers(
#         db: AsyncSession,
#         department_guid: Optional[str] = None,
#         fallback_short_name: Optional[str] = None
# ) -> Set[str]:
#     """
#     Возвращает множество допустимых идентификаторов (department_code И short_name),
#     на которые у пользователя есть доступ, исходя из полной иерархии
#     (группа -> раздел -> департамент -> общество).
#
#     Args:
#         db: Сессия БД
#         department_guid: GUID подразделения сотрудника (обычно группы)
#         fallback_short_name: Короткое имя департамента из токена (используется, если department_guid не передан)
#     """
#     # Получаем иерархию департаментов
#     hierarchy = None
#     if department_guid:
#         hierarchy = await get_hierarchy_departments(db, guid=department_guid)
#     elif fallback_short_name:
#         hierarchy = await get_hierarchy_departments(db, short_name=fallback_short_name)
#
#     if not hierarchy:
#         logger.warning(f"Иерархия департаментов не найдена для guid={department_guid}, short_name={fallback_short_name}")
#         return set()
#
#     # Собираем ВСЕ short_name из всех уровней иерархии
#     short_names = set()
#     for level in [hierarchy.society, hierarchy.department, hierarchy.division, hierarchy.group]:
#         if level and hasattr(level, "short_name") and level.short_name:
#             short_names.add(str(level.short_name).strip().upper())
#
#     if not short_names:
#         return set()
#
#     # Ищем соответствующие department_code в таблице SapDepartment (регистронезависимо)
#     upper_short_names_list = list(short_names)
#     query = select(SapDepartment.department_code).where(
#         func.upper(SapDepartment.department_shortname).in_(upper_short_names_list)
#     )
#     result = await db.execute(query)
#
#     permitted_identifiers = set()
#     for row in result.all():
#         if row[0] and str(row[0]).strip():
#             permitted_identifiers.add(str(row[0]).strip().upper())
#
#     # Добавляем сами short_name как допустимые идентификаторы
#     permitted_identifiers.update(short_names)
#
#     logger.debug(f"Разрешенные идентификаторы департаментов: {permitted_identifiers}")
#     return permitted_identifiers
#
#
# async def resolve_cost_center_filter(
#         db: AsyncSession,
#         request: Request,
#         requested_codes: Optional[str],
#         action: Literal["read", "write"] = "read",
#         current_user=None
# ) -> Optional[str]:
#     """
#     Проверяет и фильтрует запрошенные коды/названия департаментов на основе прав пользователя.
#     """
#     token = await get_token_from_request(request)
#
#     if check_assets_is_admin(token):
#         return requested_codes
#
#     # Извлекаем department_guid из current_user, если передан
#     department_guid = None
#     if current_user and hasattr(current_user, "department_guid"):
#         department_guid = current_user.department_guid
#     logger.debug(f"{department_guid=}")
#
#     # Fallback на short_name из токена
#     fallback_short_name = None
#     try:
#         user_data = get_user_from_token(token)
#         fallback_short_name = user_data.department
#     except Exception:
#         pass
#
#     permitted_identifiers = await get_permitted_department_identifiers(
#         db=db,
#         department_guid=department_guid,
#         fallback_short_name=fallback_short_name
#     )
#
#     if not permitted_identifiers:
#         return "__NO_ACCESS__"
#
#     requested_set = set()
#     if requested_codes:
#         requested_set = {code.strip().upper() for code in str(requested_codes).split(';') if code.strip()}
#
#     if requested_set:
#         allowed_requested = requested_set.intersection(permitted_identifiers)
#         if not allowed_requested:
#             return "__NO_ACCESS__"
#         return "; ".join(sorted(list(allowed_requested)))
#     else:
#         return "; ".join(sorted(list(permitted_identifiers)))
#
#
# async def check_cost_center_permission(
#         db: AsyncSession,
#         request: Request,
#         cost_center_code: Optional[str],
#         action: Literal["read", "write"],
#         current_user=None
# ) -> None:
#     """
#     Строгая проверка: вызывает 403, если у пользователя нет прав
#     хотя бы на один из запрошенных кодов/названий департаментов.
#     """
#     if not cost_center_code or not str(cost_center_code).strip():
#         return
#
#     token = await get_token_from_request(request)
#     if check_assets_is_admin(token):
#         return
#
#     # Извлекаем department_guid из current_user, если передан
#     department_guid = None
#     if current_user and hasattr(current_user, "department_guid"):
#         department_guid = current_user.department_guid
#
#     # Fallback на short_name из токена
#     fallback_short_name = None
#     try:
#         user_data = get_user_from_token(token)
#         fallback_short_name = user_data.department
#     except Exception:
#         pass
#
#     permitted_identifiers = await get_permitted_department_identifiers(
#         db=db,
#         department_guid=department_guid,
#         fallback_short_name=fallback_short_name
#     )
#
#     if not permitted_identifiers:
#         raise HTTPException(status_code=403, detail="Права департаментов не найдены для пользователя")
#
#     target_identifiers = {code.strip().upper() for code in str(cost_center_code).split(';') if code.strip()}



import logging
from fastapi import HTTPException, Request
from typing import List, Optional, Literal, Set, Dict
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.auth.auth_service import (
    get_user_permissions_from_token,
    get_token_from_request,
    get_user_from_token,
    check_assets_is_admin,
    decode_token,
)
from app.database.assets import get_asset_type_by_id
from app.database.zup.crud_zup_departments import get_hierarchy_departments
from app.models.sap.SapDepartment import SapDepartment

logger = logging.getLogger(__name__)

WITHOUT_TYPE_EN_NAME = "without_type"

# ==============================================================================
# 0. РОЛИ И МАТРИЦА ВОЗМОЖНОСТЕЙ (RBAC) — по ТЗ пользователя
# ==============================================================================

class Role:
    VIEWER = "VIEWER"
    ADMIN = "ADMIN"
    INVENTORY_COMMISSION = "INVENTORY_COMMISSION"
    ASSET_RESPONSIBLE = "ASSET_RESPONSIBLE"
    ASSETS_MANAGER = "ASSETS_MANAGER"

class Capability:
    VIEW_ASSETS = "view_assets"
    EDIT_ASSETS = "edit_assets"
    VIEW_INVENTORY = "view_inventory"
    CREATE_INVENTORY = "create_inventory"

class DepartmentScope:
    ALL = "all"                      # все департаменты/отделы/группы
    OWN_HIERARCHY = "own_hierarchy"  # свой департамент + отдел + группа
    OWN_DEPARTMENT = "own_department"  # только свой департамент

# ---- ТОЧКА РАСШИРЕНИЯ: подстрока -> роль (ищется без учёта регистра в
# payload["roles"], permissions["name_group"], user_data["groups"]) ----
ROLE_GROUP_MAPPING: Dict[str, str] = {
    "VIEWER": Role.VIEWER,
    "ASSETS_MANAGER": Role.ASSETS_MANAGER,
    "ASSET_RESPONSIBLE": Role.ASSET_RESPONSIBLE,
    "INVENTORY_COMMISSION": Role.INVENTORY_COMMISSION,
    "ADMIN": Role.ADMIN,
}

ALL_ROLES = {Role.VIEWER, Role.ADMIN, Role.INVENTORY_COMMISSION,
             Role.ASSET_RESPONSIBLE, Role.ASSETS_MANAGER}

# Матрица capabilities (ИСПРАВЛЕНО по ТЗ)
ROLE_CAPABILITIES: Dict[str, Set[str]] = {
    Role.VIEWER: {Capability.VIEW_ASSETS},
    Role.ASSET_RESPONSIBLE: {
        Capability.VIEW_ASSETS, Capability.EDIT_ASSETS, Capability.VIEW_INVENTORY,
    },
    Role.ASSETS_MANAGER: {
        Capability.VIEW_ASSETS, Capability.EDIT_ASSETS,
        Capability.VIEW_INVENTORY, Capability.CREATE_INVENTORY,
    },
    Role.ADMIN: {
        Capability.VIEW_ASSETS, Capability.EDIT_ASSETS,
        Capability.VIEW_INVENTORY, Capability.CREATE_INVENTORY,
    },
    Role.INVENTORY_COMMISSION: {
        Capability.VIEW_INVENTORY, Capability.CREATE_INVENTORY,
    },
}

# Матрица scope (ИСПРАВЛЕНО по ТЗ)
ROLE_DEPARTMENT_SCOPE: Dict[str, str] = {
    Role.VIEWER: DepartmentScope.OWN_HIERARCHY,
    Role.ASSET_RESPONSIBLE: DepartmentScope.OWN_HIERARCHY,
    Role.ASSETS_MANAGER: DepartmentScope.OWN_DEPARTMENT,
    Role.ADMIN: DepartmentScope.ALL,
    Role.INVENTORY_COMMISSION: DepartmentScope.ALL,
}

# ==============================================================================
# 1. ИЗВЛЕЧЕНИЕ РОЛЕЙ
# ==============================================================================

def _match_roles_from_value(value: str) -> Set[str]:
    found: Set[str] = set()
    if not value:
        return found
    v = str(value).upper()
    for key, role in ROLE_GROUP_MAPPING.items():
        if key.upper() in v:
            found.add(role)
    return found


def get_user_roles(token: str) -> Set[str]:
    """
    Роли пользователя из токена. Источники: payload['roles'],
    permissions['name_group'], user_data['groups'] (через маппинг).
    Совместимость со старым флагом assets_admin -> ADMIN.
    """
    roles: Set[str] = set()
    try:
        payload = decode_token(token)
    except Exception:
        return roles

    raw_roles = payload.get("roles") or []
    if isinstance(raw_roles, str):
        raw_roles = [raw_roles]
    for r in raw_roles:
        ru = str(r).upper()
        if ru in ALL_ROLES:
            roles.add(ru)
        roles |= _match_roles_from_value(r)

    perms_raw = payload.get("permissions") or []
    if isinstance(perms_raw, list):
        for perm in perms_raw:
            ng = str(perm.get("name_group", "")).upper()
            if ng in ALL_ROLES:
                roles.add(ng)
            roles |= _match_roles_from_value(str(perm.get("name_group", "")))

    user_data = payload.get("user_data", {}) or {}
    for group in (user_data.get("groups") or []):
        roles |= _match_roles_from_value(group)

    if payload.get("assets_admin", False) or payload.get("assets_is_admin", False):
        roles.add(Role.ADMIN)

    return roles


async def get_request_roles(request: Request) -> Set[str]:
    token = await get_token_from_request(request)
    return get_user_roles(token)


async def has_capability(request: Request, capability: str) -> bool:
    roles = await get_request_roles(request)
    for role in roles:
        if capability in ROLE_CAPABILITIES.get(role, set()):
            return True
    return False


async def get_department_scope(request: Request) -> str:
    """
    Scope видимости. Если ролей нет — безопасное сужение OWN_HIERARCHY.
    ALL имеет приоритет, затем OWN_DEPARTMENT, затем OWN_HIERARCHY.
    """
    roles = await get_request_roles(request)
    scopes = {ROLE_DEPARTMENT_SCOPE.get(r, DepartmentScope.OWN_HIERARCHY) for r in roles}
    if DepartmentScope.ALL in scopes:
        return DepartmentScope.ALL
    if DepartmentScope.OWN_DEPARTMENT in scopes:
        return DepartmentScope.OWN_DEPARTMENT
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
# 2. ПРАВА НА ТИПЫ АКТИВОВ (без изменений)
# ==============================================================================

async def check_asset_permission(
        db: AsyncSession,
        request: Request,
        asset_type_id: Optional[int],
        action: Literal["read", "write"]
) -> None:
    if asset_type_id is None or asset_type_id == 0:
        return
    asset_type = await get_asset_type_by_id(db, asset_type_id)
    if not asset_type:
        raise HTTPException(status_code=404, detail="Тип актива не найден")
    if not await check_permission(request, asset_type.en_name, action):
        raise HTTPException(
            status_code=403,
            detail=f"Нет права '{action}' на тип актива '{asset_type.en_name}'"
        )


async def check_permission(
        request: Request,
        resource: str,
        action: Literal["read", "write"]
) -> bool:
    try:
        token = await get_token_from_request(request)
        if check_assets_is_admin(token):
            return True
        if resource and resource.strip().lower() == WITHOUT_TYPE_EN_NAME.lower():
            return True
        permissions = get_user_permissions_from_token(token)
        if not permissions:
            return False
        return bool(permissions.get(resource, {}).get(action, False))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Ошибка проверки прав на ресурс: {e}")
        return False

# ==============================================================================
# 3. ПРАВА НА ДЕПАРТАМЕНТЫ (через иерархию + SapDepartment, с учётом scope)
# ==============================================================================

async def get_permitted_department_identifiers(
        db: AsyncSession,
        request: Request
) -> Set[str]:
    """
    Допустимые идентификаторы (department_code И short_name) в зависимости
    от scope роли. Для ALL -> {"*"}.
    """
    scope = await get_department_scope(request)

    # ALL: ADMIN и INVENTORY_COMMISSION видят всё
    if scope == DepartmentScope.ALL:
        return {"*"}

    token = await get_token_from_request(request)
    user_data = get_user_from_token(token)
    user_dept_short_name = user_data.department
    if not user_dept_short_name:
        return set()

    hierarchy = await get_hierarchy_departments(db, short_name=user_dept_short_name)
    if not hierarchy:
        logger.warning(f"Иерархия не найдена для short_name: {user_dept_short_name}")
        return set()

    # Собираем short_name в зависимости от scope (общество НЕ включаем)
    if scope == DepartmentScope.OWN_DEPARTMENT:
        levels = [hierarchy.department]
    else:  # OWN_HIERARCHY: департамент + отдел + группа
        levels = [hierarchy.department, hierarchy.division, hierarchy.group]

    short_names: Set[str] = set()
    for level in levels:
        if level and getattr(level, "short_name", None):
            short_names.add(str(level.short_name).strip().upper())

    if not short_names:
        return set()

    query = select(SapDepartment.department_code).where(
        func.upper(SapDepartment.department_shortname).in_(list(short_names))
    )
    result = await db.execute(query)

    permitted: Set[str] = set()
    for row in result.all():
        if row[0] and str(row[0]).strip():
            permitted.add(str(row[0]).strip().upper())

    # fallback: сами short_name как идентификаторы
    permitted.update(short_names)
    logger.debug(f"Разрешенные идентификаторы ({scope}) для {user_data.login}: {permitted}")
    return permitted


async def resolve_cost_center_filter(
        db: AsyncSession,
        request: Request,
        requested_codes: Optional[str],
        action: Literal["read", "write"] = "read"
) -> Optional[str]:
    permitted = await get_permitted_department_identifiers(db, request)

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
        return "; ".join(sorted(allowed))
    return "; ".join(sorted(permitted))


async def check_cost_center_permission(
        db: AsyncSession,
        request: Request,
        cost_center_code: Optional[str],
        action: Literal["read", "write"]
) -> None:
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
# 4. СТАРЫЕ ЗАВИСИМОСТИ (совместимость, без изменений)
# ==============================================================================

def require_permission(resource: Optional[str] = None, action: Literal["read", "write"] = "read"):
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
    async def dependency(request: Request):
        token = await get_token_from_request(request)
        if check_assets_is_admin(token):
            return get_user_from_token(token)
        permissions = get_user_permissions_from_token(token)
        if not permissions:
            raise HTTPException(status_code=403, detail="Права не найдены")
        check_resources = resources or [k for k in permissions.keys() if k != "users"]
        for res in check_resources:
            if permissions.get(res, {}).get(action, False):
                return get_user_from_token(token)
        raise HTTPException(status_code=403, detail=f"Нет права '{action}' ни на один из ресурсов")
    return dependency


async def check_any_permission(request: Request, action: Literal["read", "write"]) -> bool:
    try:
        token = await get_token_from_request(request)
        if check_assets_is_admin(token):
            return True
        permissions = get_user_permissions_from_token(token)
        if not permissions:
            return False
        for resource, perms in permissions.items():
            if resource == "users":
                continue
            if resource.strip().lower() == WITHOUT_TYPE_EN_NAME.lower():
                continue
            if perms.get(action, False):
                return True
        return False
    except Exception as e:
        logger.error(f"Ошибка проверки любых прав: {e}")
        return False


async def get_accessible_asset_types(request: Request) -> List[str]:
    token = await get_token_from_request(request)
    if check_assets_is_admin(token):
        return ["*"]
    permissions = get_user_permissions_from_token(token)
    if not permissions:
        return []
    accessible = [r for r, p in permissions.items() if r != "users" and p.get("read", False)]
    if WITHOUT_TYPE_EN_NAME not in accessible:
        accessible.append(WITHOUT_TYPE_EN_NAME)
    return accessible