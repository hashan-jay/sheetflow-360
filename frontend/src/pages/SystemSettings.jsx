import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { lockPageScroll } from "./Dashboard";
import GoogleSheets from "./GoogleSheets";

const EMPTY_BRAND = { name: "", domain: "", access_id: "", merchant_id: "", token: "" };

export default function SystemSettings({ group = "KABOOM77" }) {
  const [groups, setGroups] = useState([]);
  const [drafts, setDrafts] = useState({});
  const [files, setFiles] = useState({});
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [editing, setEditing] = useState(null);
  const [removing, setRemoving] = useState(null);
  const [openGroup, setOpenGroup] = useState("");
  const [unlock, setUnlock] = useState("");
  const [adminUser, setAdminUser] = useState("");
  const [adminPassword, setAdminPassword] = useState("");
  const [unlockError, setUnlockError] = useState("");
  const [unlockBusy, setUnlockBusy] = useState(false);
  const [statusLog, setStatusLog] = useState([]);
  const statusSeen = useRef(new Set());
  const statusBox = useRef(null);

  function addLog(entry) {
    if (!entry?.text) return;
    const at = entry.at || new Intl.DateTimeFormat("sv-SE", {
      timeZone: "Australia/Sydney",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    }).format(new Date());
    if (entry.event) {
      setStatusLog((current) => [...current, { ...entry, key: `event:${Date.now()}:${entry.text}`, at }].slice(-200));
      return;
    }
    const key = entry.key || entry.text;
    if (statusSeen.current.has(key)) return;
    statusSeen.current.add(key);
    setStatusLog((current) => [...current, { ...entry, key, at }].slice(-200));
  }

  useEffect(() => {
    statusSeen.current = new Set();
    setStatusLog([]);
    setOpenGroup("");
  }, [group]);

  async function confirmUnlock() {
    setUnlockBusy(true);
    setUnlockError("");
    try {
      await api("/api/auth/verify/", {
        method: "POST",
        body: { username: adminUser.trim(), password: adminPassword },
      });
      setOpenGroup(unlock);
      setUnlock("");
      setAdminPassword("");
      addLog({ text: `Opened API settings for ${unlock}.`, level: "info", event: true });
    } catch (err) {
      setUnlockError(err.message);
    } finally {
      setUnlockBusy(false);
    }
  }

  useEffect(() => {
    let stopped = false;
    async function load() {
      try {
        const body = await api(`/api/status-log/?group=${encodeURIComponent(group)}`);
        if (stopped) return;
        for (const line of body.lines || []) addLog(line);
      } catch (err) {
        if (!stopped) addLog({ key: `settings-client:${err.message}`, text: err.message, level: "error" });
      }
    }
    load();
    const timer = window.setInterval(load, 4000);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [group]);

  useEffect(() => {
    const box = statusBox.current;
    if (!box) return;
    const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 48;
    if (nearBottom) box.scrollTop = box.scrollHeight;
  }, [statusLog]);

  useEffect(() => {
    let stopped = false;
    function load() {
      api(`/api/system-settings/?group=${encodeURIComponent(group)}`)
        .then((body) => {
          if (!stopped) setGroups(body.groups || []);
        })
        .catch((err) => {
          if (!stopped) {
            setError(err.message);
            addLog({ text: err.message, level: "error", event: true });
          }
        });
    }
    load();
    const timer = window.setInterval(load, 8000);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [group]);

  useEffect(() => {
    setFiles((current) => {
      const next = { ...current };
      for (const item of groups) {
        if (next[item.code] === undefined) next[item.code] = item.credentials_file || "";
      }
      return next;
    });
    setDrafts((current) => {
      const next = { ...current };
      for (const item of groups) {
        if (!next[item.code]) next[item.code] = { ...EMPTY_BRAND };
      }
      return next;
    });
  }, [groups]);

  function applyGroups(next) {
    setGroups(next);
    const fileMap = {};
    const draftMap = {};
    for (const group of next) {
      fileMap[group.code] = group.credentials_file || "";
      draftMap[group.code] = { ...EMPTY_BRAND };
    }
    setFiles(fileMap);
    setDrafts(draftMap);
  }

  async function save(code, brand) {
    setBusy(code);
    setError("");
    setMessage("");
    try {
      const saved = await api("/api/system-settings/", {
        method: "POST",
        body: { group: code, brand },
      });
      setGroups((current) => current.map((group) => (group.code === code ? saved : group)));
      setDrafts((current) => ({ ...current, [code]: { ...EMPTY_BRAND } }));
      const text = `${code} settings were saved.`;
      setMessage(text);
      addLog({ text, level: "info", event: true });
    } catch (err) {
      setError(err.message);
      addLog({ text: err.message, level: "error", event: true });
    } finally {
      setBusy("");
    }
  }

  async function saveEdit() {
    if (!editing) return;
    setBusy(editing.group);
    setError("");
    setMessage("");
    try {
      const saved = await api("/api/system-settings/", {
        method: "POST",
        body: {
          group: editing.group,
          brand: { ...editing, previous_name: editing.previous_name },
        },
      });
      setGroups((current) => current.map((group) => (group.code === editing.group ? saved : group)));
      setEditing(null);
      setMessage("API key was updated.");
      addLog({ text: "API key was updated.", level: "info", event: true });
    } catch (err) {
      setError(err.message);
      addLog({ text: err.message, level: "error", event: true });
    } finally {
      setBusy("");
    }
  }

  async function saveFile(code) {
    setBusy(code);
    setError("");
    setMessage("");
    try {
      const saved = await api("/api/system-settings/", {
        method: "POST",
        body: { group: code, credentials_file: (files[code] || "").trim() },
      });
      setGroups((current) => current.map((item) => (item.code === code ? saved : item)));
      setFiles((current) => ({ ...current, [code]: saved.credentials_file || "" }));
      const text = `Saved the JSON file name for ${code}.`;
      setMessage(text);
      addLog({ text, level: "info", event: true });
    } catch (err) {
      setError(err.message);
      addLog({ text: err.message, level: "error", event: true });
    } finally {
      setBusy("");
    }
  }

  async function confirmDelete() {
    if (!removing) return;
    setBusy(removing.group);
    setError("");
    setMessage("");
    try {
      const saved = await api("/api/system-settings/", {
        method: "DELETE",
        body: { group: removing.group, name: removing.name },
      });
      setGroups((current) => current.map((group) => (group.code === removing.group ? saved : group)));
      setRemoving(null);
      setMessage("API key was deleted.");
      addLog({ text: "API key was deleted.", level: "info", event: true });
    } catch (err) {
      setError(err.message);
      addLog({ text: err.message, level: "error", event: true });
      setRemoving(null);
    } finally {
      setBusy("");
    }
  }

  return (
    <main className="settings-page">
      <header className="users-head">
        <div>
          <h2>System Settings</h2>
          <p>Google Sheets, Google account, and brand API keys for {group}.</p>
        </div>
      </header>
      <GoogleSheets group={group} onLog={addLog} statusLog={statusLog} statusBox={statusBox} />
      <div className="settings-groups">
        {groups.map((item) => (
          openGroup === item.code ? (
            <GroupCard
              key={item.code}
              group={item}
              email={files[item.code] || ""}
              draft={drafts[item.code] || EMPTY_BRAND}
              busy={busy === item.code}
              onEmail={(value) => setFiles((current) => ({ ...current, [item.code]: value }))}
              onDraft={(draft) => setDrafts((current) => ({ ...current, [item.code]: draft }))}
              onSave={save}
              onSaveFile={saveFile}
              onEdit={(brand) => setEditing({ ...brand, group: item.code, previous_name: brand.name })}
              onDelete={(brand) => setRemoving({ name: brand.name, group: item.code })}
            />
          ) : (
            <section key={item.code} className="settings-group is-collapsed">
              <div>
                <header>
                  <h3>Critical Settings</h3>
                  <span>Locked</span>
                </header>
              </div>
              <button
                type="button"
                className="primary"
                onClick={() => { setUnlockError(""); setAdminUser(""); setAdminPassword(""); setUnlock(item.code); }}
              >
                Open section
              </button>
            </section>
          )
        ))}
      </div>
      {unlock && (
        <KeyDialog
          className="credential-dialog"
          title="Open Critical Settings"
          busy={unlockBusy}
          onCancel={() => { if (!unlockBusy) { setUnlock(""); setAdminPassword(""); } }}
          saveLabel="Open"
          onSave={confirmUnlock}
        >
          <label>
            Username
            <input value={adminUser} autoComplete="username" onChange={(event) => setAdminUser(event.target.value)} />
          </label>
          <label>
            Password
            <input type="password" value={adminPassword} autoComplete="current-password" onChange={(event) => setAdminPassword(event.target.value)} />
          </label>
          {unlockError && <p className="sheet-url-note is-error">{unlockError}</p>}
        </KeyDialog>
      )}
      {editing && (
        <KeyDialog
          title={`Edit ${editing.previous_name}`}
          busy={busy === editing.group}
          onCancel={() => { if (!busy) setEditing(null); }}
          onSave={saveEdit}
        >
          <label>
            Brand name
            <input value={editing.name} onChange={(event) => setEditing({ ...editing, name: event.target.value })} />
          </label>
          <label>
            API domain
            <input value={editing.domain} onChange={(event) => setEditing({ ...editing, domain: event.target.value })} />
          </label>
          <label>
            Access ID
            <input value={editing.access_id} onChange={(event) => setEditing({ ...editing, access_id: event.target.value })} />
          </label>
          <label>
            Merchant ID
            <input value={editing.merchant_id} onChange={(event) => setEditing({ ...editing, merchant_id: event.target.value })} />
          </label>
          <label>
            Token
            <input value={editing.token} onChange={(event) => setEditing({ ...editing, token: event.target.value })} />
          </label>
        </KeyDialog>
      )}
      {removing && (
        <ConfirmDelete
          busy={busy === removing.group}
          onYes={confirmDelete}
          onNo={() => { if (!busy) setRemoving(null); }}
        />
      )}
    </main>
  );
}

function GroupCard({ group, email, draft, busy, onEmail, onDraft, onSave, onSaveFile, onEdit, onDelete }) {
  const savedName = group.credentials_file || "";
  const typed = email.trim();
  const showStatus = savedName && typed === savedName;
  return (
    <section className="settings-group">
      <header>
        <h3>Critical Settings</h3>
        <span>{group.live ? "Live group" : "Saved only, not writing yet"}</span>
      </header>
      <form
        className="settings-file"
        onSubmit={(event) => {
          event.preventDefault();
          if (!busy && typed) onSaveFile(group.code);
        }}
      >
        <label>
          JSON file name
          <input value={email} onChange={(event) => onEmail(event.target.value)} placeholder="betmeth.json" />
        </label>
        <button type="submit" className="primary settings-file-save" disabled={busy || !typed}>
          {busy ? "Saving…" : "Save"}
        </button>
      </form>
      {(showStatus && (group.file_status === "found" || group.file_status === "missing")) && (
        <div className="settings-file-meta">
          {group.file_status === "found" && <p className="settings-file-found">FILE FOUND</p>}
          {group.file_status === "missing" && <p className="settings-file-missing">The file is missing.</p>}
          {group.file_status === "found" && group.google_email && (
            <p className="settings-account"><span>Google service account</span>{group.google_email}</p>
          )}
        </div>
      )}
      <div className="settings-split">
        <div className="settings-panel">
          <h4>Add a brand</h4>
          <div className="settings-form">
            <label>
              Brand name
              <input value={draft.name} onChange={(event) => onDraft({ ...draft, name: event.target.value })} />
            </label>
            <label>
              API domain
              <input value={draft.domain} onChange={(event) => onDraft({ ...draft, domain: event.target.value })} placeholder="https://brand.example" />
            </label>
            <label>
              Access ID
              <input value={draft.access_id} onChange={(event) => onDraft({ ...draft, access_id: event.target.value })} />
            </label>
            <label>
              Merchant ID
              <input value={draft.merchant_id} onChange={(event) => onDraft({ ...draft, merchant_id: event.target.value })} />
            </label>
            <label className="settings-span">
              Token
              <input value={draft.token} onChange={(event) => onDraft({ ...draft, token: event.target.value })} />
            </label>
            <button type="button" className="primary" disabled={busy} onClick={() => onSave(group.code, draft)}>
              {busy ? "Saving…" : "Save"}
            </button>
          </div>
        </div>
        <aside className="settings-saved" aria-label="Saved API keys">
          <h4>Saved API keys</h4>
          {group.brands.length === 0 ? (
            <p className="settings-empty">No brand API key is saved for this group yet.</p>
          ) : (
            group.brands.map((brand) => (
              <article key={brand.name}>
                <header>
                  <strong>{brand.name}</strong>
                  <span>{brand.active ? "Running" : "Saved"}</span>
                </header>
                {brand.error ? <p className="settings-api-error">{brand.error}</p> : null}
                <div className="settings-key-fields">
                  <p><span>Brand name</span>{brand.name}</p>
                  <p><span>API domain</span>{brand.domain || "—"}</p>
                  <p><span>Access ID</span>{brand.access_id || "—"}</p>
                  <p><span>Merchant ID</span>{brand.merchant_id || "—"}</p>
                  <p className="settings-span"><span>Token</span>{brand.token || "—"}</p>
                </div>
                <div className="settings-key-actions">
                  <button type="button" className="settings-edit" onClick={() => onEdit(brand)}>Edit</button>
                  <button type="button" className="settings-delete" onClick={() => onDelete(brand)}>Delete</button>
                </div>
              </article>
            ))
          )}
        </aside>
      </div>
    </section>
  );
}

function KeyDialog({ title, busy, onCancel, onSave, saveLabel = "Save", className = "", children }) {
  useEffect(() => lockPageScroll(), []);
  return (
    <div className="modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onCancel(); }}>
      <form
        className={`modal settings-dialog ${className}`.trim()}
        role="dialog"
        aria-modal="true"
        onSubmit={(event) => {
          event.preventDefault();
          if (!busy) onSave();
        }}
      >
        <h2>{title}</h2>
        <div className="settings-form">{children}</div>
        <div className="logout-actions">
          <button type="button" className="modal-close" onClick={onCancel} disabled={busy}>Cancel</button>
          <button type="submit" className="primary" disabled={busy}>{busy ? "Checking…" : saveLabel}</button>
        </div>
      </form>
    </div>
  );
}

function ConfirmDelete({ busy, onYes, onNo }) {
  useEffect(() => lockPageScroll(), []);
  return (
    <div className="modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onNo(); }}>
      <div className="modal logout-dialog" role="dialog" aria-modal="true">
        <h2>Do you really want to delete this API key?</h2>
        <div className="logout-actions">
          <button type="button" className="modal-close" onClick={onNo} disabled={busy}>No</button>
          <button type="button" className="logout-yes" onClick={onYes} disabled={busy}>Yes</button>
        </div>
      </div>
    </div>
  );
}
