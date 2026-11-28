"""Read-only lines for the dashboard status log. Nothing here writes or starts a job."""
from __future__ import annotations

import json

from django.db import connection
from django.db.utils import OperationalError
from django.utils import timezone

from brands.models import SYDNEY, BrandSync, GoogleSheetSetting, GroupSetting, Transaction
from brands.sheets import credentials_file_status, credentials_path, normalize_google_sheet_id


def _now() -> str:
    moment = timezone.now().astimezone(SYDNEY)
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def _line(key: str, level: str, text: str, at: str | None = None) -> dict:
    return {"key": key, "level": level, "at": at or _now(), "text": text}


def _ranges_ok(row: GoogleSheetSetting) -> bool:
    deposit = int(row.deposit_start_row or 0)
    withdraw = int(row.withdraw_start_row or 0)
    deposit_end = int(row.deposit_end_row or 0) or withdraw - 1
    withdraw_end = int(row.withdraw_end_row or 0) or withdraw
    return (
        deposit >= 2
        and withdraw <= 1_000_000
        and deposit <= deposit_end
        and deposit_end < withdraw
        and withdraw_end >= withdraw
        and withdraw_end <= 1_000_000
    )


def _sheet_problem(label: str, message: str) -> str:
    text = message.lower()
    if "service account key is missing" in text or "no such file" in text:
        return message
    if any(word in text for word in ("permission", "403", "forbidden", "caller does not have")):
        return (
            f"{label} is not shared with the Google service account, "
            "so this system cannot write to that sheet."
        )
    if any(word in text for word in ("not found", "404", "unable to parse", "invalid")):
        return f"{label} is not a valid Google Sheet. Check the link saved in System Settings."
    if "service account" in text or "json" in text or "no such file" in text:
        return f"{label} could not be opened because the Google service account JSON file is missing or incorrect."
    return f"{label} reported an error: {message[:220]}"


def _credential_lines(group: str, at: str) -> list[dict]:
    setting = GroupSetting.objects.filter(code=group).first()
    filename = (setting.credentials_file if setting else "") or ""
    filename = filename.strip()
    if not filename:
        return [_line(
            f"json-missing:{group}",
            "error",
            f"No JSON file path is saved for {group}. Enter the Google service account file name in System Settings.",
            at,
        )]
    status = credentials_file_status(filename)
    if status != "found":
        return [_line(
            f"json-missing:{group}:{filename}",
            "error",
            f"The JSON file {filename} was not found. Enter the correct service account file name in System Settings.",
            at,
        )]
    path = credentials_path(group)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return [_line(
            f"json-invalid:{group}:{filename}",
            "error",
            f"The JSON file {filename} is not a valid Google service account key.",
            at,
        )]
    if not isinstance(payload, dict) or not str(payload.get("client_email") or "").strip():
        return [_line(
            f"json-invalid:{group}:{filename}",
            "error",
            f"The JSON file {filename} does not contain a Google service account email.",
            at,
        )]
    email = str(payload["client_email"]).strip()
    return [_line(
        f"json-ok:{group}:{filename}",
        "info",
        f"Google service account {email} is loaded from {filename}.",
        at,
    )]


def collect_status(group: str, day, brand: str = "") -> list[dict]:
    at = _now()
    try:
        connection.ensure_connection()
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except (OperationalError, Exception):
        return [_line(
            "postgres-down",
            "error",
            "PostgreSQL is not active. Activate the database and run the system again.",
            at,
        )]

    lines = [_line("postgres-up", "info", "PostgreSQL is active.", at)]
    lines.extend(_credential_lines(group, at))

    sheets = list(GoogleSheetSetting.objects.filter(group=group, slot__in=(1, 2, 3)).order_by("slot"))
    active_sheets = []
    for row in sheets:
        label = (row.sheet_name or "").strip() or f"Google Sheet {row.slot}"
        url = (row.sheet_url or "").strip()
        if not url:
            lines.append(_line(
                f"sheet-empty:{group}:{row.slot}",
                "info",
                f"{label} has no Google Sheet link saved.",
                at,
            ))
            continue
        if not normalize_google_sheet_id(url):
            lines.append(_line(
                f"sheet-bad-link:{group}:{row.slot}",
                "error",
                f"{label} does not contain a valid Google Sheet link.",
                at,
            ))
            continue
        active_sheets.append(row)
        if not _ranges_ok(row):
            lines.append(_line(
                f"rows-invalid:{group}:{row.slot}:{row.deposit_start_row}:{row.deposit_end_row}:{row.withdraw_start_row}:{row.withdraw_end_row}",
                "error",
                f"Deposit and withdrawal rows on {label} are not a valid range. Deposits must start at row 2 or later and finish before withdrawals.",
                at,
            ))
        error = (row.last_error or "").strip()
        if error:
            lines.append(_line(
                f"sheet-error:{group}:{row.slot}:{error[:180]}",
                "error",
                _sheet_problem(label, error),
                at,
            ))
        elif row.blocked:
            lines.append(_line(
                f"sheet-blocked:{group}:{row.slot}",
                "info",
                f"{label} is blocked, so live writing is paused.",
                at,
            ))
        elif row.auto_sync:
            lines.append(_line(
                f"sheet-live:{group}:{row.slot}",
                "live",
                f"{label} auto sync is on. Completed rows are written as they arrive.",
                at,
            ))
        else:
            lines.append(_line(
                f"sheet-manual:{group}:{row.slot}",
                "info",
                f"{label} auto sync is off. Rows are written only when Sync with Google Sheet is used.",
                at,
            ))

    if active_sheets:
        pending = list(
            Transaction.objects.filter(
                txn_date=day,
                status="COMPLETED",
                type__in=["DEPOSIT", "WITHDRAW"],
            Transaction.objects            .filter(
                txn_date=day,
                status="COMPLETED",
                type__in=["DEPOSIT", "WITHDRAW"],
                brand__is_active=True,
                brand__group=group,
                **({"brand__name": brand_name} if brand_name else {}),
        shown = 0
            .select_related("brand")
        for item in pending:
            exported = {export.slot for export in item.sheet_exports.all()}
            for row in active_sheets:
                if row.slot in exported or row.blocked:
                    continue
                if item.type == "DEPOSIT" and not row.deposits_enabled:
                    continue
                if item.type == "WITHDRAW" and not row.withdrawals_enabled:
                    continue
                label = (row.sheet_name or "").strip() or f"Google Sheet {row.slot}"
                lines.append(_line(
                    f"unwritten:{day.isoformat()}:{item.external_id}:{row.slot}",
                    "error",
                    f"Transaction {item.external_id} has not been written to {label}.",
                    at,
                ))
                shown += 1
                    f"Transaction {item.external_id} for {item.brand.name} has not been written to {label}.",
                    break
            if shown >= 40:
                break
        del missing

    for sync in BrandSync.objects.filter(day=day, brand__group=group).select_related("brand"):
        message = (sync.message or "").strip()

    syncs = BrandSync.objects.filter(day=day, brand__group=group).select_related("brand")
    if brand_name:
        syncs = syncs.filter(brand__name=brand_name)
    for sync in syncs:
                "live",
                f"{sync.brand.name} is live for {day.isoformat()} with {sync.row_count} saved rows.",
                at,
            ))
            continue
        lowered = message.lower()
        if any(word in lowered for word in ("error", "fail", "timeout", "refused", "not reachable", "exception")):
            lines.append(_line(
                f"sync-error:{sync.brand_id}:{day.isoformat()}:{message[:160]}",
                "error",
                f"{sync.brand.name} could not finish the live read: {message[:220]}",
                at,
            ))
        else:
            lines.append(_line(
                f"sync-note:{sync.brand_id}:{day.isoformat()}:{message[:160]}",
                "info",
                f"{sync.brand.name}: {message[:220]}",
                at,
            ))

    if len(lines) == 1:
        lines.append(_line("idle", "info", "No live errors are reported.", at))
    return lines
