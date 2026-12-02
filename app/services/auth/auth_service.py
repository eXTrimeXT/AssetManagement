import os
import jwt
import logging
from typing import Optional, Dict, Any, List
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.UserJWTData import UserJWTData
from app.models.zup.employee import Employee
from app.database.connection import get_db
from app.database.zup.crud_zup_employees import update_employee_active_directory_login, get_employee_by_email
from app.database.zup.crud_zup_employees import get_employee_by_active_directory_login
from app.services.auth.system_users import MockSystemEmployee, SYSTEM_USERS
from app.schemas.auth.AuthSchemas import PermissionDepartments
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)
JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", "")

class TokenValidationError(Exception):
    pass

security = HTTPBearer(auto_error=False)

async def get_token_from_request(request: Request) -> str:
    """
    Получает токен из:
    Заголовка Authorization: Bearer <token>
    Куки session_token
    """
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header[7:].strip()

    token = request.cookies.get("session_token")
    if token:
        return token.strip()

    logger.warning("Токен не предоставлен")
    raise HTTPException(status_code=401, detail="Токен не предоставлен")

def decode_token(token: str, secret_key: Optional[str] = None) -> Dict[str, Any]:
    key = secret_key or JWT_SECRET_KEY
    try:
        if key:
            payload = jwt.decode(
                token,
                key=key,
                algorithms=["HS256"],
                options={"verify_exp": True}
            )
        else:
            logger.warning(
                "Секретный ключ JWT не настроен. Токен декодирования без проверки подписи! "
                "Установите JWT_SECRET_KEY для работы."
            )
            payload = jwt.decode(
                token,
                options={"verify_signature": False, "verify_exp": True}
            )
        return payload
    except jwt.ExpiredSignatureError:
        logger.warning("Срок действия токена истек")
        raise TokenValidationError("Срок действия токена истек")
    except jwt.InvalidTokenError as e:
        logger.warning(f"Недопустимый токен: {str(e)}")
        raise TokenValidationError(f"Недопустимый токен: {str(e)}")

def get_user_from_token(token: str, secret_key: Optional[str] = None) -> UserJWTData:
    key = secret_key or JWT_SECRET_KEY
    payload = decode_token(token, key)
    return UserJWTData(payload)

def is_token_valid(token: str, secret_key: Optional[str] = None) -> bool:
    key = secret_key or JWT_SECRET_KEY
    try:
        decode_token(token, key)
        return True
    except TokenValidationError:
        logger.error("Исключение: TokenValidationError")
        return False

def check_assets_is_admin(token: str) -> bool:
    """
    Проверяет флаг админа.
    Новый формат: assets.assets_is_admin
    Старый формат (совместимость): assets_admin в корне
    """
    payload = decode_token(token)
    # Новый формат
    assets = payload.get("assets", {}) or {}
    if assets.get("assets_is_admin", False):
        return True
    # Старый формат (fallback)
    if payload.get("assets_admin", False):
        return True
    # Роль ADMIN в assets.role тоже считается админом
    if str(assets.get("role", "")).upper() == "ADMIN":
        return True
    return False

def get_user_permissions_from_token(token: str) -> Optional[Dict[str, Dict[str, bool]]]:
    """
    Получает права на типы активов из токена.
    Новый формат: assets.types = [{"name_group": "computer", "read": true, "write": true}, ...]
    Старый формат (совместимость): permissions в корне
    """
    try:
        payload = decode_token(token)

        # === Новый формат: assets.types ===
        assets = payload.get("assets", {}) or {}
        types_raw = assets.get("types", [])

        # === Fallback: старый формат permissions в корне ===
        if not types_raw:
            types_raw = payload.get("permissions", [])

        if isinstance(types_raw, list):
            permissions_dict = {}
            for perm in types_raw:
                name_group = perm.get("name_group")
                if name_group:
                    permissions_dict[name_group] = {
                        "read": bool(perm.get("read", False)),
                        "write": bool(perm.get("write", False)),
                    }
            return permissions_dict

        if isinstance(types_raw, dict):
            return types_raw

        return None
    except Exception as e:
        logger.error(f"Ошибка получения permissions из токена: {e}")
        return None

def get_departments_permission_from_token(token: str):
    """
    Получает права на департаменты из токена.
    Новый формат: assets.permission_departments
    Старый формат (совместимость): permission_departments в корне
    """
    try:
        payload = decode_token(token)

        # === Новый формат: assets.permission_departments ===
        assets = payload.get("assets", {}) or {}
        permissions_raw = assets.get("permission_departments", [])

        # === Fallback: старый формат в корне ===
        if not permissions_raw:
            permissions_raw = payload.get("permission_departments", [])

        return permissions_raw
    except Exception as e:
        logger.error(f"Ошибка получения permission_departments из токена: {e}")
        return None

async def require_authorized_user(
        request: Request,
        db: AsyncSession = Depends(get_db)
) -> Employee:
    """
    Проверяет авторизацию и возвращает сотрудника.
    - Системные пользователи возвращаются как MockSystemEmployee
    - Обычные пользователи ищутся по строгому алгоритму с синхронизацией
    """
    try:
        token = await get_token_from_request(request)
        user_data = get_user_from_token(token)

        if user_data.is_expired:
            logger.warning("Срок действия токена истек")
            raise HTTPException(status_code=401, detail="Срок действия токена истек")

        # === Системные пользователи (призраки) ===
        if user_data.login in SYSTEM_USERS:
            # logger.debug(f"Системный пользователь: {user_data.login}")
            return MockSystemEmployee(user_data.login)

        # === Обычные пользователи ===
        # Ищем по active_directory_login
        employee = await get_employee_by_active_directory_login(db, login=user_data.login)

        # Ищем по почте
        if not employee:
            employee = await get_employee_by_email(db, email=str(user_data.email))

        # Финальная проверка, нашли ли мы сотрудника
        if not employee:
            raise HTTPException(
                status_code=404,
                detail=f"Сотрудник {user_data.login} не найден в системе"
            )

        # Проверяем, не уволен ли сотрудник
        if employee.dismissal_date:
            logger.warning(f"Сотрудник {user_data.login} уволен")
            raise HTTPException(status_code=403, detail="Учетная запись сотрудника деактивирована")

        # Обновляем active_directory_login, если нашли по почте и поле пустое
        if not employee.active_directory_login:
            logger.info(f"Обновляем active_directory_login для {user_data.login}")
            await update_employee_active_directory_login(db, employee, user_data.login)

        return employee

    except TokenValidationError as e:
        logger.warning(f"Недопустимый токен: {str(e)}")
        raise HTTPException(status_code=401, detail=f"Недопустимый токен: {str(e)}")

def get_current_user_id(
        current_user: Employee = Depends(require_authorized_user)
) -> str:
    """
    Зависимость для получения employee_id текущего авторизованного сотрудника.
    """
    return current_user.employee_id

async def extract_login_from_request(request: Request) -> dict:
    """
    Извлекает login из токена.
    Возвращает dict с login.
    """
    try:
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
        else:
            token = request.cookies.get("session_token")
            if not token:
                return {"login": None}

        payload = decode_token(token)
        login = payload.get("login")
        return {"login": login}

    except Exception as e:
        logger.error(f"Ошибка извлечения login: {str(e)}")
        return {"login": None}

async def extract_role_from_request(request: Request) -> dict:
    """
    Извлекает assets/role из токена.
    Возвращает dict с role.
    """
    try:
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header[7:].strip()
        else:
            token = request.cookies.get("session_token")
            if not token:
                return {"role": None}

        payload = decode_token(token)
        assets = payload.get("assets", {}) or {}
        role = assets.get("role")
        return {"role": str(role).strip().upper() if role else None}

    except Exception as e:
        logger.error(f"Ошибка извлечения role: {str(e)}")
        return {"role": None}

def get_assets_role(token: str) -> Optional[str]:
    """Возвращает роль из assets.role (ADMIN, VIEWER, ASSET_RESPONSIBLE, ASSETS_MANAGER, INVENTORY_COMMISSION)."""
    try:
        payload = decode_token(token)
        assets = payload.get("assets", {}) or {}
        role = assets.get("role")
        return str(role).strip().upper() if role else None
    except Exception as e:
        logger.error(f"Ошибка получения assets.role из токена: {e}")
        return None


def get_assets_capabilities(token: str) -> List[str]:
    """Возвращает список capabilities из assets.permissions (INVENTORY_RUN, ASSET_WRITE, INVENTORY_VIEW, ASSET_READ)."""
    try:
        payload = decode_token(token)
        assets = payload.get("assets", {}) or {}
        caps = assets.get("permissions", []) or []
        return [str(c).strip().upper() for c in caps if c]
    except Exception as e:
        logger.error(f"Ошибка получения assets.permissions из токена: {e}")
        return []


def get_assets_is_admin(token: str) -> bool:
    """Возвращает assets.assets_is_admin из нового блока assets."""
    try:
        payload = decode_token(token)
        assets = payload.get("assets", {}) or {}
        return bool(assets.get("assets_is_admin", False))
    except Exception as e:
        logger.error(f"Ошибка получения assets.assets_is_admin из токена: {e}")
        return False


def get_assets_types(token: str) -> Optional[Dict[str, Dict[str, bool]]]:
    """Возвращает права на типы активов из assets.types в формате {name_group: {read, write}}."""
    try:
        payload = decode_token(token)
        assets = payload.get("assets", {}) or {}
        types_raw = assets.get("types", []) or []
        if isinstance(types_raw, list):
            result = {}
            for perm in types_raw:
                if isinstance(perm, dict):
                    name_group = perm.get("name_group")
                    if name_group:
                        result[name_group] = {
                            "read": bool(perm.get("read", False)),
                            "write": bool(perm.get("write", False)),
                        }
            return result
        return None
    except Exception as e:
        logger.error(f"Ошибка получения assets.types из токена: {e}")
        return None