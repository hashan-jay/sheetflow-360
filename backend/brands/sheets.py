"""Append completed deposits and withdrawals to the Google Sheet entered in the UI.

Same credential style as finance-automation: a service-account JSON file and gspread.
The spreadsheet must be shared with the service account as Editor.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path

from django.conf import settings
from django.db import close_old_connections
from django.db import transaction as db_transaction
from django.utils import timezone

from brands.models import GoogleSheetSetting, SheetExport, Transaction, sydney_today

log = logging.getLogger("django")

_SHEET_URL_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9-_]+)")
_GID_RE = re.compile(r"[?#&]gid=(\d+)")
_lock = threading.Lock()
_book_lock = threading.Lock()
_wake = threading.Event()
_gspread_clients: dict[str, object] = {}
_open_books: dict[str, tuple[object, float]] = {}
_quota_pause_until = 0.0
_gap_check_at = 0.0
_gateway_patch = threading.Event()
_writer_started = False
_writer_guard = threading.Lock()
_warn_at: dict[str, float] = {}

SECRETS = Path(settings.BASE_DIR).parent / "secrets"
CREDENTIALS = SECRETS / "google-sheets.json"


def _default_credentials(group: str) -> Path:
    code = (group or "KABOOM77").strip() or "KABOOM77"
    if code.casefold() == "kaboom77":
        return CREDENTIALS
    slug = "".join(ch.lower() if ch.isalnum() else "-" for ch in code).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return SECRETS / f"{slug or 'group'}.json"


def secrets_json(name: str) -> Path | None:
    """A JSON file name that stays inside the secrets folder. Paths are rejected."""
    text = str(name or "").strip()
    if not text or Path(text).name != text or ".." in text:
        return None
    if not text.lower().endswith(".json"):
        return None
    path = (SECRETS / text).resolve()
    try:
        path.relative_to(SECRETS.resolve())
    except ValueError:
        return None
    if path.parent != SECRETS.resolve():
        return None
    return path


def credentials_path(group: str = "KABOOM77") -> Path:
    """Use the saved secrets file when it is present. Otherwise keep the existing key."""
    code = (group or "KABOOM77").strip() or "KABOOM77"
    default = _default_credentials(code)
    saved = ""
    try:
        from brands.models import GroupSetting

        saved = GroupSetting.objects.filter(code=code).values_list("credentials_file", flat=True).first() or ""
    except Exception:
        return default
    chosen = secrets_json(saved)
    if chosen is not None and chosen.is_file():
        return chosen
    return default


def credentials_file_status(name: str) -> str:
    path = secrets_json(name)
    if path is None or not path.is_file():
        return "missing"
    return "found"


def credentials_ready(group: str = "KABOOM77") -> bool:
    """True when this group has a service-account JSON that can open Google Sheets."""
    return credentials_path(group).is_file()


def _warn_throttled(key: str, message: str, every: float = 120.0) -> None:
    """Log repeated Google Sheet noise at most once per interval."""
    if not message:
        return
    now = time.monotonic()
    if now - _warn_at.get(key, 0.0) < every:
        return
    _warn_at[key] = now
    log.warning("%s", message)


DEFAULT_SHEET_URL = (
    "https://docs.google.com/spreadsheets/d/1AsiDeo0e08NEehnnsJZGd29dVXLIMlQ-KaUF_-mW-zY/edit?gid=2040112683"
)
DEFAULT_DEPOSIT_START = 105
DEFAULT_WITHDRAW_START = 1000
MIN_SHEET_START_ROW = 2
MAX_SHEET_START_ROW = 1_000_000


def normalize_google_sheet_id(raw: object) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    match = _SHEET_URL_RE.search(text)
    if match:
        return match.group(1)
    if re.fullmatch(r"[a-zA-Z0-9-_]{20,}", text):
        return text
    return ""


def worksheet_gid(raw: object) -> int | None:
    match = _GID_RE.search(str(raw or ""))
    return int(match.group(1)) if match else None


def google_sheet_url(sheet_id: object) -> str:
    key = normalize_google_sheet_id(sheet_id)
    return f"https://docs.google.com/spreadsheets/d/{key}" if key else ""


SHEET_SLOTS = (1, 2, 3)


def sheet_label(slot: int) -> str:
    return f"Google Sheet {slot}"


def _slot_number(raw) -> int:
    try:
        slot = int(raw)
    except (TypeError, ValueError):
        slot = 0
    if slot not in SHEET_SLOTS:
        raise ValueError("Choose Google Sheet 1, Google Sheet 2, or Google Sheet 3.")
    return slot


def ensure_sheet_slots(group: str = "KABOOM77") -> None:
    for slot in SHEET_SLOTS:
        sheet_setting(slot, group)


def sheet_setting(slot: int = 1, group: str = "KABOOM77") -> GoogleSheetSetting:
    slot = _slot_number(slot)
    group = (group or "KABOOM77").strip() or "KABOOM77"
    defaults = {"sheet_url": DEFAULT_SHEET_URL if slot == 1 and group == "KABOOM77" else "", "blocked": False}
    row, _created = GoogleSheetSetting.objects.get_or_create(slot=slot, group=group, defaults=defaults)
    return row


def active_sheet_settings() -> list[GoogleSheetSetting]:
    """Sheets that should receive live writes: a saved link, credentials, and not blocked."""
    ensure_sheet_slots()
    rows = []
    for row in GoogleSheetSetting.objects.filter(slot__in=SHEET_SLOTS).order_by("group", "slot"):
        group = row.group or "KABOOM77"
        if row.blocked or not row.auto_sync or not normalize_google_sheet_id(row.sheet_url):
            continue
        if not credentials_ready(group):
            continue
        rows.append(row)
    return rows


def save_sheet_url(raw: str, slot_raw=1, group: str = "KABOOM77") -> GoogleSheetSetting:
    slot = _slot_number(slot_raw)
    text = str(raw or "").strip()
    sheet_id = normalize_google_sheet_id(text)
    if text and not sheet_id:
        raise ValueError("Paste a Google Sheets link, or clear the field to stop writing.")
    row = sheet_setting(slot, group)
    if row.blocked:
        raise ValueError(f"Unblock {sheet_label(slot)} before changing its link.")
    gid = worksheet_gid(text)
    clean = google_sheet_url(sheet_id)
    if clean and gid is not None:
        clean = f"{clean}/edit?gid={gid}"
    row.sheet_url = clean
    row.sheet_name = _spreadsheet_title(sheet_id, group) if sheet_id else ""
    row.last_error = ""
    row.save(update_fields=["sheet_url", "sheet_name", "last_error", "updated_at"])
    return row


def set_sheet_blocked(slot_raw, blocked_raw, group: str = "KABOOM77") -> GoogleSheetSetting:
    slot = _slot_number(slot_raw)
    blocked = blocked_raw is True or str(blocked_raw).strip().lower() in {"1", "true", "yes", "on"}
    row = sheet_setting(slot, group)
    if blocked and not normalize_google_sheet_id(row.sheet_url):
        raise ValueError(f"Save a link for {sheet_label(slot)} before blocking it.")
    row.blocked = blocked
    row.last_error = ""
    row.save(update_fields=["blocked", "last_error", "updated_at"])
    if not blocked:
        request_export()
    return row


def clear_blocked_sheet(slot_raw, group: str = "KABOOM77") -> GoogleSheetSetting:
    """Remove the saved link and return that card to an open sheet with no link."""
    slot = _slot_number(slot_raw)
    row = sheet_setting(slot, group)
    if not row.blocked:
        raise ValueError(f"Block {sheet_label(slot)} before clearing its link.")
    row.sheet_url = ""
    row.sheet_name = ""
    row.blocked = False
    row.last_error = ""
    row.save(update_fields=["sheet_url", "sheet_name", "blocked", "last_error", "updated_at"])
    return row


def set_sheet_auto_sync(slot_raw, enabled_raw, group: str = "KABOOM77") -> GoogleSheetSetting:
    slot = _slot_number(slot_raw)
    enabled = enabled_raw is True or str(enabled_raw).strip().lower() in {"1", "true", "yes", "on"}
    row = sheet_setting(slot, group)
    if enabled and not normalize_google_sheet_id(row.sheet_url):
        raise ValueError(f"Save a link for {sheet_label(slot)} before turning Auto Sync on.")
    row.auto_sync = enabled
    row.last_error = ""
    row.save(update_fields=["auto_sync", "last_error", "updated_at"])
    if enabled and not row.blocked:
        request_export()
    return row


def _optional_row(raw, label: str) -> int:
    text = str(raw if raw is not None else "").strip()
    if not text:
        return 0
    try:
        number = int(text)
    except (TypeError, ValueError):
        raise ValueError(f"Enter a whole number for the {label} row.")
    if number < MIN_SHEET_START_ROW or number > MAX_SHEET_START_ROW:
        raise ValueError(f"Enter a {label} row between 2 and 1000000.")
    return number


def save_start_rows(deposit_raw, withdraw_raw, slot_raw=1, deposit_end_raw=None, withdraw_end_raw=None, group: str = "KABOOM77") -> GoogleSheetSetting:
    """Same bounds as finance-automation: deposits must start before withdrawals."""
    try:
        deposit = int(str(deposit_raw).strip())
        withdraw = int(str(withdraw_raw).strip())
    except (TypeError, ValueError):
        raise ValueError("Enter a whole number for the deposit and withdraw start rows.")
    if deposit < MIN_SHEET_START_ROW or deposit > MAX_SHEET_START_ROW:
        raise ValueError("Enter a deposit start row between 2 and 1000000.")
    if withdraw < MIN_SHEET_START_ROW or withdraw > MAX_SHEET_START_ROW:
        raise ValueError("Enter a withdraw start row between 2 and 1000000.")
    if deposit >= withdraw:
        raise ValueError(
            f"Deposits must start before withdrawals. Deposit row is {deposit} and withdraw row is {withdraw}."
        )
    deposit_end = _optional_row(deposit_end_raw, "deposit end")
    withdraw_end = _optional_row(withdraw_end_raw, "withdraw end")
    if deposit_end and (deposit_end < deposit or deposit_end >= withdraw):
        raise ValueError("The deposit end row must be from the deposit start through the row before withdrawals.")
    if withdraw_end and withdraw_end < withdraw:
        raise ValueError("The withdrawal end row must be the withdrawal start row or a row below it.")
    row = sheet_setting(_slot_number(slot_raw), group)
    row.deposit_start_row = deposit
    row.deposit_end_row = deposit_end
    row.withdraw_start_row = withdraw
    row.withdraw_end_row = withdraw_end
    row.last_error = ""
    row.save(update_fields=["deposit_start_row", "deposit_end_row", "withdraw_start_row", "withdraw_end_row", "last_error", "updated_at"])
    return row


def set_sheet_writes(slot_raw, deposits_raw=None, withdrawals_raw=None, group: str = "KABOOM77") -> GoogleSheetSetting:
    """Turn new deposit rows or new withdrawal rows off for one spreadsheet only."""
    slot = _slot_number(slot_raw)
    row = sheet_setting(slot, group)
    fields = ["last_error", "updated_at"]
    if deposits_raw is not None:
        row.deposits_enabled = deposits_raw is True or str(deposits_raw).strip().lower() in {"1", "true", "yes", "on"}
        fields.append("deposits_enabled")
    if withdrawals_raw is not None:
        row.withdrawals_enabled = withdrawals_raw is True or str(withdrawals_raw).strip().lower() in {"1", "true", "yes", "on"}
        fields.append("withdrawals_enabled")
    if len(fields) == 2:
        raise ValueError("Choose deposits or withdrawals.")
    row.last_error = ""
    row.save(update_fields=fields)
    return row


def _sheet_public(row: GoogleSheetSetting) -> dict:
    return {
        "slot": row.slot,
        "label": sheet_label(row.slot),
        "sheet_name": row.sheet_name,
        "sheet_url": row.sheet_url,
        "blocked": bool(row.blocked),
        "auto_sync": bool(row.auto_sync),
        "deposit_start_row": row.deposit_start_row or DEFAULT_DEPOSIT_START,
        "deposit_end_row": row.deposit_end_row or 0,
        "withdraw_start_row": row.withdraw_start_row or DEFAULT_WITHDRAW_START,
        "withdraw_end_row": row.withdraw_end_row or 0,
        "deposits_enabled": bool(row.deposits_enabled),
        "withdrawals_enabled": bool(row.withdrawals_enabled),
        "sheet_id": normalize_google_sheet_id(row.sheet_url),
        "last_error": row.last_error,
        "last_written_at": row.last_written_at.isoformat() if row.last_written_at else "",
    }


def _spreadsheet_title(sheet_id: str, group: str = "KABOOM77") -> str:
    if not sheet_id or not credentials_ready(group):
        return ""
    try:
        return str(_open_spreadsheet(sheet_id, group).title or "").strip()[:200]
    except Exception as exc:
        message = _sheet_error(exc)
        if message:
            _warn_throttled(f"title-{group}", f"Google Sheet title lookup failed: {message}", 120)
        return ""


def _fill_missing_sheet_names() -> None:
    for row in GoogleSheetSetting.objects.filter(slot__in=SHEET_SLOTS):
        group = row.group or "KABOOM77"
        if row.sheet_name or not normalize_google_sheet_id(row.sheet_url) or not credentials_ready(group):
            continue
        title = _spreadsheet_title(normalize_google_sheet_id(row.sheet_url), group)
        if not title:
            continue
        GoogleSheetSetting.objects.filter(pk=row.pk, sheet_name="").update(sheet_name=title)


def public_status(group: str = "KABOOM77") -> dict:
    group = (group or "KABOOM77").strip() or "KABOOM77"
    ensure_sheet_slots(group)
    GoogleSheetSetting.objects.filter(group=group, last_error__contains="Quota exceeded").update(last_error="")
    GoogleSheetSetting.objects.filter(group=group, last_error__contains="[429]").update(last_error="")
    _fill_missing_sheet_names()
    row = sheet_setting(1, group)
    sheets = [
        _sheet_public(item)
        for item in GoogleSheetSetting.objects.filter(group=group, slot__in=SHEET_SLOTS).order_by("slot")
    ]
    return {
        "sheet_url": row.sheet_url,
        "blocked": bool(row.blocked),
        "deposit_start_row": row.deposit_start_row or DEFAULT_DEPOSIT_START,
        "deposit_end_row": row.deposit_end_row or 0,
        "withdraw_start_row": row.withdraw_start_row or DEFAULT_WITHDRAW_START,
        "withdraw_end_row": row.withdraw_end_row or 0,
        "deposits_enabled": bool(row.deposits_enabled),
        "withdrawals_enabled": bool(row.withdrawals_enabled),
        "sheet_id": normalize_google_sheet_id(row.sheet_url),
        "last_error": row.last_error,
        "last_written_at": row.last_written_at.isoformat() if row.last_written_at else "",
        "written_count": SheetExport.objects.count(),
        "sheets": sheets,
    }


def sync_brands_for_day(day, slot_raw=1, group: str = "KABOOM77") -> dict:
    """Write every deposit and withdrawal for the day, then compare counts with the sheet."""
    slot = _slot_number(slot_raw)
    if not _lock.acquire(timeout=180):
        raise ValueError("A Google Sheet sync is already running.")
    try:
        return _sync_brands_for_day(day, slot, group)
    finally:
        _lock.release()


def _sync_brands_for_day(day, slot: int, group: str = "KABOOM77") -> dict:
    row = sheet_setting(slot, group)
    sheet_id = normalize_google_sheet_id(row.sheet_url)
    if not sheet_id:
        raise ValueError(f"Save a link for {sheet_label(slot)} first.")
    pending = list(
        Transaction.objects.filter(
            txn_date=day,
            status="COMPLETED",
            type__in=_enabled_types(row),
            brand__is_active=True,
            brand__group=group,
        )
        .select_related("brand")
        .order_by("created_at", "id")
    )
    spreadsheet = _open_spreadsheet(sheet_id, group)
    title = str(day.day)
    worksheet = next((item for item in _worksheets(spreadsheet) if str(item.title).strip() == title), None)
    restored = 0
    if worksheet is not None and not _sheet_is_locked(worksheet):
        # Sync must see the live tab. Stale ID cache would treat deleted rows as still written.
        _invalidate_tab_ids(worksheet)
        present_before = _cashbook_ids(worksheet)
        restored = _forget_missing_exports(slot, day, group, present_before, _enabled_types(row))
    removed = (
        _remove_uncompleted(
            worksheet,
            day,
            slot,
            _enabled_types(row),
            row.withdraw_start_row or DEFAULT_WITHDRAW_START,
            row.deposits_enabled,
            False,
            row.deposit_end_row or 0,
            row.withdraw_end_row or 0,
        )
        if worksheet is not None and not _sheet_is_locked(worksheet)
        else 0
    )
    # Rows whose ID is already on the sheet keep the Bank and other fields the user edited.
    if worksheet is not None:
        _invalidate_tab_ids(worksheet)
    written, errors = _write_cashbook(
        spreadsheet,
        pending,
        row.deposit_start_row or DEFAULT_DEPOSIT_START,
        row.withdraw_start_row or DEFAULT_WITHDRAW_START,
        slot,
        write_deposits=row.deposits_enabled,
        write_withdrawals=False,
        deposit_end=row.deposit_end_row or 0,
        withdraw_end=row.withdraw_end_row or 0,
        fresh_ids=True,
    )
    _note_on_sheet(row, written)
    if worksheet is not None:
        worksheet = next((item for item in _worksheets(spreadsheet) if str(item.title).strip() == title), None)
    present = _cashbook_ids(worksheet) if worksheet is not None else set()
    wanted = {item.external_id for item in pending}
    database_count = len(wanted)
    sheet_count = len(wanted & present)
    deposits = sum(1 for item in pending if item.type == "DEPOSIT")
    withdraws = database_count - deposits
    detail = (
        f"Completed only: {deposits} deposits and {withdraws} withdrawals in the database. "
        f"{sheet_label(slot)} has {sheet_count} of those ids, each id once."
    )
    if restored:
        detail += f" Re-queued {restored} deleted sheet row(s) for writing."
    if removed:
        detail += f" Removed {removed} rows that were not completed."
    if errors:
        detail = f"{detail} {' '.join(errors)}"
    held = []
    if not row.deposits_enabled:
        held.append("deposits")
    detail += " Withdrawals are written only after Send or Split in Processing to the sheet."
    if held:
        detail += f" No new {' or '.join(held)} were written because that writing is disabled."
    GoogleSheetSetting.objects.filter(pk=row.pk).update(
        last_error="" if sheet_count == database_count and not errors else detail[:500],
        last_written_at=timezone.now() if written else row.last_written_at,
    )
    return {
        "ok": sheet_count == database_count and not errors,
        "database_count": database_count,
        "sheet_count": sheet_count,
        "written": len(written),
        "detail": detail,
    }


def request_export() -> None:
    """Wake the sheet writer immediately. Safe to call after new completed rows are stored."""
    _wake.set()


def _release_absent_exports() -> int:
    """Drop write marks for today's rows that are no longer on the sheet.

    The writer then sends those IDs again. One check a minute, and only the day tab.
    """
    global _gap_check_at
    now = time.monotonic()
    if now - _gap_check_at < 60 or _quota_paused():
        return 0
    _gap_check_at = now
    if not _lock.acquire(blocking=False):
        _gap_check_at = 0
        return 0
    released = 0
    try:
        day = sydney_today()
        for row in active_sheet_settings():
            types = _enabled_types(row)
            if not types:
                continue
            try:
                spreadsheet = _open_spreadsheet(normalize_google_sheet_id(row.sheet_url), row.group or "KABOOM77")
                worksheet = next((item for item in _worksheets(spreadsheet) if str(item.title).strip() == str(day.day)), None)
                if worksheet is None or _sheet_is_locked(worksheet):
                    continue
                _ids, present = _tab_ids(worksheet, fresh=True)
            except Exception as exc:
                message = _sheet_error(exc)
                if message:
                    _warn_throttled(
                        f"gap-{row.pk}",
                        f"{sheet_label(row.slot)} gap check skipped: {message}",
                        120,
                    )
                continue
            released += _forget_missing_exports(
                row.slot,
                day,
                row.group or "KABOOM77",
                present,
                types,
            )
        if released:
            _wake.set()
    finally:
        _lock.release()
    return released


def request_gateway_bank_patch() -> None:
    """Write AtasPay and AmoPay into the Bank column of rows already on the sheet."""
    _gateway_patch.set()
    _wake.set()


def start_writer() -> None:
    """Keep writing completed rows for as long as this process is running."""
    global _writer_started
    with _writer_guard:
        if _writer_started:
            return
        _writer_started = True
    thread = threading.Thread(target=_writer_loop, name="sheet-writer", daemon=True)
    thread.start()
    request_gateway_bank_patch()


def _writer_loop() -> None:
    while True:
        _wake.wait(timeout=5 if _quota_paused() else 1)
        _wake.clear()
        try:
            close_old_connections()
            while True:
                if _quota_paused():
                    break
                count = export_pending(limit=200)
                if count < 0:
                    time.sleep(0.25)
                    continue
                if count == 0:
                    break
                time.sleep(0.2)
            if not _quota_paused():
                _release_absent_exports()
                _harvest_unclaim_rows()
            if _gateway_patch.is_set() and not _quota_paused():
                _gateway_patch.clear()
                patch_gateway_banks()
        except Exception as exc:
            message = _sheet_error(exc)
            if message:
                _warn_throttled("export-failed", f"Google Sheet export failed: {message}", 60)
        finally:
            close_old_connections()


def export_pending(limit: int = 200, slot=None, group: str | None = None) -> int:
    """Append rows that have not been written yet.

    Returns the number written, 0 when nothing is waiting, or -1 when another
    sheet write is already in progress. Pass slot to write only that sheet.
    """
    if time.monotonic() < _quota_pause_until:
        return 0
    if not _lock.acquire(blocking=False):
        return -1
    try:
        return _export_pending(limit, None if slot is None else _slot_number(slot), group)
    finally:
        _lock.release()


def _export_pending(limit: int, only_slot: int | None = None, group: str | None = None) -> int:
    sheets = active_sheet_settings()
    if only_slot is not None:
        sheets = [row for row in sheets if row.slot == only_slot]
    if group:
        sheets = [row for row in sheets if (row.group or "KABOOM77") == group]
    if not sheets:
        return 0
    written_total = 0
    for row in sheets:
        if _quota_paused():
            break
        deposit_start = row.deposit_start_row or DEFAULT_DEPOSIT_START
        withdraw_start = row.withdraw_start_row or DEFAULT_WITHDRAW_START
        pending = _pending_for_sheet(row.slot, limit, _enabled_types(row), row.group or "KABOOM77")
        try:
            spreadsheet = _open_spreadsheet(normalize_google_sheet_id(row.sheet_url), row.group or "KABOOM77")
        except Exception as exc:
            message = _sheet_error(exc)
            if message:
                _warn_throttled(
                    f"write-open-{row.pk}",
                    f"{sheet_label(row.slot)} write failed: {message}",
                    120,
                )
                GoogleSheetSetting.objects.filter(pk=row.pk).update(last_error=message[:500])
            continue
        # Gap check re-queues IDs deleted from the sheet; avoid an extra fresh read here.
        if not pending:
            continue
        try:
            written, errors = _write_cashbook(
                spreadsheet,
                pending,
                deposit_start,
                withdraw_start,
                row.slot,
                write_deposits=row.deposits_enabled,
                write_withdrawals=False,
                deposit_end=row.deposit_end_row or 0,
                withdraw_end=row.withdraw_end_row or 0,
                fresh_ids=False,
            )
        except Exception as exc:
            message = _sheet_error(exc)
            if message:
                _warn_throttled(
                    f"write-{row.pk}",
                    f"{sheet_label(row.slot)} write failed: {message}",
                    120,
                )
                GoogleSheetSetting.objects.filter(pk=row.pk).update(last_error=message[:500])
            continue
        _note_on_sheet(row, written)
        GoogleSheetSetting.objects.filter(pk=row.pk).update(
            last_error=_sheet_error(" ".join(errors))[:500],
            last_written_at=timezone.now() if written else row.last_written_at,
        )
        written_total += len(written)
    return written_total


def _enabled_types(row: GoogleSheetSetting) -> list[str]:
    """Automatic writing and Sync send deposits only. Withdrawals stay for Send or Split."""
    if row.deposits_enabled:
        return ["DEPOSIT"]
    return []


_missing_check_at: dict[int, float] = {}


def _deposits_missing_on_sheet(row: GoogleSheetSetting, spreadsheet) -> list[Transaction]:
    """Completed deposits marked sent, but whose ID is not on today's tab, need one real row."""
    if _quota_paused():
        return []
    now = time.monotonic()
    if now - _missing_check_at.get(row.pk, 0.0) < 120:
        return []
    _missing_check_at[row.pk] = now
    day = sydney_today()
    try:
        worksheet = next((item for item in _worksheets(spreadsheet) if str(item.title).strip() == str(day.day)), None)
        if worksheet is None or _sheet_is_locked(worksheet):
            return []
        _ids, present = _tab_ids(worksheet, fresh=True)
    except Exception as exc:
        message = _sheet_error(exc)
        if message:
            _warn_throttled(
                f"missing-{row.pk}",
                f"Could not compare deposits with the sheet: {message}",
                120,
            )
        return []
    marked = list(
        Transaction.objects.filter(
            txn_date=day,
            status="COMPLETED",
            type="DEPOSIT",
            brand__is_active=True,
            brand__group=row.group or "KABOOM77",
            sheet_exports__slot=row.slot,
        ).select_related("brand")
    )
    missing = [item for item in marked if item.external_id and item.external_id not in present]
    if not missing:
        return []
    SheetExport.objects.filter(slot=row.slot, transaction__in=missing).delete()
    return missing


def _pending_for_sheet(slot: int, limit: int, types: list[str] | None = None, group: str = "KABOOM77") -> list[Transaction]:
    """Today's missing rows go out before older days, so the live count can match the sheet."""
    allowed = types if types is not None else ["DEPOSIT", "WITHDRAW"]
    if not allowed:
        return []
    base = (
        Transaction.objects.filter(
            status="COMPLETED",
            type__in=allowed,
            brand__is_active=True,
            brand__group=group,
        )
        .exclude(sheet_exports__slot=slot)
        .select_related("brand")
    )
    today = sydney_today()
    current = list(base.filter(txn_date=today).order_by("created_at", "id")[:limit])
    if len(current) >= limit:
        return current
    older = list(
        base.exclude(txn_date=today).order_by("txn_date", "created_at", "id")[: limit - len(current)]
    )
    return current + older


def _locked_sheet_ids(spreadsheet) -> set[int]:
    """Tabs with the lock icon. The whole sheet is protected, so nothing on it is edited."""
    cached = getattr(spreadsheet, "_kaboom_locked", None)
    if isinstance(cached, set):
        return cached
    locked: set[int] = set()
    try:
        meta = spreadsheet.fetch_sheet_metadata({"fields": "sheets(properties.sheetId,protectedRanges.range)"})
    except Exception as exc:
        message = _sheet_error(exc)
        if message:
            _warn_throttled("sheet-locks", f"Could not read sheet locks: {message}", 120)
        spreadsheet._kaboom_locked = locked
        return locked
    for sheet in meta.get("sheets") or []:
        sheet_id = (sheet.get("properties") or {}).get("sheetId")
        for rule in sheet.get("protectedRanges") or []:
            area = rule.get("range") or {}
            whole_sheet = not any(
                key in area for key in ("startRowIndex", "endRowIndex", "startColumnIndex", "endColumnIndex")
            )
            if whole_sheet and sheet_id is not None:
                locked.add(int(sheet_id))
    spreadsheet._kaboom_locked = locked
    return locked


def _sheet_is_locked(worksheet) -> bool:
    return int(worksheet.id) in _locked_sheet_ids(worksheet.spreadsheet)


def _quota_paused() -> bool:
    return time.monotonic() < _quota_pause_until


def _pause_for_quota() -> None:
    global _quota_pause_until
    _quota_pause_until = time.monotonic() + 90


def _exc_first_line(exc: object, limit: int = 500) -> str:
    if isinstance(exc, str):
        text = exc
    else:
        lines = str(exc).splitlines()
        text = lines[0] if lines else type(exc).__name__
    return text[:limit]


def _is_protected_cell_error(message: str) -> bool:
    text = message.casefold()
    return "protected cell" in text or "protectedranges" in text


def _sheet_error(exc: object) -> str:
    """Hide Google's one-minute read limit. Writing continues when the minute passes."""
    message = _exc_first_line(exc)
    if "Quota exceeded" in message or "[429]" in message:
        _pause_for_quota()
        return ""
    if _is_protected_cell_error(message):
        return ""
    return message


def _worksheets(spreadsheet):
    """Reuse the tab list for half a minute so a write does not re-read it every pass."""
    now = time.monotonic()
    cached = getattr(spreadsheet, "_kaboom_tabs", None)
    if isinstance(cached, tuple) and now - cached[1] < 30:
        return cached[0]
    tabs = spreadsheet.worksheets()
    spreadsheet._kaboom_tabs = (tabs, now)
    return tabs


def _open_spreadsheet(sheet_id: str, group: str = "KABOOM77"):
    key_path = credentials_path(group)
    if not key_path.is_file():
        raise FileNotFoundError(f"Service account key is missing: {key_path}")
    import gspread

    now = time.monotonic()
    cache_key = f"{key_path}|{sheet_id}"
    with _book_lock:
        cached = _open_books.get(cache_key)
        if cached and now - cached[1] < 600:
            return cached[0]
        client = _gspread_clients.get(str(key_path))
        if client is None:
            client = gspread.service_account(filename=str(key_path))
            _gspread_clients[str(key_path)] = client
        book = client.open_by_key(sheet_id)
        _open_books[cache_key] = (book, now)
        return book


def _write_cashbook(
    spreadsheet,
    pending: list[Transaction],
    deposit_start: int = DEFAULT_DEPOSIT_START,
    withdraw_start: int = DEFAULT_WITHDRAW_START,
    slot: int = 1,
    write_deposits: bool = True,
    write_withdrawals: bool = True,
    deposit_end: int = 0,
    withdraw_end: int = 0,
    fresh_ids: bool = False,
) -> tuple[list[Transaction], list[str]]:
    """Finance cashbook: tab name is the transaction date's day number.

    Deposits fill empty rows from deposit_start and stop before withdraw_start.
    Withdrawals fill empty rows from withdraw_start downward. Column A and any
    row that already has an ID are not touched. A missing ID is written again
    as a full row. Other fields on a row whose ID is already present stay as
    the user left them.
    """
    deposit_start = int(deposit_start)
    withdraw_start = int(withdraw_start)
    deposit_limit = int(deposit_end or 0)
    deposit_end = withdraw_start - 1 if deposit_limit < deposit_start else min(deposit_limit, withdraw_start - 1)
    withdraw_limit = int(withdraw_end or 0)
    tabs = {str(worksheet.title).strip(): worksheet for worksheet in _worksheets(spreadsheet)}
    grouped: dict[str, list[Transaction]] = {}
    for item in pending:
        grouped.setdefault(_tab_name(item), []).append(item)
    written: list[Transaction] = []
    errors: list[str] = []
    for title, items in grouped.items():
        worksheet = tabs.get(title)
        if worksheet is None:
            errors.append(f"No tab named {title}.")
            continue
        if _sheet_is_locked(worksheet):
            continue
        try:
            ids, existing = _tab_ids(worksheet, fresh=fresh_ids)
            # A duplicate id can hide an empty row. Clear those before choosing slots.
            # The full-column bank repair waits until the new rows are already written.
            if _id_column_has_duplicates(ids):
                _clear_duplicate_ids(worksheet, ids, withdraw_start, write_deposits, write_withdrawals, deposit_end, withdraw_limit)
            deposit_choices = _bank_dropdown(worksheet, deposit_start)
            withdraw_choices = _bank_dropdown(worksheet, withdraw_start) or deposit_choices
            owner_choices = _owner_dropdown(worksheet)
            seen: set[str] = set()
            unique_items: list[Transaction] = []
            for item in items:
                if not item.external_id or item.external_id in seen:
                    continue
                seen.add(item.external_id)
                unique_items.append(item)
            # IDs already on the tab (any Status) are never written again.
            # Bank, name, amount, status, owner, and the other cells stay as edited.
            already = [item for item in unique_items if item.external_id in existing]
            fresh = [item for item in unique_items if item.external_id not in existing]
            deposits = [item for item in fresh if item.type != "WITHDRAW"] if write_deposits else []
            withdraws = [item for item in fresh if item.type == "WITHDRAW"] if write_withdrawals else []
            if deposits:
                settled, waiting = _settle_unclaim_deposits(spreadsheet, deposits)
                settled_ids = {item.external_id for item in settled}
                waiting_ids = {item.external_id for item in waiting}
                _remember(settled, slot)
                written.extend(settled)
                deposits = [
                    item for item in deposits
                    if item.external_id not in settled_ids and item.external_id not in waiting_ids
                ]
            placed = _write_block(worksheet, ids, deposits, deposit_start, deposit_end, deposit_choices, owner_choices)
            if write_withdrawals and withdraws:
                if withdraw_limit >= withdraw_start:
                    withdraw_last = withdraw_limit
                else:
                    needed_rows = withdraw_start + len(withdraws) + 5
                    if worksheet.row_count < needed_rows:
                        worksheet.add_rows(needed_rows - worksheet.row_count)
                    withdraw_last = max(worksheet.row_count, needed_rows)
                placed += _write_block(worksheet, ids, withdraws, withdraw_start, withdraw_last, withdraw_choices, owner_choices)
            _remember(placed, slot)
            for item in placed:
                existing.add(item.external_id)
            worksheet._kaboom_ids = (ids, time.monotonic(), existing)
            written.extend(placed)
            now = time.monotonic()
            if now - getattr(worksheet, "_kaboom_maint", 0.0) > 60:
                _clear_blank_category(worksheet, ids, withdraw_start, write_deposits, write_withdrawals, deposit_end, withdraw_limit)
                worksheet._kaboom_maint = now
            _copy_owner_validation(worksheet)
            # The ID is already on this tab, so Bank, owner, and the other cells are left alone.
            _remember(already, slot)
            written.extend(already)
            left = (len(deposits) + len(withdraws)) - len(placed)
            if left:
                errors.append(f"Tab {title} ran out of empty rows for {left} transaction(s).")
        except Exception as exc:
            message = _sheet_error(exc)
            if message:
                errors.append(f"Tab {title}: {message[:180]}")
                _warn_throttled(f"tab-{title}", f"Google Sheet tab {title} failed: {message}", 60)
            if _quota_paused():
                break
    return written, errors


def _row_is_held(
    index: int,
    withdraw_start: int,
    write_deposits: bool,
    write_withdrawals: bool,
    deposit_end: int = 0,
    withdraw_end: int = 0,
) -> bool:
    """Rows outside the saved deposit or withdrawal block are left as the user left them."""
    start = int(withdraw_start)
    if deposit_end and int(deposit_end) < index < start:
        return True
    if withdraw_end and index > int(withdraw_end):
        return True
    if index >= start:
        return not write_withdrawals
    return not write_deposits


def _remove_uncompleted(
    worksheet,
    day,
    slot: int,
    types: list[str] | None = None,
    withdraw_start: int = DEFAULT_WITHDRAW_START,
    write_deposits: bool = True,
    write_withdrawals: bool = True,
    deposit_end: int = 0,
    withdraw_end: int = 0,
) -> int:
    """Clear cashbook rows whose transaction is a deposit or withdrawal that is not completed."""
    allowed = types if types is not None else ["DEPOSIT", "WITHDRAW"]
    if not allowed:
        return 0
    unwanted = set(
        Transaction.objects.filter(txn_date=day, type__in=allowed)
        .exclude(status="COMPLETED")
        .values_list("external_id", flat=True)
    )
    if not unwanted:
        return 0
    ranges = []
    cleared: list[str] = []
    for index, value in enumerate(worksheet.col_values(7), start=1):
        txn_id = str(value).strip()
        if txn_id not in unwanted or _row_is_held(index, withdraw_start, write_deposits, write_withdrawals, deposit_end, withdraw_end):
            continue
        ranges.append({"range": f"B{index}:J{index}", "values": [["", "", "", "", "", "", "", "", ""]]})
        cleared.append(txn_id)
    for offset in range(0, len(ranges), 200):
        chunk = ranges[offset : offset + 200]
        if chunk:
            worksheet.batch_update(chunk, value_input_option="USER_ENTERED")
    if cleared:
        SheetExport.objects.filter(
            slot=slot,
            transaction__external_id__in=cleared,
            transaction__txn_date=day,
        ).delete()
    return len(cleared)


def _write_payment_methods(
    spreadsheet,
    day,
    types: list[str] | None = None,
    withdraw_start: int = DEFAULT_WITHDRAW_START,
    deposit_end: int = 0,
    withdraw_end: int = 0,
) -> int:
    """Leave Bank alone once the transaction ID is already on the sheet."""
    return 0


def _invalidate_tab_ids(worksheet) -> None:
    """Drop cached STATUS/ID columns so the next read matches the live Google Sheet."""
    if hasattr(worksheet, "_kaboom_ids"):
        delattr(worksheet, "_kaboom_ids")


def _forget_missing_exports(
    slot: int,
    day,
    group: str,
    present: set[str],
    types: list[str] | None = None,
) -> int:
    """Clear write marks for IDs that are no longer on the sheet tab."""
    marks = SheetExport.objects.filter(
        slot=slot,
        transaction__txn_date=day,
        transaction__status="COMPLETED",
        transaction__brand__group=group,
    ).select_related("transaction")
    if types is not None:
        marks = marks.filter(transaction__type__in=types)
    stale = [
        mark.pk
        for mark in marks
        if mark.transaction.external_id not in present and not _is_claimed_deposit(mark.transaction)
    ]
    if not stale:
        return 0
    return SheetExport.objects.filter(pk__in=stale).delete()[0]


def _sheet_txn_id(txn_id: str, status: str = "") -> bool:
    """True when column G is a cashbook transaction id.

    Status may be edited on the sheet (for example Deposit More M). The id is still
    unique, so any digit id counts even when Status is no longer Deposit/Withdraw.
    """
    key = str(txn_id or "").strip()
    if not key:
        return False
    label = str(status or "").strip()
    if label in {"Deposit", "Withdraw"}:
        return True
    return key.isdigit()


def _id_column_has_duplicates(id_column: list[str]) -> bool:
    seen: set[str] = set()
    for value in id_column:
        txn_id = str(value).strip()
        if not txn_id or not txn_id.isdigit():
            continue
        if txn_id in seen:
            return True
        seen.add(txn_id)
    return False


def _tab_ids(worksheet, fresh: bool = False) -> tuple[list[str], set[str]]:
    """One read of columns F and G, reused for the next few writes on this tab."""
    now = time.monotonic()
    if fresh:
        _invalidate_tab_ids(worksheet)
    cached = getattr(worksheet, "_kaboom_ids", None)
    if isinstance(cached, tuple) and len(cached) == 3 and now - cached[1] < 45:
        return cached[0], cached[2]
    ids: list[str] = []
    existing: set[str] = set()
    for row in worksheet.get("F:G"):
        status = str(row[0]).strip() if row else ""
        txn_id = str(row[1]).strip() if len(row) > 1 else ""
        ids.append(txn_id)
        if _sheet_txn_id(txn_id, status):
            existing.add(txn_id)
    worksheet._kaboom_ids = (ids, now, existing)
    return ids, existing


def _cashbook_ids(worksheet) -> set[str]:
    """Transaction ids already on this tab. Bank-summary numbers in column G are not ids."""
    _invalidate_tab_ids(worksheet)
    _ids, found = _tab_ids(worksheet, fresh=True)
    return found


def _clear_duplicate_ids(
    worksheet,
    id_column: list[str],
    withdraw_start: int = DEFAULT_WITHDRAW_START,
    write_deposits: bool = True,
    write_withdrawals: bool = True,
    deposit_end: int = 0,
    withdraw_end: int = 0,
) -> None:
    """Blank later cashbook rows when their transaction id is already on an earlier row.

    The first row wins, including user edits to Bank/Status/Amount. Later repeats
    from a re-write are cleared so each transaction id stays unique on the tab.
    """
    seen: dict[str, int] = {}
    ranges = []
    for index, value in enumerate(id_column, start=1):
        txn_id = str(value).strip()
        if not txn_id or not txn_id.isdigit():
            continue
        if _row_is_held(index, withdraw_start, write_deposits, write_withdrawals, deposit_end, withdraw_end):
            continue
        if txn_id in seen:
            ranges.append({"range": f"B{index}:J{index}", "values": [["", "", "", "", "", "", "", "", ""]]})
            id_column[index - 1] = ""
            continue
        seen[txn_id] = index
    for offset in range(0, len(ranges), 200):
        chunk = ranges[offset : offset + 200]
        if chunk:
            worksheet.batch_update(chunk, value_input_option="USER_ENTERED")


def _remember(items: list[Transaction], slot: int = 1) -> None:
    if items:
        SheetExport.objects.bulk_create(
            [SheetExport(transaction=item, slot=slot) for item in items],
            ignore_conflicts=True,
        )


def _write_block(
    worksheet,
    id_column: list[str],
    items: list[Transaction],
    start: int,
    end: int,
    bank_choices: list[str] | None = None,
    owner_choices: list[str] | None = None,
):
    if not items:
        return []
    slots = _empty_slots(id_column, start, end, len(items))
    if not slots:
        return []
    batch = items[: len(slots)]
    ranges = []
    run_start = slots[0]
    run_values = [_cashbook_cells(batch[0], bank_choices, owner_choices)]
    for index in range(1, len(slots)):
        if slots[index] == slots[index - 1] + 1:
            run_values.append(_cashbook_cells(batch[index], bank_choices, owner_choices))
            continue
        ranges.append((run_start, run_values))
        run_start = slots[index]
        run_values = [_cashbook_cells(batch[index], bank_choices, owner_choices)]
    ranges.append((run_start, run_values))
    # Column I is the Category dropdown. Writing a blank there is what Sheets marks invalid.
    worksheet.batch_update(
        [
            item
            for start_row, values in ranges
            for item in (
                {
                    "range": f"B{start_row}:H{start_row + len(values) - 1}",
                    "values": [row[:7] for row in values],
                },
                {
                    "range": f"J{start_row}:J{start_row + len(values) - 1}",
                    "values": [[row[8]] for row in values],
                },
            )
        ],
        value_input_option="USER_ENTERED",
    )
    for slot, item in zip(slots, batch):
        while len(id_column) < slot:
            id_column.append("")
        id_column[slot - 1] = item.external_id
    return batch


def _empty_slots(id_column: list[str], start: int, end: int, count: int) -> list[int]:
    slots: list[int] = []
    for number in range(start, end + 1):
        current = id_column[number - 1] if number - 1 < len(id_column) else ""
        if not str(current).strip():
            slots.append(number)
            if len(slots) == count:
                break
    return slots


def _tab_name(item: Transaction) -> str:
    """Day-of-month tab. 9 November 2026 is the sheet titled 9."""
    if item.txn_date is not None:
        return str(item.txn_date.day)
    from brands.models import sydney_today

    return str(sydney_today().day)


def _when(item: Transaction) -> str:
    from brands.models import SYDNEY
    from django.utils import timezone as dj_tz

    moment = item.created_at or item.processed_at
    if moment is None:
        return item.txn_date.strftime("%d/%m/%Y") if item.txn_date else ""
    aware = moment.astimezone(SYDNEY) if dj_tz.is_aware(moment) else moment.replace(tzinfo=SYDNEY)
    return aware.strftime("%d/%m/%Y %H:%M")


def patch_gateway_banks() -> int:
    """Leave Bank alone once the transaction ID is already on the sheet."""
    return 0


def _patch_gateway_tabs(tabs, grouped: dict[str, list[Transaction]], withdraw_start: int = DEFAULT_WITHDRAW_START, allowed: set[str] | None = None, deposit_end: int = 0, withdraw_end: int = 0) -> int:
    updated = 0
    for title, group in grouped.items():
        worksheet = tabs.get(title)
        if worksheet is None or _sheet_is_locked(worksheet):
            continue
        positions: dict[str, tuple[int, str]] = {}
        for index, cells in enumerate(worksheet.get("C:G"), start=1):
            txn_id = str(cells[4]).strip() if len(cells) > 4 else ""
            if not txn_id or txn_id in positions:
                continue
            current = str(cells[0]).strip() if cells else ""
            positions[txn_id] = (index, current)
        choices = _bank_dropdown(worksheet)
        ranges = []
        for item in group:
            found = positions.get(item.external_id)
            if found is None:
                continue
            row_number, current = found
            if _row_is_held(row_number, withdraw_start, allowed is None or "DEPOSIT" in allowed, allowed is None or "WITHDRAW" in allowed, deposit_end, withdraw_end):
                continue
            if current:
                continue
            method = item.method.strip()
            matched = _match_bank(method, choices)
            if not matched:
                continue
            ranges.append({"range": f"C{row_number}", "values": [[matched]]})
        for offset in range(0, len(ranges), 200):
            chunk = ranges[offset : offset + 200]
            if chunk:
                worksheet.batch_update(chunk, value_input_option="USER_ENTERED")
                updated += len(chunk)
    return updated


def _bank_dropdown(worksheet, around_row: int = 105) -> list[str]:
    """Dropdown entries for the Bank column around a deposit or withdrawal row."""
    cached = getattr(worksheet, "_kaboom_banks", None)
    if not isinstance(cached, dict):
        cached = {}
        worksheet._kaboom_banks = cached
    key = max(2, int(around_row))
    if key not in cached:
        cached[key] = _read_dropdown(worksheet, "C", key, key + 30)
    return cached[key]


def _read_bank_dropdown(worksheet, start_row: int = 105, end_row: int = 135) -> list[str]:
    return _read_dropdown(worksheet, "C", start_row, end_row)


def _read_dropdown(worksheet, column: str, start_row: int = 105, end_row: int = 135) -> list[str]:
    title = str(worksheet.title).replace("'", "''")
    column = str(column or "C").upper()
    start_row = max(2, int(start_row))
    end_row = max(start_row, int(end_row))
    try:
        meta = worksheet.spreadsheet.fetch_sheet_metadata(
            {
                "includeGridData": True,
                "ranges": [f"'{title}'!{column}{start_row}:{column}{end_row}"],
                "fields": "sheets.data.rowData.values.dataValidation",
            }
        )
    except Exception as exc:
        log.warning("Bank dropdown lookup failed: %s", _exc_first_line(exc, 300))
        return []
    rule = None
    for sheet in meta.get("sheets") or []:
        for grid in sheet.get("data") or []:
            for row in grid.get("rowData") or []:
                for cell in row.get("values") or []:
                    found = cell.get("dataValidation")
                    if found:
                        rule = found
                        break
                if rule:
                    break
            if rule:
                break
        if rule:
            break
    if not rule:
        return []
    condition = rule.get("condition") or {}
    raw_values = _validation_values(condition)
    kind = condition.get("type")
    if kind == "ONE_OF_LIST":
        return raw_values
    if kind == "ONE_OF_RANGE" and raw_values:
        return _dropdown_range_values(worksheet.spreadsheet, raw_values[0])
    return []


def _validation_values(condition: dict) -> list[str]:
    """Dropdown entries as Sheets stores them. Outer spaces stay, blank entries do not."""
    found: list[str] = []
    for item in condition.get("values") or []:
        text = str(item.get("userEnteredValue") or "")
        if text.strip():
            found.append(text)
    return found


def _dropdown_range_values(spreadsheet, raw: str) -> list[str]:
    ref = str(raw or "").strip().lstrip("=")
    if not ref:
        return []
    try:
        result = spreadsheet.values_get(ref)
    except Exception as exc:
        log.warning("Bank dropdown range failed: %s", _exc_first_line(exc, 300))
        return []
    found: list[str] = []
    seen: set[str] = set()
    for row in result.get("values") or []:
        for cell in row:
            text = str(cell)
            # A leading or trailing space is part of the dropdown entry.
            # ' ANZ ABN SARAH ANN PARIN' is not the same cell as 'ANZ ABN SARAH ANN PARIN'.
            key = text.casefold()
            if text.strip() and key not in seen:
                seen.add(key)
                found.append(text)
    return found


# API bank codes → sheet bank words used in Google Sheet dropdowns.
_BANK_CODE_ALIASES: dict[str, tuple[str, ...]] = {
    "ubau": ("ubank",),
    "ubank": ("ubank",),
    "vmau": ("virgin", "money"),
    "virginmoney": ("virgin", "money"),
}

_BANK_CODE_LABELS: dict[str, tuple[str, ...]] = {
    "ubau": ("UBANK",),
    "vmau": ("VIRGIN", "MONEY"),
}


def _ubank_token(token: str) -> str:
    """Normalize one bank word. Prefer _expand_bank_tokens for full labels."""
    expanded = _BANK_CODE_ALIASES.get(token)
    if expanded and len(expanded) == 1:
        return expanded[0]
    return token


def _expand_bank_tokens(parts: list[str]) -> list[str]:
    """Turn API codes such as UBAU and VMAU into the sheet bank words."""
    out: list[str] = []
    for part in parts:
        key = re.sub(r"[^a-z0-9]+", "", str(part or "").casefold())
        if not key:
            continue
        alias = _BANK_CODE_ALIASES.get(key)
        if alias:
            out.extend(alias)
        else:
            out.append(key)
    return out


def _normalize_bank_label(text: str) -> str:
    """Rewrite API bank codes to the Google Sheet bank names before matching."""
    parts = str(text or "").split()
    if not parts:
        return str(text or "").strip()
    head = re.sub(r"[^a-z0-9]+", "", parts[0].casefold())
    replacement = _BANK_CODE_LABELS.get(head)
    if replacement:
        parts = [*replacement, *parts[1:]]
    return " ".join(parts).strip()


def _normalize_ubank_label(text: str) -> str:
    """Backward-compatible name for _normalize_bank_label."""
    return _normalize_bank_label(text)


def _bank_key(text: str) -> str:
    """Compact bank id. UBAU/UBANK and VMAU/VIRGIN MONEY count as the same codes."""
    raw = re.sub(r"[^a-z0-9]+", " ", str(text or "").casefold()).split()
    return "".join(_expand_bank_tokens(raw))


def _bank_tokens(text: str) -> tuple[str, ...]:
    raw = re.sub(r"[^a-z0-9]+", " ", str(text or "").casefold()).split()
    return tuple(sorted(_expand_bank_tokens(raw)))


_BANK_SUFFIXES = {"au", "nz", "uk", "us", "sg"}
_BANK_FILLERS = {"abn", "acn", "pty", "ltd"}


def _one_letter_apart(left: str, right: str) -> bool:
    """True when two longer words differ by a single added, removed, or changed letter.

    SOLUTIONS and SOLUTION are the same word for dropdown matching. Short codes such as NAB are not guessed.
    """
    if abs(len(left) - len(right)) > 1 or len(left) < 5 or len(right) < 5:
        return False
    if len(left) == len(right):
        return sum(a != b for a, b in zip(left, right)) == 1
    longer, shorter = (left, right) if len(left) > len(right) else (right, left)
    index = 0
    skipped = False
    for character in longer:
        if index < len(shorter) and character == shorter[index]:
            index += 1
            continue
        if skipped:
            return False
        skipped = True
    return True


def _token_gap(left: str, right: str) -> int | None:
    """0 when the words are the same. A small gap for a country code, as in ING and INGAU, or one different letter."""
    left = _ubank_token(left)
    right = _ubank_token(right)
    if left == right:
        return 0
    longer, shorter = (left, right) if len(left) >= len(right) else (right, left)
    if len(shorter) >= 2 and longer.startswith(shorter):
        extra = longer[len(shorter) :]
        if extra in _BANK_SUFFIXES:
            return len(extra)
    if _one_letter_apart(left, right):
        return 1
    return None


def _cover_tokens(required: tuple[str, ...], available: tuple[str, ...]) -> tuple[int, int] | None:
    """Match every required word to a different available word. Return the gap and leftover words."""
    pool = list(available)
    fuzzy = 0
    for token in required:
        found = None
        best = 99
        for index, other in enumerate(pool):
            gap = _token_gap(token, other)
            if gap is None or gap >= best:
                continue
            best = gap
            found = index
        if found is None:
            return None
        fuzzy += best
        pool.pop(found)
    extra = sum(1 for token in pool if token not in _BANK_FILLERS)
    return fuzzy, extra


def _dropdown_score(label: str, choice: str) -> int | None:
    """Lower is a closer dropdown entry.

    The dropdown may contain extra words, as in ANZ BAILEY JAMES BROWN matching
    ANZ ABN BAILEY JAMES BROWN. The transaction may also contain extra words, as in
    MEGOAU HALLE CHERIE SMITH matching MEGO CHERIE SMITH. MEGOAU matches MEGO.
    A filler word such as ABN does not count as a different bank.
    A single shared word such as ANZ is not enough.
    """
    label_tokens = _bank_tokens(label)
    choice_tokens = _bank_tokens(choice)
    if len(label_tokens) < 2 or len(choice_tokens) < 2:
        return None
    covered = [
        item
        for item in (
            _cover_tokens(label_tokens, choice_tokens),
            _cover_tokens(choice_tokens, label_tokens),
        )
        if item is not None
    ]
    if not covered:
        return None
    fuzzy, extra = min(covered)
    if fuzzy > 2 or extra > 4:
        return None
    return fuzzy + extra


def _gateway_dropdown(label: str, choices: list[str]) -> str:
    """AmoPayRamp uses the AMOPAY dropdown entry. AtasPay uses the AtasPay entry."""
    compact = _bank_key(label)
    needle = "amopay" if "amopay" in compact else "ataspay" if "ataspay" in compact else ""
    if not needle:
        return ""
    exact = [choice for choice in choices if _bank_key(choice) == needle]
    if exact:
        return exact[0]
    contains = [choice for choice in choices if needle in _bank_key(choice)]
    if not contains:
        return ""
    return min(contains, key=lambda choice: len(_bank_key(choice)))


def _match_bank(label: str, choices: list[str]) -> str:
    """Return the dropdown entry for this bank. The cell is then that list value, not a free-typed name.

    Bank name and account name are matched together. ANZ plus SARAH ANN PARIN matches
    ANZ ABN SARAH ANN PARIN. A filler word such as ABN does not make it a different bank.
    The returned text is the dropdown cell exactly, including a leading or trailing space.
    ANZ JOSEPH PERERA matches Joseph Perera anz. INGAU SZE LIN LAU matches ING SZE LIN LAU.
    ANZ BAILEY JAMES BROWN matches ANZ ABN BAILEY JAMES BROWN.
    ANZ SHANNON MAURICE HUGGARD matches ANZ ABN SHANNON MAURICE HUGGARD.
    UBAU PHUONG LINH BUI matches UBANK PHUONG LINH BUI.
    VMAU LISA MAREE FSADNI matches VIRGIN MONEY LISA MAREE FSADNI.
    MEGOAU HALLE CHERIE SMITH matches MEGO CHERIE SMITH.
    """
    text = _normalize_bank_label(str(label or "").strip())
    if not text:
        return text
    if not choices:
        return text
    label_words = _expand_bank_tokens(text.split())
    for choice in choices:
        if not str(choice).strip():
            continue
        choice_words = _expand_bank_tokens(str(choice).split())
        if choice_words == label_words:
            return choice
    gateway = _gateway_dropdown(text, choices)
    if gateway:
        return gateway
    # Bank name + account name. Extra filler words such as ABN stay in the dropdown text.
    wanted = tuple(token for token in _bank_tokens(text) if token not in _BANK_FILLERS)
    if len(wanted) >= 2:
        same = [
            choice
            for choice in choices
            if str(choice).strip()
            and tuple(token for token in _bank_tokens(choice) if token not in _BANK_FILLERS) == wanted
        ]
        if len(same) == 1:
            return same[0]
    best_choice = ""
    best_rank = None
    for choice in choices:
        if not str(choice).strip():
            continue
        if choice == text or str(choice).strip() == text:
            return choice
        score = 0 if _bank_key(choice) == _bank_key(text) else _dropdown_score(text, choice)
        if score is None:
            continue
        rank = (score, -len(_bank_tokens(choice)))
        if best_rank is None or rank < best_rank:
            best_rank = rank
            best_choice = choice
    return best_choice or text


def _spacing_key(text: str) -> str:
    """Ignore only spacing. ABN and the account name still count as different words."""
    return " ".join(str(text or "").replace("\xa0", " ").replace("\u200b", "").split()).casefold()


def _exact_choices(choices: list[str]) -> dict[str, str]:
    """Map a spacing-insensitive bank to the dropdown's own text."""
    exact: dict[str, str] = {}
    for choice in choices:
        if not choice or not str(choice).strip():
            continue
        exact.setdefault(_spacing_key(choice), choice)
    return exact


def _snap_bank_spacing(worksheet, choices: list[str], withdraw_start: int, write_deposits: bool, write_withdrawals: bool, deposit_end: int, withdraw_end: int) -> None:
    """Leave Bank alone once the row is already on the sheet. The first write uses the dropdown text."""
    return


def _align_existing_banks(worksheet, items: list[Transaction], choices: list[str]) -> None:
    """Leave Bank as it is when the transaction ID is already on the sheet.

    The first write still stores the matched dropdown bank. Later user edits stay.
    """
    return


def _sheet_bank(item: Transaction) -> str:
    """Bank column is the bank name plus account name, or the payment method for AtasPay and AmoPay."""
    from brands.models import is_gateway_method

    if is_gateway_method(item.method):
        return (item.method or "").strip()
    bank = (item.bank_name or "").strip()
    account = (item.bank_account_name or "").strip()
    label = " ".join(part for part in (bank, account) if part)
    if label:
        return label
    return (item.method or "").strip()


OWNER_COLUMN = 8
OWNER_VALID_ROW = 428


def _owner_dropdown(worksheet) -> list[str]:
    """Company Owner entries from the row the sheet already accepts as valid."""
    cached = getattr(worksheet, "_kaboom_owners", None)
    if isinstance(cached, list):
        return cached
    choices = _read_dropdown(worksheet, "H", OWNER_VALID_ROW, OWNER_VALID_ROW + 20)
    if not choices:
        choices = _read_dropdown(worksheet, "H", 105, 140)
    worksheet._kaboom_owners = choices
    return choices


def _validation_rule(worksheet, column: str, row: int) -> dict | None:
    title = str(worksheet.title).replace("'", "''")
    meta = worksheet.spreadsheet.fetch_sheet_metadata(
        {
            "includeGridData": True,
            "ranges": [f"'{title}'!{column}{row}"],
            "fields": "sheets.data.rowData.values.dataValidation",
        }
    )
    for sheet in meta.get("sheets") or []:
        for grid in sheet.get("data") or []:
            for grid_row in grid.get("rowData") or []:
                for cell in grid_row.get("values") or []:
                    rule = cell.get("dataValidation")
                    if rule and rule.get("condition"):
                        return rule
    return None


def _copy_owner_validation(worksheet) -> None:
    """Rows above 428 use another list, so the same Company Owner is marked invalid there.

    Apply the exact row-428 rule, including its range, to those earlier rows.
    Once a tab has that rule, later transactions do not set it again.
    """
    if getattr(worksheet, "_kaboom_owner_copied", False):
        return
    rule = _validation_rule(worksheet, "H", OWNER_VALID_ROW)
    if not rule:
        worksheet._kaboom_owner_copied = True
        return
    try:
        worksheet.spreadsheet.batch_update(
            {
                "requests": [
                    {
                        "setDataValidation": {
                            "range": {
                                "sheetId": worksheet.id,
                                "startRowIndex": 1,
                                "endRowIndex": OWNER_VALID_ROW - 1,
                                "startColumnIndex": OWNER_COLUMN - 1,
                                "endColumnIndex": OWNER_COLUMN,
                            },
                            "rule": rule,
                        }
                    }
                ]
            }
        )
        worksheet._kaboom_owner_copied = True
    except Exception as exc:
        message = _exc_first_line(exc, 300)
        # Protected sheets cannot take this rule; stop retrying every write.
        if _is_protected_cell_error(message):
            worksheet._kaboom_owner_copied = True
            _warn_throttled("owner-protected", f"Company Owner dropdown update failed: {message}", 300)
        else:
            _warn_throttled("owner-validation", f"Company Owner dropdown update failed: {message}", 120)


def _clear_blank_category(
    worksheet,
    id_column: list[str],
    withdraw_start: int = DEFAULT_WITHDRAW_START,
    write_deposits: bool = True,
    write_withdrawals: bool = True,
    deposit_end: int = 0,
    withdraw_end: int = 0,
) -> None:
    """A blank written into the Category dropdown is rejected. Remove only those blanks."""
    categories = worksheet.col_values(9)
    targets = []
    for index, txn in enumerate(id_column, start=1):
        if not str(txn).strip().isdigit() or _row_is_held(index, withdraw_start, write_deposits, write_withdrawals, deposit_end, withdraw_end):
            continue
        if index - 1 >= len(categories):
            break
        if str(categories[index - 1]).strip():
            continue
        targets.append(f"I{index}")
    for offset in range(0, len(targets), 200):
        chunk = targets[offset : offset + 200]
        if chunk:
            worksheet.batch_clear(chunk)


def _align_existing_owners(worksheet, items: list[Transaction], choices: list[str]) -> None:
    """Leave Company Owner as it is when the transaction ID is already on the sheet."""
    return


def _cashbook_cells(item: Transaction, bank_choices: list[str] | None = None, owner_choices: list[str] | None = None) -> list[str]:
    """B Date through J Player. Column A, Rate, and Staff are never written."""
    amount = f"{abs(item.amount):.2f}"
    status = "Withdraw" if item.type == "WITHDRAW" else "Deposit"
    if item.type == "WITHDRAW":
        amount = f"-{amount}"
    return [
        _when(item),
        _match_bank(_sheet_bank(item), bank_choices or []),
        (item.player_name or "").strip(),
        amount,
        status,
        item.external_id,
        _match_bank(item.brand.name, owner_choices or []),
        "",
        item.username,
    ]


def repair_written_columns() -> int:
    """Leave Bank and the other cells alone once the transaction ID is already written."""
    return 0


# The writing screen polls every second. Reading Google that often uses up the
# read limit, and the writer then has to wait. Reuse the last read for a few seconds.
_PRESENCE_REFRESH_SECONDS = 5
_sheet_presence_cache: dict[tuple, tuple[float, dict]] = {}
_presence_refresh_lock = threading.Lock()
_presence_refreshing: set[tuple] = set()


def sheet_presence(sheet: GoogleSheetSetting, day, fresh: bool = False, block: bool = True) -> dict:
    """Transaction IDs actually present on one sheet tab, split by section.

    A fresh request still reuses a read from the last few seconds. Rows just
    written are added to that copy, so the screen moves them without another read.
    The live screen passes block=False so a Google read never holds the dashboard.
    """
    key = (sheet.pk, day.isoformat())
    now = time.monotonic()
    cached = _sheet_presence_cache.get(key)
    ttl = 3 if not fresh else _PRESENCE_REFRESH_SECONDS
    if cached:
        age = now - cached[0]
        if age < ttl or _quota_paused():
            return cached[1]
        if not block:
            _schedule_presence_refresh(sheet, day)
            return cached[1]
    elif _quota_paused():
        return {"ok": False, "deposits": set(), "withdraws": set()}
    elif not block:
        _schedule_presence_refresh(sheet, day)
        return {"ok": False, "deposits": set(), "withdraws": set()}
    try:
        result = _read_sheet_presence(sheet, day)
    except Exception:
        # A screen refresh must not stop the writer. The writer pauses itself
        # when a write is rejected for quota.
        if cached:
            return cached[1]
        return {"ok": False, "deposits": set(), "withdraws": set()}
    _sheet_presence_cache[key] = (time.monotonic(), result)
    return result


def _schedule_presence_refresh(sheet: GoogleSheetSetting, day) -> None:
    """Read the day tab in the background so the live screen can keep polling."""
    if _quota_paused():
        return
    key = (sheet.pk, day.isoformat())
    with _presence_refresh_lock:
        if key in _presence_refreshing:
            return
        _presence_refreshing.add(key)
    thread = threading.Thread(
        target=_refresh_sheet_presence,
        args=(sheet.pk, day.isoformat()),
        name="sheet-presence",
        daemon=True,
    )
    thread.start()


def _refresh_sheet_presence(sheet_pk: int, day_text: str) -> None:
    from datetime import date

    key = (sheet_pk, day_text)
    try:
        close_old_connections()
        sheet = GoogleSheetSetting.objects.filter(pk=sheet_pk).first()
        if sheet is None or _quota_paused():
            return
        result = _read_sheet_presence(sheet, date.fromisoformat(day_text))
        _sheet_presence_cache[key] = (time.monotonic(), result)
    except Exception:
        pass
    finally:
        close_old_connections()
        with _presence_refresh_lock:
            _presence_refreshing.discard(key)


def _note_on_sheet(sheet: GoogleSheetSetting, items: list[Transaction]) -> None:
    """Remember IDs just written so the screen can show them without reading Google again."""
    if not items:
        return
    now = time.monotonic()
    grouped: dict[str, list[Transaction]] = {}
    for item in items:
        if item.txn_date is None or not item.external_id:
            continue
        grouped.setdefault(item.txn_date.isoformat(), []).append(item)
    for day_text, group in grouped.items():
        key = (sheet.pk, day_text)
        cached = _sheet_presence_cache.get(key)
        if not cached or not cached[1].get("ok"):
            continue
        result = cached[1]
        for item in group:
            bucket = result["withdraws"] if item.type == "WITHDRAW" else result["deposits"]
            bucket.add(item.external_id)
        _sheet_presence_cache[key] = (now, result)


def _read_sheet_presence(sheet: GoogleSheetSetting, day) -> dict:
    spreadsheet = _open_spreadsheet(normalize_google_sheet_id(sheet.sheet_url), sheet.group or "KABOOM77")
    worksheet = next((item for item in _worksheets(spreadsheet) if str(item.title).strip() == str(day.day)), None)
    deposits: set[str] = set()
    withdraws: set[str] = set()
    if worksheet is None:
        return {"ok": True, "deposits": deposits, "withdraws": withdraws}
    start = sheet.withdraw_start_row or DEFAULT_WITHDRAW_START
    for index, value in enumerate(worksheet.col_values(7), start=1):
        key = str(value).strip()
        if not key:
            continue
        if index >= start:
            withdraws.add(key)
        else:
            deposits.add(key)
    return {"ok": True, "deposits": deposits, "withdraws": withdraws}


def sent_withdraw_rows(sheet: GoogleSheetSetting, day) -> list[dict]:
    """Rows already written in the selected sheet's withdraw block. Read only."""
    spreadsheet = _open_spreadsheet(normalize_google_sheet_id(sheet.sheet_url), sheet.group or "KABOOM77")
    worksheet = next((item for item in _worksheets(spreadsheet) if str(item.title).strip() == str(day.day)), None)
    if worksheet is None:
        return []
    start = sheet.withdraw_start_row or DEFAULT_WITHDRAW_START
    end = sheet.withdraw_end_row or 0
    if end < start:
        end = 1200 if start == 1000 else start + 200
    values = worksheet.get(f"B{start}:J{end}") or []
    rows = []
    for offset, raw in enumerate(values):
        cells = list(raw) + [""] * (9 - len(raw))
        txn_id = str(cells[5]).strip()
        if not txn_id:
            continue
        rows.append({
            "sheet_row": start + offset,
            "time": str(cells[0]).strip(),
            "bank": str(cells[1]).strip(),
            "name": str(cells[2]).strip(),
            "amount": str(cells[3]).strip(),
            "status": str(cells[4]).strip(),
            "id": txn_id,
            "brand": str(cells[6]).strip(),
            "username": str(cells[8]).strip(),
        })
    return rows


def withdraw_sheet_form(group: str, slot=None, brand_name: str = "") -> dict:
    """Dropdowns for one sheet's withdraw columns. Does not write anything."""
    slot_number = int(slot) if str(slot or "").isdigit() else None
    key = f"form-v3:{group}:{slot_number or 0}"
    now = time.monotonic()
    fresh = _bank_list_cache.get(key)
    # The Category list changes when a bank is added, so keep this copy only long enough
    # to cover the popup's own preload and open.
    if isinstance(fresh, tuple) and now - fresh[0] < 15 and isinstance(fresh[1], dict) and fresh[1].get("sources") and fresh[1].get("banks"):
        cached = fresh[1]
    else:
        cached = None
    if cached is None and _quota_paused():
        cached = _form_from_file(key)
        if isinstance(cached, dict) and not cached.get("sources"):
            cached = None
    if cached is None:
        try:
            cached = _read_withdraw_form(group, slot_number)
        except Exception as exc:
            saved = _form_from_file(key)
            if "quota" in str(exc).lower():
                _pause_for_quota()
                if saved:
                    cached = saved
                else:
                    raise ValueError("Google Sheets is busy. Wait a minute, then open Split or send again.") from exc
            elif saved:
                cached = saved
            else:
                raise
        else:
            if list(cached.get("banks") or []) and list(cached.get("sources") or []):
                _bank_list_cache[key] = (now, cached)
                _store_banks(key, cached)
    banks = _with_other(list(cached.get("banks") or []))
    statuses = list(cached.get("statuses") or ["WITHDRAW", "TRANSFER IN + WITHDRAW"])
    sources = _with_blank(list(cached.get("sources") or []))
    brands = list(cached.get("brands") or [])
    brand = _match_bank(brand_name, brands) if brands else brand_name
    if not brand:
        brand = brand_name
    return {"banks": banks, "statuses": statuses, "sources": sources, "brand": brand}


def _form_from_file(key: str) -> dict | None:
    try:
        saved = json.loads(_bank_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = saved.get(key) if isinstance(saved, dict) else None
    return value if isinstance(value, dict) else None


def _read_withdraw_form(group: str, slot: int | None) -> dict:
    sheets = [
        row for row in GoogleSheetSetting.objects.filter(group=group, slot__in=(1, 2, 3)).order_by("slot")
        if (row.sheet_url or "").strip() and not row.blocked and (slot is None or row.slot == slot)
    ]
    if not credentials_ready(group):
        return {"banks": [], "statuses": [], "sources": [], "brands": []}
    partial = None
    for sheet in sheets:
        spreadsheet = _open_spreadsheet(normalize_google_sheet_id(sheet.sheet_url), sheet.group or "KABOOM77")
        start = sheet.withdraw_start_row or DEFAULT_WITHDRAW_START
        worksheets = list(_worksheets(spreadsheet))
        day_tabs = [item for item in worksheets if str(item.title).strip().isdigit()]
        ordered = day_tabs[:2] + [item for item in worksheets if item not in day_tabs][:2]
        for worksheet in ordered or worksheets[:2]:
            found = _column_dropdowns(worksheet, ("C", "F", "I", "H"), (start, 1000, 105, 428, 2))
            banks = found.get("C") or []
            statuses = found.get("F") or []
            sources = found.get("I") or []
            brands = found.get("H") or []
            if not brands and (banks or sources):
                brands = _owner_dropdown(worksheet)
            current = {"banks": banks, "statuses": statuses, "sources": sources, "brands": brands}
            if sources:
                return current
            if partial is None and (banks or statuses):
                partial = current
    return partial or {"banks": [], "statuses": [], "sources": [], "brands": []}


def _column_dropdowns(worksheet, columns: tuple[str, ...], rows: tuple[int, ...]) -> dict[str, list[str]]:
    """Read several dropdowns in one request. Empty columns stay empty."""
    title = str(worksheet.title).replace("'", "''")
    ranges = []
    owners = []
    for column in columns:
        for row in rows:
            ranges.append(f"'{title}'!{column}{max(2, int(row))}")
            owners.append(column)
    try:
        meta = worksheet.spreadsheet.fetch_sheet_metadata(
            {
                "includeGridData": True,
                "ranges": ranges,
                "fields": "sheets.data.rowData.values.dataValidation",
            }
        )
    except Exception as exc:
        log.warning("Withdraw dropdown lookup failed: %s", _exc_first_line(exc, 300))
        return {}
    blocks = []
    for sheet in meta.get("sheets") or []:
        blocks.extend(sheet.get("data") or [])
    found: dict[str, list[str]] = {}
    for column, block in zip(owners, blocks):
        if found.get(column):
            continue
        rule = None
        for grid_row in block.get("rowData") or []:
            for cell in grid_row.get("values") or []:
                candidate = cell.get("dataValidation")
                if candidate:
                    rule = candidate
                    break
            if rule:
                break
        if not rule:
            continue
        condition = rule.get("condition") or {}
        raw_values = _validation_values(condition)
        kind = condition.get("type")
        choices: list[str] = []
        if kind == "ONE_OF_LIST":
            choices = raw_values
        elif kind == "ONE_OF_RANGE" and raw_values:
            choices = _dropdown_range_values(worksheet.spreadsheet, raw_values[0])
        if choices:
            found[column] = choices
    return found


BLANK_SOURCE = "KEEP IT BLANK"


def _with_blank(choices: list[str]) -> list[str]:
    names = [name for name in choices if name.strip().upper() != BLANK_SOURCE]
    return [BLANK_SOURCE] + names


def _with_other(choices: list[str]) -> list[str]:
    names = [name for name in choices if name.strip().upper() != "OTHER"]
    return names + ["OTHER"]


_bank_list_cache: dict[str, tuple[float, list[str]]] = {}


def _bank_cache_path() -> Path:
    return Path(settings.BASE_DIR) / "withdraw-bank-cache.json"


def _cached_banks(group: str) -> list[str]:
    fresh = _bank_list_cache.get(group)
    if fresh and fresh[1]:
        return list(fresh[1])
    try:
        saved = json.loads(_bank_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    names = saved.get(group) if isinstance(saved, dict) else None
    if not isinstance(names, list):
        return []
    return [str(name).strip() for name in names if str(name).strip()]


def _store_banks(group: str, choices: list[str]) -> None:
    path = _bank_cache_path()
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    saved[group] = choices
    path.write_text(json.dumps(saved), encoding="utf-8")


def _read_withdraw_banks(group: str, slot: int | None) -> list[str]:
    choices: list[str] = []
    seen: set[str] = set()
    if not credentials_ready(group):
        return choices
    sheets = [
        row for row in GoogleSheetSetting.objects.filter(group=group, slot__in=(1, 2, 3)).order_by("slot")
        if (row.sheet_url or "").strip() and not row.blocked and (slot is None or row.slot == slot)
    ]
    for sheet in sheets:
        spreadsheet = _open_spreadsheet(normalize_google_sheet_id(sheet.sheet_url), sheet.group or "KABOOM77")
        start = sheet.withdraw_start_row or DEFAULT_WITHDRAW_START
        for worksheet in _worksheets(spreadsheet):
            found = [str(name).strip() for name in _bank_dropdown(worksheet, start) if str(name).strip()]
            if not found:
                continue
            for label in found:
                if label not in seen:
                    seen.add(label)
                    choices.append(label)
            break
    return choices


def commit_approved_withdraw(item: Transaction, parts: list[dict], slot=None) -> dict:
    """Write one approved withdraw, as one row or as saved split rows.

    This does not turn withdrawal writing on. Rows that already contain a
    transaction ID are left unchanged.
    """
    if item.type != "WITHDRAW" or item.status != "COMPLETED":
        raise ValueError("Only a completed withdrawal can be sent.")
    checked = _checked_parts(item, parts)
    if len(checked) == 1 and checked[0]["bank"].upper() != "OTHER":
        choices = withdraw_sheet_form(item.brand.group or "KABOOM77", slot, item.brand.name)["banks"]
        if checked[0]["bank"] not in choices:
            matched = _match_bank(checked[0]["bank"], choices) if choices else ""
            if not matched:
                raise ValueError("This withdrawal's bank is not in the Google Sheet list.")
            checked[0]["bank"] = matched
    slot_number = int(slot) if str(slot or "").isdigit() else None
    sheets = [row for row in _group_sheets(item) if slot_number is None or row.slot == slot_number]
    written_slots = []
    for sheet in sheets:
        worksheet = _day_worksheet(sheet, item)
        if worksheet is None or _sheet_is_locked(worksheet):
            continue
        start = sheet.withdraw_start_row or DEFAULT_WITHDRAW_START
        end = sheet.withdraw_end_row or 0
        if end < start:
            end = 1200 if start == 1000 else start + 200
        ids = worksheet.col_values(7)
        start = sheet.withdraw_start_row or DEFAULT_WITHDRAW_START
        already = {
            str(value).strip()
            for index, value in enumerate(ids, start=1)
            if index >= start and str(value).strip()
        }
        if item.external_id in already:
            _remember([item], sheet.slot)
            _note_on_sheet(sheet, [item])
            written_slots.append(sheet.slot)
            continue
        slots = _empty_slots(ids, start, end, len(checked))
        if len(slots) < len(checked):
            raise ValueError("The withdraw section does not have enough empty rows.")
        _write_parts(worksheet, slots, item, checked)
        _remember([item], sheet.slot)
        _note_on_sheet(sheet, [item])
        written_slots.append(sheet.slot)
    if not written_slots:
        raise ValueError("No open Google Sheet could take this withdrawal.")
    return {"slots": written_slots, "rows": len(checked)}


def _checked_parts(item: Transaction, parts: list[dict]) -> list[dict]:
    total = round(abs(float(item.amount)), 2)
    cleaned = []
    for part in parts:
        bank = str(part.get("bank") or "").strip()
        status = str(part.get("status") or "").strip()
        source = str(part.get("source") or "").strip()
        if source.upper() == BLANK_SOURCE:
            source = ""
        brand = str(part.get("brand") or "").strip()
        try:
            amount = round(abs(float(part.get("amount"))), 2)
        except (TypeError, ValueError):
            raise ValueError("Each split needs an amount.")
        if not bank:
            raise ValueError("Each split needs a bank from the sheet.")
        if not status:
            raise ValueError("Each split needs a status from the sheet.")
        if amount <= 0:
            raise ValueError("Each split amount must be greater than zero.")
        cleaned.append({"bank": bank, "amount": amount, "status": status, "source": source, "brand": brand})
    if not cleaned:
        raise ValueError("Choose how this withdrawal should be written.")
    if len(cleaned) > 15:
        raise ValueError("A withdrawal can be split across 15 banks at most.")
    spent = round(sum(part["amount"] for part in cleaned), 2)
    if spent != total:
        raise ValueError(f"The split amounts must add up to {total:.2f}.")
    return cleaned


def _group_sheets(item: Transaction):
    group = item.brand.group or "KABOOM77"
    return [
        row for row in GoogleSheetSetting.objects.filter(group=group, slot__in=(1, 2, 3)).order_by("slot")
        if (row.sheet_url or "").strip() and not row.blocked
    ]


def _day_worksheet(sheet, item: Transaction):
    spreadsheet = _open_spreadsheet(normalize_google_sheet_id(sheet.sheet_url), sheet.group or "KABOOM77")
    tabs = {str(worksheet.title).strip(): worksheet for worksheet in _worksheets(spreadsheet)}
    return tabs.get(_tab_name(item))


def _write_parts(worksheet, slots: list[int], item: Transaction, parts: list[dict]) -> None:
    owner = _match_bank(item.brand.name, _owner_dropdown(worksheet))
    ranges = []
    for slot, part in zip(slots, parts):
        amount = f"-{part['amount']:.2f}"
        brand = part.get("brand") or owner or item.brand.name
        ranges.append({
            "range": f"B{slot}:J{slot}",
            "values": [[
                _when(item),
                part["bank"],
                (item.player_name or "").strip(),
                amount,
                part["status"],
                item.external_id,
                brand,
                part.get("source") or "",
                item.username or "",
            ]],
        })
    worksheet.batch_update(ranges, value_input_option="USER_ENTERED")


def clear_exports_for_tests() -> None:
    with db_transaction.atomic():
        SheetExport.objects.all().delete()


_unclaim_cache: dict[tuple, tuple[float, dict]] = {}
_UNCLAIM_REFRESH_SECONDS = 30
_unclaim_harvest_at = 0.0
_UNCLAIM_PLACEHOLDERS = {"", "nf", "hold"}


def _is_claimed_deposit(item: Transaction) -> bool:
    """A claimed unclaim is stored as a deposit and carries the CLAIMED DEPOSIT remark."""
    if getattr(item, "type", "") == "WITHDRAW":
        return False
    text = " ".join(str(getattr(item, "detail", "") or "").casefold().split())
    return "claimed deposit" in text


def _amount_key(value: object) -> str:
    cleaned = re.sub(r"[^0-9.\-]", "", str(value or "").replace(",", ""))
    if cleaned in {"", ".", "-", "-."}:
        return ""
    try:
        return f"{abs(float(cleaned)):.2f}"
    except ValueError:
        return ""


def _customer_key(value: object) -> str:
    return " ".join(str(value or "").casefold().split())


def _customer_tokens(value: object) -> tuple[str, ...]:
    """Name words used for an UNCLAIM customer tally. Middle initials are ignored."""
    return tuple(token for token in _customer_key(value).split() if len(token) > 1)


def _close_customer_token(left: str, right: str) -> bool:
    if left == right:
        return True
    if _one_letter_apart(left, right):
        return True
    if len(left) != len(right) or len(left) < 5:
        return False
    diffs = [index for index, pair in enumerate(zip(left, right)) if pair[0] != pair[1]]
    if len(diffs) != 2 or diffs[1] != diffs[0] + 1:
        return False
    first = diffs[0]
    return left[first] == right[first + 1] and left[first + 1] == right[first]


def _customers_tally(left: object, right: object) -> bool:
    """True when two customer names are the same person on the UNCLAIM row.

    Case and spacing are ignored. A middle initial may be missing. A sheet name
    may be the shorter bank name, and one longer word may differ by a small spelling change.
    """
    left_tokens = _customer_tokens(left)
    right_tokens = _customer_tokens(right)
    if not left_tokens or not right_tokens:
        return False
    if left_tokens == right_tokens:
        return True
    left_set, right_set = set(left_tokens), set(right_tokens)
    shorter, longer = (left_set, right_set) if len(left_set) <= len(right_set) else (right_set, left_set)
    if shorter <= longer and any(len(token) >= 4 for token in shorter):
        return True
    if len(left_tokens) != len(right_tokens):
        return False
    unused = list(right_tokens)
    close_used = False
    for token in left_tokens:
        exact = next((index for index, other in enumerate(unused) if other == token), None)
        if exact is not None:
            unused.pop(exact)
            continue
        close = next((index for index, other in enumerate(unused) if _close_customer_token(token, other)), None)
        if close is None or close_used:
            return False
        unused.pop(close)
        close_used = True
    return not unused


def _bank_match_key(value: object) -> tuple[str, ...]:
    return tuple(token for token in _bank_tokens(str(value or "")) if token not in _BANK_FILLERS)


def _unclaim_txn_id(value: object) -> str:
    text = str(value or "").strip()
    if text.isdigit():
        return text
    match = re.match(r"(\d{6,})", text)
    return match.group(1) if match else ""


def _status_is_unclaim(value: object) -> bool:
    return str(value or "").strip().casefold() == "unclaim"


def _day_key(value: object) -> str:
    text = str(value or "").strip()
    if text.isdigit():
        return str(int(text))
    match = re.match(r"(\d{1,2})[/-]", text)
    if match:
        return str(int(match.group(1)))
    return ""


def _clock_part(value: object) -> str:
    match = re.search(r"(\d{1,2}:\d{2}(?::\d{2})?)", str(value or ""))
    return match.group(1) if match else ""


def _col_letter(index: int) -> str:
    number = index + 1
    letters = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _claim_identity(item: Transaction) -> tuple[tuple[str, ...], str, str] | None:
    bank = _bank_match_key(_sheet_bank(item))
    customer = _customer_key(item.player_name)
    amount = _amount_key(item.amount)
    if not bank or not customer or not amount:
        return None
    return (bank, customer, amount)


def _claim_key(item: Transaction) -> tuple[str, tuple[str, ...], str, str] | None:
    identity = _claim_identity(item)
    day = str(item.txn_date.day) if item.txn_date is not None else ""
    if identity is None or not day:
        return None
    bank, customer, amount = identity
    return (day, bank, customer, amount)


def _load_unclaim_table(spreadsheet):
    """One short-lived read of the UNCLAIM tab. A display refresh must not force another read."""
    now = time.monotonic()
    cached = getattr(spreadsheet, "_kaboom_unclaim", None)
    if isinstance(cached, tuple) and now - cached[0] < 20:
        return cached[1]
    worksheet = next(
        (item for item in _worksheets(spreadsheet) if str(item.title).strip().casefold() == "unclaim"),
        None,
    )
    table = _parse_unclaim_table(worksheet, worksheet.get("A1:N2000") or []) if worksheet is not None else None
    spreadsheet._kaboom_unclaim = (now, table)
    return table


def _parse_unclaim_table(worksheet, values: list) -> dict | None:
    rows = [[str(cell).strip() for cell in (row or [])] for row in values]
    header_index = None
    for index, row in enumerate(rows[:8]):
        names = {cell.casefold() for cell in row if cell}
        if "bank" in names and ("customer" in names or "status" in names):
            header_index = index
            break
    if header_index is None:
        return None
    header = rows[header_index]

    def named(name: str, start: int = 0) -> int | None:
        wanted = name.casefold()
        for index in range(start, len(header)):
            if header[index].casefold() == wanted:
                return index
        return None

    id_at = named("ID")
    columns = {
        "date": named("DATE"),
        "time": named("TIME"),
        "bank": named("BANK"),
        "customer": named("CUSTOMER"),
        "amount": named("AMOUNT"),
        "status": named("STATUS"),
        "new_status": named("New STATUS"),
        "id": id_at,
        "claim_date": named("Date", (id_at + 1) if id_at is not None else 0),
        "player": named("PLAYER"),
        "company": named("COMPANY"),
    }
    if None in (columns["date"], columns["bank"], columns["customer"], columns["amount"], columns["id"], columns["status"]):
        return None
    parsed = []
    for offset, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
        cells = row + [""] * (len(header) - len(row))
        day = _day_key(cells[columns["date"]])
        bank = _bank_match_key(cells[columns["bank"]])
        customer = _customer_key(cells[columns["customer"]])
        amount = _amount_key(cells[columns["amount"]])
        if not any((day, bank, customer, amount)):
            continue
        txn_id = cells[columns["id"]]
        status = cells[columns["status"]] if columns["status"] is not None else ""
        parsed.append({
            "row": offset,
            "cells": cells,
            "id": txn_id,
            "id_key": _unclaim_txn_id(txn_id),
            "open": txn_id.casefold() in _UNCLAIM_PLACEHOLDERS,
            "status": status,
            "unclaim": _status_is_unclaim(status),
            "day": day,
            "bank": bank,
            "customer": customer,
            "customer_text": cells[columns["customer"]],
            "amount": amount,
            "match": (day, bank, customer, amount) if day and bank and customer and amount else None,
            "stamp": (_clock_part(cells[columns["time"]]) if columns["time"] is not None else "",),
        })
    return {"worksheet": worksheet, "columns": columns, "rows": parsed, "header_row": header_index + 1}


def _row_fits_claim(row: dict, item: Transaction) -> bool:
    identity = _claim_identity(item)
    if identity is None or not row.get("bank") or not row.get("amount"):
        return False
    bank, _customer, amount = identity
    if row["bank"] != bank or row["amount"] != amount:
        return False
    return _customers_tally(item.player_name, row.get("customer_text") or row.get("customer"))


def _claim_hits(table: dict, item: Transaction, used: set[int], exact_customer: bool) -> list[dict]:
    identity = _claim_identity(item)
    if identity is None:
        return []
    bank, customer, amount = identity
    hits = []
    for row in table["rows"]:
        if row["row"] in used or not row.get("unclaim"):
            continue
        own = row.get("id_key") == item.external_id
        if not row["open"] and not own:
            continue
        if row.get("bank") != bank or row.get("amount") != amount:
            continue
        if exact_customer:
            if row.get("customer") != customer:
                continue
        elif not _customers_tally(item.player_name, row.get("customer_text") or row.get("customer")):
            continue
        hits.append(row)
    return hits


def _one_claim_hit(hits: list[dict], item: Transaction) -> dict | None:
    if len(hits) == 1:
        return hits[0]
    if len(hits) < 2 or item.txn_date is None:
        return None
    day = str(item.txn_date.day)
    dated = [row for row in hits if row.get("day") == day]
    if len(dated) == 1:
        return dated[0]
    return None


def _unique_unclaim_row(table: dict, item: Transaction, used: set[int]) -> dict | None:
    own = [
        row for row in table["rows"]
        if row.get("id_key") == item.external_id and row["row"] not in used and _row_fits_claim(row, item)
    ]
    if len(own) == 1:
        return own[0]
    if len(own) > 1:
        return None
    if _is_claimed_deposit(item):
        exact = _one_claim_hit(_claim_hits(table, item, used, True), item)
        if exact is not None:
            return exact
        return _one_claim_hit(_claim_hits(table, item, used, False), item)
    key = _claim_key(item)
    if key is None:
        return None
    hits = [
        row for row in table["rows"]
        if row["row"] not in used and row["open"] and row.get("unclaim") and row["match"] == key
    ]
    if len(hits) == 1:
        return hits[0]
    return None


def _unclaim_choice(wanted: str, choices: list[str]) -> str:
    text = str(wanted or "").strip()
    if not text or not choices:
        return text
    key = text.casefold()
    for choice in choices:
        if str(choice).strip().casefold() == key:
            return choice
    return text


def _attach_unclaim_dropdowns(table: dict) -> None:
    if table.get("dropdowns") is not None:
        return
    worksheet = table["worksheet"]
    cached = getattr(worksheet, "_kaboom_unclaim_dropdowns", None)
    if isinstance(cached, dict):
        table["dropdowns"] = cached
        return
    columns = table["columns"]
    dropdowns = {}
    for name in ("new_status", "company"):
        index = columns.get(name)
        dropdowns[name] = _read_dropdown(worksheet, _col_letter(index), 2, 12) if index is not None else []
    worksheet._kaboom_unclaim_dropdowns = dropdowns
    table["dropdowns"] = dropdowns


def _unclaim_updates(table: dict, found: dict, item: Transaction) -> list[dict]:
    """Fill only the claim columns that finance left blank. Staff stays untouched."""
    columns = table["columns"]
    cells = found["cells"]
    row_number = found["row"]
    claim_day = str(item.txn_date.day) if item.txn_date is not None else ""
    dropdowns = table.get("dropdowns") or {}
    wanted = {
        "new_status": _unclaim_choice("Claimed Depo", dropdowns.get("new_status") or []),
        "id": item.external_id,
        "claim_date": claim_day,
        "player": (item.username or "").strip(),
        "company": _unclaim_choice((item.brand.name or "").strip(), dropdowns.get("company") or []),
    }
    ranges = []
    for name, value in wanted.items():
        index = columns.get(name)
        if index is None or not value:
            continue
        current = cells[index] if index < len(cells) else ""
        if name == "id":
            if _unclaim_txn_id(current) == item.external_id:
                continue
            if current.casefold() not in _UNCLAIM_PLACEHOLDERS and current != item.external_id:
                continue
        elif current:
            continue
        ranges.append({"range": f"{_col_letter(index)}{row_number}", "values": [[value]]})
        if index >= len(cells):
            cells.extend([""] * (index + 1 - len(cells)))
        cells[index] = value
    found["id"] = item.external_id
    found["open"] = False
    return ranges


def _mark_claimed(items: list[Transaction]) -> None:
    for item in items:
        if _is_claimed_deposit(item):
            continue
        text = " · ".join(part for part in ((item.detail or "").strip(), "CLAIMED DEPOSIT") if part)
        Transaction.objects.filter(pk=item.pk).update(detail=text)
        item.detail = text


def _claim_row_complete(table: dict, found: dict, item: Transaction) -> bool:
    columns = table["columns"]
    cells = found["cells"]

    def cell(name: str) -> str:
        index = columns.get(name)
        if index is None or index >= len(cells):
            return ""
        return str(cells[index] or "").strip()

    return (
        _unclaim_txn_id(cell("id")) == item.external_id
        and cell("new_status").casefold() == "claimed depo"
        and bool(cell("claim_date"))
        and cell("player") == (item.username or "").strip()
        and cell("company").casefold() == (item.brand.name or "").strip().casefold()
    )


def _settle_unclaim_deposits(spreadsheet, deposits: list[Transaction]) -> tuple[list[Transaction], list[Transaction]]:
    """Put a unique BANK, CUSTOMER, and AMOUNT match on the Unclaim row.

    Those deposits are not written on the day tab. A claimed deposit with no
    unique row yet waits, instead of being written as a normal deposit.
    """
    if not deposits:
        return [], []
    try:
        table = _load_unclaim_table(spreadsheet)
    except Exception as exc:
        _sheet_error(exc)
        return [], [item for item in deposits if _is_claimed_deposit(item)]
    if not table:
        return [], [item for item in deposits if _is_claimed_deposit(item)]
    if _sheet_is_locked(table["worksheet"]):
        return [], [item for item in deposits if _is_claimed_deposit(item)]
    _attach_unclaim_dropdowns(table)
    settled: list[Transaction] = []
    waiting: list[Transaction] = []
    used: set[int] = set()
    ranges: list[dict] = []
    for item in deposits:
        found = _unique_unclaim_row(table, item, used)
        if found is None:
            if _is_claimed_deposit(item):
                waiting.append(item)
            continue
        used.add(found["row"])
        ranges.extend(_unclaim_updates(table, found, item))
        settled.append(item)
    if ranges:
        table["worksheet"].batch_update(ranges, value_input_option="USER_ENTERED")
        if hasattr(spreadsheet, "_kaboom_unclaim"):
            del spreadsheet._kaboom_unclaim
        _unclaim_cache.clear()
    _mark_claimed(settled)
    return settled, waiting


def _harvest_unclaim_rows() -> None:
    """Copy finance Unclaim rows from today's day tab, and move claimed deposits off that tab."""
    global _unclaim_harvest_at
    now = time.monotonic()
    if now - _unclaim_harvest_at < 60 or _quota_paused():
        return
    if not _lock.acquire(blocking=False):
        return
    _unclaim_harvest_at = now
    try:
        day = sydney_today()
        for row in active_sheet_settings():
            try:
                _harvest_one_sheet(row, day)
            except Exception as exc:
                message = _sheet_error(exc)
                if message:
                    _warn_throttled(f"unclaim-{row.pk}", f"UNCLAIM update skipped: {message}", 120)
                if _quota_paused():
                    break
    finally:
        _lock.release()


def _claim_deposits_for_day(group: str, day) -> list[Transaction]:
    return list(
        Transaction.objects.filter(
            txn_date=day,
            status="COMPLETED",
            type="DEPOSIT",
            brand__group=group,
            brand__is_active=True,
            detail__icontains="claimed deposit",
        ).select_related("brand").order_by("created_at", "id")
    )


def _writable_unclaim_settings(group: str) -> list[GoogleSheetSetting]:
    rows = []
    for row in GoogleSheetSetting.objects.filter(group=group, slot__in=SHEET_SLOTS).order_by("slot"):
        sheet_group = row.group or group
        if row.blocked or not normalize_google_sheet_id(row.sheet_url):
            continue
        if not credentials_ready(sheet_group):
            continue
        rows.append(row)
    return rows


def _day_claim_values(row: GoogleSheetSetting, day_sheet) -> tuple[list, int, int] | None:
    start = int(row.deposit_start_row or DEFAULT_DEPOSIT_START)
    end = int(row.withdraw_start_row or DEFAULT_WITHDRAW_START) - 1
    if end < start:
        return None
    values = day_sheet.get(f"B{start}:G{end}") or []
    return values, start, end


def _settle_missing_claims(spreadsheet, table: dict, row: GoogleSheetSetting, day) -> None:
    """Write recent claimed deposits onto UNCLAIM when their matching row is still open."""
    if _sheet_is_locked(table["worksheet"]):
        return
    start_day = day.fromordinal(day.toordinal() - 2)
    claimed = list(
        Transaction.objects.filter(
            txn_date__gte=start_day,
            txn_date__lte=day,
            status="COMPLETED",
            type="DEPOSIT",
            brand__group=row.group or "KABOOM77",
            brand__is_active=True,
            detail__icontains="claimed deposit",
        ).select_related("brand").order_by("created_at", "id")
    )
    missing = []
    used: set[int] = set()
    for item in claimed:
        found = _unique_unclaim_row(table, item, used)
        if found is None or not _claim_row_complete(table, found, item):
            missing.append(item)
            continue
        used.add(found["row"])
    if missing:
        settled, _waiting = _settle_unclaim_deposits(spreadsheet, missing)
        _remember(settled, row.slot)


def _rehome_claim_day(spreadsheet, row: GoogleSheetSetting, day, table: dict | None) -> None:
    if not table:
        return
    day_sheet = next((item for item in _worksheets(spreadsheet) if str(item.title).strip() == str(day.day)), None)
    if day_sheet is None or _sheet_is_locked(day_sheet):
        return
    loaded = _day_claim_values(row, day_sheet)
    if loaded is None:
        return
    values, start, _end = loaded
    _rehome_claimed_day_rows(spreadsheet, day_sheet, table, row, day, values, start)


def _harvest_one_sheet(row: GoogleSheetSetting, day) -> None:
    spreadsheet = _open_spreadsheet(normalize_google_sheet_id(row.sheet_url), row.group or "KABOOM77")
    table = _load_unclaim_table(spreadsheet)
    if table:
        _settle_missing_claims(spreadsheet, table, row, day)
        table = _load_unclaim_table(spreadsheet) or table
    day_sheet = next((item for item in _worksheets(spreadsheet) if str(item.title).strip() == str(day.day)), None)
    if day_sheet is not None and not _sheet_is_locked(day_sheet) and table:
        loaded = _day_claim_values(row, day_sheet)
        if loaded is not None:
            values, start, _end = loaded
            _append_finance_unclaims(table, values, start, str(day.day))
            table = _load_unclaim_table(spreadsheet) or table
            _rehome_claimed_day_rows(spreadsheet, day_sheet, table, row, day, values, start)
    start_day = day.fromordinal(day.toordinal() - 2)
    older_days = (
        Transaction.objects.filter(
            txn_date__gte=start_day,
            txn_date__lt=day,
            status="COMPLETED",
            type="DEPOSIT",
            brand__group=row.group or "KABOOM77",
            brand__is_active=True,
            detail__icontains="claimed deposit",
        )
        .values_list("txn_date", flat=True)
        .distinct()
    )
    for claim_day in sorted(set(older_days)):
        table = _load_unclaim_table(spreadsheet) or table
        _rehome_claim_day(spreadsheet, row, claim_day, table)


def sync_unclaim_claims(group: str = "KABOOM77", day=None) -> dict:
    """Write the selected date's claimed deposits onto UNCLAIM. Day-sheet deposits stay untouched."""
    group_name = (group or "KABOOM77").strip() or "KABOOM77"
    chosen_day = day or sydney_today()
    if _quota_paused():
        raise ValueError("Google Sheets is busy. Try Sync with UNCLAIM sheet again shortly.")
    if not _lock.acquire(timeout=60):
        raise ValueError("The Google Sheet writer is busy. Try Sync with UNCLAIM sheet again shortly.")
    try:
        rows = _writable_unclaim_settings(group_name)
        if not rows:
            raise ValueError("No Google Sheet is saved for this group.")
        claimed = _claim_deposits_for_day(group_name, chosen_day)
        settled_ids: set[str] = set()
        waiting_ids: set[str] = set()
        sheets_done = 0
        for row in rows:
            spreadsheet = _open_spreadsheet(normalize_google_sheet_id(row.sheet_url), row.group or group_name)
            table = _load_unclaim_table(spreadsheet)
            if not table:
                continue
            sheets_done += 1
            settled, waiting = _settle_unclaim_deposits(spreadsheet, claimed)
            _remember(settled, row.slot)
            settled_ids.update(item.external_id for item in settled)
            waiting_ids.update(item.external_id for item in waiting)
            table = _load_unclaim_table(spreadsheet) or table
            _rehome_claim_day(spreadsheet, row, chosen_day, table)
        if sheets_done == 0:
            raise ValueError("This Google Sheet has no UNCLAIM tab.")
        waiting_ids -= settled_ids
        _unclaim_cache.clear()
        written = len(settled_ids)
        waiting = len(waiting_ids)
        if not claimed:
            detail = "No claimed deposits for this date."
        elif waiting and written:
            detail = (
                f"Wrote {written} claimed deposit{'s' if written != 1 else ''} on the UNCLAIM sheet. "
                f"{waiting} still waiting for one matching Unclaim row."
            )
        elif waiting:
            detail = f"{waiting} claimed deposit{'s' if waiting != 1 else ''} still waiting for one matching Unclaim row."
        else:
            detail = f"Wrote {written} claimed deposit{'s' if written != 1 else ''} on the UNCLAIM sheet."
        return {
            "ok": waiting == 0,
            "written": written,
            "waiting": waiting,
            "total": len(claimed),
            "detail": detail,
            "date": chosen_day.isoformat(),
        }
    finally:
        _lock.release()


def _append_finance_unclaims(table: dict, values: list, start: int, day_number: str) -> None:
    """Finance rows marked Unclaim, NF, or HOLD are added with only the open columns."""
    columns = table["columns"]
    known = set()
    for item in table["rows"]:
        if item["match"] is None:
            continue
        known.add(item["match"] + item["stamp"])
    additions = []
    for offset, raw in enumerate(values):
        cells = list(raw) + [""] * (6 - len(raw))
        status = str(cells[4]).strip()
        txn_id = str(cells[5]).strip()
        if not _finance_unclaim(status, txn_id):
            continue
        day = _day_key(cells[0]) or day_number
        clock = _clock_part(cells[0])
        bank = _bank_match_key(cells[1])
        customer = _customer_key(cells[2])
        amount = _amount_key(cells[3])
        if not bank or not customer or not amount or not day:
            continue
        stamp = (day, bank, customer, amount, clock)
        if stamp in known:
            continue
        known.add(stamp)
        additions.append({
            "date": day,
            "time": clock,
            "bank": str(cells[1]).strip(),
            "customer": str(cells[2]).strip(),
            "amount": str(cells[3]).strip(),
            "id": txn_id if txn_id.casefold() in {"nf", "hold"} else "NF",
        })
    if not additions:
        return
    used = {item["row"] for item in table["rows"]}
    next_row = table["header_row"] + 1
    ranges = []
    for item in additions:
        while next_row in used:
            next_row += 1
        used.add(next_row)
        pairs = {
            "date": item["date"],
            "time": item["time"],
            "bank": item["bank"],
            "customer": item["customer"],
            "amount": item["amount"],
            "status": "Unclaim",
            "id": item["id"],
        }
        for name, value in pairs.items():
            index = columns.get(name)
            if index is None or not value:
                continue
            ranges.append({"range": f"{_col_letter(index)}{next_row}", "values": [[value]]})
        next_row += 1
    if ranges:
        table["worksheet"].batch_update(ranges, value_input_option="USER_ENTERED")
        worksheet = table["worksheet"]
        if hasattr(worksheet.spreadsheet, "_kaboom_unclaim"):
            del worksheet.spreadsheet._kaboom_unclaim
        _unclaim_cache.clear()


def _finance_unclaim(status: str, txn_id: str) -> bool:
    if txn_id.casefold() in {"nf", "hold"}:
        return True
    return status.casefold() == "unclaim" and not txn_id.isdigit()


def _rehome_claimed_day_rows(spreadsheet, day_sheet, table: dict, row: GoogleSheetSetting, day, values: list, start: int) -> None:
    """A claimed deposit already on the day tab moves onto its UNCLAIM row and leaves the day tab."""
    positions = {}
    for offset, raw in enumerate(values):
        cells = list(raw) + [""] * (6 - len(raw))
        txn_id = str(cells[5]).strip()
        if txn_id.isdigit():
            positions.setdefault(txn_id, start + offset)
    if not positions:
        return
    claimed = list(
        Transaction.objects.filter(
            txn_date=day,
            status="COMPLETED",
            type="DEPOSIT",
            brand__group=row.group or "KABOOM77",
            brand__is_active=True,
            external_id__in=list(positions),
            detail__icontains="claimed deposit",
        ).select_related("brand")
    )
    if not claimed:
        return
    _attach_unclaim_dropdowns(table)
    end = int(row.withdraw_start_row or DEFAULT_WITHDRAW_START) - 1
    ranges = []
    clears = []
    used: set[int] = set()
    settled = []
    for item in claimed:
        sheet_row = positions.get(item.external_id)
        if sheet_row is None or _row_is_held(sheet_row, end + 1, True, False, row.deposit_end_row or 0, row.withdraw_end_row or 0):
            continue
        found = _unique_unclaim_row(table, item, used)
        if found is None:
            continue
        used.add(found["row"])
        ranges.extend(_unclaim_updates(table, found, item))
        clears.append({"range": f"B{sheet_row}:J{sheet_row}", "values": [["", "", "", "", "", "", "", "", ""]]})
        settled.append(item)
    if ranges:
        table["worksheet"].batch_update(ranges, value_input_option="USER_ENTERED")
    if clears:
        day_sheet.batch_update(clears, value_input_option="USER_ENTERED")
        _invalidate_tab_ids(day_sheet)
    if ranges or clears:
        if hasattr(spreadsheet, "_kaboom_unclaim"):
            del spreadsheet._kaboom_unclaim
        _unclaim_cache.clear()
    _remember(settled, row.slot)


def unclaim_board(group: str = "KABOOM77", slot=None, day=None) -> dict:
    """Read the UNCLAIM tab for the screen. This does not write or pause the sheet writer."""
    group_name = (group or "KABOOM77").strip() or "KABOOM77"
    slot_number = _slot_number(slot) if str(slot or "").isdigit() else None
    chosen_day = day or sydney_today()
    key = (group_name, slot_number or 0)
    now = time.monotonic()
    cached = _unclaim_cache.get(key)
    if cached and now - cached[0] < _UNCLAIM_REFRESH_SECONDS:
        return _with_claim_deposits(group_name, chosen_day, cached[1])
    if _quota_paused():
        if cached:
            return _with_claim_deposits(group_name, chosen_day, cached[1])
        return _with_claim_deposits(
            group_name,
            chosen_day,
            _unclaim_payload(None, [], [], "Google Sheets is busy. The UNCLAIM table will load again shortly."),
        )
    try:
        result = _read_unclaim_group(group_name, slot_number)
    except Exception as exc:
        message = _exc_first_line(exc, 300)
        if cached:
            return _with_claim_deposits(group_name, chosen_day, cached[1])
        if "quota" in message.lower() or "[429]" in message:
            message = "Google Sheets is busy. The UNCLAIM table will load again shortly."
        return _with_claim_deposits(
            group_name,
            chosen_day,
            _unclaim_payload(None, [], [], message, ok=False),
        )
    _unclaim_cache[key] = (now, result)
    return _with_claim_deposits(group_name, chosen_day, result)


def _with_claim_deposits(group: str, day, board: dict) -> dict:
    """Attach the day's detected claims without storing them in the sheet cache."""
    payload = dict(board)
    payload["claim_date"] = day.isoformat()
    payload["claims"] = _detected_claim_deposits(group, day, board)
    return payload


_claim_written_seen: dict[tuple[str, str], tuple[set[str], set[str]]] = {}


def _board_column(columns: list, name: str) -> int | None:
    wanted = name.casefold()
    for index, header in enumerate(columns):
        if str(header or "").strip().casefold() == wanted:
            return index
    return None


def _claim_written_on_board(item: Transaction, board: dict) -> bool:
    """A claim is written only when its ID sits on the matching BANK, CUSTOMER, and AMOUNT row."""
    columns = board.get("columns") or []
    id_at = _board_column(columns, "ID")
    bank_at = _board_column(columns, "BANK")
    customer_at = _board_column(columns, "CUSTOMER")
    amount_at = _board_column(columns, "AMOUNT")
    if None in (id_at, bank_at, customer_at, amount_at):
        return False
    identity = _claim_identity(item)
    if identity is None:
        return False
    bank, _customer, amount = identity
    for row in board.get("rows") or []:
        if max(id_at, bank_at, customer_at, amount_at) >= len(row):
            continue
        if _unclaim_txn_id(row[id_at]) != item.external_id:
            continue
        if _bank_match_key(row[bank_at]) != bank or _amount_key(row[amount_at]) != amount:
            continue
        if _customers_tally(item.player_name, row[customer_at]):
            return True
    return False


def _unclaim_written_ids(board: dict) -> set[str]:
    columns = board.get("columns") or []
    index = _board_column(columns, "ID")
    if index is None:
        return set()
    found: set[str] = set()
    for row in board.get("rows") or []:
        if index >= len(row):
            continue
        txn_id = _unclaim_txn_id(row[index])
        if txn_id:
            found.add(txn_id)
    return found


def _stable_written_ids(group: str, day, board: dict, items: list[Transaction]) -> set[str]:
    """Keep a matched claim through one missed refresh. Two misses mark it processing again."""
    fresh = {item.external_id for item in items if _claim_written_on_board(item, board)}
    key = (group, day.isoformat())
    if not board.get("ok"):
        _last, stable = _claim_written_seen.get(key, (set(), set()))
        return set(stable or fresh)
    last, stable = _claim_written_seen.get(key, (set(), set()))
    if fresh == last:
        stable = set(fresh)
    else:
        stable = set(fresh) | (set(stable) & set(last))
    _claim_written_seen[key] = (set(fresh), set(stable))
    return stable


def _detected_claim_deposits(group: str, day, board: dict) -> dict:
    """Claimed deposits for one date, split by whether their id is on the matching UNCLAIM row."""
    written_ids_on_tab = _unclaim_written_ids(board)
    base = Transaction.objects.filter(
        txn_date=day,
        type="DEPOSIT",
        brand__is_active=True,
        brand__group=group,
    ).select_related("brand")
    found: dict[int, Transaction] = {
        item.pk: item
        for item in base.filter(detail__icontains="claimed deposit")
    }
    if written_ids_on_tab:
        for item in base.filter(external_id__in=written_ids_on_tab):
            found.setdefault(item.pk, item)
    items = sorted(
        found.values(),
        key=lambda item: ((item.created_at or item.updated_at).timestamp() if (item.created_at or item.updated_at) else 0, item.id),
        reverse=True,
    )
    written_ids = _stable_written_ids(group, day, board, items)
    rows = []
    written = 0
    processing = 0
    for item in items:
        on_sheet = item.external_id in written_ids
        if on_sheet:
            written += 1
            state = "Written"
        else:
            processing += 1
            state = "Processing"
        rows.append({
            "id": item.external_id,
            "time": _when(item),
            "customer": (item.player_name or "").strip(),
            "player": (item.username or "").strip(),
            "bank": _sheet_bank(item),
            "amount": f"{abs(item.amount):.2f}",
            "brand": item.brand.name,
            "status": item.status,
            "state": state,
        })
    return {"processing": processing, "written": written, "total": len(rows), "rows": rows}


def _unclaim_setting_rows(group: str, slot: int | None) -> list[GoogleSheetSetting]:
    rows = [
        row
        for row in GoogleSheetSetting.objects.filter(group=group, slot__in=SHEET_SLOTS).order_by("slot")
        if normalize_google_sheet_id(row.sheet_url)
    ]
    if slot is not None:
        rows = [row for row in rows if row.slot == slot]
    open_rows = [row for row in rows if not row.blocked]
    return open_rows or rows


def _read_unclaim_group(group: str, slot: int | None) -> dict:
    rows = _unclaim_setting_rows(group, slot)
    if not rows:
        return _unclaim_payload(None, [], [], "No Google Sheet is saved for this group.", ok=False)
    for row in rows:
        spreadsheet = _open_spreadsheet(normalize_google_sheet_id(row.sheet_url), row.group or "KABOOM77")
        worksheet = next(
            (item for item in _worksheets(spreadsheet) if str(item.title).strip().casefold() == "unclaim"),
            None,
        )
        if worksheet is None:
            continue
        columns, records = _unclaim_grid(worksheet.get("A1:N2000") or [])
        detail = "Showing the first 2000 rows." if len(records) >= 1990 else ""
        return _unclaim_payload(row, columns, records, detail)
    return _unclaim_payload(rows[0], [], [], "This Google Sheet has no UNCLAIM tab.")


def _unclaim_payload(row, columns: list[str], records: list[list[str]], detail: str, ok: bool = True) -> dict:
    return {
        "ok": ok and row is not None,
        "sheet": row.slot if row is not None else None,
        "sheet_name": (row.sheet_name or f"Google Sheet {row.slot}") if row is not None else "",
        "columns": columns,
        "rows": records,
        "detail": detail,
    }


def _unclaim_grid(values: list) -> tuple[list[str], list[list[str]]]:
    """First header row that names the bank columns, then each filled data row."""
    rows = [[str(cell).strip() for cell in (row or [])] for row in values]
    header_index = None
    for index, row in enumerate(rows[:8]):
        names = {cell.casefold() for cell in row if cell}
        if "bank" in names and ("customer" in names or "status" in names):
            header_index = index
            break
    if header_index is None:
        for index, row in enumerate(rows):
            if any(row):
                header_index = index
                break
    if header_index is None:
        return [], []
    used = rows[header_index:]
    width = 0
    for row in used:
        for index, cell in enumerate(row, start=1):
            if cell:
                width = max(width, index)
    if width == 0:
        return [], []
    header = used[0][:width]
    header += [""] * (width - len(header))
    # The UNCLAIM list ends at STAFF. Columns after that are the sheet's own totals.
    staff_at = next((index for index, name in enumerate(header) if name.casefold() == "staff"), None)
    if staff_at is not None:
        width = staff_at + 1
        header = header[:width]
    if header and header[0].casefold().replace(" ", "") in {"sheet", "sheetname"}:
        header[0] = "sheet"
    if len(header) > 1 and not header[1]:
        header[1] = "name"
    records = []
    for row in used[1:]:
        cells = row[:width]
        cells += [""] * (width - len(cells))
        if any(cells):
            records.append(cells)
    return header, records
