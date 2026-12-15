from pydantic import BaseModel, ConfigDict, model_validator, field_validator, Field
from datetime import datetime
from typing import Optional, List

class InventorizationSessionObj(BaseModel):
    obj: Optional[InventorizationSessionCreate]

class InventorizationSessionCreate(BaseModel):
    asset_type_ids: Optional[List[int]] = None
    department_codes: Optional[List[str]] = None
    material_classes: Optional[List[str]] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    subject_to_inventory: Optional[bool] = False

class InventorizationItemResponse(BaseModel):
    inventorization_id: int
    session_id: int
    asset_id: Optional[int] = None
    material_id: Optional[str] = None
    asset_name: str
    is_checked: bool

    serial_number: Optional[str] = None
    inventory_id: Optional[str] = None

    quantity: Optional[int] = None
    quantity_fact: Optional[int] = None

    checked_by: Optional[str] = None
    checked_by_full_name: Optional[str] = None
    note: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

# Схема для запроса обновления примечания
class UpdateItemNoteRequest(BaseModel):
    note: Optional[str] = None

class DepartmentItem(BaseModel):
    code: str
    name: Optional[str] = None
    shortname: Optional[str] = None

class MaterialClassItem(BaseModel):
    code: str
    name: Optional[str] = None
    shortname: Optional[str] = None   # = material_class_short
    display: Optional[str] = None     # name или code

class AssetTypeItem(BaseModel):
    id: Optional[int] = None
    code: str                         # ID как строка
    name: Optional[str] = None
    name_en: Optional[str] = None
    display: Optional[str] = None     # name или code

class InventorizationSessionResponse(BaseModel):
    session_id: Optional[int] = None
    asset_type_id: Optional[int] = None

    # === СТАРЫЕ ПОЛЯ (для обратной совместимости) ===
    department_codes: Optional[str] = None       # "RU01450099,RU01450002,..."
    department_name: Optional[str] = None        # только первый (для обратной совместимости)
    department_shortname: Optional[str] = None   # только первый

    # === НОВОЕ: ПОЛНЫЙ СПИСОК ДЕПАРТАМЕНТОВ ===
    departments: Optional[List[DepartmentItem]] = None

    material_class_name: Optional[str] = None
    material_class_code: Optional[str] = None

    # === НОВОЕ: полный список классов ===
    material_classes: Optional[List[MaterialClassItem]] = None
    material_classes_count: Optional[int] = None
    material_class_display: Optional[str] = None

    # === НОВОЕ: полный список типов ===
    asset_types: Optional[List[AssetTypeItem]] = None
    asset_types_count: Optional[int] = None
    asset_type_display: Optional[str] = None  # готовая строка для UI

    asset_type_display_name: Optional[str] = None
    asset_type_name: Optional[str] = None
    asset_type_en_name: Optional[str] = None

    status: Optional[str] = None
    status_ru: Optional[str] = None
    created_at: datetime
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    created_by: Optional[str] = None
    created_by_full_name: Optional[str] = None
    closed_by: Optional[str] = None
    closed_by_full_name: Optional[str] = None
    subject_to_inventory: Optional[bool] = None

    model_config = ConfigDict(from_attributes=True)

class CheckItemRequest(BaseModel):
    asset_id: Optional[int] = None
    material_id: Optional[str] = None
    quantity_fact: Optional[int] = None

    @model_validator(mode='after')
    def check_either_id(self) -> 'CheckItemRequest':
        if self.asset_id is None and self.material_id is None:
            raise ValueError("Необходимо указать либо asset_id, либо material_id")
        return self

""" Списание """
class InventorizationItemDiscrepancy(BaseModel):
    """Расхождение по активу"""
    inventorization_id: int
    asset_id: int
    asset_name: str
    serial_number: Optional[str] = None
    quantity: Optional[int] = None
    quantity_fact: Optional[int] = None
    difference: Optional[int] = None    # quantity_fact - quantity, на сколько расхождение?
    discrepancy_type: str               # "missing" | "surplus" | "match" | "not_checked"

class InventorizationReportResponse(BaseModel):
    """Отчёт по сессии инвентаризации"""
    session_id: int
    asset_type_id: Optional[int] = None
    asset_type_name: Optional[str] = None
    department_codes: Optional[str] = None
    status: Optional[str] = None
    status_ru: Optional[str] = None
    created_at: datetime
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None

    # Общая статистика
    total_items: int
    checked_items: int
    unchecked_items: int
    progress_percent: float

    # Расхождения
    matches_count: int       # количество совпало
    discrepancies_count: int # количество отличается
    surplus_count: int       # излишки (факт > учёт)
    missing_count: int       # недостача (факт < учёт)
    not_checked_count: int   # не проверено

    model_config = ConfigDict(from_attributes=True)

class InventorizationDiscrepanciesResponse(BaseModel):
    """Список расхождений сессии"""
    session_id: int
    total_discrepancies: int
    items: List[InventorizationItemDiscrepancy]

# ---------- Схемы создания сессий по material_id ----------
class CreateSessionByMaterialIdsRequest(BaseModel):
    material_ids: List[str] = Field(
        ...,
        min_length=1,
        description="Список material_id (номеров ОС) для включения в сессию",
    )
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    subject_to_inventory: bool = False
    session_name: Optional[str] = Field(
        default=None,
        description="Произвольное имя сессии (по умолчанию — 'Импорт по material_id')",
    )


class CreateSessionByMaterialIdsResponse(BaseModel):
    session_id: int
    status: str
    created_items: int
    not_found: List[str]
    message: str