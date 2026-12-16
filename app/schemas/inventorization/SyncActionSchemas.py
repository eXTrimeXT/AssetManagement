from pydantic import BaseModel, ConfigDict
from typing import Optional, List
from datetime import datetime

class SyncActionItem(BaseModel):
    """Одно действие синхронизации"""
    client_action_id: str  # UUID, генерируется на клиенте для идемпотентности
    material_id: str
    asset_id: Optional[int] = None
    quantity_fact: int
    timestamp: datetime  # Время сканирования на клиенте

class SyncBatchRequest(BaseModel):
    """Тело запроса batch-синхронизации"""
    employee_id: str
    actions: List[SyncActionItem]

class SyncActionFailed(BaseModel):
    """Неудачное действие"""
    client_action_id: str
    reason: str

class SyncBatchResponse(BaseModel):
    """Ответ сервера после обработки батча"""
    status: str  # "success", "partial_success", "error"
    session_status: str  # "in_progress", "completed" - важно для клиента
    processed: List[str]  # Список успешно обработанных client_action_id
    failed: List[SyncActionFailed]  # Список неудачных действий
    already_synced: List[str]  # Действия, которые уже были обработаны ранее (идемпотентность)
    updated_session_state: Optional[dict] = None  # Агрегированное состояние сессии