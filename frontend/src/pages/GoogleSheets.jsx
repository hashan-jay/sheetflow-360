import { useEffect, useState } from "react";
import { api } from "../api";
import { DateField, lockPageScroll, today } from "./Dashboard";

function emptySheets() {
  return [1, 2, 3].map((slot) => ({
    slot,
    sheet_url: "",
    sheet_name: "",
    blocked: false,
    auto_sync: true,
    deposit_start_row: "105",
    deposit_end_row: "",
    withdraw_start_row: "1000",
    withdraw_end_row: "",
    deposits_enabled: true,
    withdrawals_enabled: true,
  }));
}

function sheetsFromStatus(sheet) {
  const incoming = Array.isArray(sheet?.sheets) ? sheet.sheets : [];
  return emptySheets().map((blank) => {
    const found = incoming.find((item) => Number(item.slot) === blank.slot);
    if (found) {
      return {
        slot: blank.slot,
        sheet_url: found.sheet_url || "",
        sheet_name: found.sheet_name || "",
        blocked: Boolean(found.blocked),
        auto_sync: found.auto_sync !== false,
        deposit_start_row: String(found.deposit_start_row || 105),
        deposit_end_row: found.deposit_end_row ? String(found.deposit_end_row) : "",
        withdraw_start_row: String(found.withdraw_start_row || 1000),
        withdraw_end_row: found.withdraw_end_row ? String(found.withdraw_end_row) : "",
        deposits_enabled: found.deposits_enabled !== false,
        withdrawals_enabled: found.withdrawals_enabled !== false,
      };
    }
    if (blank.slot === 1) {
      return {
        slot: 1,
        sheet_url: sheet?.sheet_url || "",
        sheet_name: sheet?.sheet_name || "",
        blocked: Boolean(sheet?.blocked),
        auto_sync: sheet?.auto_sync !== false,
        deposit_start_row: String(sheet?.deposit_start_row || 105),
        deposit_end_row: sheet?.deposit_end_row ? String(sheet.deposit_end_row) : "",
        withdraw_start_row: String(sheet?.withdraw_start_row || 1000),
        withdraw_end_row: sheet?.withdraw_end_row ? String(sheet.withdraw_end_row) : "",
        deposits_enabled: sheet?.deposits_enabled !== false,
        withdrawals_enabled: sheet?.withdrawals_enabled !== false,
      };
    }
    return blank;
  });
}

function rowNumbersValid(sheet) {
  const depositNumber = Number(sheet.deposit_start_row);
  const withdrawNumber = Number(sheet.withdraw_start_row);
  const depositEnd = String(sheet.deposit_end_row || "").trim();
  const withdrawEnd = String(sheet.withdraw_end_row || "").trim();
  const depositEndNumber = depositEnd ? Number(depositEnd) : withdrawNumber - 1;
  const withdrawEndNumber = withdrawEnd ? Number(withdrawEnd) : withdrawNumber;
  return Number.isInteger(depositNumber)
    && Number.isInteger(withdrawNumber)
    && Number.isInteger(depositEndNumber)
    && Number.isInteger(withdrawEndNumber)
    && depositNumber >= 2
    && withdrawNumber <= 1000000
    && depositNumber <= depositEndNumber
    && depositEndNumber < withdrawNumber
    && withdrawEndNumber >= withdrawNumber
    && withdrawEndNumber <= 1000000;
}

function ClearSheetConfirm({ busy, onYes, onNo }) {
  useEffect(() => lockPageScroll(), []);

  useEffect(() => {
    function onKey(event) {
      if (event.key === "Escape" && !busy) onNo();
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [busy, onNo]);

  return (
    <div
      className="modal-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) onNo();
      }}
    >
      <div className="modal logout-dialog" role="dialog" aria-modal="true" aria-labelledby="clear-sheet-title">
        <h2 id="clear-sheet-title">Are you sure to Clear this Google Sheet from the system. Clearing the Link will disconnect the access with the Google Sheet writing!</h2>
        <div className="logout-actions">
          <button type="button" className="modal-close" onClick={onNo} disabled={busy}>No</button>
          <button type="button" className="logout-yes" onClick={onYes} disabled={busy}>{busy ? "Clearing…" : "Yes"}</button>
        </div>
      </div>
    </div>
  );
}

export default function GoogleSheets({ group = "KABOOM77", onLog, statusLog = [], statusBox = null }) {
  const [date, setDate] = useState(today);
  const [sheets, setSheets] = useState(() => emptySheets());
  const [rowsBusy, setRowsBusy] = useState(0);
  const [sheetNote, setSheetNote] = useState("");
  const [sheetNoteOk, setSheetNoteOk] = useState(false);
  const [sheetBusy, setSheetBusy] = useState(0);
  const [sheetSyncing, setSheetSyncing] = useState(0);
  const [sheetBlocking, setSheetBlocking] = useState(0);
  const [sheetClearing, setSheetClearing] = useState(0);
  const [confirmClear, setConfirmClear] = useState(0);
  const [sheetAuto, setSheetAuto] = useState(0);
  const [sheetWrites, setSheetWrites] = useState("");

  useEffect(() => {
    api(`/api/google-sheet/?group=${encodeURIComponent(group)}`)
      .then((sheet) => {
        setSheets(sheetsFromStatus(sheet));
        setSheetNote(sheet.last_error || "");
        setSheetNoteOk(!sheet.last_error);
      })
      .catch(() => {});
  }, [group]);

  useEffect(() => {
    if (!sheetNote || !onLog) return;
    onLog({ text: sheetNote, level: sheetNoteOk ? "info" : "error", key: `sheet-note:${sheetNote}` });
  }, [sheetNote, sheetNoteOk, onLog]);

  function updateSheetRow(slot, field, value) {
    setSheets((current) => current.map((item) => (item.slot === slot ? { ...item, [field]: value.replace(/[^\d]/g, "") } : item)));
  }

  async function saveStartRows(event, slot) {
    event.preventDefault();
    const current = sheets.find((item) => item.slot === slot);
    setRowsBusy(slot);
    setSheetNote("");
    setSheetNoteOk(false);
    try {
      const saved = await api("/api/google-sheet/", {
        method: "POST",
        body: {
          slot,
          deposit_start_row: String(current?.deposit_start_row || "105").trim(),
          deposit_end_row: String(current?.deposit_end_row || "").trim(),
          withdraw_start_row: String(current?.withdraw_start_row || "1000").trim(),
          withdraw_end_row: String(current?.withdraw_end_row || "").trim(),
          group,
        },
      });
      setSheets(sheetsFromStatus(saved));
      const savedSheet = (saved.sheets || []).find((item) => item.slot === slot) || saved;
      setSheetNote(`Saved Google Sheet ${slot}. Deposits use rows ${savedSheet.deposit_start_row}–${savedSheet.deposit_end_row || Number(savedSheet.withdraw_start_row) - 1}. Withdrawals start at row ${savedSheet.withdraw_start_row}.`);
      setSheetNoteOk(true);
    } catch (err) {
      setSheetNote(err.message);
      setSheetNoteOk(false);
    } finally {
      setRowsBusy(0);
    }
  }

  async function syncSheet(slot) {
    setSheetSyncing(slot);
    setSheetNote("");
    setSheetNoteOk(false);
    try {
      const result = await api("/api/google-sheet/sync/", { method: "POST", body: { date, slot, group } });
      setSheetNote(result.detail || `Google Sheet ${slot} sync finished.`);
      setSheetNoteOk(Boolean(result.ok));
    } catch (err) {
      setSheetNote(err.message);
      setSheetNoteOk(false);
    } finally {
      setSheetSyncing(0);
    }
  }

  async function setAutoSync(slot, enabled) {
    setSheetAuto(slot);
    setSheetNote("");
    setSheetNoteOk(false);
    try {
      const saved = await api("/api/google-sheet/auto-sync/", { method: "POST", body: { slot, auto_sync: enabled, group } });
      setSheets(sheetsFromStatus(saved));
      setSheetNote(enabled
        ? `Google Sheet ${slot} Auto Sync is on. New transactions are written as they arrive.`
        : `Google Sheet ${slot} Auto Sync is off. Use Sync with Google Sheet to send transactions.`);
      setSheetNoteOk(true);
    } catch (err) {
      setSheetNote(err.message);
      setSheetNoteOk(false);
    } finally {
      setSheetAuto(0);
    }
  }

  async function setRowWriting(slot, kind, enabled) {
    setSheetWrites(`${slot}-${kind}`);
    setSheetNote("");
    setSheetNoteOk(false);
    const body = { slot, group };
    if (kind === "deposits") body.deposits_enabled = enabled;
    else body.withdrawals_enabled = enabled;
    const label = kind === "deposits" ? "Deposits" : "Withdrawals";
    try {
      const saved = await api("/api/google-sheet/writes/", { method: "POST", body });
      setSheets(sheetsFromStatus(saved));
      setSheetNote(enabled
        ? `${label} on Google Sheet ${slot} will be written again.`
        : `${label} on Google Sheet ${slot} are disabled. No new ${label.toLowerCase()} will be written to that sheet.`);
      setSheetNoteOk(true);
    } catch (err) {
      setSheetNote(err.message);
      setSheetNoteOk(false);
    } finally {
      setSheetWrites("");
    }
  }

  async function blockSheet(slot, blocked) {
    setSheetBlocking(slot);
    setSheetNote("");
    setSheetNoteOk(false);
    try {
      const saved = await api("/api/google-sheet/block/", { method: "POST", body: { slot, blocked, group } });
      setSheets(sheetsFromStatus(saved));
      setSheetNote(blocked ? `Google Sheet ${slot} is blocked. Writing is paused.` : `Google Sheet ${slot} is unblocked. Writing is live again.`);
      setSheetNoteOk(true);
    } catch (err) {
      setSheetNote(err.message);
      setSheetNoteOk(false);
    } finally {
      setSheetBlocking(0);
    }
  }

  async function clearSheet(slot) {
    setSheetClearing(slot);
    setSheetNote("");
    setSheetNoteOk(false);
    try {
      const saved = await api("/api/google-sheet/clear/", { method: "POST", body: { slot, group } });
      setSheets(sheetsFromStatus(saved));
      setSheetNote(`Google Sheet ${slot} link was cleared. Paste a new link and save it.`);
      setSheetNoteOk(true);
      setConfirmClear(0);
    } catch (err) {
      setSheetNote(err.message);
      setSheetNoteOk(false);
    } finally {
      setSheetClearing(0);
    }
  }

  function updateSheetUrl(slot, value) {
    setSheets((current) => current.map((item) => (item.slot === slot ? { ...item, sheet_url: value, sheet_name: value.trim() === item.sheet_url.trim() ? item.sheet_name : "" } : item)));
  }

  async function saveSheet(event, slot) {
    event.preventDefault();
    const current = sheets.find((item) => item.slot === slot);
    setSheetBusy(slot);
    setSheetNote("");
    setSheetNoteOk(false);
    try {
      const saved = await api("/api/google-sheet/", {
        method: "POST",
        body: { sheet_url: (current?.sheet_url || "").trim(), slot, group },
      });
      setSheets(sheetsFromStatus(saved));
      const savedSheet = (saved.sheets || []).find((item) => item.slot === slot);
      if (savedSheet?.last_error) {
        setSheetNote(savedSheet.last_error);
        setSheetNoteOk(false);
      } else if (saved.written_now) {
        setSheetNote(`Wrote ${saved.written_now} rows.`);
        setSheetNoteOk(true);
      } else {
        setSheetNote(`Saved Google Sheet ${slot}. Completed deposits and withdrawals for each date go on that day's numbered tab.`);
        setSheetNoteOk(true);
      }
    } catch (err) {
      setSheetNote(err.message);
      setSheetNoteOk(false);
    } finally {
      setSheetBusy(0);
    }
  }

  return (
    <section className="writer settings-sheets" aria-label="Google Sheets">
      <div className="sheet-sync-row">
        <div className="page-controls">
          <DateField value={date} onChange={setDate} label="Sync date" />
        </div>
        <div className="status-log settings-status-log" ref={statusBox} role="log" aria-live="polite" aria-label="Status log">
          {statusLog.length === 0 && <p className="is-info">Waiting for the status log.</p>}
          {statusLog.map((line) => (
            <p key={line.key || line.text} className={line.level === "error" ? "is-error" : line.level === "live" ? "is-live" : "is-info"}>
              {`[${line.at}] ${line.text}`}
            </p>
          ))}
        </div>
      </div>
      {sheets.map((sheet) => {
        const link = sheet.sheet_url.trim();
        const busyHere = sheetBusy === sheet.slot || sheetSyncing === sheet.slot || sheetBlocking === sheet.slot || sheetAuto === sheet.slot;
        return (
          <form
            key={sheet.slot}
            className={sheet.blocked ? "sheet-url is-blocked" : "sheet-url"}
            onSubmit={(event) => saveSheet(event, sheet.slot)}
          >
            <div className="writer-label">
              <label htmlFor={`sheet-url-${sheet.slot}`}>
                {sheet.sheet_name ? <strong className="sheet-heading">{sheet.sheet_name}</strong> : null}
                <span>Google Sheet {sheet.slot}</span>
              </label>
              <span className={sheet.blocked ? "sheet-status paused" : sheet.auto_sync ? "sheet-status live" : "sheet-status manual"}>{sheet.blocked ? "Writing paused" : sheet.auto_sync ? "Auto Sync on" : "Manual sync only"}</span>
            </div>
            <div className="sheet-url-row">
              <input
                id={`sheet-url-${sheet.slot}`}
                type="url"
                inputMode="url"
                spellCheck={false}
                autoComplete="off"
                value={sheet.sheet_url}
                placeholder="Paste the Google Sheet link"
                disabled={sheet.blocked}
                onChange={(event) => updateSheetUrl(sheet.slot, event.target.value)}
              />
              {link && (
                <a className="sheet-open" href={link} target="_blank" rel="noreferrer">Open</a>
              )}
            </div>
            <div className="sheet-actions">
              <button type="submit" disabled={sheet.blocked || busyHere || !link}>{sheetBusy === sheet.slot ? "Saving…" : "Save"}</button>
              <button
                type="button"
                className="sheet-sync"
                onClick={() => syncSheet(sheet.slot)}
                disabled={busyHere || sheetBusy !== 0 || sheetSyncing !== 0 || rowsBusy !== 0 || !link}
                aria-busy={sheetSyncing === sheet.slot}
              >
                {sheetSyncing === sheet.slot ? "Syncing…" : "Sync with Google Sheet"}
              </button>
              <button
                type="button"
                className={sheet.auto_sync ? "sheet-auto on" : "sheet-auto off"}
                onClick={() => setAutoSync(sheet.slot, !sheet.auto_sync)}
                disabled={busyHere || sheetAuto !== 0 || !link}
                aria-pressed={sheet.auto_sync}
              >
                {sheetAuto === sheet.slot ? "Saving…" : sheet.auto_sync ? "Auto Sync : ON" : "Auto Sync : OFF"}
              </button>
              <button
                type="button"
                className={sheet.blocked ? "sheet-unblock" : "sheet-block"}
                onClick={() => blockSheet(sheet.slot, !sheet.blocked)}
                disabled={busyHere || sheetBlocking !== 0 || !link}
              >
                {sheetBlocking === sheet.slot ? "Saving…" : sheet.blocked ? "Unblock Sheet" : "Block Sheet"}
              </button>
              {sheet.blocked && link && (
                <button
                  type="button"
                  className="sheet-clear"
                  onClick={() => setConfirmClear(sheet.slot)}
                  disabled={busyHere || sheetClearing !== 0 || !link}
                >
                  {sheetClearing === sheet.slot ? "Clearing…" : "Clear Sheet"}
                </button>
              )}
            </div>
            <div className="sheet-starts">
              <div className="sheet-row-pair is-deposit">
                <button
                  type="button"
                  className={sheet.deposits_enabled ? "row-write" : "row-write is-stopped"}
                  onClick={() => setRowWriting(sheet.slot, "deposits", !sheet.deposits_enabled)}
                  disabled={sheetWrites !== "" || !link}
                  aria-pressed={!sheet.deposits_enabled}
                >
                  {sheetWrites === `${sheet.slot}-deposits` ? "Saving…" : sheet.deposits_enabled ? "Disable" : "Enable"}
                </button>
                <label className={rowNumbersValid(sheet) ? "" : "is-invalid"}>
                  Deposits from
                  <input
                    inputMode="numeric"
                    aria-label={`Google Sheet ${sheet.slot} deposit start row`}
                    value={sheet.deposit_start_row}
                    disabled={sheet.blocked}
                    onChange={(event) => updateSheetRow(sheet.slot, "deposit_start_row", event.target.value)}
                  />
                </label>
                <label className={rowNumbersValid(sheet) ? "" : "is-invalid"}>
                  Deposits to
                  <input
                    inputMode="numeric"
                    aria-label={`Google Sheet ${sheet.slot} deposit end row`}
                    value={sheet.deposit_end_row}
                    placeholder={String(Number(sheet.withdraw_start_row || 1000) - 1)}
                    disabled={sheet.blocked}
                    onChange={(event) => updateSheetRow(sheet.slot, "deposit_end_row", event.target.value)}
                  />
                </label>
              </div>
              <div className="sheet-row-pair is-withdraw">
                <button
                  type="button"
                  className={sheet.withdrawals_enabled ? "row-write" : "row-write is-stopped"}
                  onClick={() => setRowWriting(sheet.slot, "withdrawals", !sheet.withdrawals_enabled)}
                  disabled={sheetWrites !== "" || !link}
                  aria-pressed={!sheet.withdrawals_enabled}
                >
                  {sheetWrites === `${sheet.slot}-withdrawals` ? "Saving…" : sheet.withdrawals_enabled ? "Disable" : "Enable"}
                </button>
                <label className={rowNumbersValid(sheet) ? "" : "is-invalid"}>
                  Withdrawals from
                  <input
                    inputMode="numeric"
                    aria-label={`Google Sheet ${sheet.slot} withdraw start row`}
                    value={sheet.withdraw_start_row}
                    disabled={sheet.blocked}
                    onChange={(event) => updateSheetRow(sheet.slot, "withdraw_start_row", event.target.value)}
                  />
                </label>
                <label className={rowNumbersValid(sheet) ? "" : "is-invalid"}>
                  Withdrawals to
                  <input
                    inputMode="numeric"
                    aria-label={`Google Sheet ${sheet.slot} withdraw end row`}
                    value={sheet.withdraw_end_row}
                    placeholder="Last row"
                    disabled={sheet.blocked}
                    onChange={(event) => updateSheetRow(sheet.slot, "withdraw_end_row", event.target.value)}
                  />
                </label>
              </div>
              <button type="button" className="sheet-save-rows" onClick={(event) => saveStartRows(event, sheet.slot)} disabled={sheet.blocked || rowsBusy !== 0 || sheetSyncing !== 0 || !rowNumbersValid(sheet)}>
                {rowsBusy === sheet.slot ? "Saving…" : "Save rows"}
              </button>
              <p className="sheet-start-hint">
                {rowNumbersValid(sheet)
                  ? `${sheet.deposits_enabled ? `Deposits use empty rows ${Number(sheet.deposit_start_row)}–${Number(sheet.deposit_end_row || Number(sheet.withdraw_start_row) - 1)}` : "Deposits are disabled"}. ${sheet.withdrawals_enabled ? `Withdrawals use rows ${Number(sheet.withdraw_start_row)}${sheet.withdraw_end_row ? `–${Number(sheet.withdraw_end_row)}` : " downward"}` : "Withdrawals are disabled"}.`
                  : "Enter whole numbers from 2 to 1000000. Deposits must start above withdrawals."}
              </p>
            </div>
          </form>
        );
      })}
      {confirmClear !== 0 && (
        <ClearSheetConfirm
          busy={sheetClearing === confirmClear}
          onYes={() => clearSheet(confirmClear)}
          onNo={() => {
            if (sheetClearing === 0) setConfirmClear(0);
          }}
        />
      )}
    </section>
  );
}
