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

#
# import logging
# from fastapi import HTTPException, Request
# from typing import List, Optional, Literal, Set
# from sqlalchemy import select, func
# from sqlalchemy.ext.asyncio import AsyncSession
#
# from app.services.auth.auth_service import (
#     get_token_from_request,
#     get_user_from_token,
#     check_assets_is_admin,
#     get_departments_permission_from_token,
#     # Новые функции для работы с assets
#     get_assets_role,
#     get_assets_capabilities,
#     get_assets_is_admin,
#     get_assets_types,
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
# # 0. РОЛИ И МАТРИЦА ВОЗМОЖНОСТЕЙ (RBAC) — по ТЗ
# # ==============================================================================
#
# class Role:
#     VIEWER = "VIEWER"
#     ADMIN = "ADMIN"
#     INVENTORY_COMMISSION = "INVENTORY_COMMISSION"
#     ASSET_RESPONSIBLE = "ASSET_RESPONSIBLE"
#     ASSETS_MANAGER = "ASSETS_MANAGER"
#
#
# class Capability:
#     VIEW_ASSETS = "ASSET_READ"
#     EDIT_ASSETS = "ASSET_WRITE"
#     VIEW_INVENTORY = "INVENTORY_VIEW"
#     CREATE_INVENTORY = "INVENTORY_RUN"
#
#
# class DepartmentScope:
#     ALL = "all"
#     OWN_HIERARCHY = "own_hierarchy"
#     OWN_DEPARTMENT = "own_department"
#
#
# ALL_ROLES = {Role.VIEWER, Role.ADMIN, Role.INVENTORY_COMMISSION,
#              Role.ASSET_RESPONSIBLE, Role.ASSETS_MANAGER}
#
# # Матрица capabilities (по ТЗ)
# ROLE_CAPABILITIES: dict = {
#     Role.VIEWER: {Capability.VIEW_ASSETS, Capability.VIEW_INVENTORY},
#     Role.ASSET_RESPONSIBLE: {
#         Capability.VIEW_ASSETS, Capability.EDIT_ASSETS, Capability.VIEW_INVENTORY,
#     },
#     Role.ASSETS_MANAGER: {
#         Capability.VIEW_ASSETS, Capability.EDIT_ASSETS,
#         Capability.VIEW_INVENTORY, Capability.CREATE_INVENTORY,
#     },
#     Role.ADMIN: {
#         Capability.VIEW_ASSETS, Capability.EDIT_ASSETS,
#         Capability.VIEW_INVENTORY, Capability.CREATE_INVENTORY,
#     },
#     Role.INVENTORY_COMMISSION: {
#         Capability.VIEW_INVENTORY, Capability.CREATE_INVENTORY,
#     },
# }
#
# # Матрица scope видимости департаментов (по ТЗ)
# ROLE_DEPARTMENT_SCOPE: dict = {
#     Role.VIEWER: DepartmentScope.OWN_HIERARCHY,
#     Role.ASSET_RESPONSIBLE: DepartmentScope.OWN_HIERARCHY,
#     Role.ASSETS_MANAGER: DepartmentScope.OWN_DEPARTMENT,
#     Role.ADMIN: DepartmentScope.ALL,
#     Role.INVENTORY_COMMISSION: DepartmentScope.ALL,
# }
#
#
# # ==============================================================================
# # 1. ИЗВЛЕЧЕНИЕ РОЛИ И CAPABILITIES ИЗ ТОКЕНА
# # ==============================================================================
#
# def _get_user_role(token: str) -> Optional[str]:
#     """
#     Возвращает роль пользователя.
#     Приоритет: assets.role -> старый assets_admin -> None.
#     """
#     role = get_assets_role(token)
#     if role and role in ALL_ROLES:
#         return role
#     if get_assets_is_admin(token) or check_assets_is_admin(token):
#         return Role.ADMIN
#     return None
#
#
# def _get_user_capabilities(token: str) -> Set[str]:
#     """
#     Возвращает множество capabilities пользователя.
#     Если роль известна — берём из ROLE_CAPABILITIES.
#     Иначе — из явного списка assets.permissions (прямое сопоставление).
#     """
#     role = _get_user_role(token)
#     if role and role in ROLE_CAPABILITIES:
#         return ROLE_CAPABILITIES[role]
#
#     # Fallback: прямой маппинг из assets.permissions
#     caps = set()
#     for cap in get_assets_capabilities(token):
#         if cap in {Capability.VIEW_ASSETS, Capability.EDIT_ASSETS,
#                    Capability.VIEW_INVENTORY, Capability.CREATE_INVENTORY}:
#             caps.add(cap)
#     return caps
#
#
# async def has_capability(request: Request, capability: str) -> bool:
#     """Есть ли у пользователя capability."""
#     token = await get_token_from_request(request)
#     return capability in _get_user_capabilities(token)
#
#
# async def get_department_scope(request: Request) -> str:
#     """
#     Scope видимости департаментов.
#     ALL > OWN_DEPARTMENT > OWN_HIERARCHY (безопасное сужение по умолчанию).
#     """
#     token = await get_token_from_request(request)
#     role = _get_user_role(token)
#     if role and role in ROLE_DEPARTMENT_SCOPE:
#         return ROLE_DEPARTMENT_SCOPE[role]
#     return DepartmentScope.OWN_HIERARCHY
#
#
# def require_capability(capability: str):
#     """FastAPI-зависимость: требует capability по матрице ролей."""
#     async def dependency(request: Request):
#         if not await has_capability(request, capability):
#             raise HTTPException(
#                 status_code=403,
#                 detail=f"Нет права '{capability}' (роль не допускает это действие)"
#             )
#         token = await get_token_from_request(request)
#         return get_user_from_token(token)
#     return dependency
#
#
# # ==============================================================================
# # 2. ПРАВА НА ТИПЫ АКТИВОВ (Asset Type Permissions)
# # ==============================================================================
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
#     asset_type = await get_asset_type_by_id(db, asset_type_id)
#     if not asset_type:
#         raise HTTPException(status_code=404, detail="Тип актива не найден")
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
#     """
#     Проверяет наличие права на конкретный тип актива.
#     Читает права из assets.types (новый формат).
#     """
#     try:
#         token = await get_token_from_request(request)
#
#         # Админ — полный доступ
#         if get_assets_is_admin(token) or check_assets_is_admin(token):
#             return True
#
#         # "Без типа" — публичный ресурс
#         if resource and resource.strip().lower() == WITHOUT_TYPE_EN_NAME.lower():
#             return True
#
#         # Получаем права на типы из assets.types
#         types_perms = get_assets_types(token)
#         if not types_perms:
#             logger.warning("Права на типы активов не найдены в токене (assets.types)")
#             return False
#
#         resource_perms = types_perms.get(resource, {})
#         has_permission = resource_perms.get(action, False)
#
#         if not has_permission:
#             user_data = get_user_from_token(token)
#             logger.debug(f"Пользователь {user_data.login} не имеет права {action} на тип '{resource}'")
#
#         return has_permission
#     except HTTPException:
#         raise
#     except Exception as e:
#         logger.error(f"Ошибка проверки прав на тип актива: {e}")
#         return False
#
#
# async def check_any_permission(request: Request, action: Literal["read", "write"]) -> bool:
#     """Проверяет наличие права на ЛЮБОЙ тип актива из assets.types."""
#     try:
#         token = await get_token_from_request(request)
#         if get_assets_is_admin(token) or check_assets_is_admin(token):
#             return True
#
#         types_perms = get_assets_types(token)
#         if not types_perms:
#             return False
#
#         for resource, perms in types_perms.items():
#             if resource == "users":
#                 continue
#             if resource.strip().lower() == WITHOUT_TYPE_EN_NAME.lower():
#                 continue
#             if perms.get(action, False):
#                 return True
#         return False
#     except Exception as e:
#         logger.error(f"Ошибка проверки любых прав на типы: {e}")
#         return False
#
#
# async def get_accessible_asset_types(request: Request) -> List[str]:
#     """Возвращает список типов активов (en_name), на которые у пользователя есть право read."""
#     token = await get_token_from_request(request)
#     if get_assets_is_admin(token) or check_assets_is_admin(token):
#         return ["*"]
#
#     types_perms = get_assets_types(token)
#     if not types_perms:
#         return []
#
#     accessible = [
#         resource for resource, perms in types_perms.items()
#         if resource != "users" and perms.get("read", False)
#     ]
#     if WITHOUT_TYPE_EN_NAME not in accessible:
#         accessible.append(WITHOUT_TYPE_EN_NAME)
#     return accessible
#
#
# # ==============================================================================
# # 3. ПРАВА НА ДЕПАРТАМЕНТЫ (через иерархию + SapDepartment, с учётом scope)
# # ==============================================================================
#
# async def get_permitted_department_identifiers(
#         db: AsyncSession,
#         request: Request
# ) -> Set[str]:
#     """
#     Возвращает допустимые идентификаторы (department_code И short_name)
#     в зависимости от scope роли пользователя.
#     """
#     scope = await get_department_scope(request)
#
#     # ALL: ADMIN и INVENTORY_COMMISSION видят всё
#     if scope == DepartmentScope.ALL:
#         return {"*"}
#
#     token = await get_token_from_request(request)
#     user_data = get_user_from_token(token)
#     user_dept_short_name = user_data.department
#     if not user_dept_short_name:
#         return set()
#
#     hierarchy = await get_hierarchy_departments(db, short_name=user_dept_short_name)
#     if not hierarchy:
#         logger.warning(f"Иерархия не найдена для short_name: {user_dept_short_name}")
#         return set()
#
#     # Собираем short_name в зависимости от scope
#     if scope == DepartmentScope.OWN_DEPARTMENT:
#         # Только сам департамент (без отдела и группы)
#         levels = [hierarchy.department]
#     else:
#         # OWN_HIERARCHY: департамент + отдел + группа
#         levels = [hierarchy.department, hierarchy.division, hierarchy.group]
#
#     short_names: Set[str] = set()
#     for level in levels:
#         if level and getattr(level, "short_name", None):
#             short_names.add(str(level.short_name).strip().upper())
#
#     if not short_names:
#         return set()
#
#     # Ищем department_code в SapDepartment по short_name (регистронезависимо)
#     query = select(SapDepartment.department_code).where(
#         func.upper(SapDepartment.department_shortname).in_(list(short_names))
#     )
#     result = await db.execute(query)
#
#     permitted: Set[str] = set()
#     for row in result.all():
#         if row[0] and str(row[0]).strip():
#             permitted.add(str(row[0]).strip().upper())
#
#     # Fallback: сами short_name как идентификаторы
#     permitted.update(short_names)
#     logger.debug(f"Разрешенные идентификаторы ({scope}) для {user_data.login}: {permitted}")
#     return permitted
#
#
# async def resolve_cost_center_filter(
#         db: AsyncSession,
#         request: Request,
#         requested_codes: Optional[str],
#         action: Literal["read", "write"] = "read"
# ) -> Optional[str]:
#     """
#     Фильтрует запрошенные коды департаментов по scope роли.
#     - scope ALL -> возвращает requested как есть
#     - иначе -> пересечение с permitted, либо все permitted если ничего не запрошено
#     """
#     permitted = await get_permitted_department_identifiers(db, request)
#
#     if not permitted:
#         return "__NO_ACCESS__"
#
#     if "*" in permitted:
#         return requested_codes
#
#     requested_set = set()
#     if requested_codes:
#         requested_set = {c.strip().upper() for c in str(requested_codes).split(';') if c.strip()}
#
#     if requested_set:
#         allowed = requested_set.intersection(permitted)
#         if not allowed:
#             return "__NO_ACCESS__"
#         return "; ".join(sorted(allowed))
#     return "; ".join(sorted(permitted))
#
#
# async def check_cost_center_permission(
#         db: AsyncSession,
#         request: Request,
#         cost_center_code: Optional[str],
#         action: Literal["read", "write"]
# ) -> None:
#     """Строгая проверка: 403 если нет прав ни на один из запрошенных кодов."""
#     if not cost_center_code or not str(cost_center_code).strip():
#         return
#     permitted = await get_permitted_department_identifiers(db, request)
#     if "*" in permitted:
#         return
#     if not permitted:
#         raise HTTPException(status_code=403, detail="Права департаментов не найдены")
#     target = {c.strip().upper() for c in str(cost_center_code).split(';') if c.strip()}
#     if not (target & permitted):
#         action_ru = "чтение" if action == "read" else "изменение/создание"
#         raise HTTPException(
#             status_code=403,
#             detail=f"Нет права на {action_ru} активов для департаментов: '{cost_center_code}'"
#         )
#
#
# # ==============================================================================
# # 4. СТАРЫЕ ЗАВИСИМОСТИ (совместимость)
# # ==============================================================================
#
# def require_permission(resource: Optional[str] = None, action: Literal["read", "write"] = "read"):
#     """Зависимость для проверки права на тип актива."""
#     async def dependency(request: Request):
#         if resource is None:
#             if not await check_any_permission(request, action):
#                 raise HTTPException(status_code=403, detail=f"Нет права '{action}' ни на один тип актива")
#         else:
#             if not await check_permission(request, resource, action):
#                 raise HTTPException(status_code=403, detail=f"Нет права '{action}' на ресурс '{resource}'")
#         token = await get_token_from_request(request)
#         return get_user_from_token(token)
#     return dependency
#
#
# def require_any_permission(action: Literal["read", "write"], resources: Optional[List[str]] = None):
#     """Проверяет наличие права на ЛЮБОЙ из указанных ресурсов."""
#     async def dependency(request: Request):
#         token = await get_token_from_request(request)
#         if get_assets_is_admin(token) or check_assets_is_admin(token):
#             return get_user_from_token(token)
#         types_perms = get_assets_types(token)
#         if not types_perms:
#             raise HTTPException(status_code=403, detail="Права на типы активов не найдены")
#         check_resources = resources or [k for k in types_perms.keys() if k != "users"]
#         for res in check_resources:
#             if types_perms.get(res, {}).get(action, False):
#                 return get_user_from_token(token)
#         raise HTTPException(status_code=403, detail=f"Нет права '{action}' ни на один из ресурсов")
#     return dependency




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


class DepartmentScope:
    ALL = "all"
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
    },
}

# Матрица scope видимости департаментов (СТРОГО по ТЗ)
ROLE_DEPARTMENT_SCOPE: dict = {
    Role.VIEWER: DepartmentScope.OWN_HIERARCHY,
    Role.ASSET_RESPONSIBLE: DepartmentScope.OWN_HIERARCHY,
    Role.ASSETS_MANAGER: DepartmentScope.OWN_DEPARTMENT,
    Role.ADMIN: DepartmentScope.ALL,
    Role.INVENTORY_COMMISSION: DepartmentScope.ALL,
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

async def resolve_cost_center_filter(
        db: AsyncSession,
        request: Request,
        requested_codes: Optional[str],
        action: Literal["read", "write"] = "read",
        current_user=None  # <-- ДОБАВЛЕНО
) -> Optional[str]:
    """
    Фильтрует запрошенные коды департаментов по правам пользователя.
    """
    token = await get_token_from_request(request)

    # Админы видят всё
    scope = await get_department_scope(request)
    if scope == DepartmentScope.ALL:
        return requested_codes

    # Извлекаем department_guid из current_user (Employee.department_guid = GUID группы)
    department_guid = None
    if current_user and hasattr(current_user, "department_guid"):
        department_guid = current_user.department_guid
        logger.debug(f"department_guid из current_user: {department_guid}")

    # Fallback на short_name из токена
    fallback_short_name = None
    try:
        user_data = get_user_from_token(token)
        fallback_short_name = user_data.department
    except Exception:
        pass

    permitted = await get_permitted_department_identifiers(
        db=db,
        department_guid=department_guid,
        fallback_short_name=fallback_short_name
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
        return "; ".join(sorted(allowed))
    return "; ".join(sorted(permitted))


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