import { useEffect, useState } from "react";
import { api, getToken, setToken } from "./api";
import BankTransfers from "./pages/BankTransfers";
import Customers from "./pages/Customers";
import Dashboard, { lockPageScroll } from "./pages/Dashboard";
import Login from "./pages/Login";
import Users from "./pages/Users";
import SheetAnalytics from "./pages/SheetAnalytics";
import SystemSettings from "./pages/SystemSettings";

export default function App() {
  const [user, setUser] = useState(null);
  const [ready, setReady] = useState(false);
  const [page, setPage] = useState("dashboard");
  const [groups, setGroups] = useState(["KABOOM77"]);
  const [group, setGroup] = useState(() => localStorage.getItem("kaboom-group") || "KABOOM77");
  const [addStep, setAddStep] = useState("");
  const [groupName, setGroupName] = useState("");
  const [groupError, setGroupError] = useState("");
  const [creating, setCreating] = useState(false);
  const [confirmLogout, setConfirmLogout] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const [groupMenu, setGroupMenu] = useState("");
  const [groupAction, setGroupAction] = useState("");
  const [groupTarget, setGroupTarget] = useState("");
  const [loginName, setLoginName] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [nextGroupName, setNextGroupName] = useState("");
  const [erasing, setErasing] = useState(false);
  const [mobileNav, setMobileNav] = useState(false);

  useEffect(() => {
    if (!getToken()) {
      setReady(true);
      return;
    }
    api("/api/auth/me/")
      .then(setUser)
      .catch(() => setToken(""))
      .finally(() => setReady(true));
  }, []);

  useEffect(() => {
    if (!user) return;
    api("/api/groups/")
      .then((body) => {
        const names = body.groups || [];
        setGroups(names.length ? names : ["KABOOM77"]);
        if (names.length && !names.includes(group)) {
          setGroup("KABOOM77");
          localStorage.setItem("kaboom-group", "KABOOM77");
        }
      })
      .catch(() => {});
  }, [user, group]);

  useEffect(() => {
    if (!groupMenu) return;
    function onClick(event) {
      const chip = event.target.closest?.("[data-group]");
      if (chip?.dataset.group === groupMenu) return;
      setGroupMenu("");
    }
    document.addEventListener("click", onClick);
    return () => document.removeEventListener("click", onClick);
  }, [groupMenu]);

  useEffect(() => {
    if (!mobileNav) return undefined;
    function onKey(event) {
      if (event.key === "Escape") setMobileNav(false);
    }
    document.addEventListener("keydown", onKey);
    const unlock = lockPageScroll();
    return () => {
      document.removeEventListener("keydown", onKey);
      unlock?.();
    };
  }, [mobileNav]);

  function closeMobileNav() {
    setMobileNav(false);
    setGroupMenu("");
  }

  function goPage(next) {
    setPage(next);
    closeMobileNav();
  }

  function chooseGroup(code) {
    setGroup(code);
    localStorage.setItem("kaboom-group", code);
    setPage("dashboard");
    closeMobileNav();
  }

  async function createGroup() {
    const name = groupName.trim();
    if (!name) return;
    setCreating(true);
    setGroupError("");
    try {
      const saved = await api("/api/groups/", { method: "POST", body: { name } });
      setGroups((current) => [...current.filter((item) => item !== saved.code), saved.code]);
      chooseGroup(saved.code);
      setAddStep("");
      setGroupName("");
    } catch (err) {
      setGroupError(err.message);
    } finally {
      setCreating(false);
    }
  }

  function closeGroupAction() {
    if (creating && !erasing) return;
    setGroupAction("");
    setGroupTarget("");
    setLoginName("");
    setLoginPassword("");
    setNextGroupName("");
    setGroupError("");
  }

  async function continueDelete() {
    if (!loginName.trim() || !loginPassword) {
      setGroupError("Enter the username and password.");
      return;
    }
    setCreating(true);
    setGroupError("");
    try {
      setErasing(true);
      setGroupAction("");
      await new Promise((resolve) => window.setTimeout(resolve, 3000));
      await api("/api/groups/", {
        method: "DELETE",
        body: { name: groupTarget, username: loginName.trim(), password: loginPassword },
      });
      const remaining = groups.filter((item) => item !== groupTarget);
      setGroups(remaining);
      if (group === groupTarget) chooseGroup(remaining[0] || "KABOOM77");
      setGroupAction("");
      setGroupTarget("");
      setLoginName("");
      setLoginPassword("");
      setGroupError("");
    } catch (err) {
      setErasing(false);
      setGroupAction("delete-auth");
      setGroupError(err.message);
    } finally {
      setCreating(false);
      setErasing(false);
    }
  }

  async function openRename() {
    if (!loginName.trim() || !loginPassword) {
      setGroupError("Enter the username and password.");
      return;
    }
    setCreating(true);
    setGroupError("");
    try {
      await api("/api/groups/", {
        method: "PATCH",
        body: { name: groupTarget, new_name: groupTarget, username: loginName.trim(), password: loginPassword },
      });
      setNextGroupName(groupTarget);
      setGroupAction("edit-name");
    } catch (err) {
      setGroupError(err.message);
    } finally {
      setCreating(false);
    }
  }

  async function saveGroupName() {
    const newName = nextGroupName.trim();
    if (!newName) return;
    setCreating(true);
    setGroupError("");
    try {
      const saved = await api("/api/groups/", {
        method: "PATCH",
        body: { name: groupTarget, new_name: newName, username: loginName.trim(), password: loginPassword },
      });
      setGroups((current) => current.map((item) => (item === groupTarget ? saved.code : item)));
      if (group === groupTarget) chooseGroup(saved.code);
      closeGroupAction();
    } catch (err) {
      setGroupError(err.message);
    } finally {
      setCreating(false);
    }
  }

  async function logout() {
    setLoggingOut(true);
    try {
      await api("/api/auth/logout/", { method: "POST" });
    } catch {
      /* the token is cleared either way */
    }
    setToken("");
    setUser(null);
    setPage("dashboard");
    setConfirmLogout(false);
    setLoggingOut(false);
  }

  if (!ready) {
    return <div className="boot">Loading…</div>;
  }
  if (!user) {
    return <Login onSuccess={setUser} />;
  }
  function renderGroupSwitch(menuSuffix = "") {
    return (
      <div className="group-switch" role="group" aria-label="Groups">
        {groups.map((code) => (
          <span key={`${menuSuffix}${code}`} data-group={code} className={code === group ? "group-chip is-selected" : "group-chip"}>
            <button type="button" onClick={() => chooseGroup(code)}>{code}</button>
            <button
              type="button"
              className="group-more"
              aria-label={`Actions for ${code}`}
              aria-expanded={groupMenu === code}
              onClick={() => setGroupMenu((current) => (current === code ? "" : code))}
            >
              ⋮
            </button>
            {groupMenu === code && (
              <div className="group-menu" role="menu">
                <button type="button" onClick={() => { setGroupTarget(code); setGroupError(""); setGroupAction("delete-ask"); setGroupMenu(""); closeMobileNav(); }}>Delete Group</button>
                <button type="button" onClick={() => { setGroupTarget(code); setGroupError(""); setLoginName(""); setLoginPassword(""); setGroupAction("edit-auth"); setGroupMenu(""); closeMobileNav(); }}>Edit Group Name</button>
              </div>
            )}
          </span>
        ))}
        <button
          type="button"
          className="group-add"
          aria-label="Add group"
          title="Add group"
          onClick={() => { setGroupError(""); setAddStep("ask"); closeMobileNav(); }}
        >
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="M7 2h2v12H7zM2 7h12v2H2z" fill="currentColor" />
          </svg>
        </button>
      </div>
    );
  }

  function renderTopActions(showWho = true) {
    return (
      <div className="top-actions">
        <button
          type="button"
          className={`ghost${page === "settings" ? " selected" : ""}`}
          aria-pressed={page === "settings"}
          onClick={() => goPage(page === "settings" ? "dashboard" : "settings")}
        >
          System Settings
        </button>
        <button
          type="button"
          className={`ghost${page === "customers" ? " selected" : ""}`}
          aria-pressed={page === "customers"}
          onClick={() => goPage(page === "customers" ? "dashboard" : "customers")}
        >
          Customers
        </button>
        <button
          type="button"
          className={`ghost${page === "transfers" ? " selected" : ""}`}
          aria-pressed={page === "transfers"}
          onClick={() => goPage(page === "transfers" ? "dashboard" : "transfers")}
        >
          Bank Transfers
        </button>
        {user.is_staff && (
          <button
            type="button"
            className={`ghost${page === "users" ? " selected" : ""}`}
            onClick={() => goPage(page === "users" ? "dashboard" : "users")}
          >
            {page === "users" ? "Transactions" : "Users"}
          </button>
        )}
        {showWho && (
          <span className="who">
            <span className="who-mark" aria-hidden="true">{user.username.slice(0, 1).toUpperCase()}</span>
            {user.username}
          </span>
        )}
        <button
          type="button"
          className="ghost logout"
          onClick={() => { setConfirmLogout(true); closeMobileNav(); }}
        >
          Log out
        </button>
      </div>
    );
  }

  return (
    <div className={`app${mobileNav ? " mobile-nav-open" : ""}`}>
      <header className="topbar">
        <div className="topbar-bar">
          <div className="brand-lockup">
            <button type="button" className="brand-home" onClick={() => { setPage("dashboard"); closeMobileNav(); }}>
              <h1>Sheetflow 360</h1>
              <p>Live deposits and withdrawals.</p>
            </button>
            <div className="topbar-desktop-nav">{renderGroupSwitch("desk-")}</div>
          </div>
          <div className="topbar-desktop-nav">{renderTopActions(true)}</div>
          <button
            type="button"
            className={`nav-burger${mobileNav ? " is-open" : ""}`}
            aria-label={mobileNav ? "Close menu" : "Open menu"}
            aria-expanded={mobileNav}
            aria-controls="mobile-nav-panel"
            onClick={() => setMobileNav((open) => !open)}
          >
            <span />
            <span />
            <span />
          </button>
        </div>
        <div
          className={`mobile-nav${mobileNav ? " is-open" : ""}`}
          aria-hidden={!mobileNav}
        >
          <button type="button" className="mobile-nav-scrim" aria-label="Close menu" tabIndex={mobileNav ? 0 : -1} onClick={closeMobileNav} />
          <aside id="mobile-nav-panel" className="mobile-nav-panel" role="dialog" aria-modal="true" aria-label="Navigation menu">
            <div className="mobile-nav-head">
              <div className="who">
                <span className="who-mark" aria-hidden="true">{user.username.slice(0, 1).toUpperCase()}</span>
                <div>
                  <strong>{user.username}</strong>
                  <span>{group}</span>
                </div>
              </div>
              <button type="button" className="mobile-nav-close" aria-label="Close menu" onClick={closeMobileNav}>
                ×
              </button>
            </div>
            <p className="mobile-nav-label">Groups</p>
            {renderGroupSwitch("mobile-")}
            <p className="mobile-nav-label">Menu</p>
            {renderTopActions(false)}
          </aside>
        </div>
      </header>
      {page === "users" && user.is_staff ? (
        <Users />
      ) : page === "settings" ? (
        <SystemSettings group={group} />
      ) : page === "analytics" ? (
        <SheetAnalytics group={group} />
      ) : page === "customers" ? (
        <Customers group={group} />
      ) : page === "transfers" ? (
        <BankTransfers />
      ) : (
        <Dashboard group={group} />
      )}
      {addStep === "ask" && (
        <LogoutConfirm
          busy={false}
          title="Are you sure to Create a New Group?"
          yesLabel="YES"
          noLabel="NO"
          onYes={() => setAddStep("name")}
          onNo={() => setAddStep("")}
        />
      )}
      {addStep === "name" && (
        <GroupNameDialog
          name={groupName}
          error={groupError}
          busy={creating}
          onChange={setGroupName}
          onCancel={() => { if (!creating) { setAddStep(""); setGroupName(""); } }}
          onCreate={createGroup}
        />
      )}
      {groupAction === "delete-ask" && (
        <LogoutConfirm
          busy={false}
          title="Do you really want to delete this Group? It will delete all the relevant data related to this group!"
          yesLabel="YES"
          noLabel="NO"
          onYes={() => { setLoginName(""); setLoginPassword(""); setGroupError(""); setGroupAction("delete-auth"); }}
          onNo={closeGroupAction}
        />
      )}
      {(groupAction === "delete-auth" || groupAction === "edit-auth") && (
        <CredentialDialog
          title={groupAction === "delete-auth" ? `Enter login credentials to delete ${groupTarget}` : `Enter login credentials to edit ${groupTarget}`}
          username={loginName}
          password={loginPassword}
          error={groupError}
          busy={creating}
          confirmLabel={groupAction === "delete-auth" ? "Continue to Delete" : "Edit Group Name"}
          cancelLabel={groupAction === "delete-auth" ? "Cancel Deletion" : "Cancel"}
          onUsername={setLoginName}
          onPassword={setLoginPassword}
          onCancel={closeGroupAction}
          onConfirm={groupAction === "delete-auth" ? continueDelete : openRename}
        />
      )}
      {groupAction === "edit-name" && (
        <GroupNameDialog
          title="Edit Group Name"
          name={nextGroupName}
          error={groupError}
          busy={creating}
          saveLabel="SAVE NAME"
          onChange={setNextGroupName}
          onCancel={closeGroupAction}
          onCreate={saveGroupName}
        />
      )}
      {erasing && (
        <div className="erase-screen" role="status" aria-live="polite">
          <div className="tally-spinner" />
          <p>Erasing the Group {groupTarget} and its data from the system</p>
        </div>
      )}
      {confirmLogout && (
        <LogoutConfirm busy={loggingOut} onYes={logout} onNo={() => setConfirmLogout(false)} />
      )}
    </div>
  );
}

function LogoutConfirm({ busy, title = "Are you sure to log out", yesLabel = "Yes", noLabel = "No", onYes, onNo }) {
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
      <div className="modal logout-dialog" role="dialog" aria-modal="true" aria-labelledby="logout-title">
        <h2 id="logout-title">{title}</h2>
        <div className="logout-actions">
          <button type="button" className="modal-close" onClick={onNo} disabled={busy}>
            {noLabel}
          </button>
          <button type="button" className="logout-yes" onClick={onYes} disabled={busy}>
            {yesLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

function CredentialDialog({ title, username, password, error, busy, confirmLabel, cancelLabel, onUsername, onPassword, onCancel, onConfirm }) {
  useEffect(() => lockPageScroll(), []);
  return (
    <div className="modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onCancel(); }}>
      <form
        className="modal logout-dialog"
        role="dialog"
        aria-modal="true"
        onSubmit={(event) => {
          event.preventDefault();
          if (!busy) onConfirm();
        }}
      >
        <h2>{title}</h2>
        <label className="group-name-field">
          Username
          <input value={username} onChange={(event) => onUsername(event.target.value)} autoComplete="username" autoFocus />
        </label>
        <label className="group-name-field">
          Password
          <input type="password" value={password} onChange={(event) => onPassword(event.target.value)} autoComplete="current-password" />
        </label>
        {error && <p className="sheet-url-note is-error">{error}</p>}
        <div className="logout-actions">
          <button type="button" className="modal-close" onClick={onCancel} disabled={busy}>{cancelLabel}</button>
          <button type="submit" className="logout-yes" disabled={busy}>{confirmLabel}</button>
        </div>
      </form>
    </div>
  );
}

function GroupNameDialog({ name, error, busy, onChange, onCancel, onCreate, title = "Enter the Group Name", saveLabel = "Create Group" }) {
  useEffect(() => lockPageScroll(), []);
  return (
    <div className="modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onCancel(); }}>
      <div className="modal logout-dialog" role="dialog" aria-modal="true">
        <h2>{title}</h2>
        <label className="group-name-field">
          Group name
          <input value={name} onChange={(event) => onChange(event.target.value)} autoFocus />
        </label>
        {error && <p className="sheet-url-note is-error">{error}</p>}
        <div className="logout-actions">
          <button type="button" className="modal-close" onClick={onCancel} disabled={busy}>Cancel</button>
          <button type="button" className="logout-yes" onClick={onCreate} disabled={busy || !name.trim()}>
            {busy ? "Saving…" : saveLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
