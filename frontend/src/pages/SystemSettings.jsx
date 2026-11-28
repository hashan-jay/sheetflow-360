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
  const [statusLog, setStatusLog] = useState([]);
  const statusSeen = useRef(new Set());
  const statusBox = useRef(null);

  function addLog(entry) {
    if (!entry?.text || statusSeen.current.has(entry.key || entry.text)) return;
    statusSeen.current.add(entry.key || entry.text);
    const at = entry.at || new Date().toLocaleString("sv-SE").replace("T", " ");
    setStatusLog((current) => [...current, { ...entry, at }].slice(-200));
  }

  useEffect(() => {
    statusSeen.current = new Set();
    setStatusLog([]);
  }, [group]);

  useEffect(() => {
    if (error) addLog({ key: `settings-error:${error}`, text: error, level: "error" });
  }, [error]);

  useEffect(() => {
    if (message) addLog({ key: `settings-ok:${message}`, text: message, level: "info" });
  }, [message]);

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
          if (!stopped) setError(err.message);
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
      setMessage(`${code} settings were saved.`);
    } catch (err) {
      setError(err.message);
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
    } catch (err) {
      setError(err.message);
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
    } catch (err) {
      setError(err.message);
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
    } catch (err) {
      setError(err.message);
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
      <GoogleSheets group={group} onLog={addLog} />
      <div className="status-log" ref={statusBox} role="log" aria-live="polite" aria-label={`Status log for ${group}`}>
        {statusLog.length === 0 && <p className="is-info">Waiting for the status log.</p>}
        {statusLog.map((line) => (
          <p key={line.key || line.text} className={line.level === "error" ? "is-error" : line.level === "live" ? "is-live" : "is-info"}>
            {`[${line.at}] ${line.text}`}
          </p>
        ))}
      </div>
      <div className="settings-groups">
        {groups.map((group) => (
          <GroupCard
            key={group.code}
            group={group}
            email={files[group.code] || ""}
            draft={drafts[group.code] || EMPTY_BRAND}
            busy={busy === group.code}
            onEmail={(value) => setFiles((current) => ({ ...current, [group.code]: value }))}
            onDraft={(draft) => setDrafts((current) => ({ ...current, [group.code]: draft }))}
            onSave={save}
            onSaveFile={saveFile}
            onEdit={(brand) => setEditing({ ...brand, group: group.code, previous_name: brand.name })}
            onDelete={(brand) => setRemoving({ name: brand.name, group: group.code })}
          />
        ))}
      </div>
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
        <h3>{group.code}</h3>
        <span>{group.live ? "Live group" : "Saved only, not writing yet"}</span>
      </header>
      <label>
        JSON file name
        <input value={email} onChange={(event) => onEmail(event.target.value)} placeholder="betmeth.json" />
      </label>
      <button type="button" className="primary settings-file-save" disabled={busy || !typed} onClick={() => onSaveFile(group.code)}>
        {busy ? "Saving…" : "Save"}
      </button>
      {showStatus && group.file_status === "found" && <p className="settings-file-found">FILE FOUND</p>}
      {showStatus && group.file_status === "missing" && <p className="settings-file-missing">The file is missing.</p>}
      {showStatus && group.file_status === "found" && group.google_email && (
        <p className="settings-account"><span>Google service account</span>{group.google_email}</p>
      )}
      <div className="settings-split">
        <div>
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
            <label>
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
                <p><span>Brand name</span>{brand.name}</p>
                <p><span>API domain</span>{brand.domain || "—"}</p>
                <p><span>Access ID</span>{brand.access_id || "—"}</p>
                <p><span>Token</span>{brand.token || "—"}</p>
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

function KeyDialog({ title, busy, onCancel, onSave, children }) {
  useEffect(() => lockPageScroll(), []);
  return (
    <div className="modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onCancel(); }}>
      <div className="modal settings-dialog" role="dialog" aria-modal="true">
        <h2>{title}</h2>
        <div className="settings-form">{children}</div>
        <div className="logout-actions">
          <button type="button" className="modal-close" onClick={onCancel} disabled={busy}>Cancel</button>
          <button type="button" className="primary" onClick={onSave} disabled={busy}>{busy ? "Saving…" : "Save"}</button>
        </div>
      </div>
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
