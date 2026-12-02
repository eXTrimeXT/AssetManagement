"""
Генерация JWT с новой структурой (assets на верхнем уровне).
Использует ТОТ ЖЕ секрет, что backend (JWT_SECRET_KEY / SECRET_KEY в .env).
"""
import os
import time
import json
import base64
import hmac
import hashlib
from datetime import datetime, timedelta

from dotenv import load_dotenv

load_dotenv()

# ⚠️ Возьмите ИМЕННО ЭТО ИМЯ из вашего app/services/auth/auth_service.py
SECRET_KEY = os.getenv("JWT_SECRET_KEY") or os.getenv("SECRET_KEY") or "change-me"
ALGORITHM = "HS256"
TOKEN_TTL_HOURS = 12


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


def build_payload(
        login: str = "gw07015370",
        department: str = "RDC",
        last_ip: str = "10.168.135.126",
        role: str = "VIEWER", # VIEWER ADMIN INVENTORY_COMMISSION ASSET_RESPONSIBLE ASSETS_MANAGER
        ttl_hours: int = TOKEN_TTL_HOURS,
) -> dict:
    now = int(time.time())
    last_time = datetime.now().strftime("%H:%M:%S %d.%m.%Y")

    return {
        "iat": now,
        "exp": now + ttl_hours * 3600,
        "login": login,
        "last_ip": last_ip,
        "last_time": last_time,
        "department": department,

        # === НОВЫЙ БЛОК assets ===
        "assets": {
            "role": role,
            "permissions": [
                "INVENTORY_RUN",
                "ASSET_WRITE",
                "INVENTORY_VIEW",
                "ASSET_READ",
            ],
            "types": [
                {"name_group": "computer", "read": True, "write": True},
                {"name_group": "mes_equipment", "read": True, "write": True},
                {"name_group": "supplies", "read": True, "write": True},
                {"name_group": "power_adapter", "read": True, "write": True},
                {"name_group": "data_collection_equipment", "read": True, "write": True},
                {"name_group": "Accessories", "read": True, "write": True},
                {"name_group": "network_equipment", "read": True, "write": True},
                {"name_group": "printing_equipment", "read": True, "write": True},
                {"name_group": "server_hardware", "read": True, "write": True},
            ],
            "assets_is_admin": False,
            # "permission_departments": [
            #     {"name_group": "Активы MSG",   "read": True, "write": True, "department": "MSG",   "department_code": "RU01050020"},
            #     {"name_group": "Активы RDC",   "read": True, "write": True, "department": "RDC",   "department_code": "RU01050099"},
            #     {"name_group": "Активы ITIS",  "read": True, "write": True, "department": "ITIS",  "department_code": "RU01050001"},
            #     {"name_group": "Активы BSSS",  "read": True, "write": True, "department": "BSSS",  "department_code": "RU01050007"},
            #     {"name_group": "Активы ISSS",  "read": True, "write": True, "department": "ISSS",  "department_code": "RU01050019"},
            #     {"name_group": "Активы SAPSG", "read": True, "write": True, "department": "SAPSG", "department_code": "RU01050022"},
            #     {"name_group": "Активы SDG",   "read": True, "write": True, "department": "SDG",   "department_code": "RU01050023"},
            #     {"name_group": "Активы 1CSG",  "read": True, "write": True, "department": "1CSG",  "department_code": "RU01050024"},
            # ],
        },

        "user_data": {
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
        },
    }


if __name__ == "__main__":
    header = {"typ": "JWT", "alg": ALGORITHM}
    payload = build_payload()
    token = sign_hs256(header, payload, SECRET_KEY)
    print("HEADER: ", json.dumps(header, ensure_ascii=False))
    print("PAYLOAD:", json.dumps(payload, ensure_ascii=False, indent=2))
    print()
    print("TOKEN:")
    print(token)