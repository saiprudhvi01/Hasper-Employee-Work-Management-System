(function () {
  const user = requireRoleSession(["md", "admin"], "../login.html");
  if (!user) return;
  initSidebarToggle();

  const container = document.getElementById("view-container");
  const titleEl = document.getElementById("page-title");
  document.getElementById("btn-logout-top").onclick = () => handleLogout("../login.html");
  document.getElementById("btn-logout-side").onclick = () => handleLogout("../login.html");

  const titles = {
    pulse: "Executive Live Pulse",
    employees: "What Every Employee Is Doing",
    departments: "Departments & Managers",
    tasks: "All Hasper Tasks",
    reports: "Executive Reports & Excel Export",
    activity: "Company Activity Feed",
    profile: "My Profile",
  };

  let lastDashboard = null;

  function navigate(view) {
    syncActiveNav("#md-nav", view);
    titleEl.textContent = titles[view] || "MD Executive View";
    if (window.__closeMobileSidebar) window.__closeMobileSidebar();
    renderView(view).catch((err) => {
      container.innerHTML = `<div class="alert alert-danger">${esc(err.message)}</div>`;
    });
  }
  document.querySelectorAll("#md-nav .nav-item[data-view]").forEach((b) => {
    b.onclick = () => navigate(b.dataset.view);
  });
  bindMobileDock(navigate);

  async function renderView(view) {
    if (view === "pulse") return renderPulse();
    if (view === "employees") return renderEmployeesPulse();
    if (view === "departments") return renderDepartments();
    if (view === "tasks") return renderAllTasks();
    if (view === "reports") return renderReports();
    if (view === "activity") return renderActivity();
    if (view === "profile") return renderProfileView(container);
  }

  function employeeCardHtml(emp) {
    const focus = emp.current_focus_task;
    const st = emp.task_stats;
    const latest = emp.latest_update;
    const initials = (emp.full_name || "E").split(" ").map((p) => p[0]).join("").slice(0, 2).toUpperCase();
    return `
      <div class="task-card clickable ${st.overdue_tasks ? "overdue" : ""}" data-emp-drill="${esc(emp.employee_id)}">
        <div class="task-card-top">
          <div style="display:flex;align-items:center;gap:11px;min-width:0;">
            <div class="avatar lg">${esc(initials)}</div>
            <div style="min-width:0;">
              <h4 class="task-card-title" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(emp.full_name)}</h4>
              <div class="cell-sub">${esc(emp.designation)} &middot; ${esc(emp.department)}</div>
            </div>
          </div>
          ${st.overdue_tasks ? `<span class="badge badge-red">${st.overdue_tasks} Overdue</span>` : st.in_progress_tasks ? `<span class="badge badge-blue">Active</span>` : `<span class="badge badge-green">Clear</span>`}
        </div>
        <div class="pulse-focus">
          <div class="pulse-focus-label">${focus ? (focus.is_overdue ? "⚠️ Overdue Focus" : "Current Focus") : "Workload"}</div>
          ${focus
            ? `<div class="cell-primary" style="margin-bottom:3px;">${esc(focus.task_title)}</div>
               <div class="cell-sub">${esc(focus.status)} &middot; Due ${esc(focus.due_date)}</div>
               <div class="mt-1">${progressBar(focus.completion_percentage, focus.is_overdue)}</div>`
            : `<div class="cell-sub">No active pending tasks right now.</div>`}
        </div>
        ${latest && latest.comment
          ? `<div class="cell-sub" style="font-style:italic;">“${esc(latest.comment.slice(0, 110))}${latest.comment.length > 110 ? "…" : ""}”</div>`
          : ""}
        <div class="task-card-meta" style="justify-content:space-between;margin-top:auto;">
          <span>Done: <strong>${st.completed_tasks}/${st.total_tasks}</strong></span>
          <span>Avg: <strong>${emp.avg_completion}%</strong></span>
          <span style="color:var(--primary);font-weight:700;">Inspect &rarr;</span>
        </div>
      </div>`;
  }

  async function renderPulse() {
    container.innerHTML = loadingState("Loading live executive pulse...");
    const data = await apiFetch("/api/md/dashboard");
    lastDashboard = data;
    const s = data.stats;

    container.innerHTML = `
      <div class="hero-banner">
        <div>
          <h2>Hasper Executive Overview</h2>
          <p>See what every single employee is working on right now, spot overdue deliverables instantly, and leave executive feedback directly on any task.</p>
          <div class="flex-gap mt-2">
            <button class="btn btn-primary btn-sm" id="md-go-people">Explore All Employees</button>
            <button class="btn btn-secondary btn-sm" id="md-refresh" style="background:rgba(255,255,255,0.12);color:#fff;border-color:rgba(255,255,255,0.22);">↻ Refresh Live Data</button>
          </div>
        </div>
        <div style="display:flex;align-items:center;gap:14px;">
          ${progressRing(s.completion_rate, 88, 8, "#38bdf8", "#ffffff")}
          <div style="font-size:12.5px;color:#cbd5e1;line-height:1.5;">
            <strong style="color:#fff;font-size:14px;display:block;">Company Completion</strong>
            ${s.completed_tasks} of ${s.total_tasks} tasks done
          </div>
        </div>
      </div>

      <div class="kpi-grid">
        <div class="kpi-card accent-purple"><div class="kpi-label">Employees</div><div class="kpi-value">${s.total_employees}</div><div class="kpi-foot">${s.employees_currently_working} actively working</div></div>
        <div class="kpi-card accent-blue"><div class="kpi-label">Managers</div><div class="kpi-value">${s.managers}</div><div class="kpi-foot">Cross-team enabled</div></div>
        <div class="kpi-card accent-blue"><div class="kpi-label">In Progress</div><div class="kpi-value">${s.in_progress_tasks}</div><div class="kpi-foot">${s.pending_tasks} total pending</div></div>
        <div class="kpi-card accent-green"><div class="kpi-label">Completed</div><div class="kpi-value">${s.completed_tasks}</div><div class="kpi-foot">${s.completion_rate}% completion rate</div></div>
        <div class="kpi-card accent-red"><div class="kpi-label">Overdue</div><div class="kpi-value">${s.overdue_tasks}</div><div class="kpi-foot">Needs attention</div></div>
      </div>

      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">What Everyone Is Doing Now</h3><div class="card-subtitle">Tap any employee card to inspect all tasks, deadlines, and progress notes.</div></div>
          <button class="btn btn-secondary btn-sm" id="md-view-all-emp">Filter &amp; Search</button>
        </div>
        <div class="card-body">
          ${data.employee_pulse.length
            ? `<div class="task-card-grid">${data.employee_pulse.slice(0, 9).map(employeeCardHtml).join("")}</div>`
            : emptyState("No employees found", "Ask Admin to add employees or seed the demo accounts.")}
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header"><h3 class="card-title">Department Progress</h3></div>
          <div class="card-body">
            <div class="bar-list">
              ${data.departments.map((d) => `
                <div class="bar-row">
                  <div class="bar-label">${esc(d.department)}</div>
                  <div class="progress-track"><div class="progress-fill ${d.overdue_tasks ? "danger" : d.completion_rate >= 80 ? "done" : ""}" style="width:${d.completion_rate}%"></div></div>
                  <div class="bar-num">${d.completion_rate}%</div>
                </div>`).join("") || `<div class="cell-sub">No departments yet.</div>`}
            </div>
          </div>
        </div>
        <div class="card">
          <div class="card-header"><h3 class="card-title">Latest Company Updates</h3></div>
          <div class="card-body">
            <div class="timeline">
              ${data.recent_updates.slice(0, 6).map((u) => `
                <div class="timeline-item">
                  <div class="timeline-head"><strong>${esc(u.author_name)}</strong> ${roleBadge(u.author_role)} <span>${esc(u.new_status)} (${u.completion_percentage}%)</span></div>
                  <div class="timeline-body">${esc(u.comment || "—")}</div>
                </div>`).join("") || `<div class="cell-sub">No updates yet.</div>`}
            </div>
          </div>
        </div>
      </div>`;

    init3DTilt(container);
    container.querySelector("#md-go-people").onclick = () => navigate("employees");
    container.querySelector("#md-view-all-emp").onclick = () => navigate("employees");
    container.querySelector("#md-refresh").onclick = renderPulse;
    container.querySelectorAll("[data-emp-drill]").forEach((el) => {
      el.onclick = () => openEmployeeDrilldown(el.dataset.empDrill);
    });
  }

  async function renderEmployeesPulse() {
    if (!lastDashboard) {
      container.innerHTML = loadingState("Loading employees...");
      lastDashboard = await apiFetch("/api/md/dashboard");
    }
    const depts = [...new Set(lastDashboard.employee_pulse.map((e) => e.department).filter(Boolean))].sort();
    container.innerHTML = `
      <div class="card">
        <div class="card-header">
          <div><h3 class="card-title">Live Employee Activity Board</h3><div class="card-subtitle">Instant view of every Hasper employee's active task, progress, and latest update.</div></div>
          <button class="btn btn-secondary btn-sm" id="ep-refresh">↻ Refresh</button>
        </div>
        <div class="card-body">
          <div class="toolbar">
            <input type="search" id="md-emp-q" class="grow" placeholder="Search employee name, role, department, or current task...">
            <select id="md-emp-dept" style="width:170px;"><option value="">All Departments</option>${depts.map((d) => `<option>${esc(d)}</option>`).join("")}</select>
            <select id="md-emp-filter" style="width:160px;"><option value="">All Status</option><option value="overdue">Has Overdue</option><option value="active">Actively Working</option><option value="clear">No Active Tasks</option></select>
          </div>
          <div id="md-emp-grid"></div>
        </div>
      </div>`;

    const draw = () => {
      const q = container.querySelector("#md-emp-q").value.trim().toLowerCase();
      const dept = container.querySelector("#md-emp-dept").value;
      const flt = container.querySelector("#md-emp-filter").value;
      const items = lastDashboard.employee_pulse.filter((e) => {
        if (dept && e.department !== dept) return false;
        if (flt === "overdue" && !e.task_stats.overdue_tasks) return false;
        if (flt === "active" && !e.task_stats.in_progress_tasks) return false;
        if (flt === "clear" && e.task_stats.pending_tasks) return false;
        if (q) {
          const hay = `${e.full_name} ${e.designation} ${e.department} ${e.current_focus_task ? e.current_focus_task.task_title : ""}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });
      const box = container.querySelector("#md-emp-grid");
      box.innerHTML = items.length ? `<div class="task-card-grid">${items.map(employeeCardHtml).join("")}</div>` : emptyState("No matching employees", "Try clearing your search filter.");
      init3DTilt(box);
      box.querySelectorAll("[data-emp-drill]").forEach((el) => {
        el.onclick = () => openEmployeeDrilldown(el.dataset.empDrill);
      });
    };

    container.querySelector("#ep-refresh").onclick = async () => {
      lastDashboard = await apiFetch("/api/md/dashboard");
      draw();
      toast("Live data refreshed.", "success");
    };
    ["#md-emp-q", "#md-emp-dept", "#md-emp-filter"].forEach((s) => {
      container.querySelector(s).oninput = draw;
      container.querySelector(s).onchange = draw;
    });
    draw();
  }

  async function openEmployeeDrilldown(employeeId) {
    const ov = openModal({ title: "Employee Work Summary", wide: true, bodyHtml: loadingState() });
    try {
      const data = await apiFetch(`/api/md/employees/${encodeURIComponent(employeeId)}`);
      const e = data.employee;
      const s = data.stats;
      ov.querySelector(".modal-header h3").textContent = `${e.full_name} — ${e.department}`;
      ov.querySelector(".modal-body").innerHTML = `
        <div class="kpi-grid" style="grid-template-columns:repeat(auto-fit,minmax(120px,1fr));">
          <div class="kpi-card accent-blue"><div class="kpi-label">Total</div><div class="kpi-value" style="font-size:22px;">${s.total_tasks}</div></div>
          <div class="kpi-card accent-amber"><div class="kpi-label">Pending</div><div class="kpi-value" style="font-size:22px;">${s.pending_tasks}</div></div>
          <div class="kpi-card accent-green"><div class="kpi-label">Done</div><div class="kpi-value" style="font-size:22px;">${s.completed_tasks}</div></div>
          <div class="kpi-card accent-red"><div class="kpi-label">Overdue</div><div class="kpi-value" style="font-size:22px;">${s.overdue_tasks}</div></div>
        </div>
        <div class="cell-sub mb-2">${esc(e.designation)} &middot; Email: ${esc(e.email)} &middot; Manager: ${esc(e.manager_name || "—")}</div>
        <h4 style="margin:12px 0 8px;">Assigned Tasks</h4>
        ${data.tasks.length
          ? `<div class="table-wrap mb-2"><table><thead><tr><th>Task</th><th>Priority</th><th>Due</th><th>Status</th><th>Progress</th><th></th></tr></thead><tbody>
            ${data.tasks.map((t) => `<tr>
              <td><div class="cell-primary">${esc(t.task_title)}</div><div class="cell-sub mono">${esc(t.task_id)}</div></td>
              <td>${priorityBadge(t.priority)}</td>
              <td class="mono">${esc(t.due_date)}</td>
              <td>${statusBadge(t.status, t.is_overdue)}</td>
              <td>${progressBar(t.completion_percentage, t.is_overdue)}</td>
              <td><button class="btn btn-secondary btn-sm" data-md-task="${esc(t.task_id)}">Feedback</button></td>
            </tr>`).join("")}
            </tbody></table></div>`
          : `<div class="cell-sub mb-2">No tasks assigned yet.</div>`}
        <h4 style="margin:14px 0 8px;">Recent Updates</h4>
        <div class="timeline">
          ${data.updates.slice(0, 10).map((u) => `<div class="timeline-item">
            <div class="timeline-head"><strong>${esc(u.author_name)}</strong> ${roleBadge(u.author_role)} <span>${esc(u.new_status)} (${u.completion_percentage}%)</span> <span class="mono">${esc(u.updated_date)}</span></div>
            <div class="timeline-body">${esc(u.comment || "—")}</div>
          </div>`).join("") || `<div class="cell-sub">No updates yet.</div>`}
        </div>`;
      ov.querySelectorAll("[data-md-task]").forEach((b) => {
        b.onclick = () => openTaskFeedbackModal(b.dataset.mdTask);
      });
    } catch (err) {
      ov.querySelector(".modal-body").innerHTML = `<div class="alert alert-danger">${esc(err.message)}</div>`;
    }
  }

  async function renderDepartments() {
    container.innerHTML = loadingState("Loading departments & managers...");
    const data = await apiFetch("/api/md/dashboard");
    lastDashboard = data;
    container.innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">Department Health</h3></div>
        <div class="card-body">
          <div class="task-card-grid">
            ${data.departments.map((d) => `
              <div class="task-card">
                <div class="task-card-top">
                  <div><h4 class="task-card-title">${esc(d.department)}</h4><div class="cell-sub">${d.employees} member(s)</div></div>
                  ${progressRing(d.completion_rate, 58, 6, d.overdue_tasks ? "#ef4444" : "#3b82f6")}
                </div>
                <div class="task-card-meta"><span>Total: <strong>${d.total_tasks}</strong></span><span>Done: <strong>${d.completed_tasks}</strong></span><span>Overdue: <strong style="color:${d.overdue_tasks ? "var(--danger)" : "inherit"}">${d.overdue_tasks}</strong></span></div>
              </div>`).join("")}
          </div>
        </div>
      </div>
      <div class="card">
        <div class="card-header"><h3 class="card-title">Managers Overview</h3></div>
        <div class="card-body flush">
          <div class="table-wrap"><table><thead><tr><th>Manager</th><th>Department</th><th>Direct Team</th><th>Tasks Assigned</th><th>Overdue</th></tr></thead><tbody>
            ${data.managers.map((m) => `<tr>
              <td><div class="cell-primary">${esc(m.full_name)}</div><div class="cell-sub">${esc(m.email)}</div></td>
              <td>${esc(m.department)}</td>
              <td>${m.team_size}</td>
              <td>${m.task_stats.completed_tasks}/${m.task_stats.total_tasks} done</td>
              <td>${m.task_stats.overdue_tasks ? `<span class="badge badge-red">${m.task_stats.overdue_tasks}</span>` : "0"}</td>
            </tr>`).join("")}
          </tbody></table></div>
        </div>
      </div>`;
    init3DTilt(container);
  }

  async function renderAllTasks() {
    container.innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">All Tasks Across Hasper</h3></div>
        <div class="card-body">
          <div class="toolbar">
            <input type="search" id="mdt-q" class="grow" placeholder="Search task ID or title...">
            <select id="mdt-st" style="width:145px;"><option value="">All Status</option><option>Not Started</option><option>In Progress</option><option>On Hold</option><option>Completed</option></select>
            <select id="mdt-pr" style="width:130px;"><option value="">All Priority</option><option>Low</option><option>Medium</option><option>High</option><option>Critical</option></select>
            <label class="checkbox-row"><input type="checkbox" id="mdt-arch"> Include Archived</label>
          </div>
          <div id="mdt-box">${loadingState()}</div>
        </div>
      </div>`;
    const draw = async () => {
      const qs = new URLSearchParams({
        q: container.querySelector("#mdt-q").value.trim(),
        status: container.querySelector("#mdt-st").value,
        priority: container.querySelector("#mdt-pr").value,
        include_archived: container.querySelector("#mdt-arch").checked ? "true" : "false",
      }).toString();
      const data = await apiFetch("/api/tasks?" + qs);
      const box = container.querySelector("#mdt-box");
      if (!data.tasks.length) { box.innerHTML = emptyState("No tasks found", "Adjust your filters."); return; }
      box.innerHTML = `<div class="table-wrap"><table><thead><tr><th>Task</th><th>Employee</th><th>Manager</th><th>Priority</th><th>Due</th><th>Status</th><th>Progress</th><th></th></tr></thead><tbody>
        ${data.tasks.map((t) => `<tr>
          <td><div class="cell-primary">${esc(t.task_title)}</div><div class="cell-sub mono">${esc(t.task_id)}</div></td>
          <td>${esc(t.assigned_employee_name)}</td>
          <td>${esc(t.assigned_manager_name)}</td>
          <td>${priorityBadge(t.priority)}</td>
          <td class="mono">${esc(t.due_date)}</td>
          <td>${statusBadge(t.status, t.is_overdue)}</td>
          <td>${progressBar(t.completion_percentage, t.is_overdue)}</td>
          <td><button class="btn btn-secondary btn-sm" data-md-task="${esc(t.task_id)}">Review</button></td>
        </tr>`).join("")}
      </tbody></table></div>`;
      box.querySelectorAll("[data-md-task]").forEach((b) => {
        b.onclick = () => openTaskFeedbackModal(b.dataset.mdTask);
      });
    };
    ["#mdt-q", "#mdt-st", "#mdt-pr", "#mdt-arch"].forEach((s) => {
      container.querySelector(s).oninput = draw;
      container.querySelector(s).onchange = draw;
    });
    await draw();
  }

  async function openTaskFeedbackModal(taskId) {
    const ov = openModal({ title: `Task ${taskId}`, wide: true, bodyHtml: loadingState() });
    try {
      const data = await apiFetch(`/api/tasks/${encodeURIComponent(taskId)}`);
      const t = data.task;
      const isArchived = t.workbook_status === "ARCHIVED";
      const timeline = (data.updates || []).map((u) => `
        <div class="timeline-item">
          <div class="timeline-head"><strong>${esc(u.author_name)}</strong> ${roleBadge(u.author_role)} <span><strong>${esc(u.new_status)}</strong> (${u.completion_percentage}%)</span> <span class="mono">${esc(u.updated_date)}</span></div>
          <div class="timeline-body">${esc(u.comment || "—")}</div>
        </div>`).join("");
      ov.querySelector(".modal-body").innerHTML = `
        <h4 style="margin:0 0 6px;">${esc(t.task_title)}</h4>
        <p style="margin:0 0 12px;color:var(--text-secondary);">${esc(t.description || "No description.")}</p>
        <div class="task-card-meta mb-2">${priorityBadge(t.priority)} ${statusBadge(t.status, t.is_overdue)} <span>Employee: <strong>${esc(t.assigned_employee_name)}</strong></span> <span>Due: <strong class="mono">${esc(t.due_date)}</strong></span></div>
        ${progressBar(t.completion_percentage, t.is_overdue)}
        ${!isArchived ? `
          <hr style="border:0;border-top:1px solid var(--border);margin:16px 0;">
          <form id="md-fb-form" class="field" style="gap:10px;">
            <label>Executive Note / MD Feedback</label>
            <textarea id="md-fb-text" placeholder="Leave a quick directive or feedback for the employee & manager..." required></textarea>
            <div style="text-align:right;"><button type="submit" class="btn btn-primary" id="md-fb-btn">Post Executive Note</button></div>
          </form>` : `<div class="alert alert-warning mt-2">Archived task (read-only).</div>`}
        <hr style="border:0;border-top:1px solid var(--border);margin:16px 0;">
        <div class="timeline">${timeline || `<div class="cell-sub">No updates yet.</div>`}</div>`;
      const f = ov.querySelector("#md-fb-form");
      if (f) {
        f.onsubmit = async (e) => {
          e.preventDefault();
          const btn = ov.querySelector("#md-fb-btn");
          btn.disabled = true; btn.textContent = "Posting...";
          try {
            await apiFetch(`/api/tasks/${encodeURIComponent(taskId)}/comment`, {
              method: "POST",
              body: { comment: ov.querySelector("#md-fb-text").value.trim() },
            });
            toast("Executive note saved to Google Drive.", "success");
            closeModal();
            lastDashboard = null;
          } catch (err) { toast(err.message, "error"); btn.disabled = false; btn.textContent = "Post Executive Note"; }
        };
      }
    } catch (err) {
      ov.querySelector(".modal-body").innerHTML = `<div class="alert alert-danger">${esc(err.message)}</div>`;
    }
  }

  async function renderReports() {
    container.innerHTML = loadingState("Loading report summary...");
    const data = await apiFetch("/api/reports/summary?include_archived=false");
    container.innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">Download Excel Reports</h3></div>
        <div class="card-body flex-gap">
          <button class="btn btn-primary" data-dl="tasks">All Tasks (.xlsx)</button>
          <button class="btn btn-secondary" data-dl="employees">Employee Directory (.xlsx)</button>
          <button class="btn btn-secondary" data-dl="pending">Pending Tasks (.xlsx)</button>
          <button class="btn btn-secondary" data-dl="completed">Completed Tasks (.xlsx)</button>
          <button class="btn btn-secondary" data-dl="overdue">Overdue Tasks (.xlsx)</button>
        </div>
      </div>
      <div class="card">
        <div class="card-header"><h3 class="card-title">Performance by Employee</h3></div>
        <div class="card-body flush">
          <div class="table-wrap"><table><thead><tr><th>Employee</th><th>Department</th><th>Total</th><th>Done</th><th>Pending</th><th>Overdue</th><th>Rate</th></tr></thead><tbody>
            ${data.by_employee.map((r) => `<tr>
              <td><div class="cell-primary">${esc(r.full_name)}</div></td>
              <td>${esc(r.department)}</td><td>${r.total_tasks}</td><td>${r.completed_tasks}</td><td>${r.pending_tasks}</td>
              <td>${r.overdue_tasks ? `<span class="badge badge-red">${r.overdue_tasks}</span>` : "0"}</td>
              <td>${progressBar(r.completion_rate)}</td>
            </tr>`).join("")}
          </tbody></table></div>
        </div>
      </div>`;
    container.querySelectorAll("[data-dl]").forEach((b) => {
      b.onclick = () => apiDownload(`/api/reports/export?type=${b.dataset.dl}`, `hasper_${b.dataset.dl}.xlsx`).catch((e) => toast(e.message, "error"));
    });
  }

  async function renderActivity() {
    container.innerHTML = loadingState("Loading audit feed...");
    const data = await apiFetch("/api/md/activity-logs");
    container.innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">Company Activity Log</h3></div>
        <div class="card-body flush">
          <div class="table-wrap"><table><thead><tr><th>Time (UTC)</th><th>Action</th><th>Description</th><th>User ID</th></tr></thead><tbody>
            ${data.logs.map((l) => `<tr><td class="mono">${esc(l.timestamp)}</td><td><span class="badge badge-indigo">${esc(l.action)}</span></td><td>${esc(l.description)}</td><td class="mono">${esc(l.user_id)}</td></tr>`).join("")}
          </tbody></table></div>
        </div>
      </div>`;
  }

  navigate("pulse");
})();
