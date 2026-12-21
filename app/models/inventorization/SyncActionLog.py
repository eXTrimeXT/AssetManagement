from typing import Optional
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.models.Base import Base

class SyncActionLogStatus:
    SESSION_CLOSED = "session_closed"
    SUCCESS = "success"
    FAILED = "error"

    RU_LABELS = {
        SESSION_CLOSED: "Сессия закрыта",
        SUCCESS: "Успешно",
        FAILED: "Ошибка",
    }

    @classmethod
    def get_ru_label(cls, status: str) -> str:
        return cls.RU_LABELS.get(status, status)

class SyncActionLog(Base):
    """
    Лог обработанных действий синхронизации для обеспечения идемпотентности.
    Если client_action_id уже существует, сервер не обрабатывает действие повторно.
    """
    __tablename__ = "sync_action_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    client_action_id = Column(String(100), unique=True, nullable=False, index=True)
    session_id = Column(Integer, ForeignKey("inventorization_sessions.session_id"), nullable=False)
    employee_id = Column(String(20), ForeignKey("zup_employees.employee_id"), nullable=False)
    material_id = Column(String(100), nullable=False)
    asset_id = Column(Integer, nullable=True)
    quantity_fact = Column(Integer, nullable=False)
    timestamp = Column(DateTime(), nullable=False)
    processed_at = Column(DateTime(), server_default=func.now())
    status = Column(String(20), nullable=False, default=SyncActionLogStatus.SUCCESS)  # success, error (failed), session_closed
    error_message = Column(String(500), nullable=True)

    employee = relationship("Employee", foreign_keys=[employee_id], lazy="selectin")
    # Обновляем relationship для корректной работы ORM
    session = relationship("InventorizationSession", back_populates="sync_logs")
    @property
    def status_ru(self) -> Optional[str]:
        if not self.status:
            return None
        return SyncActionLogStatus.get_ru_label(self.status)

    @property
    def created_by_full_name(self) -> Optional[str]:
        if self.employee:
            parts = [p for p in [self.employee.last_name, self.employee.first_name, self.employee.middle_name] if p]
            return " ".join(parts) if parts else None
        return None