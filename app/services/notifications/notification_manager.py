import asyncio
import logging
from typing import Dict, Set
from fastapi import WebSocket

logger = logging.getLogger(__name__)

class NotificationManager:
    def __init__(self):
        # Храним множества WebSocket соединений для каждого сотрудника
        self.active_connections: Dict[str, Set[WebSocket]] = {}

    async def connect(self, employee_id: str, websocket: WebSocket):
        await websocket.accept()
        if employee_id not in self.active_connections:
            self.active_connections[employee_id] = set()
        self.active_connections[employee_id].add(websocket)
        logger.info(f"WebSocket подключен: employee_id={employee_id}")

    def disconnect(self, employee_id: str, websocket: WebSocket):
        if employee_id in self.active_connections:
            self.active_connections[employee_id].discard(websocket)
            if not self.active_connections[employee_id]:
                del self.active_connections[employee_id]
            logger.info(f"WebSocket отключен: employee_id={employee_id}")

    async def broadcast(self, payload: dict):
        targets = set()
        if payload.get("employee_id"):
            targets.add(payload["employee_id"])
        if payload.get("initiator_id"):
            targets.add(payload["initiator_id"])

        for target_id in targets:
            if target_id in self.active_connections:
                disconnected_clients = []
                for websocket in self.active_connections[target_id].copy():
                    try:
                        await websocket.send_json(payload)
                    except Exception as e:
                        logger.error(f"Ошибка отправки WS пользователю {target_id}: {e}")
                        disconnected_clients.append(websocket)

                for ws in disconnected_clients:
                    self.disconnect(target_id, ws)

notification_manager = NotificationManager()