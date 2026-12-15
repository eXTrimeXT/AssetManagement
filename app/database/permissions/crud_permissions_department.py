from typing import List
from sqlalchemy import select, func, or_
from sqlalchemy.engine import row
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Request
from app.models.sap.SapDepartment import SapDepartment
from app.services.auth.permission_checker import get_permitted_department_identifiers_by_request
import logging

logger = logging.getLogger(__name__)

async def get_available_departments_for_user(
        db: AsyncSession,
        request: Request,
        current_user=None
) -> List[dict]:
    """
    Получает список департаментов, доступных пользователю,
    используя логику проверки прав из permission_checker (1С/ZUP иерархия -> SAP).
    Учитывает роль пользователя и scope видимости.
    """
    # 1. Получаем разрешенные идентификаторы через НОВУЮ версию функции
    # Она сама определяет scope по роли (ADMIN/INVENTORY_COMMISSION -> "*", остальные -> иерархия)
    permitted_identifiers = await get_permitted_department_identifiers_by_request(
        db=db,
        request=request,
        current_user=current_user
    )

    if not permitted_identifiers:
        logger.warning(f"Нет разрешенных идентификаторов для пользователя")
        return []

    # 2. Если пользователь имеет доступ ко всем департаментам (ADMIN, INVENTORY_COMMISSION)
    if "*" in permitted_identifiers:
        query = select(
            SapDepartment.department_name.label("department"),
            SapDepartment.department_code,
            SapDepartment.department_shortname.label("name_group"),
            SapDepartment.parent_department,
        ).order_by(SapDepartment.department_name)
    else:
        # 3. Иначе фильтруем только по разрешенным идентификаторам
        upper_identifiers = [str(x).strip().upper() for x in permitted_identifiers if x]

        query = select(
            SapDepartment.department_name.label("department"),
            SapDepartment.department_code,
            SapDepartment.department_shortname.label("name_group"),
            SapDepartment.parent_department
        ).where(
            or_(
                func.upper(SapDepartment.department_code).in_(upper_identifiers),
                func.upper(SapDepartment.department_shortname).in_(upper_identifiers)
            )
        ).order_by(SapDepartment.department_name)

    result = await db.execute(query)
    rows = result.all()

    # 4. Маппим результат в формат, ожидаемый схемой
    result_list = []
    for row in rows:
        # Определяем базовую строку: name_group (если есть), иначе department
        base_str = row.name_group or row.department or ""

        # Разбиваем строку на слова и берем последнее
        # split() без аргументов корректно обрабатывает множественные пробелы
        words = base_str.split()
        last_word = words[-1] if words else ""

        parent_department = row.parent_department
        if row.department == row.parent_department:
            parent_department = None

        result_list.append({
            "department": row.department or "",
            "department_code": row.department_code or "",
            "name_group": row.name_group or "",
            "department_name": row.name_group or "",
            "parent_department": parent_department
        })

    return result_list