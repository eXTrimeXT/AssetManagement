import io
import logging
from datetime import datetime
from typing import List, Optional, Dict, Tuple

import pandas as pd
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.connection import async_session
from app.models.assets.Asset import Asset
from app.models.inventorization.Inventorization import (
    InventorizationSession,
    InventorizationItem,
    InventorizationStatus,
)
from app.services.assets.asset_list_service import fetch_sap_materials

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

logger = logging.getLogger(__name__)

# ---------- Константы шаблона ----------
COL_MATERIAL = "Номер основного средства"
COL_SERIAL = "Серийный номер"
COL_INVENTORY = "Инвентарный номер"
COL_NAME = "Название ОС"
COL_MVZ_CODE = "Код ответственного МВЗ"
COL_MVZ_NAME = "Название ответственного МВЗ"

REQUIRED_COLS = [COL_MATERIAL, COL_SERIAL, COL_INVENTORY, COL_NAME, COL_MVZ_CODE, COL_MVZ_NAME]

SAP_BATCH_SIZE = 50


# ---------- Утилиты ----------
def _norm(val) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    return s or None


def _normalize_material_id(val) -> Optional[str]:
    """
    Нормализует material_id:
    - обрезает пробелы;
    - если длина ровно 11 и все символы цифры → добавляет ведущий '0'.
      Пример: '10000001861' → '010000001861'
    - иначе возвращает как есть.
    """
    s = _norm(val)
    if not s:
        return None
    if len(s) == 11 and s.isdigit():
        return "0" + s
    return s

def _determine_status(start_date: Optional[datetime], end_date: Optional[datetime]) -> str:
    now = datetime.now()
    if end_date and end_date <= now:
        return InventorizationStatus.COMPLETED
    if start_date and start_date <= now:
        return InventorizationStatus.IN_PROGRESS
    return InventorizationStatus.PENDING


def _read_sheets(file_bytes: bytes) -> Dict[str, pd.DataFrame]:
    """Читает все листы Excel. Возвращает {sheet_name: DataFrame}."""
    xls = pd.ExcelFile(io.BytesIO(file_bytes))
    result: Dict[str, pd.DataFrame] = {}
    for sheet in xls.sheet_names:
        df = xls.parse(sheet, dtype=str)
        # Нормализуем заголовки (убираем пробелы)
        df.columns = [str(c).strip() for c in df.columns]
        result[sheet] = df
    return result


def _extract_rows(df: pd.DataFrame) -> List[dict]:
    """Извлекает строки шаблона. Пропускает пустые и строки без ключей."""
    missing = [c for c in REQUIRED_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"В листе отсутствуют колонки: {missing}")

    rows: List[dict] = []
    for _, r in df.iterrows():
        row = {
            "material_id": _normalize_material_id(r.get(COL_MATERIAL)),
            "serial_number": _norm(r.get(COL_SERIAL)),
            "inventory_number": _norm(r.get(COL_INVENTORY)),
            "asset_name": _norm(r.get(COL_NAME)),
            "mvz_code": _norm(r.get(COL_MVZ_CODE)),
            "mvz_name": _norm(r.get(COL_MVZ_NAME)),
        }
        # Строка считается валидной, если есть хотя бы один идентификатор
        if row["material_id"] or row["serial_number"] or row["inventory_number"]:
            rows.append(row)
    return rows


# ---------- Поиск в SAP ----------
async def _sap_search_batch(
        *,
        material_ids: Optional[List[str]] = None,
        serial_numbers: Optional[List[str]] = None,
        inventory_numbers: Optional[List[str]] = None,
        subject_to_inventory: bool = False,
) -> List[dict]:
    """
    Один батч-запрос в SAP по одному из ключей (material_id / serial / inventory).
    Возвращает список SAP-элементов.
    """
    subject_mode = "NOT_NULLS" if subject_to_inventory else "ALL"
    param = ";".join([x for x in (material_ids or serial_numbers or inventory_numbers or []) if x])
    if not param:
        return []

    kwargs = dict(
        offset=0,
        page_size=1000,
        search_mode="ALL",
        base_material_name_like=None,
        employee_id=None,
        cost_center_code_from=None,
        cost_center_code_from_search_mode="ALL",
        cost_center_shortname_from=None,
        cost_center_code=None,
        cost_center_shortname=None,
        material_class=None,
        subject_to_inventory=subject_mode,
        is_write_off_date="NULLS",
        material_id=param if material_ids else None,
        serial_number=param if serial_numbers else None,
        inventory_number=param if inventory_numbers else None,
    )

    try:
        resp = await fetch_sap_materials(**kwargs)
        if resp.get("success") and "response" in resp:
            return resp["response"].get("data") or []
    except Exception as e:
        logger.warning(f"[SAP SEARCH] Ошибка батча: {e}", exc_info=True)
    return []


async def _sap_find_by_keys(keys: List[str], key_type: str, subject_to_inventory: bool) -> Dict[str, dict]:
    """
    Ищет в SAP по списку ключей одного типа (material_id / serial_number / inventory_number).
    Батчами по SAP_BATCH_SIZE, fallback поштучно.
    Возвращает {ключ: sap_item}.
    """
    found: Dict[str, dict] = {}
    if not keys:
        return found

    for i in range(0, len(keys), SAP_BATCH_SIZE):
        batch = keys[i:i + SAP_BATCH_SIZE]
        items = await _sap_search_batch(
            material_ids=batch if key_type == "material_id" else None,
            serial_numbers=batch if key_type == "serial_number" else None,
            inventory_numbers=batch if key_type == "inventory_number" else None,
            subject_to_inventory=subject_to_inventory,
        )

        # Сопоставляем ответ с исходными ключами
        for it in items:
            mid = _norm(it.get("material_id"))
            sn = _norm(it.get("serial_number") or it.get("long_serial_number"))
            inv = _norm(it.get("inventory_number"))
            candidates = {mid, sn, inv}
            for k in batch:
                if k in candidates and k not in found:
                    found[k] = it

        # Fallback поштучно, если батч ничего не дал
        if not items:
            for k in batch:
                single = await _sap_search_batch(
                    material_ids=[k] if key_type == "material_id" else None,
                    serial_numbers=[k] if key_type == "serial_number" else None,
                    inventory_numbers=[k] if key_type == "inventory_number" else None,
                    subject_to_inventory=subject_to_inventory,
                )
                if single:
                    found[k] = single[0]

    return found


# ---------- Поиск в локальной БД ----------
async def _db_find_by_keys(db: AsyncSession, keys: List[str], key_type: str) -> Dict[str, Asset]:
    """Ищет в локальной БД по списку ключей одного типа."""
    if not keys:
        return {}
    if key_type == "material_id":
        keys = [_normalize_material_id(k) for k in keys if _normalize_material_id(k)]
        if not keys:
            return {}

    column = {
        "material_id": Asset.material_id,
        "serial_number": Asset.serial_number,
        "inventory_id": Asset.inventory_id,
    }[key_type]
    res = await db.execute(select(Asset).where(column.in_(keys)))
    assets = res.scalars().all()
    found: Dict[str, Asset] = {}
    for a in assets:
        val = _norm(getattr(a, key_type))
        if val:
            found[val] = a
    return found


# ---------- Основная логика по листу ----------
async def _process_sheet(
        db: AsyncSession,
        sheet_name: str,
        rows: List[dict],
        start_date: Optional[datetime],
        end_date: Optional[datetime],
        subject_to_inventory: bool,
        creator_employee_id: str,
) -> Tuple[Optional[InventorizationSession], Dict[str, int]]:
    """
    Создаёт одну сессию по листу. Возвращает (session | None, статистика).
    """
    stats = {"found_sap": 0, "found_db": 0, "not_found": 0, "created_items": 0}

    # 1. Собираем ключи
    material_ids = sorted({r["material_id"] for r in rows if r["material_id"]})
    serial_numbers = sorted({r["serial_number"] for r in rows if r["serial_number"]})
    inventory_numbers = sorted({r["inventory_number"] for r in rows if r["inventory_number"]})

    # 2. SAP: material_id → serial → inventory (в порядке приоритета)
    sap_by_material = await _sap_find_by_keys(material_ids, "material_id", subject_to_inventory)
    sap_by_serial = await _sap_find_by_keys(serial_numbers, "serial_number", subject_to_inventory)
    sap_by_inventory = await _sap_find_by_keys(inventory_numbers, "inventory_number", subject_to_inventory)

    # 3. Локальная БД: только для тех, кто не нашёлся в SAP
    unmatched_material = [k for k in material_ids if k not in sap_by_material]
    unmatched_serial = [k for k in serial_numbers if k not in sap_by_serial]
    unmatched_inventory = [k for k in inventory_numbers if k not in sap_by_inventory]

    db_by_material = await _db_find_by_keys(db, unmatched_material, "material_id")
    db_by_serial = await _db_find_by_keys(db, unmatched_serial, "serial_number")
    db_by_inventory = await _db_find_by_keys(db, unmatched_inventory, "inventory_id")

    # 4. Создаём сессию
    status = _determine_status(start_date, end_date)
    session = InventorizationSession(
        asset_type_id=None,
        asset_type_name=sheet_name[:500],
        asset_type_en_name=f"excel_sheet_{sheet_name.lower()}"[:100],
        asset_type_display_name=sheet_name[:500],
        subject_to_inventory=subject_to_inventory,
        status=status,
        created_by=creator_employee_id,
        start_date=start_date,
        end_date=end_date,
    )
    db.add(session)
    await db.flush()

    # 5. Items
    seen_keys: set = set()
    items_to_add: List[InventorizationItem] = []

    for r in rows:
        sap_item = (
                sap_by_material.get(r["material_id"])
                or sap_by_serial.get(r["serial_number"])
                or sap_by_inventory.get(r["inventory_number"])
        )

        if sap_item:
            stats["found_sap"] += 1
            mat_id = _norm(sap_item.get("material_id"))
            inv = _norm(sap_item.get("inventory_number"))
            serial = _norm(sap_item.get("long_serial_number") or sap_item.get("serial_number"))
            name = sap_item.get("base_material_name") or r["asset_name"]
            qty = int(sap_item.get("quantity") or 1)
            asset_id = None
        else:
            db_asset = (
                    db_by_material.get(r["material_id"])
                    or db_by_serial.get(r["serial_number"])
                    or db_by_inventory.get(r["inventory_number"])
            )
            if db_asset:
                stats["found_db"] += 1
                mat_id = _norm(db_asset.material_id)
                inv = _norm(db_asset.inventory_id)
                serial = _norm(db_asset.serial_number)
                name = db_asset.name or r["asset_name"]
                qty = db_asset.quantity or 1
                asset_id = db_asset.asset_id
            else:
                # Не найден нигде — всё равно кладём в сессию, чтобы было видно расхождение
                stats["not_found"] += 1
                mat_id = r["material_id"]
                inv = r["inventory_number"]
                serial = r["serial_number"]
                name = r["asset_name"]
                qty = 1
                asset_id = None
                logger.warning(f"Не найдено: {mat_id=} {inv=} {serial=} {name=}")

        key = (mat_id, serial, inv)
        if key in seen_keys:
            continue
        seen_keys.add(key)

        items_to_add.append(
            InventorizationItem(
                session_id=session.session_id,
                asset_id=asset_id,
                material_id=mat_id,
                asset_name=name,
                is_checked=False,
                serial_number=serial or None,
                inventory_id=inv or None,
                quantity=qty,
                quantity_fact=None,
            )
        )

    db.add_all(items_to_add)
    stats["created_items"] = len(items_to_add)

    await db.commit()
    await db.refresh(session)
    return session, stats


# ---------- Фоновая задача ----------
async def process_excel_multi_sheet_import_job(
        task_id: str,
        file_bytes: bytes,
        start_date: Optional[datetime],
        end_date: Optional[datetime],
        subject_to_inventory: bool,
        creator_employee_id: str,
        session_id: Optional[int] = None,
):
    """
    Фоновая задача:
    - если session_id is None → создаёт по сессии на каждый лист (как раньше);
    - если session_id задан → добавляет элементы из ВСЕХ листов в эту сессию.
    """
    from app.database.inventorization.crud_inventory_creation_task import (
        update_task_status, increment_task_progress,
    )

    logger.info(f"[MULTI-SHEET IMPORT] Старт task_id={task_id}, session_id={session_id}")
    try:
        async with async_session() as db:
            await update_task_status(db=db, task_id=task_id, status=InventorizationStatus.IN_PROGRESS)

        sheets = _read_sheets(file_bytes)

        # ===== РЕЖИМ APPEND В СУЩЕСТВУЮЩУЮ СЕССИЮ =====
        if session_id is not None:
            async with async_session() as db:
                session_res = await db.execute(
                    select(InventorizationSession).where(
                        InventorizationSession.session_id == session_id
                    )
                )
                session = session_res.scalar_one_or_none()
                if not session:
                    raise ValueError(f"Сессия #{session_id} не найдена")
                if session.status == InventorizationStatus.COMPLETED:
                    raise ValueError(f"Сессия #{session_id} уже завершена — добавлять элементы нельзя")

                total_stats = {"found_sap": 0, "found_db": 0, "not_found": 0,
                               "added": 0, "skipped_duplicates": 0}
                processed_sheets: List[str] = []

                for sheet_name, df in sheets.items():
                    try:
                        rows = _extract_rows(df)
                    except ValueError as e:
                        logger.warning(f"[EXCEL APPEND] Лист '{sheet_name}' пропущен: {e}")
                        continue
                    if not rows:
                        logger.warning(f"[EXCEL APPEND] Лист '{sheet_name}' пуст — пропуск")
                        continue

                    processed_sheets.append(sheet_name)
                    s = await _append_rows_to_existing_session(
                        db=db,
                        session=session,
                        rows=rows,
                        subject_to_inventory=subject_to_inventory,
                    )
                    for k in total_stats:
                        total_stats[k] += s.get(k, 0)
                    logger.info(
                        f"[EXCEL APPEND] Лист '{sheet_name}': "
                        f"added={s['added']}, dup={s['skipped_duplicates']}, "
                        f"SAP={s['found_sap']}, DB={s['found_db']}, not_found={s['not_found']}"
                    )
                    await db.commit()

                await update_task_status(
                    db=db,
                    task_id=task_id,
                    status=InventorizationStatus.COMPLETED,
                    created_session_ids=[session_id],
                    created_sessions_count=1,
                )
                logger.info(
                    f"[EXCEL APPEND] Готово. session_id={session_id}, "
                    f"stats={total_stats}, sheets={processed_sheets}"
                )
                return

        # ===== РЕЖИМ СОЗДАНИЯ НОВЫХ СЕССИЙ (как раньше) =====
        created_sessions = []
        async with async_session() as db:
            for sheet_name, df in sheets.items():
                try:
                    rows = _extract_rows(df)
                except ValueError as e:
                    logger.warning(f"[MULTI-SHEET IMPORT] Лист '{sheet_name}' пропущен: {e}")
                    continue
                if not rows:
                    logger.warning(f"[MULTI-SHEET IMPORT] Лист '{sheet_name}' пуст — пропуск")
                    continue

                session, stats = await _process_sheet(
                    db=db,
                    sheet_name=sheet_name,
                    rows=rows,
                    start_date=start_date,
                    end_date=end_date,
                    subject_to_inventory=subject_to_inventory,
                    creator_employee_id=creator_employee_id,
                )
                if session:
                    created_sessions.append(session.session_id)
                    logger.info(
                        f"[MULTI-SHEET IMPORT] Лист '{sheet_name}' → сессия #{session.session_id}: "
                        f"SAP={stats['found_sap']}, DB={stats['found_db']}, "
                        f"не найдено={stats['not_found']}, items={stats['created_items']}"
                    )
                    await increment_task_progress(db=db, task_id=task_id, session_id=session.session_id)

            await update_task_status(
                db=db,
                task_id=task_id,
                status=InventorizationStatus.COMPLETED,
                created_session_ids=created_sessions,
                created_sessions_count=len(created_sessions),
            )

        logger.info(f"[MULTI-SHEET IMPORT] Готово. Создано сессий: {len(created_sessions)}")

    except Exception as e:
        logger.error(f"[MULTI-SHEET IMPORT] Ошибка: {e}", exc_info=True)
        async with async_session() as db:
            await update_task_status(
                db=db, task_id=task_id, status=InventorizationStatus.ERROR, error_message=str(e)
            )

def build_import_template() -> bytes:
    """
    Собирает Excel-шаблон для импорта сессий инвентаризации.
    Возвращает bytes готового .xlsx.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Шаблон"

    headers = [
        COL_MATERIAL,   # Номер основного средства
        COL_SERIAL,     # Серийный номер
        COL_INVENTORY,  # Инвентарный номер
        COL_NAME,       # Название ОС
        COL_MVZ_CODE,   # Код ответственного МВЗ
        COL_MVZ_NAME,   # Название ответственного МВЗ
    ]

    # --- Шапка ---
    header_fill = PatternFill(start_color="D3D3D3", end_color="D3D3D3", fill_type="solid")
    header_font = Font(bold=True)
    for col_idx, header in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # --- Пример заполнения (одна строка) ---
    example = [
        "",
        "",
        "",
        "",
        "",
        "",
    ]
    for col_idx, val in enumerate(example, start=1):
        ws.cell(row=2, column=col_idx, value=val)

    # --- Автофильтр по всем столбцам ---
    last_col = get_column_letter(len(headers))
    ws.auto_filter.ref = f"A1:{last_col}1"

    # --- Закрепить шапку ---
    ws.freeze_panes = "A2"

    # --- Ширина колонок ---
    widths = [25, 25, 25, 45, 25, 35]
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width

    # --- Подсказки в шапке (комментарии) ---
    from openpyxl.comments import Comment
    hints = {
        1: "Номер основного средства (material_id). Приоритетный ключ поиска в SAP.",
        2: "Серийный номер. Используется, если material_id не найден.",
        3: "Инвентарный номер. Используется, если material_id и серийный не найдены.",
        4: "Название ОС (для отображения, если не найдено в SAP/БД).",
        5: "Код ответственного МВЗ (cost_center_code_from).",
        6: "Название ответственного МВЗ (для информации).",
    }
    for col_idx, text in hints.items():
        ws.cell(row=1, column=col_idx).comment = Comment(text, "system")

    # --- Сохраняем в буфер ---
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output.getvalue()


async def _append_rows_to_existing_session(
        db: AsyncSession,
        session: InventorizationSession,
        rows: List[dict],
        subject_to_inventory: bool,
) -> Dict[str, int]:
    """
    Добавляет строки (из одного или нескольких листов) в УЖЕ существующую сессию.
    Возвращает статистику: added / skipped_duplicates / found_sap / found_db / not_found.
    """
    stats = {"found_sap": 0, "found_db": 0, "not_found": 0,
             "added": 0, "skipped_duplicates": 0}

    # 1. Уже существующие ключи в сессии
    existing_res = await db.execute(
        select(
            InventorizationItem.material_id,
            InventorizationItem.serial_number,
            InventorizationItem.inventory_id,
        ).where(InventorizationItem.session_id == session.session_id)
    )
    existing_mids, existing_serials, existing_invs = set(), set(), set()
    for mid, sn, inv in existing_res.all():
        if mid:
            existing_mids.add(_norm(mid))
        if sn:
            existing_serials.add(_norm(sn))
        if inv:
            existing_invs.add(_norm(inv))

    # 2. Ключи из строк
    material_ids = sorted({r["material_id"] for r in rows if r["material_id"]})
    serial_numbers = sorted({r["serial_number"] for r in rows if r["serial_number"]})
    inventory_numbers = sorted({r["inventory_number"] for r in rows if r["inventory_number"]})

    # 3. SAP (material → serial → inventory) и локальная БД для ненайденных
    sap_by_material = await _sap_find_by_keys(material_ids, "material_id", subject_to_inventory)
    sap_by_serial = await _sap_find_by_keys(serial_numbers, "serial_number", subject_to_inventory)
    sap_by_inventory = await _sap_find_by_keys(inventory_numbers, "inventory_number", subject_to_inventory)

    unmatched_material = [k for k in material_ids if k not in sap_by_material]
    unmatched_serial = [k for k in serial_numbers if k not in sap_by_serial]
    unmatched_inventory = [k for k in inventory_numbers if k not in sap_by_inventory]

    db_by_material = await _db_find_by_keys(db, unmatched_material, "material_id")
    db_by_serial = await _db_find_by_keys(db, unmatched_serial, "serial_number")
    db_by_inventory = await _db_find_by_keys(db, unmatched_inventory, "inventory_id")

    # 4. Строки → items
    seen_new_keys: set = set()
    items_to_add: List[InventorizationItem] = []

    for r in rows:
        sap_item = (
                sap_by_material.get(r["material_id"])
                or sap_by_serial.get(r["serial_number"])
                or sap_by_inventory.get(r["inventory_number"])
        )

        if sap_item:
            mat_id = _norm(sap_item.get("material_id"))
            inv = _norm(sap_item.get("inventory_number"))
            serial = _norm(sap_item.get("long_serial_number") or sap_item.get("serial_number"))
            name = sap_item.get("base_material_name") or r["asset_name"]
            qty = int(sap_item.get("quantity") or 1)
            asset_id = None
            source = "sap"
        else:
            db_asset = (
                    db_by_material.get(r["material_id"])
                    or db_by_serial.get(r["serial_number"])
                    or db_by_inventory.get(r["inventory_number"])
            )
            if db_asset:
                mat_id = _norm(db_asset.material_id)
                inv = _norm(db_asset.inventory_id)
                serial = _norm(db_asset.serial_number)
                name = db_asset.name or r["asset_name"]
                qty = db_asset.quantity or 1
                asset_id = db_asset.asset_id
                source = "db"
            else:
                mat_id = r["material_id"]
                inv = r["inventory_number"]
                serial = r["serial_number"]
                name = r["asset_name"]
                qty = 1
                asset_id = None
                source = "not_found"

        # Дубликаты: уже в сессии или уже добавлены в этом батче
        if (mat_id and mat_id in existing_mids) or \
                (serial and serial in existing_serials) or \
                (inv and inv in existing_invs) or \
                ((mat_id, serial, inv) in seen_new_keys):
            stats["skipped_duplicates"] += 1
            continue

        seen_new_keys.add((mat_id, serial, inv))
        # Обновляем "existing", чтобы не добавлять дважды
        if mat_id:
            existing_mids.add(mat_id)
        if serial:
            existing_serials.add(serial)
        if inv:
            existing_invs.add(inv)

        if source == "sap":
            stats["found_sap"] += 1
        elif source == "db":
            stats["found_db"] += 1
        else:
            stats["not_found"] += 1
            logger.warning(f"[EXCEL APPEND] Не найдено: {mat_id=} {inv=} {serial=} {name=}")

        items_to_add.append(
            InventorizationItem(
                session_id=session.session_id,
                asset_id=asset_id,
                material_id=mat_id,
                asset_name=name,
                is_checked=False,
                serial_number=serial or None,
                inventory_id=inv or None,
                quantity=qty,
                quantity_fact=None,
            )
        )

    if items_to_add:
        db.add_all(items_to_add)
        stats["added"] = len(items_to_add)

    return stats