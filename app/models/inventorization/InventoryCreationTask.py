from typing import Optional

from sqlalchemy import Column, String, Integer, DateTime, Text, JSON, ForeignKey, func
from sqlalchemy.orm import relationship

from app.models.Base import Base
from app.models.inventorization.Inventorization import InventorizationStatus


class InventoryCreationTask(Base):
    __tablename__ = "inventory_creation_tasks"

    task_id = Column(String(36), primary_key=True, index=True)
    employee_id = Column(String(20), ForeignKey("zup_employees.employee_id"), nullable=True)

    # Статусы: pending, processing, completed, failed
    status = Column(String(20), default=InventorizationStatus.PENDING, nullable=False)

    # Прогресс
    total_sessions_to_create = Column(Integer, default=0)   # Сколько всего
    created_sessions_count = Column(Integer, default=0)     # Сколько реально создано
    empty_sessions_count = Column(Integer, default=0)      # Сколько пустых сессий

    # Результаты
    created_session_ids = Column(JSON, default=list)  # Список ID созданных сессий
    error_message = Column(Text, nullable=True)

    # Параметры запроса (для повторного запуска или отображения)
    parameters = Column(JSON, nullable=True)

    # Аудит
    created_at = Column(DateTime, default=func.now(), nullable=False)
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())

    # ДОБАВЛЯЕМ СВЯЗЬ с таблицей сотрудников (lazy="selectin" предотвращает N+1 запросы)
    employee = relationship("Employee", foreign_keys=[employee_id], lazy="selectin")

    @property
    def status_ru(self) -> Optional[str]:
        if not self.status:
            return None
        return InventorizationStatus.get_ru_label(self.status)

    @property
    def employee_by_full_name(self) -> Optional[str]:
        if self.employee:
            parts = [p for p in [self.employee.last_name, self.employee.first_name, self.employee.middle_name] if p]
            return " ".join(parts) if parts else None
        return None