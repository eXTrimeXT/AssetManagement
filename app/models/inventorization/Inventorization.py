from typing import Optional

from pydantic import computed_field
from sqlalchemy import Column, Integer, Boolean, String, DateTime, ForeignKey
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.models.Base import Base

class InventorizationStatus:
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    ERROR = "error"

    RU_LABELS = {
        PENDING: "В ожидании",
        IN_PROGRESS: "В работе",
        COMPLETED: "Завершено",
        ERROR: "Ошибка",
    }

    @classmethod
    def get_ru_label(cls, status: str) -> str:
        return cls.RU_LABELS.get(status, status)

class InventorizationSession(Base):
    __tablename__ = "inventorization_sessions"

    session_id = Column(Integer, primary_key=True, index=True)
    asset_type_id = Column(Integer, ForeignKey("asset_types.asset_type_id"), nullable=True)
    department_codes = Column(String(), nullable=True)
    asset_type_ids = Column(String(), nullable=True)  # "1,2,3,4"

    # === НОВЫЕ ОТДЕЛЬНЫЕ СТОЛБЦЫ ===
    department_name = Column(String(), nullable=True)           # Название департамента
    department_shortname = Column(String(), nullable=True)      # Аббревиатура департамента
    material_class_name = Column(String(), nullable=True)       # Название класса материалов
    material_class_code = Column(String(), nullable=True)       # Код класса материалов
    asset_type_display_name = Column(String(), nullable=True)   # Отображаемое имя типа актива
    subject_to_inventory = Column(Boolean, default=False)       # Входят ли активы в инвентаризационную опись ?

    # Старое поле (оставляем для обратной совместимости)
    asset_type_name = Column(String(), nullable=True)
    asset_type_en_name = Column(String(), nullable=True)

    status = Column(String(50), default=InventorizationStatus.PENDING)
    created_at = Column(DateTime(), server_default=func.now())
    start_date = Column(DateTime(), nullable=True)
    end_date = Column(DateTime(), nullable=True)
    created_by = Column(String(20), ForeignKey("zup_employees.employee_id"), nullable=True)
    created_by_role = Column(String(), nullable=True)  # роль создателя сессии
    closed_by = Column(String(20), ForeignKey("zup_employees.employee_id"), nullable=True)

    items = relationship("InventorizationItem", back_populates="session", cascade="all, delete-orphan")
    asset_type = relationship("AssetType", foreign_keys=[asset_type_id])
    creator = relationship("Employee", foreign_keys=[created_by], lazy="selectin")
    closed = relationship("Employee", foreign_keys=[closed_by], lazy="selectin")
    
    sync_logs = relationship("SyncActionLog", back_populates="session", cascade="all, delete-orphan")

    @property
    def status_ru(self) -> Optional[str]:
        if not self.status:
            return None
        return InventorizationStatus.get_ru_label(self.status)

    @property
    def created_by_full_name(self) -> Optional[str]:
        if self.creator:
            parts = [p for p in [self.creator.last_name, self.creator.first_name, self.creator.middle_name] if p]
            return " ".join(parts) if parts else None
        return None

    @property
    def closed_by_full_name(self) -> Optional[str]:
        if self.closed:
            parts = [p for p in [self.closed.last_name, self.closed.first_name, self.closed.middle_name] if p]
            return " ".join(parts) if parts else None
        return None

class InventorizationItem(Base):
    __tablename__ = "inventorization_items"

    inventorization_id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("inventorization_sessions.session_id"), nullable=False)
    asset_id = Column(Integer, nullable=True)  # Без ForeignKey, чтобы удаление из assets не ломало запись здесь
    material_id = Column(String(100), index=True, nullable=True)
    serial_number = Column(String(100), index=True, nullable=True)
    inventory_id = Column(String(100), index=True, nullable=True)
    asset_name = Column(String(150), nullable=False)
    is_checked = Column(Boolean, default=False)

    quantity = Column(Integer, nullable=True)                       # Количество из актива (копируется при создании сессии)
    quantity_fact = Column(Integer, nullable=True, default=None)    # Фактическое количество (указывается при проверке)

    checked_by = Column(String(20), ForeignKey("zup_employees.employee_id"), nullable=True) # Кто сверил
    note = Column(String(500), nullable=True)                       # примечение
    checked_at = Column(DateTime(), nullable=True)                  # локальное время сканирования актива

    session = relationship("InventorizationSession", back_populates="items")

    # === ДОБАВЛЯЕМ СВЯЗЬ С СОТРУДНИКОМ ===
    checked_employee = relationship(
        "Employee",
        primaryjoin="InventorizationItem.checked_by == Employee.employee_id",
        foreign_keys=[checked_by],
        lazy="selectin" # Гарантирует загрузку без N+1 запросов
    )

    # === ДОБАВЛЯЕМ ВЫЧИСЛЯЕМОЕ ПОЛЕ ДЛЯ ФИО ===
    @computed_field
    @property
    def checked_by_full_name(self) -> Optional[str]:
        if self.checked_employee:
            parts = [
                self.checked_employee.last_name,
                self.checked_employee.first_name,
                self.checked_employee.middle_name
            ]
            # Фильтруем None и пустые строки, затем объединяем через пробел
            clean_parts = [p for p in parts if p]
            return " ".join(clean_parts) if clean_parts else None
        return None