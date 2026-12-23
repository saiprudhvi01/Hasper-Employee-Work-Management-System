(function () {
  const user = requireRoleSession(["manager", "admin"], "../login.html");
  if (!user) return;
  initSidebarToggle();

  const container = document.getElementById("view-container");
  const titleEl = document.getElementById("page-title");
  document.getElementById("btn-logout-top").onclick = () => handleLogout("../login.html");
  document.getElementById("btn-logout-side").onclick = () => handleLogout("../login.html");

  let myTeam = [];

  const titles = {
    dashboard: "Manager Dashboard",
    team: "My Team",
    assign: "Assign New Task",
    tasks: "Team Tasks",
    progress: "Employee Progress",
    reports: "Team Reports",
    profile: "My Profile",
  };

  function navigate(view) {
    syncActiveNav("#manager-nav", view);
    titleEl.textContent = titles[view] || "Manager Portal";
    if (window.__closeMobileSidebar) window.__closeMobileSidebar();
    renderView(view).catch((err) => {
      container.innerHTML = `<div class="alert alert-danger">${esc(err.message)}</div>`;
    });
  }
  document.querySelectorAll("#manager-nav .nav-item[data-view]").forEach((b) => {
    b.onclick = () => navigate(b.dataset.view);
  });
  bindMobileDock(navigate);

  async function ensureTeam() {
    const res = await apiFetch("/api/manager/team");
    myTeam = res.team || [];
    return myTeam;
  }

  async function renderView(view) {
    if (view === "dashboard") return renderDashboard();
    if (view === "team") return renderTeam();
    if (view === "assign") return renderAssignTask();
    if (view === "tasks") return renderTeamTasks();
    if (view === "progress") return renderProgress();
    if (view === "reports") return renderReports();
    if (view === "profile") return renderProfileView(container);
  }

  async function renderDashboard() {
    container.innerHTML = loadingState("Loading team dashboard...");
    const data = await apiFetch("/api/manager/dashboard");
    const s = data.stats;
    container.innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card accent-blue"><div class="kpi-label">Team Members</div><div class="kpi-value">${s.team_size}</div><div class="kpi-foot">${s.active_team_members} active</div></div>
        <div class="kpi-card accent-blue"><div class="kpi-label">Team Tasks</div><div class="kpi-value">${s.total_tasks}</div><div class="kpi-foot">${s.in_progress_tasks} in progress</div></div>
        <div class="kpi-card accent-amber"><div class="kpi-label">Pending</div><div class="kpi-value">${s.pending_tasks}</div><div class="kpi-foot">${s.not_started_tasks} not started</div></div>
        <div class="kpi-card accent-green"><div class="kpi-label">Completed</div><div class="kpi-value">${s.completed_tasks}</div><div class="kpi-foot">Done</div></div>
        <div class="kpi-card accent-red"><div class="kpi-label">Overdue</div><div class="kpi-value">${s.overdue_tasks}</div><div class="kpi-foot">Needs review</div></div>
      </div>
      <div class="grid-2">
        <div class="card">
          <div class="card-header"><h3 class="card-title">Overdue Team Tasks</h3><button class="btn btn-primary btn-sm" id="mg-go-assign">+ Assign Task</button></div>
          <div class="card-body flush">
            ${data.overdue_tasks.length
              ? `<div class="table-wrap"><table><thead><tr><th>Task</th><th>Employee</th><th>Due</th><th>Progress</th></tr></thead><tbody>
                ${data.overdue_tasks.map((t) => `<tr style="cursor:pointer" data-open-task="${esc(t.task_id)}">
                  <td><div class="cell-primary">${esc(t.task_title)}</div><div class="cell-sub mono">${esc(t.task_id)}</div></td>
                  <td>${esc(t.assigned_employee_name)}</td>
                  <td class="mono">${esc(t.due_date)}</td>
                  <td>${progressBar(t.completion_percentage, true)}</td>
                </tr>`).join("")}
                </tbody></table></div>`
              : emptyState("All caught up!", "No team tasks are overdue right now.")}
          </div>
        </div>
        <div class="card">
          <div class="card-header"><h3 class="card-title">Latest Team Updates</h3></div>
          <div class="card-body">
            <div class="timeline">
              ${data.recent_updates.length
                ? data.recent_updates.map((u) => `<div class="timeline-item">
                    <div class="timeline-head"><strong>${esc(u.author_name)}</strong> &middot; <span class="mono">${esc(u.task_id)}</span> &middot; <strong>${esc(u.new_status)}</strong> (${u.completion_percentage}%)</div>
                    <div class="timeline-body">${esc(u.comment || "—")}</div>
                  </div>`).join("")
                : `<div class="cell-sub">No recent progress updates yet.</div>`}
            </div>
          </div>
        </div>
      </div>`;
    init3DTilt(container);
    container.querySelector("#mg-go-assign").onclick = () => navigate("assign");
    container.querySelectorAll("[data-open-task]").forEach((r) => {
      r.onclick = () => openManagerTaskModal(r.dataset.openTask, renderDashboard);
    });
  }

  async function renderTeam() {
    container.innerHTML = loadingState("Loading team members...");
    const team = await ensureTeam();
    container.innerHTML = `
      <div class="card">
        <div class="card-header"><div><h3 class="card-title">All Hasper Employees (${team.length})</h3><div class="card-subtitle">You can assign tasks to any active employee working under Hasper.</div></div></div>
        <div class="card-body flush">
          ${team.length
            ? `<div class="table-wrap"><table><thead><tr><th>Employee</th><th>Department</th><th>Tasks</th><th>Avg Completion</th><th>Status</th></tr></thead><tbody>
              ${team.map((m) => `<tr>
                <td><div class="cell-primary">${esc(m.full_name)}</div><div class="cell-sub mono">${esc(m.employee_id)} &middot; ${esc(m.email)}</div></td>
                <td><div>${esc(m.department)}</div><div class="cell-sub">${esc(m.designation)}</div></td>
                <td>${m.task_stats.completed_tasks}/${m.task_stats.total_tasks} completed &middot; ${m.task_stats.overdue_tasks} overdue</td>
                <td>${progressBar(m.avg_completion)}</td>
                <td>${statusBadge(m.account_status)}</td>
              </tr>`).join("")}
              </tbody></table></div>`
            : emptyState("No assigned employees yet", "Ask an Administrator to assign employees to you.")}
        </div>
      </div>`;
  }

  async function renderAssignTask() {
    const team = await ensureTeam();
    const activeTeam = team.filter((m) => m.account_status === "Active");
    const today = new Date().toISOString().slice(0, 10);
    container.innerHTML = `
      <div class="card" style="max-width:760px;">
        <div class="card-header"><div><h3 class="card-title">Assign Task to Any Hasper Employee</h3><div class="card-subtitle">Cross-team assignment is enabled across all departments.</div></div></div>
        <div class="card-body">
          ${!activeTeam.length
            ? `<div class="alert alert-warning">No active employees found yet. Ask an Administrator to add employees.</div>`
            : `<form id="mg-assign-form" class="form-grid">
                <div class="field full"><label>Task Title *</label><input type="text" id="ma-title" required placeholder="e.g. Prepare Q2 Sales Deck"></div>
                <div class="field full"><label>Description</label><textarea id="ma-desc" placeholder="Provide clear instructions and deliverables..."></textarea></div>
                <div class="field"><label>Assign To *</label><select id="ma-emp" required>${activeTeam.map((m) => `<option value="${esc(m.employee_id)}">${esc(m.full_name)} — ${esc(m.department)}${m.is_direct_report ? " (My Team)" : ""}</option>`).join("")}</select></div>
                <div class="field"><label>Priority *</label><select id="ma-prio"><option>Low</option><option selected>Medium</option><option>High</option><option>Critical</option></select></div>
                <div class="field"><label>Start Date</label><input type="date" id="ma-start" value="${today}"></div>
                <div class="field"><label>Due Date *</label><input type="date" id="ma-due" value="${today}" required></div>
                <div class="full"><button type="submit" class="btn btn-primary" id="ma-submit">Assign Task</button></div>
              </form>`}
        </div>
      </div>`;
    const form = container.querySelector("#mg-assign-form");
    if (form) {
      form.onsubmit = async (e) => {
        e.preventDefault();
        const btn = container.querySelector("#ma-submit");
        btn.disabled = true; btn.textContent = "Saving to Drive...";
        try {
          await apiFetch("/api/tasks", {
            method: "POST",
            body: {
              task_title: container.querySelector("#ma-title").value.trim(),
              description: container.querySelector("#ma-desc").value.trim(),
              assigned_employee_id: container.querySelector("#ma-emp").value,
              priority: container.querySelector("#ma-prio").value,
              start_date: container.querySelector("#ma-start").value,
              due_date: container.querySelector("#ma-due").value,
            },
          });
          toast("Task assigned and saved to Google Drive!", "success");
          navigate("tasks");
        } catch (err) { toast(err.message, "error"); btn.disabled = false; btn.textContent = "Assign Task"; }
      };
    }
  }

  async function renderTeamTasks() {
    await ensureTeam();
    const empOpts = myTeam.map((m) => `<option value="${esc(m.employee_id)}">${esc(m.full_name)}</option>`).join("");
    container.innerHTML = `
      <div class="card">
        <div class="card-header">
          <h3 class="card-title">Team Tasks</h3>
          <button class="btn btn-primary btn-sm" id="mg-new-task">+ Assign Task</button>
        </div>
        <div class="card-body">
          <div class="toolbar">
            <input type="search" id="mt-q" class="grow" placeholder="Search task ID or title...">
            <select id="mt-emp" style="width:170px;"><option value="">All Team</option>${empOpts}</select>
            <select id="mt-status" style="width:140px;"><option value="">All Status</option><option>Not Started</option><option>In Progress</option><option>On Hold</option><option>Completed</option></select>
            <select id="mt-prio" style="width:130px;"><option value="">All Priority</option><option>Low</option><option>Medium</option><option>High</option><option>Critical</option></select>
            <input type="date" id="mt-from" style="width:140px;">
            <input type="date" id="mt-to" style="width:140px;">
          </div>
          <div id="mt-box">${loadingState()}</div>
        </div>
      </div>`;
    const draw = async () => {
      const qs = new URLSearchParams({
        q: container.querySelector("#mt-q").value.trim(),
        employee_id: container.querySelector("#mt-emp").value,
        status: container.querySelector("#mt-status").value,
        priority: container.querySelector("#mt-prio").value,
        date_from: container.querySelector("#mt-from").value,
        date_to: container.querySelector("#mt-to").value,
      }).toString();
      const data = await apiFetch("/api/tasks?" + qs);
      const box = container.querySelector("#mt-box");
      if (!data.tasks.length) { box.innerHTML = emptyState("No team tasks found", "Assign a task or adjust your filters."); return; }
      box.innerHTML = `<div class="table-wrap"><table><thead><tr><th>Task</th><th>Employee</th><th>Priority</th><th>Due Date</th><th>Status</th><th>Progress</th><th></th></tr></thead><tbody>
        ${data.tasks.map((t) => `<tr>
          <td><div class="cell-primary">${esc(t.task_title)}</div><div class="cell-sub mono">${esc(t.task_id)}</div></td>
          <td>${esc(t.assigned_employee_name)}</td>
          <td>${priorityBadge(t.priority)}</td>
          <td class="mono">${esc(t.due_date)}</td>
          <td>${statusBadge(t.status, t.is_overdue)}</td>
          <td>${progressBar(t.completion_percentage, t.is_overdue)}</td>
          <td><button class="btn btn-secondary btn-sm" data-open-task="${esc(t.task_id)}">Review</button></td>
        </tr>`).join("")}
      </tbody></table></div>`;
      box.querySelectorAll("[data-open-task]").forEach((b) => {
        b.onclick = () => openManagerTaskModal(b.dataset.openTask, draw);
      });
    };
    container.querySelector("#mg-new-task").onclick = () => navigate("assign");
    ["#mt-q", "#mt-emp", "#mt-status", "#mt-prio", "#mt-from", "#mt-to"].forEach((s) => {
      container.querySelector(s).oninput = draw;
      container.querySelector(s).onchange = draw;
    });
    await draw();
  }

  async function openManagerTaskModal(taskId, onDone) {
    const ov = openModal({ title: `Review Task ${taskId}`, wide: true, bodyHtml: loadingState() });
    try {
      const data = await apiFetch(`/api/tasks/${encodeURIComponent(taskId)}`);
      const t = data.task;
      const timeline = (data.updates || []).map((u) => `
        <div class="timeline-item">
          <div class="timeline-head"><strong>${esc(u.author_name)}</strong> ${roleBadge(u.author_role)} <span><strong>${esc(u.new_status)}</strong> (${u.completion_percentage}%)</span> <span class="mono">${esc(u.updated_date)}</span></div>
          <div class="timeline-body">${esc(u.comment || "—")}</div>
        </div>`).join("");
      ov.querySelector(".modal-body").innerHTML = `
        <div class="form-grid mb-2">
          <div class="full"><h4 style="margin:0 0 4px;">${esc(t.task_title)}</h4><p style="margin:0;color:#475569;">${esc(t.description || "No description.")}</p></div>
          <div class="field"><label>Assigned Employee</label><div>${esc(t.assigned_employee_name)}</div></div>
          <div class="field"><label>Priority</label><div>${priorityBadge(t.priority)}</div></div>
          <div class="field"><label>Status</label><div>${statusBadge(t.status, t.is_overdue)}</div></div>
          <div class="field"><label>Dates</label><div class="mono">${esc(t.start_date)} &rarr; ${esc(t.due_date)}</div></div>
          <div class="field full"><label>Current Progress</label>${progressBar(t.completion_percentage, t.is_overdue)}</div>
        </div>
        <hr style="border:0;border-top:1px solid #e2e8f0;margin:14px 0;">
        <form id="mg-comment-form" class="field" style="gap:10px;">
          <label>Manager Feedback / Comment</label>
          <textarea id="mc-text" placeholder="Share feedback, next steps, or review notes..." required></textarea>
          <div style="text-align:right;"><button type="submit" class="btn btn-primary" id="mc-btn">Post Feedback</button></div>
        </form>
        <hr style="border:0;border-top:1px solid #e2e8f0;margin:14px 0;">
        <h4 style="margin:0 0 10px;font-size:14px;">Progress &amp; Feedback Timeline</h4>
        <div class="timeline">${timeline || `<div class="cell-sub">No updates yet.</div>`}</div>`;
      ov.querySelector("#mg-comment-form").onsubmit = async (e) => {
        e.preventDefault();
        const btn = ov.querySelector("#mc-btn");
        btn.disabled = true; btn.textContent = "Posting...";
        try {
          await apiFetch(`/api/tasks/${encodeURIComponent(taskId)}/comment`, {
            method: "POST",
            body: { comment: ov.querySelector("#mc-text").value.trim() },
          });
          toast("Feedback saved.", "success");
          closeModal();
          if (onDone) onDone();
        } catch (err) { toast(err.message, "error"); btn.disabled = false; btn.textContent = "Post Feedback"; }
      };
    } catch (err) {
      ov.querySelector(".modal-body").innerHTML = `<div class="alert alert-danger">${esc(err.message)}</div>`;
    }
  }

  async function renderProgress() {
    container.innerHTML = loadingState("Loading employee progress...");
    const data = await apiFetch("/api/reports/summary");
    container.innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">Team Member Progress</h3></div>
        <div class="card-body">
          ${data.by_employee.length
            ? `<div class="task-card-grid">
              ${data.by_employee.map((e) => `<div class="task-card">
                <div class="task-card-top"><div><div class="task-card-title">${esc(e.full_name)}</div><div class="cell-sub">${esc(e.department)}</div></div>${e.overdue_tasks ? `<span class="badge badge-red">${e.overdue_tasks} Overdue</span>` : `<span class="badge badge-green">On Track</span>`}</div>
                ${progressBar(e.completion_rate, e.overdue_tasks > 0)}
                <div class="task-card-meta"><span>Total: <strong>${e.total_tasks}</strong></span><span>Completed: <strong>${e.completed_tasks}</strong></span><span>Pending: <strong>${e.pending_tasks}</strong></span></div>
              </div>`).join("")}
              </div>`
            : emptyState("No team data", "Assign employees and tasks to monitor progress.")}
        </div>
      </div>`;
  }

  async function renderReports() {
    container.innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">Download Team Excel Reports</h3></div>
        <div class="card-body flex-gap">
          <button class="btn btn-primary" data-dl="team">Team Tasks Report (.xlsx)</button>
          <button class="btn btn-secondary" data-dl="pending">Pending Team Tasks (.xlsx)</button>
          <button class="btn btn-secondary" data-dl="completed">Completed Team Tasks (.xlsx)</button>
          <button class="btn btn-secondary" data-dl="overdue">Overdue Team Tasks (.xlsx)</button>
          <button class="btn btn-secondary" data-dl="employees">Team Directory (.xlsx)</button>
        </div>
      </div>`;
    container.querySelectorAll("[data-dl]").forEach((b) => {
      b.onclick = () => apiDownload(`/api/reports/export?type=${b.dataset.dl}`, `team_${b.dataset.dl}.xlsx`).catch((e) => toast(e.message, "error"));
    });
  }

  navigate("dashboard");
})();
