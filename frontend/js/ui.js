/**
 * Shared UI helpers: escaping, badges, progress bars, modals, toasts, profile view.
 */
function esc(val) {
  if (val === null || val === undefined) return "";
  return String(val)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function toast(message, type = "info", durationMs = 4000) {
  let box = document.getElementById("toast-container");
  if (!box) {
    box = document.createElement("div");
    box.id = "toast-container";
    document.body.appendChild(box);
  }
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  box.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity 0.25s ease";
    setTimeout(() => el.remove(), 260);
  }, durationMs);
}

function statusBadge(status, isOverdue = false) {
  const s = String(status || "").trim();
  let cls = "badge-gray";
  if (s === "Completed" || s === "Active" || s === "ACTIVE" || s === "COMPLETED") cls = "badge-green";
  else if (s === "In Progress" || s === "SYSTEM") cls = "badge-blue";
  else if (s === "On Hold" || s === "PENDING" || s === "FAILED_RETRYABLE" || s === "ARCHIVED") cls = "badge-amber";
  else if (s === "Inactive" || s === "FAILED" || s === "NEEDS_ADMIN_ATTENTION") cls = "badge-red";
  const main = `<span class="badge ${cls}">${esc(s || "—")}</span>`;
  return isOverdue && s !== "Completed" ? `${main} <span class="badge badge-red">Overdue</span>` : main;
}

function priorityBadge(priority) {
  const p = String(priority || "").trim();
  const map = { Critical: "badge-red", High: "badge-amber", Medium: "badge-indigo", Low: "badge-gray" };
  return `<span class="badge ${map[p] || "badge-gray"}">${esc(p || "—")}</span>`;
}

function roleBadge(role) {
  const r = String(role || "").toLowerCase();
  const map = { admin: "badge-red", manager: "badge-indigo", employee: "badge-blue" };
  return `<span class="badge ${map[r] || "badge-gray"}">${esc(r || "—")}</span>`;
}

function progressBar(pct, isOverdue = false) {
  const v = Math.max(0, Math.min(100, Number(pct) || 0));
  const cls = v >= 100 ? "done" : isOverdue ? "danger" : v >= 50 ? "" : "warn";
  return `
    <div class="progress-wrap">
      <div class="progress-track"><div class="progress-fill ${cls}" style="width:${v}%"></div></div>
      <span class="progress-pct">${v}%</span>
    </div>`;
}

function formatBytes(bytes) {
  const n = Number(bytes) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

function emptyState(title, message) {
  return `<div class="empty-state"><h4>${esc(title)}</h4><p>${esc(message)}</p></div>`;
}

function loadingState(text = "Loading from Google Drive...") {
  return `<div class="loading-state"><div class="spinner"></div><span>${esc(text)}</span></div>`;
}

function openModal({ title, bodyHtml, footerHtml = "", wide = false, onOpen }) {
  closeModal();
  const overlay = document.createElement("div");
  overlay.className = "modal-overlay";
  overlay.id = "active-modal";
  overlay.innerHTML = `
    <div class="modal ${wide ? "wide" : ""}" role="dialog" aria-modal="true">
      <div class="modal-header">
        <h3>${esc(title)}</h3>
        <button class="btn btn-ghost btn-sm" id="modal-close-btn" aria-label="Close">✕</button>
      </div>
      <div class="modal-body">${bodyHtml}</div>
      ${footerHtml ? `<div class="modal-footer">${footerHtml}</div>` : ""}
    </div>`;
  document.body.appendChild(overlay);
  overlay.querySelector("#modal-close-btn").onclick = closeModal;
  overlay.addEventListener("click", (e) => {
    if (e.target === overlay) closeModal();
  });
  if (typeof onOpen === "function") onOpen(overlay);
  return overlay;
}

function closeModal() {
  const el = document.getElementById("active-modal");
  if (el) el.remove();
}

function confirmDialog({ title, message, confirmText = "Confirm", danger = false }) {
  return new Promise((resolve) => {
    const overlay = openModal({
      title,
      bodyHtml: `<p style="margin:0;color:#475569;line-height:1.6;">${esc(message)}</p>`,
      footerHtml: `
        <button class="btn btn-secondary" id="cfm-cancel">Cancel</button>
        <button class="btn ${danger ? "btn-danger" : "btn-primary"}" id="cfm-ok">${esc(confirmText)}</button>
      `,
    });
    overlay.querySelector("#cfm-cancel").onclick = () => { closeModal(); resolve(false); };
    overlay.querySelector("#cfm-ok").onclick = () => { closeModal(); resolve(true); };
    overlay.querySelector("#modal-close-btn").onclick = () => { closeModal(); resolve(false); };
  });
}

function initSidebarToggle() {
  const btn = document.getElementById("menu-toggle");
  const sidebar = document.getElementById("sidebar");
  const backdrop = document.getElementById("sidebar-backdrop");
  if (!btn || !sidebar || !backdrop) return;
  const close = () => { sidebar.classList.remove("open"); backdrop.classList.remove("open"); };
  btn.onclick = () => { sidebar.classList.toggle("open"); backdrop.classList.toggle("open"); };
  backdrop.onclick = close;
  window.__closeMobileSidebar = close;
}

async function handleLogout(loginRelative = "../login.html") {
  const ok = await confirmDialog({
    title: "Log Out",
    message: "Are you sure you want to log out? Your active session token will be invalidated.",
    confirmText: "Log Out",
  });
  if (!ok) return;
  try {
    await apiFetch("/api/auth/logout", { method: "POST", skipAuthRedirect: true });
  } catch { /* ignore */ }
  AuthSession.clear();
  window.location.href = loginRelative;
}

function requireRoleSession(allowedRoles, loginRelative = "../login.html") {
  const token = AuthSession.getToken();
  const user = AuthSession.getUser();
  if (!token || !user || !allowedRoles.includes((user.role || "").toLowerCase())) {
    AuthSession.clear();
    window.location.href = loginRelative;
    return null;
  }
  const initial = (user.full_name || user.username || "U").charAt(0).toUpperCase();
  const av = document.getElementById("top-avatar");
  const nm = document.getElementById("top-user-name");
  const rl = document.getElementById("top-user-role");
  if (av) av.textContent = initial;
  if (nm) nm.textContent = user.full_name || user.username;
  if (rl) rl.textContent = user.role;
  return user;
}

async function renderProfileView(container) {
  container.innerHTML = loadingState("Loading profile...");
  const data = await apiFetch("/api/auth/me");
  const p = data.profile || {};
  const u = data.user || {};
  container.innerHTML = `
    <div class="grid-2">
      <div class="card">
        <div class="card-header"><h3 class="card-title">My Profile</h3>${roleBadge(u.role)}</div>
        <div class="card-body">
          <div class="form-grid">
            <div class="field"><label>Full Name</label><div class="cell-primary">${esc(p.full_name || u.full_name)}</div></div>
            <div class="field"><label>Employee ID</label><div class="mono">${esc(p.employee_id || u.employee_id)}</div></div>
            <div class="field"><label>Username</label><div class="mono">${esc(u.username)}</div></div>
            <div class="field"><label>Email</label><div>${esc(p.email || "—")}</div></div>
            <div class="field"><label>Department</label><div>${esc(p.department || "—")}</div></div>
            <div class="field"><label>Designation</label><div>${esc(p.designation || "—")}</div></div>
            <div class="field"><label>Phone</label><div>${esc(p.phone || "—")}</div></div>
            <div class="field"><label>Manager</label><div>${esc(p.manager_name || "—")}</div></div>
            <div class="field"><label>Joining Date</label><div>${esc(p.joining_date || "—")}</div></div>
            <div class="field"><label>Last Login (UTC)</label><div>${esc(u.last_login || "—")}</div></div>
          </div>
        </div>
      </div>
      <div class="card">
        <div class="card-header"><h3 class="card-title">Change Password</h3></div>
        <div class="card-body">
          <form id="change-pw-form" class="field" style="gap:12px;">
            <div class="field"><label>Current Password</label><input type="password" id="cp-old" required></div>
            <div class="field"><label>New Password</label><input type="password" id="cp-new" minlength="8" required></div>
            <div class="field"><label>Confirm New Password</label><input type="password" id="cp-confirm" minlength="8" required></div>
            <button class="btn btn-primary" type="submit">Update Password</button>
          </form>
        </div>
      </div>
    </div>`;
  container.querySelector("#change-pw-form").onsubmit = async (e) => {
    e.preventDefault();
    const cur = container.querySelector("#cp-old").value;
    const nw = container.querySelector("#cp-new").value;
    const cf = container.querySelector("#cp-confirm").value;
    if (nw !== cf) { toast("New passwords do not match.", "error"); return; }
    try {
      await apiFetch("/api/auth/change-password", {
        method: "POST",
        body: { current_password: cur, new_password: nw },
      });
      toast("Password changed! Please log in again.", "success");
      AuthSession.clear();
      setTimeout(() => (window.location.href = "../login.html"), 900);
    } catch (err) {
      toast(err.message, "error");
    }
  };
}
