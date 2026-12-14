from pydantic import BaseModel, ConfigDict
from datetime import datetime
from typing import Optional, List

# ==============================================================================
# СХЕМЫ ДЛЯ ЗАДАЧИ СОЗДАНИЯ ИНВЕНТАРИЗАЦИИ (creation-tasks)
# ==============================================================================

class TaskAssetTypeItem(BaseModel):
    """Тип актива в параметрах задачи (ID + name + en_name)."""
    id: int
    name: Optional[str] = None
    name_en: Optional[str] = None
    display: Optional[str] = None   # name или name_en или id


class TaskDepartmentItem(BaseModel):
    """Департамент в параметрах задачи (code + name + shortname)."""
    code: str
    name: Optional[str] = None
    shortname: Optional[str] = None
    display: Optional[str] = None   # shortname или name или code


class TaskMaterialClassItem(BaseModel):
    """Класс материала в параметрах задачи (code + name + shortname)."""
    code: str
    name: Optional[str] = None
    shortname: Optional[str] = None
    display: Optional[str] = None   # name или shortname или code


class InventorizationTaskParameters(BaseModel):
    """
    Параметры задачи — с ОБОГАЩЁННЫМИ полями.

    - asset_type_ids_raw / department_codes_raw / material_classes_raw — как в БД (для обратной совместимости)
    - asset_types / departments / material_classes — обогащённые (с именами)
    """
    # === RAW (как в БД) ===
    asset_type_ids_raw: Optional[List[int]] = None
    department_codes_raw: Optional[List[str]] = None
    material_classes_raw: Optional[List[str]] = None

    # === ОБОГАЩЁННЫЕ ===
    asset_types: Optional[List[TaskAssetTypeItem]] = None
    departments: Optional[List[TaskDepartmentItem]] = None
    material_classes: Optional[List[TaskMaterialClassItem]] = None

    # === ОСТАЛЬНОЕ ===
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    subject_to_inventory: Optional[bool] = None
    creator_role: Optional[str] = None
    type: Optional[str] = None       # "excel_import" | None
    file_name: Optional[str] = None
    sheet_names: Optional[List[str]] = None


class InventorizationCreationTaskResponse(BaseModel):
    """Ответ для одного эндпоинта `creation-tasks/{task_id}/status` и элемента `creation-tasks/latest`."""
    task_id: str
    employee_id: str
    status: str

    total_sessions_to_create: int
    created_sessions_count: int
    empty_sessions_count: int
    progress_percent: float

    created_session_ids: List[int] = []
    error_message: Optional[str] = None

    parameters: Optional[InventorizationTaskParameters] = None

    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)