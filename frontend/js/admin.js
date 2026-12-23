(function () {
  const user = requireRoleSession(["admin"], "../login.html");
  if (!user) return;
  initSidebarToggle();

  const container = document.getElementById("view-container");
  const titleEl = document.getElementById("page-title");
  document.getElementById("btn-logout-top").onclick = () => handleLogout("../login.html");
  document.getElementById("btn-logout-side").onclick = () => handleLogout("../login.html");

  let cachedEmployees = [];

  async function refreshOrgName() {
    try {
      const me = await apiFetch("/api/auth/me");
      if (me.organization_name) {
        document.getElementById("brand-org-name").textContent = me.organization_name;
      }
    } catch { /* ignore */ }
  }
  refreshOrgName();

  const titles = {
    dashboard: "Admin Dashboard",
    employees: "Employee Management",
    managers: "Manager Management",
    users: "User Account Management",
    tasks: "All Tasks",
    reports: "Reports & Excel Export",
    activity: "Activity Logs",
    storage: "Google Drive Storage Status",
    workbooks: "Workbook Management & Recovery",
    archives: "Archived Records",
    settings: "System Settings",
    profile: "My Profile",
  };

  function navigate(view) {
    syncActiveNav("#admin-nav", view);
    titleEl.textContent = titles[view] || "Admin Console";
    if (window.__closeMobileSidebar) window.__closeMobileSidebar();
    renderView(view).catch((err) => {
      container.innerHTML = `<div class="alert alert-danger">${esc(err.message)}</div>`;
    });
  }

  document.querySelectorAll("#admin-nav .nav-item[data-view]").forEach((btn) => {
    btn.onclick = () => navigate(btn.dataset.view);
  });
  bindMobileDock(navigate);

  async function loadEmployeesCache() {
    const res = await apiFetch("/api/admin/employees");
    cachedEmployees = res.employees || [];
    return res;
  }

  async function renderView(view) {
    if (view === "dashboard") return renderDashboard();
    if (view === "employees") return renderEmployees();
    if (view === "managers") return renderManagers();
    if (view === "users") return renderUsers();
    if (view === "tasks") return renderTasks();
    if (view === "reports") return renderReports();
    if (view === "activity") return renderActivity();
    if (view === "storage") return renderStorage();
    if (view === "workbooks") return renderWorkbooks();
    if (view === "archives") return renderArchives();
    if (view === "settings") return renderSettings();
    if (view === "profile") return renderProfileView(container);
  }

  // ---------------- DASHBOARD ----------------
  async function renderDashboard() {
    container.innerHTML = loadingState("Loading dashboard from Google Drive...");
    const data = await apiFetch("/api/admin/dashboard");
    const s = data.stats;
    const st = data.storage_summary || {};
    const warningsHtml = (st.warnings || []).map((w) => `<div class="alert alert-warning">${esc(w)}</div>`).join("");

    const deptEntries = Object.entries(data.department_breakdown || {});
    const maxDept = Math.max(1, ...deptEntries.map(([, c]) => c));
    const deptBars = deptEntries.length
      ? deptEntries
          .map(
            ([name, count]) => `
            <div class="bar-row">
              <div class="bar-label">${esc(name)}</div>
              <div class="progress-track"><div class="progress-fill" style="width:${Math.round((count / maxDept) * 100)}%"></div></div>
              <div class="bar-num">${count}</div>
            </div>`
          )
          .join("")
      : `<div class="cell-sub">No departments yet.</div>`;

    const completionRate = s.total_tasks ? Math.round((s.completed_tasks / s.total_tasks) * 100) : 0;

    container.innerHTML = `
      ${warningsHtml}
      <div class="kpi-grid">
        <div class="kpi-card accent-blue"><div class="kpi-label">Total Employees</div><div class="kpi-value">${s.total_employees}</div><div class="kpi-foot">${s.active_employees} active &middot; ${s.inactive_employees} inactive</div></div>
        <div class="kpi-card accent-blue"><div class="kpi-label">Managers</div><div class="kpi-value">${s.managers}</div><div class="kpi-foot">${s.total_users} total login accounts</div></div>
        <div class="kpi-card accent-blue"><div class="kpi-label">Total Tasks</div><div class="kpi-value">${s.total_tasks}</div><div class="kpi-foot">${completionRate}% completion rate</div></div>
        <div class="kpi-card accent-green"><div class="kpi-label">Completed Tasks</div><div class="kpi-value">${s.completed_tasks}</div><div class="kpi-foot">Saved in Drive workbook</div></div>
        <div class="kpi-card accent-amber"><div class="kpi-label">Pending Tasks</div><div class="kpi-value">${s.pending_tasks}</div><div class="kpi-foot">${s.in_progress_tasks} in progress</div></div>
        <div class="kpi-card accent-red"><div class="kpi-label">Overdue Tasks</div><div class="kpi-value">${s.overdue_tasks}</div><div class="kpi-foot">Past due date</div></div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <div><h3 class="card-title">Overdue Tasks</h3><div class="card-subtitle">Immediate attention recommended</div></div>
            <button class="btn btn-secondary btn-sm" id="dash-view-tasks">View All Tasks</button>
          </div>
          <div class="card-body flush">
            ${data.overdue_tasks.length
              ? `<div class="table-wrap"><table><thead><tr><th>Task</th><th>Employee</th><th>Due</th><th>Progress</th></tr></thead><tbody>
                ${data.overdue_tasks
                  .map(
                    (t) => `<tr style="cursor:pointer" data-task-open="${esc(t.task_id)}">
                      <td><div class="cell-primary">${esc(t.task_title)}</div><div class="cell-sub mono">${esc(t.task_id)}</div></td>
                      <td>${esc(t.assigned_employee_name)}</td>
                      <td><span class="badge badge-red">${esc(t.due_date)}</span></td>
                      <td>${progressBar(t.completion_percentage, true)}</td>
                    </tr>`
                  )
                  .join("")}
                </tbody></table></div>`
              : emptyState("No overdue tasks", "Every active task is currently on schedule.")}
          </div>
        </div>

        <div class="card">
          <div class="card-header"><h3 class="card-title">Team by Department &amp; Storage</h3></div>
          <div class="card-body">
            <div class="bar-list mb-2">${deptBars}</div>
            <hr style="border:0;border-top:1px solid #e2e8f0;margin:16px 0;">
            <div style="font-size:12.5px;color:#475569;display:flex;flex-direction:column;gap:5px;">
              <div><strong>Active Workbook:</strong> <code>${esc(st.active_workbook || "—")}</code> (${esc(st.active_size_mb || 0)} MB)</div>
              <div><strong>Last Verified Write:</strong> ${esc(st.last_successful_write_at || "None yet")}</div>
              <div><strong>Journal Items Needing Attention:</strong> ${esc(st.journal_attention || 0)}</div>
              ${st.quota && st.quota.free_mb !== null ? `<div><strong>Google Drive Free Space:</strong> ${esc(st.quota.free_mb)} MB / ${esc(st.quota.limit_mb)} MB</div>` : ""}
            </div>
            <div class="mt-2 flex-gap">
              <button class="btn btn-secondary btn-sm" id="dash-open-storage">Storage Status</button>
              <button class="btn btn-secondary btn-sm" id="dash-open-workbooks">Workbooks &amp; Recovery</button>
            </div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">Recent Activity</h3>
          <button class="btn btn-secondary btn-sm" id="dash-open-activity">Full Log</button>
        </div>
        <div class="card-body flush">
          ${data.recent_activity.length
            ? `<div class="table-wrap"><table><thead><tr><th>Time (UTC)</th><th>Action</th><th>Description</th><th>User ID</th></tr></thead><tbody>
              ${data.recent_activity
                .map(
                  (a) => `<tr>
                    <td class="mono">${esc(a.timestamp)}</td>
                    <td><span class="badge badge-indigo">${esc(a.action)}</span></td>
                    <td>${esc(a.description)}</td>
                    <td class="mono">${esc(a.user_id)}</td>
                  </tr>`
                )
                .join("")}
              </tbody></table></div>`
            : emptyState("No activity yet", "Actions will be recorded automatically in Activity_Log.xlsx.")}
        </div>
      </div>`;

    init3DTilt(container);
    container.querySelector("#dash-view-tasks").onclick = () => navigate("tasks");
    container.querySelector("#dash-open-storage").onclick = () => navigate("storage");
    container.querySelector("#dash-open-workbooks").onclick = () => navigate("workbooks");
    container.querySelector("#dash-open-activity").onclick = () => navigate("activity");
    container.querySelectorAll("[data-task-open]").forEach((row) => {
      row.onclick = () => openTaskDetailModal(row.dataset.taskOpen, () => renderDashboard());
    });
  }

  // ---------------- EMPLOYEES ----------------
  async function renderEmployees() {
    container.innerHTML = `
      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Employees Directory</h3><div class="card-subtitle">Manage staff profiles, manager assignments, and login accounts.</div></div>
          <div class="flex-gap">
            <button class="btn btn-secondary" id="btn-seed-demo">+ Add 5 Manager &amp; 5 Employee Demos</button>
            <button class="btn btn-primary" id="btn-add-emp">+ Add Employee</button>
          </div>
        </div>
        <div class="card-body">
          <div class="toolbar">
            <input type="search" id="emp-q" class="grow" placeholder="Search by name, ID, email, or department...">
            <select id="emp-dept" style="width:180px;"><option value="">All Departments</option></select>
            <select id="emp-status" style="width:140px;"><option value="">All Status</option><option value="Active">Active</option><option value="Inactive">Inactive</option></select>
            <button class="btn btn-secondary" id="emp-export">Export Excel</button>
          </div>
          <div id="emp-table-box">${loadingState()}</div>
        </div>
      </div>`;

    const fetchAndDraw = async () => {
      const q = container.querySelector("#emp-q").value.trim();
      const dept = container.querySelector("#emp-dept").value;
      const st = container.querySelector("#emp-status").value;
      const qs = new URLSearchParams({ q, department: dept, status: st }).toString();
      const data = await apiFetch("/api/admin/employees?" + qs);
      if (!q && !dept && !st) cachedEmployees = data.employees;

      const deptSel = container.querySelector("#emp-dept");
      const currentDept = deptSel.value;
      deptSel.innerHTML = `<option value="">All Departments</option>` + (data.departments || []).map((d) => `<option value="${esc(d)}" ${d === currentDept ? "selected" : ""}>${esc(d)}</option>`).join("");

      const box = container.querySelector("#emp-table-box");
      if (!data.employees.length) {
        box.innerHTML = emptyState("No employees found", "Try adjusting your filters or click Add Employee.");
        return;
      }
      box.innerHTML = `<div class="table-wrap"><table><thead><tr>
        <th>Employee</th><th>Department / Role</th><th>Manager</th><th>Login</th><th>Status</th><th>Actions</th>
      </tr></thead><tbody>
      ${data.employees
        .map(
          (e) => `<tr>
            <td><div class="cell-primary">${esc(e.full_name)}</div><div class="cell-sub mono">${esc(e.employee_id)} &middot; ${esc(e.email)}</div></td>
            <td><div>${esc(e.department)}</div><div class="cell-sub">${esc(e.designation)}</div></td>
            <td>${esc(e.manager_name || "—")}</td>
            <td>${e.has_account ? `<div class="mono">${esc(e.username)}</div>${roleBadge(e.role)}` : `<button class="btn btn-secondary btn-sm" data-mk-acct="${esc(e.employee_id)}">Create Login</button>`}</td>
            <td>${statusBadge(e.account_status)}</td>
            <td class="flex-gap">
              <button class="btn btn-secondary btn-sm" data-edit-emp="${esc(e.employee_id)}">Edit</button>
              <button class="btn btn-ghost btn-sm" data-toggle-emp="${esc(e.employee_id)}" data-cur-st="${esc(e.account_status)}">${e.account_status === "Active" ? "Deactivate" : "Activate"}</button>
            </td>
          </tr>`
        )
        .join("")}
      </tbody></table></div>`;

      box.querySelectorAll("[data-edit-emp]").forEach((b) => {
        b.onclick = () => {
          const emp = data.employees.find((x) => x.employee_id === b.dataset.editEmp);
          openEmployeeModal(emp, fetchAndDraw);
        };
      });
      box.querySelectorAll("[data-mk-acct]").forEach((b) => {
        b.onclick = () => openCreateUserModal(b.dataset.mkAcct, fetchAndDraw);
      });
      box.querySelectorAll("[data-toggle-emp]").forEach((b) => {
        b.onclick = async () => {
          const next = b.dataset.curSt === "Active" ? "Inactive" : "Active";
          const ok = await confirmDialog({
            title: `${next === "Inactive" ? "Deactivate" : "Activate"} Employee`,
            message: `Set employee ${b.dataset.toggleEmp} status to ${next}? ${next === "Inactive" ? "Their login sessions will be revoked immediately." : ""}`,
            confirmText: next === "Inactive" ? "Deactivate" : "Activate",
            danger: next === "Inactive",
          });
          if (!ok) return;
          try {
            await apiFetch(`/api/admin/employees/${encodeURIComponent(b.dataset.toggleEmp)}/status`, {
              method: "POST",
              body: { account_status: next },
            });
            toast(`Employee marked ${next}.`, "success");
            fetchAndDraw();
          } catch (err) { toast(err.message, "error"); }
        };
      });
    };

    container.querySelector("#btn-add-emp").onclick = () => openEmployeeModal(null, fetchAndDraw);
    container.querySelector("#btn-seed-demo").onclick = () => openSeedDemoModal(fetchAndDraw);
    container.querySelector("#emp-export").onclick = () =>
      apiDownload("/api/reports/export?type=employees", "employees_report.xlsx").catch((e) => toast(e.message, "error"));
    container.querySelector("#emp-q").oninput = () => fetchAndDraw();
    container.querySelector("#emp-dept").onchange = () => fetchAndDraw();
    container.querySelector("#emp-status").onchange = () => fetchAndDraw();
    await fetchAndDraw();
  }

  function openSeedDemoModal(onDone) {
    const ov = openModal({
      title: "Add 5 Managers, 5 Employees & MD Account",
      wide: true,
      bodyHtml: `
        <p class="cell-sub" style="margin-top:0;line-height:1.6;">
          Creates <strong>manager1–manager5</strong>, <strong>employee1–employee5</strong>, and optionally the <strong>MD (Managing Director)</strong> executive login in <strong>one single Google Drive Excel write</strong>. Existing usernames are skipped safely.
        </p>
        <form id="seed-demo-form" class="field" style="gap:12px;">
          <div class="field">
            <label>Temporary Password for 10 Demo Accounts (min 8 chars) *</label>
            <div class="flex-gap">
              <input type="text" id="sd-pass" minlength="8" placeholder="Choose a temporary password (e.g. Demo@2026)" required style="flex:1;">
              <button type="button" class="btn btn-secondary" id="sd-gen">Generate</button>
            </div>
          </div>
          <label class="checkbox-row"><input type="checkbox" id="sd-inc-md" checked> Also create Managing Director (MD) executive account</label>
          <div id="sd-md-fields" class="form-grid">
            <div class="field"><label>MD Username</label><input type="text" id="sd-md-user" value="md" required></div>
            <div class="field"><label>MD Password (min 6 chars; blank = same as demo)</label><input type="text" id="sd-md-pass" minlength="6" placeholder="Enter MD password"></div>
          </div>
          <label class="checkbox-row"><input type="checkbox" id="sd-tasks" checked> Also create 10 realistic sample tasks across the 5 teams</label>
          <div class="flex-gap" style="justify-content:flex-end;">
            <button type="button" class="btn btn-secondary" onclick="closeModal()">Cancel</button>
            <button type="submit" class="btn btn-primary" id="sd-submit">Save Accounts to Drive</button>
          </div>
        </form>
        <div id="sd-result" class="mt-2"></div>`,
    });
    const incMdChk = ov.querySelector("#sd-inc-md");
    incMdChk.onchange = () => ov.querySelector("#sd-md-fields").classList.toggle("hidden", !incMdChk.checked);
    ov.querySelector("#sd-gen").onclick = () => {
      const chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789!@#$";
      let pw = "";
      for (let i = 0; i < 12; i++) pw += chars[Math.floor(Math.random() * chars.length)];
      ov.querySelector("#sd-pass").value = pw;
    };
    ov.querySelector("#seed-demo-form").onsubmit = async (e) => {
      e.preventDefault();
      const btn = ov.querySelector("#sd-submit");
      const pw = ov.querySelector("#sd-pass").value;
      const includeTasks = ov.querySelector("#sd-tasks").checked;
      const includeMd = incMdChk.checked;
      const mdUser = ov.querySelector("#sd-md-user").value.trim() || "md";
      const mdPass = ov.querySelector("#sd-md-pass").value;
      btn.disabled = true;
      btn.textContent = "Saving accounts to Drive...";
      try {
        const res = await apiFetch("/api/admin/seed-demo", {
          method: "POST",
          body: {
            demo_password: pw,
            include_sample_tasks: includeTasks,
            include_md: includeMd,
            md_username: mdUser,
            md_password: mdPass,
          },
        });
        toast(`Added ${res.added_users} account(s) and ${res.added_tasks} task(s)!`, "success", 5000);
        ov.querySelector("#seed-demo-form").classList.add("hidden");
        ov.querySelector("#sd-result").innerHTML = `
          <div class="alert alert-success">
            Saved to Google Drive! Added <strong>${res.added_employees}</strong> employee rows, <strong>${res.added_users}</strong> login accounts, and <strong>${res.added_tasks}</strong> sample tasks.
            ${res.skipped_usernames.length ? `<br>Skipped existing: ${esc(res.skipped_usernames.join(", "))}` : ""}
          </div>
          <div class="cell-sub mb-2">Demo password: <code style="user-select:all;font-weight:700;">${esc(pw)}</code>${includeMd && mdPass ? ` &middot; MD password: <code style="user-select:all;font-weight:700;">${esc(mdPass)}</code>` : ""}</div>
          <div class="table-wrap"><table><thead><tr><th>Username</th><th>Role</th><th>Name</th><th>Department</th><th>Manager</th></tr></thead><tbody>
            ${(res.accounts || []).map((a) => `<tr><td class="mono cell-primary">${esc(a.username)}</td><td>${roleBadge(a.role)}</td><td>${esc(a.name)}</td><td>${esc(a.department)}</td><td>${esc(a.manager)}</td></tr>`).join("")}
          </tbody></table></div>
          <div class="mt-2" style="text-align:right;"><button type="button" class="btn btn-primary" onclick="closeModal()">Done</button></div>`;
        cachedEmployees = [];
        onDone();
      } catch (err) {
        toast(err.message, "error");
        btn.disabled = false;
        btn.textContent = "Save Accounts to Drive";
      }
    };
  }

  async function openEmployeeModal(emp, onDone) {
    if (!cachedEmployees.length) await loadEmployeesCache();
    const mgrOpts = cachedEmployees
      .filter((e) => !emp || e.employee_id !== emp.employee_id)
      .map((e) => `<option value="${esc(e.employee_id)}" ${emp && emp.manager_id === e.employee_id ? "selected" : ""}>${esc(e.full_name)} (${esc(e.employee_id)})</option>`)
      .join("");

    const overlay = openModal({
      title: emp ? "Edit Employee" : "Add New Employee",
      wide: true,
      bodyHtml: `
        <form id="emp-form" class="form-grid">
          <div class="field"><label>Full Name *</label><input type="text" id="ef-name" value="${esc(emp ? emp.full_name : "")}" required></div>
          <div class="field"><label>Email *</label><input type="email" id="ef-email" value="${esc(emp ? emp.email : "")}" required></div>
          <div class="field"><label>Phone</label><input type="text" id="ef-phone" value="${esc(emp ? emp.phone : "")}"></div>
          <div class="field"><label>Department *</label><input type="text" id="ef-dept" value="${esc(emp ? emp.department : "")}" required></div>
          <div class="field"><label>Designation *</label><input type="text" id="ef-desig" value="${esc(emp ? emp.designation : "")}" required></div>
          <div class="field"><label>Assigned Manager</label><select id="ef-mgr"><option value="">No Manager</option>${mgrOpts}</select></div>
          <div class="field"><label>Joining Date</label><input type="date" id="ef-join" value="${esc(emp ? emp.joining_date : new Date().toISOString().slice(0, 10))}"></div>
          ${!emp ? `
            <div class="full">
              <label class="checkbox-row"><input type="checkbox" id="ef-mk-acct"> Create login account right away</label>
            </div>
            <div id="ef-acct-fields" class="full form-grid hidden">
              <div class="field"><label>Username *</label><input type="text" id="ef-user" placeholder="e.g. jane.smith"></div>
              <div class="field"><label>Password (min 8 chars) *</label><input type="password" id="ef-pass" minlength="8"></div>
              <div class="field"><label>Role *</label><select id="ef-role"><option value="employee">Employee</option><option value="manager">Manager</option><option value="md">Managing Director (MD)</option><option value="admin">Admin</option></select></div>
            </div>
          ` : ""}
          <div class="full flex-gap" style="justify-content:flex-end;margin-top:6px;">
            <button type="button" class="btn btn-secondary" onclick="closeModal()">Cancel</button>
            <button type="submit" class="btn btn-primary" id="ef-save">${emp ? "Save Changes" : "Add Employee"}</button>
          </div>
        </form>`,
    });

    const chk = overlay.querySelector("#ef-mk-acct");
    if (chk) {
      chk.onchange = () => {
        overlay.querySelector("#ef-acct-fields").classList.toggle("hidden", !chk.checked);
      };
    }
    overlay.querySelector("#emp-form").onsubmit = async (e) => {
      e.preventDefault();
      const saveBtn = overlay.querySelector("#ef-save");
      saveBtn.disabled = true;
      saveBtn.textContent = "Saving to Drive...";
      try {
        const body = {
          full_name: overlay.querySelector("#ef-name").value.trim(),
          email: overlay.querySelector("#ef-email").value.trim(),
          phone: overlay.querySelector("#ef-phone").value.trim(),
          department: overlay.querySelector("#ef-dept").value.trim(),
          designation: overlay.querySelector("#ef-desig").value.trim(),
          manager_id: overlay.querySelector("#ef-mgr").value,
          joining_date: overlay.querySelector("#ef-join").value,
        };
        if (emp) {
          await apiFetch(`/api/admin/employees/${encodeURIComponent(emp.employee_id)}`, { method: "PUT", body });
          toast("Employee updated in Google Drive.", "success");
        } else {
          if (chk && chk.checked) {
            body.create_account = true;
            body.username = overlay.querySelector("#ef-user").value.trim();
            body.password = overlay.querySelector("#ef-pass").value;
            body.role = overlay.querySelector("#ef-role").value;
          }
          await apiFetch("/api/admin/employees", { method: "POST", body });
          toast("Employee created in Google Drive.", "success");
        }
        closeModal();
        cachedEmployees = [];
        onDone();
      } catch (err) {
        toast(err.message, "error");
        saveBtn.disabled = false;
        saveBtn.textContent = emp ? "Save Changes" : "Add Employee";
      }
    };
  }

  // ---------------- MANAGERS ----------------
  async function renderManagers() {
    container.innerHTML = loadingState("Loading managers...");
    const data = await apiFetch("/api/admin/managers");
    container.innerHTML = `
      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Managers &amp; Teams</h3><div class="card-subtitle">Promote users to Manager in User Accounts, and assign team members in Employees.</div></div>
        </div>
        <div class="card-body flush">
          ${data.managers.length
            ? `<div class="table-wrap"><table><thead><tr><th>Manager</th><th>Role</th><th>Team Size</th><th>Tasks Overview</th><th>Status</th></tr></thead><tbody>
              ${data.managers
                .map(
                  (m) => `<tr>
                    <td><div class="cell-primary">${esc(m.full_name)}</div><div class="cell-sub">${esc(m.department)} &middot; ${esc(m.designation)}</div></td>
                    <td>${roleBadge(m.role)}</td>
                    <td><strong>${m.team_size}</strong><div class="cell-sub">${esc((m.team_members || []).slice(0, 3).map((x) => x.full_name).join(", "))}${m.team_size > 3 ? "…" : ""}</div></td>
                    <td>${m.task_stats.completed_tasks}/${m.task_stats.total_tasks} completed &middot; <span style="color:${m.task_stats.overdue_tasks ? "#b91c1c" : "inherit"}">${m.task_stats.overdue_tasks} overdue</span></td>
                    <td>${statusBadge(m.account_status)}</td>
                  </tr>`
                )
                .join("")}
              </tbody></table></div>`
            : emptyState("No managers configured", "Create a user account with role 'manager' to see them here.")}
        </div>
      </div>`;
  }

  // ---------------- USER ACCOUNTS ----------------
  async function renderUsers() {
    container.innerHTML = loadingState("Loading user accounts...");
    await loadEmployeesCache();
    const data = await apiFetch("/api/admin/users");
    container.innerHTML = `
      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">User Accounts &amp; Roles</h3><div class="card-subtitle">Passwords are stored exclusively as Argon2id hashes in Google Drive.</div></div>
          <button class="btn btn-primary" id="btn-new-user">+ Create Login Account</button>
        </div>
        <div class="card-body flush">
          <div class="table-wrap"><table><thead><tr><th>Username</th><th>Employee</th><th>Role</th><th>Status</th><th>Last Login (UTC)</th><th>Actions</th></tr></thead><tbody>
          ${data.users
            .map(
              (u) => `<tr>
                <td class="mono cell-primary">${esc(u.username)}</td>
                <td><div>${esc(u.full_name || "—")}</div><div class="cell-sub mono">${esc(u.employee_id)}</div></td>
                <td>${roleBadge(u.role)}</td>
                <td>${statusBadge(u.account_status)}</td>
                <td class="mono">${esc(u.last_login || "Never")}</td>
                <td class="flex-gap">
                  <button class="btn btn-secondary btn-sm" data-edit-usr="${esc(u.user_id)}">Role / Status</button>
                  <button class="btn btn-ghost btn-sm" data-reset-pw="${esc(u.user_id)}" data-uname="${esc(u.username)}">Reset Password</button>
                </td>
              </tr>`
            )
            .join("")}
          </tbody></table></div>
        </div>
      </div>`;

    container.querySelector("#btn-new-user").onclick = () => openCreateUserModal("", renderUsers);
    container.querySelectorAll("[data-edit-usr]").forEach((b) => {
      b.onclick = () => {
        const u = data.users.find((x) => x.user_id === b.dataset.editUsr);
        const ov = openModal({
          title: `Edit User: ${u.username}`,
          bodyHtml: `
            <form id="usr-edit-form" class="field" style="gap:12px;">
              <div class="field"><label>Role</label><select id="ue-role">
                <option value="employee" ${u.role === "employee" ? "selected" : ""}>Employee</option>
                <option value="manager" ${u.role === "manager" ? "selected" : ""}>Manager</option>
                <option value="md" ${u.role === "md" ? "selected" : ""}>Managing Director (MD)</option>
                <option value="admin" ${u.role === "admin" ? "selected" : ""}>Admin</option>
              </select></div>
              <div class="field"><label>Account Status</label><select id="ue-status">
                <option value="Active" ${u.account_status === "Active" ? "selected" : ""}>Active</option>
                <option value="Inactive" ${u.account_status === "Inactive" ? "selected" : ""}>Inactive</option>
              </select></div>
              <button type="submit" class="btn btn-primary">Save Changes</button>
            </form>`,
        });
        ov.querySelector("#usr-edit-form").onsubmit = async (ev) => {
          ev.preventDefault();
          try {
            await apiFetch(`/api/admin/users/${encodeURIComponent(u.user_id)}`, {
              method: "PUT",
              body: { role: ov.querySelector("#ue-role").value, account_status: ov.querySelector("#ue-status").value },
            });
            toast("User account updated.", "success");
            closeModal();
            renderUsers();
          } catch (err) { toast(err.message, "error"); }
        };
      };
    });
    container.querySelectorAll("[data-reset-pw]").forEach((b) => {
      b.onclick = () => {
        const ov = openModal({
          title: `Reset Password: ${b.dataset.uname}`,
          bodyHtml: `
            <form id="pw-reset-form" class="field" style="gap:12px;">
              <p class="cell-sub" style="margin:0;">Resetting immediately invalidates the user's existing login sessions.</p>
              <div class="field"><label>New Temporary Password (min 8 chars)</label><input type="password" id="rp-new" minlength="8" required></div>
              <button type="submit" class="btn btn-primary">Reset Password</button>
            </form>`,
        });
        ov.querySelector("#pw-reset-form").onsubmit = async (ev) => {
          ev.preventDefault();
          try {
            await apiFetch(`/api/admin/users/${encodeURIComponent(b.dataset.resetPw)}/reset-password`, {
              method: "POST",
              body: { new_password: ov.querySelector("#rp-new").value },
            });
            toast("Password reset successfully.", "success");
            closeModal();
          } catch (err) { toast(err.message, "error"); }
        };
      };
    });
  }

  async function openCreateUserModal(preselectedEmpId, onDone) {
    if (!cachedEmployees.length) await loadEmployeesCache();
    const withoutAcct = cachedEmployees.filter((e) => !e.has_account);
    const opts = withoutAcct
      .map((e) => `<option value="${esc(e.employee_id)}" ${e.employee_id === preselectedEmpId ? "selected" : ""}>${esc(e.full_name)} (${esc(e.employee_id)})</option>`)
      .join("");
    if (!withoutAcct.length) { toast("Every employee already has a login account.", "info"); return; }
    const ov = openModal({
      title: "Create Login Account",
      bodyHtml: `
        <form id="mk-usr-form" class="field" style="gap:12px;">
          <div class="field"><label>Employee *</label><select id="mu-emp" required>${opts}</select></div>
          <div class="field"><label>Username *</label><input type="text" id="mu-user" minlength="3" required></div>
          <div class="field"><label>Password (min 8 chars) *</label><input type="password" id="mu-pass" minlength="8" required></div>
          <div class="field"><label>Role *</label><select id="mu-role"><option value="employee">Employee</option><option value="manager">Manager</option><option value="md">Managing Director (MD)</option><option value="admin">Admin</option></select></div>
          <button type="submit" class="btn btn-primary">Create Account</button>
        </form>`,
    });
    ov.querySelector("#mk-usr-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        await apiFetch("/api/admin/users", {
          method: "POST",
          body: {
            employee_id: ov.querySelector("#mu-emp").value,
            username: ov.querySelector("#mu-user").value.trim(),
            password: ov.querySelector("#mu-pass").value,
            role: ov.querySelector("#mu-role").value,
          },
        });
        toast("Login account created.", "success");
        closeModal();
        cachedEmployees = [];
        onDone();
      } catch (err) { toast(err.message, "error"); }
    };
  }

  // ---------------- TASKS ----------------
  async function renderTasks() {
    await loadEmployeesCache();
    const empOpts = cachedEmployees.map((e) => `<option value="${esc(e.employee_id)}">${esc(e.full_name)}</option>`).join("");
    container.innerHTML = `
      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">All Tasks</h3><div class="card-subtitle">Create, assign, filter, and monitor every task across the organization.</div></div>
          <button class="btn btn-primary" id="btn-create-task">+ Assign New Task</button>
        </div>
        <div class="card-body">
          <div class="toolbar">
            <input type="search" id="tk-q" class="grow" placeholder="Search task ID or title...">
            <select id="tk-status" style="width:145px;"><option value="">All Status</option><option>Not Started</option><option>In Progress</option><option>On Hold</option><option>Completed</option></select>
            <select id="tk-prio" style="width:130px;"><option value="">All Priority</option><option>Low</option><option>Medium</option><option>High</option><option>Critical</option></select>
            <select id="tk-emp" style="width:170px;"><option value="">All Employees</option>${empOpts}</select>
            <input type="date" id="tk-from" style="width:145px;" title="From date">
            <input type="date" id="tk-to" style="width:145px;" title="To date">
          </div>
          <div id="tk-table-box">${loadingState()}</div>
        </div>
      </div>`;

    const draw = async () => {
      const qs = new URLSearchParams({
        q: container.querySelector("#tk-q").value.trim(),
        status: container.querySelector("#tk-status").value,
        priority: container.querySelector("#tk-prio").value,
        employee_id: container.querySelector("#tk-emp").value,
        date_from: container.querySelector("#tk-from").value,
        date_to: container.querySelector("#tk-to").value,
      }).toString();
      const data = await apiFetch("/api/tasks?" + qs);
      const box = container.querySelector("#tk-table-box");
      if (!data.tasks.length) { box.innerHTML = emptyState("No tasks match", "Create a task or relax your filters."); return; }
      box.innerHTML = `<div class="table-wrap"><table><thead><tr>
        <th>Task</th><th>Assigned To</th><th>Priority</th><th>Due Date</th><th>Status</th><th>Progress</th><th></th>
      </tr></thead><tbody>
      ${data.tasks
        .map(
          (t) => `<tr>
            <td><div class="cell-primary">${esc(t.task_title)}</div><div class="cell-sub mono">${esc(t.task_id)}</div></td>
            <td><div>${esc(t.assigned_employee_name)}</div><div class="cell-sub">Mgr: ${esc(t.assigned_manager_name)}</div></td>
            <td>${priorityBadge(t.priority)}</td>
            <td class="mono">${esc(t.due_date)}</td>
            <td>${statusBadge(t.status, t.is_overdue)}</td>
            <td>${progressBar(t.completion_percentage, t.is_overdue)}</td>
            <td><button class="btn btn-secondary btn-sm" data-open-task="${esc(t.task_id)}">Details</button></td>
          </tr>`
        )
        .join("")}
      </tbody></table></div>`;
      box.querySelectorAll("[data-open-task]").forEach((b) => {
        b.onclick = () => openTaskDetailModal(b.dataset.openTask, draw);
      });
    };

    container.querySelector("#btn-create-task").onclick = () => openCreateTaskModal(draw);
    ["#tk-q", "#tk-status", "#tk-prio", "#tk-emp", "#tk-from", "#tk-to"].forEach((sel) => {
      container.querySelector(sel).oninput = draw;
      container.querySelector(sel).onchange = draw;
    });
    await draw();
  }

  function openCreateTaskModal(onDone) {
    const empOpts = cachedEmployees
      .filter((e) => e.account_status === "Active")
      .map((e) => `<option value="${esc(e.employee_id)}">${esc(e.full_name)} — ${esc(e.department)}</option>`)
      .join("");
    const today = new Date().toISOString().slice(0, 10);
    const ov = openModal({
      title: "Assign New Task",
      wide: true,
      bodyHtml: `
        <form id="new-task-form" class="form-grid">
          <div class="field full"><label>Task Title *</label><input type="text" id="nt-title" required></div>
          <div class="field full"><label>Description</label><textarea id="nt-desc" placeholder="Describe deliverables, context, and expectations..."></textarea></div>
          <div class="field"><label>Assign To Employee *</label><select id="nt-emp" required>${empOpts}</select></div>
          <div class="field"><label>Priority *</label><select id="nt-prio"><option>Low</option><option selected>Medium</option><option>High</option><option>Critical</option></select></div>
          <div class="field"><label>Start Date</label><input type="date" id="nt-start" value="${today}"></div>
          <div class="field"><label>Due Date *</label><input type="date" id="nt-due" value="${today}" required></div>
          <div class="full flex-gap" style="justify-content:flex-end;">
            <button type="button" class="btn btn-secondary" onclick="closeModal()">Cancel</button>
            <button type="submit" class="btn btn-primary" id="nt-submit">Create &amp; Save to Drive</button>
          </div>
        </form>`,
    });
    ov.querySelector("#new-task-form").onsubmit = async (e) => {
      e.preventDefault();
      const btn = ov.querySelector("#nt-submit");
      btn.disabled = true; btn.textContent = "Saving...";
      try {
        await apiFetch("/api/tasks", {
          method: "POST",
          body: {
            task_title: ov.querySelector("#nt-title").value.trim(),
            description: ov.querySelector("#nt-desc").value.trim(),
            assigned_employee_id: ov.querySelector("#nt-emp").value,
            priority: ov.querySelector("#nt-prio").value,
            start_date: ov.querySelector("#nt-start").value,
            due_date: ov.querySelector("#nt-due").value,
          },
        });
        toast("Task created and saved to Google Drive.", "success");
        closeModal();
        onDone();
      } catch (err) { toast(err.message, "error"); btn.disabled = false; btn.textContent = "Create & Save to Drive"; }
    };
  }

  async function openTaskDetailModal(taskId, onDone) {
    const ov = openModal({ title: `Task ${taskId}`, wide: true, bodyHtml: loadingState() });
    try {
      const data = await apiFetch(`/api/tasks/${encodeURIComponent(taskId)}`);
      const t = data.task;
      const isArchived = t.workbook_status === "ARCHIVED";
      const timeline = (data.updates || [])
        .map(
          (u) => `<div class="timeline-item">
            <div class="timeline-head">
              <strong>${esc(u.author_name)}</strong> ${roleBadge(u.author_role)}
              <span>${esc(u.previous_status ? `${u.previous_status} → ` : "")}<strong>${esc(u.new_status)}</strong> (${u.completion_percentage}%)</span>
              <span class="mono">${esc(u.updated_date)}</span>
            </div>
            <div class="timeline-body">${esc(u.comment || "—")}</div>
          </div>`
        )
        .join("");

      ov.querySelector(".modal-body").innerHTML = `
        ${isArchived ? `<div class="alert alert-warning">This task is stored in archived workbook <strong>${esc(t.workbook_id)}</strong> (read-only).</div>` : ""}
        <div class="form-grid mb-2">
          <div class="full"><h4 style="margin:0 0 4px;">${esc(t.task_title)}</h4><p style="margin:0;color:#475569;">${esc(t.description || "No description.")}</p></div>
          <div class="field"><label>Assigned Employee</label><div>${esc(t.assigned_employee_name)}</div></div>
          <div class="field"><label>Assigned Manager</label><div>${esc(t.assigned_manager_name)}</div></div>
          <div class="field"><label>Status</label><div>${statusBadge(t.status, t.is_overdue)}</div></div>
          <div class="field"><label>Priority</label><div>${priorityBadge(t.priority)}</div></div>
          <div class="field"><label>Start / Due</label><div class="mono">${esc(t.start_date)} &rarr; ${esc(t.due_date)}</div></div>
          <div class="field"><label>Progress</label>${progressBar(t.completion_percentage, t.is_overdue)}</div>
        </div>
        ${!isArchived ? `
          <hr style="border:0;border-top:1px solid #e2e8f0;margin:16px 0;">
          <form id="td-update-form" class="form-grid">
            <div class="field"><label>Update Status</label><select id="tdu-status">
              ${["Not Started", "In Progress", "On Hold", "Completed"].map((s) => `<option ${s === t.status ? "selected" : ""}>${s}</option>`).join("")}
            </select></div>
            <div class="field"><label>Priority</label><select id="tdu-prio">
              ${["Low", "Medium", "High", "Critical"].map((p) => `<option ${p === t.priority ? "selected" : ""}>${p}</option>`).join("")}
            </select></div>
            <div class="field"><label>Due Date</label><input type="date" id="tdu-due" value="${esc(t.due_date)}"></div>
            <div class="field"><label>Completion %</label><input type="number" id="tdu-pct" min="0" max="100" value="${t.completion_percentage}"></div>
            <div class="field full"><label>Admin / Manager Feedback Comment</label><textarea id="tdu-comment" placeholder="Add review comment or guidance..."></textarea></div>
            <div class="full flex-gap" style="justify-content:flex-end;">
              <button type="submit" class="btn btn-primary" id="tdu-save">Save Task Update</button>
            </div>
          </form>` : ""}
        <hr style="border:0;border-top:1px solid #e2e8f0;margin:16px 0;">
        <h4 style="margin:0 0 12px;font-size:14px;">Update History</h4>
        <div class="timeline">${timeline || `<div class="cell-sub">No updates yet.</div>`}</div>`;

      const f = ov.querySelector("#td-update-form");
      if (f) {
        f.onsubmit = async (e) => {
          e.preventDefault();
          const btn = ov.querySelector("#tdu-save");
          btn.disabled = true; btn.textContent = "Saving...";
          try {
            await apiFetch(`/api/tasks/${encodeURIComponent(taskId)}`, {
              method: "PUT",
              body: {
                status: ov.querySelector("#tdu-status").value,
                priority: ov.querySelector("#tdu-prio").value,
                due_date: ov.querySelector("#tdu-due").value,
                completion_percentage: Number(ov.querySelector("#tdu-pct").value),
                manager_comment: ov.querySelector("#tdu-comment").value.trim(),
              },
            });
            toast("Task updated.", "success");
            closeModal();
            if (onDone) onDone();
          } catch (err) { toast(err.message, "error"); btn.disabled = false; btn.textContent = "Save Task Update"; }
        };
      }
    } catch (err) {
      ov.querySelector(".modal-body").innerHTML = `<div class="alert alert-danger">${esc(err.message)}</div>`;
    }
  }

  // ---------------- REPORTS ----------------
  async function renderReports() {
    container.innerHTML = loadingState("Generating summary...");
    const data = await apiFetch("/api/reports/summary?include_archived=false");
    container.innerHTML = `
      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Excel Report Exports</h3><div class="card-subtitle">Download freshly generated .xlsx reports directly from Google Drive data.</div></div>
        </div>
        <div class="card-body flex-gap">
          <button class="btn btn-primary" data-dl="employees">Export Employees (.xlsx)</button>
          <button class="btn btn-secondary" data-dl="tasks">Export All Tasks (.xlsx)</button>
          <button class="btn btn-secondary" data-dl="pending">Export Pending Tasks (.xlsx)</button>
          <button class="btn btn-secondary" data-dl="completed">Export Completed Tasks (.xlsx)</button>
          <button class="btn btn-secondary" data-dl="overdue">Export Overdue Tasks (.xlsx)</button>
          <button class="btn btn-secondary" id="dl-all-hist">Export Active + Archived Tasks (.xlsx)</button>
        </div>
      </div>
      <div class="card">
        <div class="card-header"><h3 class="card-title">Employee Performance Breakdown</h3></div>
        <div class="card-body flush">
          <div class="table-wrap"><table><thead><tr><th>Employee</th><th>Department</th><th>Total</th><th>Completed</th><th>Pending</th><th>Overdue</th><th>Completion Rate</th></tr></thead><tbody>
          ${data.by_employee
            .map(
              (r) => `<tr>
                <td><div class="cell-primary">${esc(r.full_name)}</div><div class="cell-sub mono">${esc(r.employee_id)}</div></td>
                <td>${esc(r.department)}</td>
                <td>${r.total_tasks}</td>
                <td>${r.completed_tasks}</td>
                <td>${r.pending_tasks}</td>
                <td>${r.overdue_tasks ? `<span class="badge badge-red">${r.overdue_tasks}</span>` : "0"}</td>
                <td>${progressBar(r.completion_rate)}</td>
              </tr>`
            )
            .join("")}
          </tbody></table></div>
        </div>
      </div>`;
    container.querySelectorAll("[data-dl]").forEach((b) => {
      b.onclick = () => apiDownload(`/api/reports/export?type=${b.dataset.dl}`, `${b.dataset.dl}_report.xlsx`).catch((e) => toast(e.message, "error"));
    });
    container.querySelector("#dl-all-hist").onclick = () =>
      apiDownload("/api/reports/export?type=tasks&include_archived=true", "all_tasks_including_archived.xlsx").catch((e) => toast(e.message, "error"));
  }

  // ---------------- ACTIVITY LOGS ----------------
  async function renderActivity() {
    container.innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">Audit &amp; Activity Log</h3></div>
        <div class="card-body">
          <div class="toolbar">
            <input type="search" id="act-q" class="grow" placeholder="Search action, description, or user ID...">
            <button class="btn btn-secondary" id="act-refresh">Refresh</button>
          </div>
          <div id="act-box">${loadingState()}</div>
        </div>
      </div>`;
    const draw = async () => {
      const q = container.querySelector("#act-q").value.trim();
      const data = await apiFetch("/api/admin/activity-logs?limit=300&q=" + encodeURIComponent(q));
      const box = container.querySelector("#act-box");
      if (!data.logs.length) { box.innerHTML = emptyState("No activity records", "No matching audit entries found."); return; }
      box.innerHTML = `<div class="table-wrap"><table><thead><tr><th>Timestamp (UTC)</th><th>Action</th><th>Description</th><th>User ID</th></tr></thead><tbody>
        ${data.logs.map((l) => `<tr><td class="mono">${esc(l.timestamp)}</td><td><span class="badge badge-indigo">${esc(l.action)}</span></td><td>${esc(l.description)}</td><td class="mono">${esc(l.user_id)}</td></tr>`).join("")}
      </tbody></table></div>`;
    };
    container.querySelector("#act-q").oninput = draw;
    container.querySelector("#act-refresh").onclick = draw;
    await draw();
  }

  // ---------------- STORAGE STATUS ----------------
  async function renderStorage() {
    container.innerHTML = loadingState("Inspecting Google Drive storage status...");
    const st = await apiFetch("/api/admin/storage/status");
    const q = st.quota || {};
    const usedPct = q.limit_bytes ? Math.min(100, Math.round((q.usage_bytes / q.limit_bytes) * 100)) : 0;
    container.innerHTML = `
      ${st.warnings.map((w) => `<div class="alert alert-warning">${esc(w)}</div>`).join("")}
      <div class="kpi-grid">
        <div class="kpi-card accent-blue"><div class="kpi-label">Drive Used</div><div class="kpi-value">${q.usage_mb !== undefined ? q.usage_mb + " MB" : "—"}</div><div class="kpi-foot">${q.limit_mb ? "of " + q.limit_mb + " MB quota" : "Quota info unavailable"}</div></div>
        <div class="kpi-card accent-green"><div class="kpi-label">Drive Free Space</div><div class="kpi-value">${q.free_mb !== null && q.free_mb !== undefined ? q.free_mb + " MB" : "—"}</div><div class="kpi-foot">Stops writes below ${st.thresholds.quota_stop_mb} MB</div></div>
        <div class="kpi-card accent-blue"><div class="kpi-label">Active Workbook</div><div class="kpi-value">${st.active_size_mb} MB</div><div class="kpi-foot">Rotates at ${st.thresholds.rotate_size_mb} MB</div></div>
        <div class="kpi-card accent-amber"><div class="kpi-label">Journal Status</div><div class="kpi-value">${st.journal_summary.completed}/${st.journal_summary.total_entries}</div><div class="kpi-foot">${st.journal_summary.pending_or_attention} pending/attention</div></div>
      </div>
      <div class="card">
        <div class="card-header"><h3 class="card-title">Personal Google Drive Account Quota</h3><span class="badge badge-green">Connected</span></div>
        <div class="card-body">
          <div class="mb-2"><strong>Account:</strong> ${esc(q.account_email || "Personal Gmail")} &middot; <strong>Root Folder ID:</strong> <code>${esc(st.root_folder_id)}</code></div>
          ${progressBar(usedPct, usedPct >= 90)}
          <div class="alert alert-info mt-3 mb-0">${esc(st.quota_note)}</div>
        </div>
      </div>
      <div class="card">
        <div class="card-header"><h3 class="card-title">Single-Writer Queue &amp; Concurrency</h3></div>
        <div class="card-body">
          <div class="form-grid">
            <div class="field"><label>Writer Queue Running</label><div>${st.queue.running ? '<span class="badge badge-green">Active (Single-Writer)</span>' : '<span class="badge badge-red">Stopped</span>'}</div></div>
            <div class="field"><label>Queue Depth</label><div>${st.queue.queue_depth} pending</div></div>
            <div class="field"><label>Processed Writes</label><div>${st.queue.processed_count} (${st.queue.failed_count} failed)</div></div>
            <div class="field"><label>Last Verified Write (UTC)</label><div class="mono">${esc(st.last_successful_write_at || "None yet")}</div></div>
            <div class="field"><label>Read Cache (Memory Only)</label><div>${st.cache.entries} cached workbook(s), TTL ${st.cache.ttl_seconds}s</div></div>
          </div>
          <div class="alert alert-warning mt-3 mb-0">${esc(st.concurrency_note)}</div>
        </div>
      </div>`;
  }

  // ---------------- WORKBOOKS & RECOVERY ----------------
  async function renderWorkbooks() {
    container.innerHTML = loadingState("Loading workbook index and operation journal...");
    const st = await apiFetch("/api/admin/storage/status");
    const rec = st.last_recovery_report;
    const attn = st.journal_summary.attention_items || [];
    container.innerHTML = `
      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Google Drive Excel Workbooks</h3><div class="card-subtitle">All files tracked by Google Drive File ID in Master_Index.xlsx.</div></div>
          <div class="flex-gap">
            <button class="btn btn-secondary" id="btn-run-recovery">Run Recovery Check</button>
            <button class="btn btn-primary" id="btn-rotate-now">Rotate Active Workbook</button>
          </div>
        </div>
        <div class="card-body flush">
          <div class="table-wrap"><table><thead><tr><th>ID</th><th>File Name</th><th>Folder</th><th>Status</th><th>Tasks</th><th>Size</th><th>Last Updated</th></tr></thead><tbody>
          ${st.workbooks
            .map(
              (w) => `<tr>
                <td class="mono">${esc(w.WorkbookID)}</td>
                <td><div class="cell-primary">${esc(w.FileName)}</div><div class="cell-sub mono">Drive ID: ${esc(w.DriveFileID)}</div></td>
                <td>${esc(w.FolderName)}</td>
                <td>${statusBadge(w.Status)}</td>
                <td>${esc(w.TaskCount || 0)}</td>
                <td>${formatBytes(w.FileSizeBytes)}</td>
                <td class="mono">${esc(w.LastUpdatedDate)}</td>
              </tr>`
            )
            .join("")}
          </tbody></table></div>
        </div>
      </div>
      <div class="card">
        <div class="card-header"><h3 class="card-title">Operation Journal &amp; Recovery Status</h3></div>
        <div class="card-body">
          ${rec ? `<div class="alert alert-info">Last recovery run: checked <strong>${rec.checked || 0}</strong> incomplete item(s), reconciled <strong>${rec.reconciled_already_applied || 0}</strong>, replayed <strong>${rec.replayed_succeeded || 0}</strong>, needs attention <strong>${rec.needs_admin_attention || 0}</strong>.</div>` : `<div class="cell-sub mb-2">No startup recovery report recorded yet.</div>`}
          ${attn.length
            ? `<div class="table-wrap"><table><thead><tr><th>Operation ID</th><th>Type</th><th>Status</th><th>Attempts</th><th>Message</th></tr></thead><tbody>
              ${attn.map((j) => `<tr><td class="mono">${esc(j.OperationID)}</td><td>${esc(j.OperationType)}</td><td>${statusBadge(j.Status)}</td><td>${esc(j.AttemptCount)}</td><td>${esc(j.ErrorMessage || "—")}</td></tr>`).join("")}
              </tbody></table></div>`
            : emptyState("Journal is clean", "All recorded write operations completed and were verified in Google Drive.")}
        </div>
      </div>`;

    container.querySelector("#btn-run-recovery").onclick = async () => {
      try {
        const res = await apiFetch("/api/admin/storage/recover", { method: "POST" });
        toast(`Recovery checked ${res.report.checked || 0} pending operations.`, "success");
        renderWorkbooks();
      } catch (err) { toast(err.message, "error"); }
    };
    container.querySelector("#btn-rotate-now").onclick = async () => {
      const ok = await confirmDialog({
        title: "Rotate Active Excel Workbook",
        message: "This moves the current Employee_Data workbook to Archives/ (no records are deleted!) and creates a new active workbook carrying forward all Employees and Users.",
        confirmText: "Rotate Now",
      });
      if (!ok) return;
      try {
        await apiFetch("/api/admin/storage/rotate", { method: "POST", body: { reason: "Manual rotation by administrator" } });
        toast("Workbook rotated cleanly! Old records preserved in Archives.", "success");
        renderWorkbooks();
      } catch (err) { toast(err.message, "error"); }
    };
  }

  // ---------------- ARCHIVED RECORDS ----------------
  async function renderArchives() {
    container.innerHTML = `
      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Search Archived Historical Tasks</h3><div class="card-subtitle">Uses Master_Index.xlsx to read only the relevant archived Excel workbook(s).</div></div>
        </div>
        <div class="card-body">
          <div class="toolbar">
            <input type="search" id="ar-q" class="grow" placeholder="Task ID or title...">
            <input type="date" id="ar-from" style="width:150px;">
            <input type="date" id="ar-to" style="width:150px;">
            <button class="btn btn-primary" id="ar-search">Search Archives</button>
          </div>
          <div id="ar-box">${emptyState("Search historical archives", "Enter a filter or click Search Archives to query archived workbooks.")}</div>
        </div>
      </div>`;
    const runSearch = async () => {
      const box = container.querySelector("#ar-box");
      box.innerHTML = loadingState("Searching archived workbooks...");
      const qs = new URLSearchParams({
        archived_only: "true",
        q: container.querySelector("#ar-q").value.trim(),
        date_from: container.querySelector("#ar-from").value,
        date_to: container.querySelector("#ar-to").value,
      }).toString();
      const data = await apiFetch("/api/tasks?" + qs);
      if (!data.tasks.length) { box.innerHTML = emptyState("No archived tasks found", "Workbooks move to Archives once rotation occurs."); return; }
      box.innerHTML = `<div class="table-wrap"><table><thead><tr><th>Task</th><th>Workbook</th><th>Assigned To</th><th>Status</th><th>Due Date</th><th></th></tr></thead><tbody>
        ${data.tasks.map((t) => `<tr>
          <td><div class="cell-primary">${esc(t.task_title)}</div><div class="cell-sub mono">${esc(t.task_id)}</div></td>
          <td class="mono">${esc(t.workbook_id)}</td>
          <td>${esc(t.assigned_employee_name)}</td>
          <td>${statusBadge(t.status)}</td>
          <td class="mono">${esc(t.due_date)}</td>
          <td><button class="btn btn-secondary btn-sm" data-open-arch="${esc(t.task_id)}">View</button></td>
        </tr>`).join("")}
      </tbody></table></div>`;
      box.querySelectorAll("[data-open-arch]").forEach((b) => {
        b.onclick = () => openTaskDetailModal(b.dataset.openArch, null);
      });
    };
    container.querySelector("#ar-search").onclick = runSearch;
  }

  // ---------------- SETTINGS ----------------
  async function renderSettings() {
    container.innerHTML = loadingState("Loading Storage_Config.xlsx settings...");
    const data = await apiFetch("/api/admin/settings");
    const items = data.settings || [];
    container.innerHTML = `
      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Application Settings</h3><div class="card-subtitle">Saved directly to <code>System/Storage_Config.xlsx</code> in your Google Drive.</div></div>
        </div>
        <div class="card-body">
          <form id="settings-form" style="display:flex;flex-direction:column;gap:14px;">
            ${items
              .map(
                (s) => `<div class="field">
                  <label>${esc(s.Key)} <span style="font-weight:400;color:#64748b;">— ${esc(s.Description)}</span></label>
                  <input type="text" data-setting-key="${esc(s.Key)}" value="${esc(s.Value)}">
                </div>`
              )
              .join("")}
            <div><button type="submit" class="btn btn-primary" id="st-save">Save Settings to Drive</button></div>
          </form>
        </div>
      </div>`;
    container.querySelector("#settings-form").onsubmit = async (e) => {
      e.preventDefault();
      const btn = container.querySelector("#st-save");
      btn.disabled = true; btn.textContent = "Saving...";
      const payload = {};
      container.querySelectorAll("[data-setting-key]").forEach((inp) => {
        payload[inp.dataset.settingKey] = inp.value.trim();
      });
      try {
        await apiFetch("/api/admin/settings", { method: "PUT", body: { settings: payload } });
        toast("Settings saved to Storage_Config.xlsx!", "success");
        refreshOrgName();
      } catch (err) { toast(err.message, "error"); }
      btn.disabled = false; btn.textContent = "Save Settings to Drive";
    };
  }

  navigate("dashboard");
})();
