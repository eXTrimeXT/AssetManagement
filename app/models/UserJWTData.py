from datetime import datetime
from typing import Optional, Dict, Any, List, Literal


class UserJWTData:
    """Модель данных пользователя, извлеченных из JWT токена"""

    def __init__(self, payload: Dict[str, Any]):
        # Базовые поля из корня payload
        self.login: str = payload.get("login", "")
        self.last_ip: Optional[str] = payload.get("last_ip")
        self.last_time: Optional[str] = payload.get("last_time")

        # Вложенные данные из user_data
        user_data = payload.get("user_data", {}) or {}
        self.department: Optional[str] = user_data.get("department")
        self.email: Optional[str] = user_data.get("email")
        self.fullname: Optional[str] = user_data.get("fullname")
        self.distinguished_name: Optional[str] = user_data.get("distinguishedName")
        self.groups: List[str] = user_data.get("groups", []) or []

        # === НОВЫЙ БЛОК: assets ===
        assets_raw = payload.get("assets", {}) or {}
        self.assets_role: Optional[str] = assets_raw.get("role")
        self.assets_capabilities: List[str] = assets_raw.get("permissions", []) or []
        self.assets_is_admin: bool = assets_raw.get("assets_is_admin", False)

        # Права на департаменты — из assets.permission_departments (если есть)
        self.permission_departments: List[Dict[str, Any]] = (
                assets_raw.get("permission_departments", []) or []
        )
        # Fallback на старый формат в корне
        if not self.permission_departments:
            self.permission_departments = payload.get("permission_departments", []) or []

        # Права на типы активов — из assets.types (новый формат)
        # Fallback на старый payload["permissions"]
        types_raw = assets_raw.get("types", []) or payload.get("permissions", []) or []
        self.permissions: Dict[str, Dict[str, bool]] = {}
        if isinstance(types_raw, list):
            for perm in types_raw:
                if isinstance(perm, dict):
                    name_group = perm.get("name_group")
                    if name_group:
                        self.permissions[name_group] = {
                            "read": bool(perm.get("read", False)),
                            "write": bool(perm.get("write", False)),
                        }
        elif isinstance(types_raw, dict):
            self.permissions = types_raw

        # Старый флаг assets_admin (корень токена) — для совместимости
        self.assets_admin: bool = payload.get("assets_admin", False)

        # Timestamps
        self.iat: Optional[int] = payload.get("iat")
        self.exp: Optional[int] = payload.get("exp")

    @property
    def is_expired(self) -> bool:
        if not self.exp:
            return True
        return datetime.now().timestamp() > self.exp

    def has_access(self, group: str, access_type: Literal["read", "write"]) -> bool:
        """Проверка доступа: group='computer', access_type='read' или 'write'"""
        perms = self.permissions.get(group)
        if not perms:
            return False
        return perms.get(access_type) is True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "login": self.login,
            "email": self.email,
            "fullname": self.fullname,
            "department": self.department,
            "distinguished_name": self.distinguished_name,
            "groups": self.groups,
            "permissions": self.permissions,
            "permission_departments": self.permission_departments or None,
            "assets_admin": self.assets_is_admin or self.assets_admin,
            "last_ip": self.last_ip,
            "last_time": self.last_time,
            "is_expired": self.is_expired,
            "iat": self.iat,
            "exp": self.exp,
            "ttl": (self.exp - self.iat) / 3600 if self.iat and self.exp else None,
            # Новый блок assets
            "assets": {
                "role": self.assets_role,
                "permissions": self.assets_capabilities,
                "types": [
                    {"name_group": ng, "read": p["read"], "write": p["write"]}
                    for ng, p in self.permissions.items()
                ],
                "assets_is_admin": self.assets_is_admin,
                "permission_departments": self.permission_departments or None,
            },
        }