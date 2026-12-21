"""
Генерация JWT с новой структурой (assets на верхнем уровне) — под эталон.

Структура payload:
{
  "login": "gw07015370",
  "email": "Timur.Malyshev@hmmr.ru",
  "fullname": "Timur Malyshev",
  "distinguished_name": "CN=Timur Malyshev,OU=SOFTWARE DEVELOPMENT GROUP (SDG),OU=INFORMATION SYSTEMS SUPPORT SECTION (ISSS),OU=Russian Digital Center (RDC),OU=Users,OU=HMMR,DC=local,DC=hmmr,DC=ru",
  "department": "RDC",
  "groups": [
    "CN=RDC_SDG_Share,OU=Share,OU=User Groups,OU=Security,OU=Groups,OU=HMMR,DC=local,DC=hmmr,DC=ru",
    "CN=RDC_ISSS_Share,OU=Share,OU=User Groups,OU=Security,OU=Groups,OU=HMMR,DC=local,DC=hmmr,DC=ru"
  ],
  "permissions": {
    "computer": {
      "read": true,
      "write": true
    },
    "mes_equipment": {
      "read": true,
      "write": true
    },
    "supplies": {
      "read": true,
      "write": true
    },
    "power_adapter": {
      "read": true,
      "write": true
    },
    "data_collection_equipment": {
      "read": true,
      "write": true
    },
    "Accessories": {
      "read": true,
      "write": true
    },
    "network_equipment": {
      "read": true,
      "write": true
    },
    "printing_equipment": {
      "read": true,
      "write": true
    },
    "server_hardware": {
      "read": true,
      "write": true
    }
  },
  "permission_departments": null,
  "assets_admin": false,
  "last_ip": "10.168.154.42",
  "last_time": "07:47:20 02.12.2026",
  "token": "eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJpYXQiOjE3OTYxOTc3NzAsImV4cCI6MTc5NjI0MDk3MCwibG9naW4iOiJndzA3MDE1MzcwIiwibGFzdF9pcCI6IjEwLjE2OC4xNTQuNDIiLCJsYXN0X3RpbWUiOiIwNzo0NzoyMCAwMi4xMi4yMDI2IiwiZGVwYXJ0bWVudCI6IlJEQyIsInBlcm1pc3Npb25zIjpbeyJuYW1lX2dyb3VwIjoiY29tcHV0ZXIiLCJyZWFkIjp0cnVlLCJ3cml0ZSI6dHJ1ZX0seyJuYW1lX2dyb3VwIjoibWVzX2VxdWlwbWVudCIsInJlYWQiOnRydWUsIndyaXRlIjp0cnVlfSx7Im5hbWVfZ3JvdXAiOiJzdXBwbGllcyIsInJlYWQiOnRydWUsIndyaXRlIjp0cnVlfSx7Im5hbWVfZ3JvdXAiOiJwb3dlcl9hZGFwdGVyIiwicmVhZCI6dHJ1ZSwid3JpdGUiOnRydWV9LHsibmFtZV9ncm91cCI6ImRhdGFfY29sbGVjdGlvbl9lcXVpcG1lbnQiLCJyZWFkIjp0cnVlLCJ3cml0ZSI6dHJ1ZX0seyJuYW1lX2dyb3VwIjoiQWNjZXNzb3JpZXMiLCJyZWFkIjp0cnVlLCJ3cml0ZSI6dHJ1ZX0seyJuYW1lX2dyb3VwIjoibmV0d29ya19lcXVpcG1lbnQiLCJyZWFkIjp0cnVlLCJ3cml0ZSI6dHJ1ZX0seyJuYW1lX2dyb3VwIjoicHJpbnRpbmdfZXF1aXBtZW50IiwicmVhZCI6dHJ1ZSwid3JpdGUiOnRydWV9LHsibmFtZV9ncm91cCI6InNlcnZlcl9oYXJkd2FyZSIsInJlYWQiOnRydWUsIndyaXRlIjp0cnVlfV0sInBlcm1pc3Npb25fZGVwYXJ0bWVudHMiOlt7Im5hbWVfZ3JvdXAiOiJcdTA0MTBcdTA0M2FcdTA0NDJcdTA0MzhcdTA0MzJcdTA0NGIgTVNHIiwicmVhZCI6dHJ1ZSwid3JpdGUiOnRydWUsImRlcGFydG1lbnQiOiJNU0ciLCJkZXBhcnRtZW50X2NvZGUiOiJSVTAxMDUwMDIwIn0seyJuYW1lX2dyb3VwIjoiXHUwNDEwXHUwNDNhXHUwNDQyXHUwNDM4XHUwNDMyXHUwNDRiIFJEQyIsInJlYWQiOnRydWUsIndyaXRlIjp0cnVlLCJkZXBhcnRtZW50IjoiUkRDIiwiZGVwYXJ0bWVudF9jb2RlIjoiUlUwMTA1MDA5OSJ9LHsibmFtZV9ncm91cCI6Ilx1MDQxMFx1MDQzYVx1MDQ0Mlx1MDQzOFx1MDQzMlx1MDQ0YiBJVElTIiwicmVhZCI6dHJ1ZSwid3JpdGUiOnRydWUsImRlcGFydG1lbnQiOiJJVElTIiwiZGVwYXJ0bWVudF9jb2RlIjoiUlUwMTA1MDAwMSJ9LHsibmFtZV9ncm91cCI6Ilx1MDQxMFx1MDQzYVx1MDQ0Mlx1MDQzOFx1MDQzMlx1MDQ0YiBCU1NTIiwicmVhZCI6dHJ1ZSwid3JpdGUiOnRydWUsImRlcGFydG1lbnQiOiJCU1NTIiwiZGVwYXJ0bWVudF9jb2RlIjoiUlUwMTA1MDAwNyJ9LHsibmFtZV9ncm91cCI6Ilx1MDQxMFx1MDQzYVx1MDQ0Mlx1MDQzOFx1MDQzMlx1MDQ0YiBJU1NTIiwicmVhZCI6dHJ1ZSwid3JpdGUiOnRydWUsImRlcGFydG1lbnQiOiJJU1NTIiwiZGVwYXJ0bWVudF9jb2RlIjoiUlUwMTA1MDAxOSJ9LHsibmFtZV9ncm91cCI6Ilx1MDQxMFx1MDQzYVx1MDQ0Mlx1MDQzOFx1MDQzMlx1MDQ0YiBTQVBTRyIsInJlYWQiOnRydWUsIndyaXRlIjp0cnVlLCJkZXBhcnRtZW50IjoiU0FQU0ciLCJkZXBhcnRtZW50X2NvZGUiOiJSVTAxMDUwMDIyIn0seyJuYW1lX2dyb3VwIjoiXHUwNDEwXHUwNDNhXHUwNDQyXHUwNDM4XHUwNDMyXHUwNDRiIFNERyIsInJlYWQiOnRydWUsIndyaXRlIjp0cnVlLCJkZXBhcnRtZW50IjoiU0RHIiwiZGVwYXJ0bWVudF9jb2RlIjoiUlUwMTA1MDAyMyJ9LHsibmFtZV9ncm91cCI6Ilx1MDQxMFx1MDQzYVx1MDQ0Mlx1MDQzOFx1MDQzMlx1MDQ0YiAxQ1NHIiwicmVhZCI6dHJ1ZSwid3JpdGUiOnRydWUsImRlcGFydG1lbnQiOiIxQ1NHIiwiZGVwYXJ0bWVudF9jb2RlIjoiUlUwMTA1MDAyNCJ9XSwiYXNzZXRzX2lzX2FkbWluIjpmYWxzZSwiYXNzZXRzIjp7InJvbGUiOiJBRE1JTiIsInBlcm1pc3Npb25zIjpbIkFTU0VUX1dSSVRFIiwiSU5WRU5UT1JZX1ZJRVciLCJBU1NFVF9SRUFEIiwiSU5WRU5UT1JZX1JVTiJdLCJ0eXBlcyI6W3sibmFtZV9ncm91cCI6ImNvbXB1dGVyIiwicmVhZCI6dHJ1ZSwid3JpdGUiOnRydWV9LHsibmFtZV9ncm91cCI6Im1lc19lcXVpcG1lbnQiLCJyZWFkIjp0cnVlLCJ3cml0ZSI6dHJ1ZX0seyJuYW1lX2dyb3VwIjoic3VwcGxpZXMiLCJyZWFkIjp0cnVlLCJ3cml0ZSI6dHJ1ZX0seyJuYW1lX2dyb3VwIjoicG93ZXJfYWRhcHRlciIsInJlYWQiOnRydWUsIndyaXRlIjp0cnVlfSx7Im5hbWVfZ3JvdXAiOiJkYXRhX2NvbGxlY3Rpb25fZXF1aXBtZW50IiwicmVhZCI6dHJ1ZSwid3JpdGUiOnRydWV9LHsibmFtZV9ncm91cCI6IkFjY2Vzc29yaWVzIiwicmVhZCI6dHJ1ZSwid3JpdGUiOnRydWV9LHsibmFtZV9ncm91cCI6Im5ldHdvcmtfZXF1aXBtZW50IiwicmVhZCI6dHJ1ZSwid3JpdGUiOnRydWV9LHsibmFtZV9ncm91cCI6InByaW50aW5nX2VxdWlwbWVudCIsInJlYWQiOnRydWUsIndyaXRlIjp0cnVlfSx7Im5hbWVfZ3JvdXAiOiJzZXJ2ZXJfaGFyZHdhcmUiLCJyZWFkIjp0cnVlLCJ3cml0ZSI6dHJ1ZX1dLCJhc3NldHNfaXNfYWRtaW4iOmZhbHNlfSwidXNlcl9kYXRhIjp7ImVtYWlsIjoiVGltdXIuTWFseXNoZXZAaG1tci5ydSIsImZ1bGxuYW1lIjoiVGltdXIgTWFseXNoZXYiLCJkZXBhcnRtZW50IjoiUkRDIiwiZGlzdGluZ3Vpc2hlZE5hbWUiOiJDTj1UaW11ciBNYWx5c2hldixPVT1TT0ZUV0FSRSBERVZFTE9QTUVOVCBHUk9VUCAoU0RHKSxPVT1JTkZPUk1BVElPTiBTWVNURU1TIFNVUFBPUlQgU0VDVElPTiAoSVNTUyksT1U9UnVzc2lhbiBEaWdpdGFsIENlbnRlciAoUkRDKSxPVT1Vc2VycyxPVT1ITU1SLERDPWxvY2FsLERDPWhtbXIsREM9cnUiLCJncm91cHMiOlsiQ049UkRDX1NER19TaGFyZSxPVT1TaGFyZSxPVT1Vc2VyIEdyb3VwcyxPVT1TZWN1cml0eSxPVT1Hcm91cHMsT1U9SE1NUixEQz1sb2NhbCxEQz1obW1yLERDPXJ1IiwiQ049UkRDX0lTU1NfU2hhcmUsT1U9U2hhcmUsT1U9VXNlciBHcm91cHMsT1U9U2VjdXJpdHksT1U9R3JvdXBzLE9VPUhNTVIsREM9bG9jYWwsREM9aG1tcixEQz1ydSJdfX0.hND1rd2OqwUazQQjuHLphxoRbOfPImTqXZHemoxKQzk",
  "is_expired": false,
  "iat": 1796197770,
  "exp": 1796240970,
  "ttl": 43182,
  "assets": {
    "role": "ADMIN",
    "permissions": [
      "ASSET_WRITE",
      "INVENTORY_VIEW",
      "ASSET_READ",
      "INVENTORY_RUN"
    ],
    "types": [
      {
        "name_group": "computer",
        "read": true,
        "write": true
      },
      {
        "name_group": "mes_equipment",
        "read": true,
        "write": true
      },
      {
        "name_group": "supplies",
        "read": true,
        "write": true
      },
      {
        "name_group": "power_adapter",
        "read": true,
        "write": true
      },
      {
        "name_group": "data_collection_equipment",
        "read": true,
        "write": true
      },
      {
        "name_group": "Accessories",
        "read": true,
        "write": true
      },
      {
        "name_group": "network_equipment",
        "read": true,
        "write": true
      },
      {
        "name_group": "printing_equipment",
        "read": true,
        "write": true
      },
      {
        "name_group": "server_hardware",
        "read": true,
        "write": true
      }
    ],
    "assets_is_admin": false
  }
}
"""
import os
import time
import json
import base64
import hmac
import hashlib
from datetime import datetime

from dotenv import load_dotenv

load_dotenv()

SECRET_KEY = os.getenv("JWT_SECRET_KEY") or os.getenv("SECRET_KEY") or "change-me"
ALGORITHM = "HS256"
# TOKEN_TTL_HOURS = 12
TOKEN_TTL_HOURS = 800


# ==============================================================================
# BASE64URL + HS256
# ==============================================================================
def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

def b64url_decode(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)

def sign_hs256(header: dict, payload: dict, secret: str) -> str:
    h = b64url_encode(json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode())
    p = b64url_encode(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode())
    signing_input = f"{h}.{p}".encode("ascii")
    sig = hmac.new(secret.encode(), signing_input, hashlib.sha256).digest()
    return f"{h}.{p}.{b64url_encode(sig)}"


# ==============================================================================
# СТАТИЧЕСКИЕ СПИСКИ (ровно как в эталоне)
# ==============================================================================
ASSET_TYPES = [
    {"name_group": "computer", "read": True, "write": True},
    {"name_group": "mes_equipment", "read": True, "write": True},
    {"name_group": "supplies", "read": True, "write": True},
    {"name_group": "power_adapter", "read": True, "write": True},
    {"name_group": "data_collection_equipment", "read": True, "write": True},
    {"name_group": "Accessories", "read": True, "write": True},
    {"name_group": "network_equipment", "read": True, "write": True},
    {"name_group": "printing_equipment", "read": True, "write": True},
    {"name_group": "server_hardware", "read": True, "write": True},
]

PERMISSION_DEPARTMENTS = [
    {"name_group": "Активы MSG",   "read": True, "write": True, "department": "MSG",   "department_code": "RU01050020"},
    {"name_group": "Активы RDC",   "read": True, "write": True, "department": "RDC",   "department_code": "RU01050099"},
    {"name_group": "Активы ITIS",  "read": True, "write": True, "department": "ITIS",  "department_code": "RU01050001"},
    {"name_group": "Активы BSSS",  "read": True, "write": True, "department": "BSSS",  "department_code": "RU01050007"},
    {"name_group": "Активы ISSS",  "read": True, "write": True, "department": "ISSS",  "department_code": "RU01050019"},
    {"name_group": "Активы SAPSG", "read": True, "write": True, "department": "SAPSG", "department_code": "RU01050022"},
    {"name_group": "Активы SDG",   "read": True, "write": True, "department": "SDG",   "department_code": "RU01050023"},
    {"name_group": "Активы 1CSG",  "read": True, "write": True, "department": "1CSG",  "department_code": "RU01050024"},
]

# Права для нового блока assets (порядок — как в эталоне)
ASSET_PERMISSIONS = [
    "ASSET_WRITE",
    "INVENTORY_VIEW",
    "ASSET_READ",
    "INVENTORY_RUN",
]


# ==============================================================================
# PAYLOAD
# ==============================================================================
def build_payload(
        login: str = "gw07015370",
        # login: str = "gw07012657",
        department: str = "RDC",
        last_ip: str = "10.168.154.42",
        role: str = "ADMIN",  # VIEWER | ADMIN | INVENTORY_COMMISSION | ASSET_RESPONSIBLE | ASSETS_MANAGER
        assets_is_admin: bool = True,
        ttl_hours: int = TOKEN_TTL_HOURS,
        *,
        # можно переопределить для конкретного пользователя
        permissions: list | None = None,
        permission_departments: list | None = None,
        asset_permissions: list | None = None,
        asset_types: list | None = None,
        user_data: dict | None = None,
) -> dict:
    now = int(time.time())
    last_time = datetime.now().strftime("%H:%M:%S %d.%m.%Y")

    _permissions = permissions if permissions is not None else ASSET_TYPES
    _perm_departments = (
        permission_departments if permission_departments is not None else PERMISSION_DEPARTMENTS
    )
    _asset_permissions = (
        asset_permissions if asset_permissions is not None else ASSET_PERMISSIONS
    )
    _asset_types = asset_types if asset_types is not None else _permissions

    _user_data = user_data if user_data is not None else {
        "email": "Timur.Malyshev@hmmr.ru",
        "fullname": "Timur Malyshev",
        "department": "RDC",
        "distinguishedName": (
            "CN=Timur Malyshev,OU=SOFTWARE DEVELOPMENT GROUP (SDG),"
            "OU=INFORMATION SYSTEMS SUPPORT SECTION (ISSS),"
            "OU=Russian Digital Center (RDC),OU=Users,OU=HMMR,"
            "DC=local,DC=hmmr,DC=ru"
        ),
        "groups": [
            "CN=RDC_SDG_Share,OU=Share,OU=User Groups,OU=Security,OU=Groups,OU=HMMR,DC=local,DC=hmmr,DC=ru",
            "CN=RDC_ISSS_Share,OU=Share,OU=User Groups,OU=Security,OU=Groups,OU=HMMR,DC=local,DC=hmmr,DC=ru",
        ],
    }

    return {
        # ── База ──
        "iat": now,
        "exp": now + ttl_hours * 360000,
        "login": login,
        "last_ip": last_ip,
        "last_time": last_time,
        "department": department,

        # ── Старое (верхний уровень) ──
        "permissions": _permissions,
        "permission_departments": _perm_departments,
        "assets_is_admin": assets_is_admin,

        # ── НОВОЕ (верхний уровень) ──
        "assets": {
            "role": role,
            "permissions": _asset_permissions,
            "types": _asset_types,
            "assets_is_admin": assets_is_admin,
            # permission_departments сюда НЕ кладём (в эталоне их нет)
        },

        # ── Пользователь ──
        "user_data": _user_data,
    }


# ==============================================================================
# CLI
# ==============================================================================
if __name__ == "__main__":
    for role in ["VIEWER", "ADMIN", "INVENTORY_COMMISSION", "ASSET_RESPONSIBLE", "ASSETS_MANAGER"]:
        print(f"********************* ROLE = {role} *********************")
        header = {"typ": "JWT", "alg": ALGORITHM}
        payload = build_payload(role=role)
        token = sign_hs256(header, payload, SECRET_KEY)

        # print("HEADER: ", json.dumps(header, ensure_ascii=False))
        # print("PAYLOAD:", json.dumps(payload, ensure_ascii=False, indent=2))
        # print()
        print("TOKEN:")
        print(token)
        print(f"********************* ROLE = {role} *********************\n")