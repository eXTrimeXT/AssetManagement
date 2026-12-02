# from pydantic import BaseModel
# from typing import Optional, List, Dict
#
# class TokenRequest(BaseModel):
#     token: str
#
# class UserInfoResponse(BaseModel):
#     login: str
#     email: Optional[str]
#     fullname: Optional[str]
#     distinguished_name: Optional[str] = None
#     department: Optional[str] = None
#     groups: List[str] = None
#     permissions: Dict[str, Dict[str, bool]]  # {"computer": {"read": true, "write": false}, ...}
#     permission_departments: Optional[List[PermissionDepartments]] = None
#     assets_admin: Optional[bool]
#     last_ip: Optional[str]
#     last_time: Optional[str]
#     token: Optional[str] = None
#     is_expired: Optional[bool] = None
#     iat: Optional[int] = None
#     exp: Optional[int] = None
#     ttl: Optional[int] = None
#
# class LoginRequest(BaseModel):
#     login: str
#     password: str
#
# class PermissionDepartments(BaseModel):
#     name_group: Optional[str] = None
#     read: Optional[bool] = None
#     write: Optional[bool] = None
#     department: Optional[str] = None
#     department_code: Optional[str] = None


from pydantic import BaseModel
from typing import Optional, List, Dict


class TokenRequest(BaseModel):
    token: str


class LoginRequest(BaseModel):
    login: str
    password: str


class PermissionDepartments(BaseModel):
    name_group: Optional[str] = None
    read: Optional[bool] = None
    write: Optional[bool] = None
    department: Optional[str] = None
    department_code: Optional[str] = None


class AssetTypePermission(BaseModel):
    """Один элемент из assets.types"""
    name_group: str = None
    read: bool = False
    write: bool = False


class AssetsResponse(BaseModel):
    """Блок assets из нового формата токена"""
    role: Optional[str] = None
    permissions: Optional[List[str]] = None          # capabilities: ["ASSET_READ", "ASSET_WRITE", ...]
    types: Optional[List[AssetTypePermission]] = None  # права на типы активов
    assets_is_admin: Optional[bool] = None


class UserInfoResponse(BaseModel):
    login: str
    email: Optional[str]
    fullname: Optional[str]
    distinguished_name: Optional[str] = None
    department: Optional[str] = None
    groups: List[str] = []

    # Права на типы активов (удобный формат для фронта: {name_group: {read, write}})
    permissions: Dict[str, Dict[str, bool]] = {}

    # Старый блок permission_departments (может отсутствовать в новых токенах)
    permission_departments: Optional[List[PermissionDepartments]] = None

    # Флаг админа (из assets.assets_is_admin)
    assets_admin: Optional[bool] = None

    last_ip: Optional[str] = None
    last_time: Optional[str] = None
    token: Optional[str] = None
    is_expired: Optional[bool] = None
    iat: Optional[int] = None
    exp: Optional[int] = None
    ttl: Optional[int] = None

    # Новый блок assets (полная структура из токена)
    assets: Optional[AssetsResponse] = None