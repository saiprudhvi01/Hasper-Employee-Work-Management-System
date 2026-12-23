(function () {
  const user = requireRoleSession(["employee", "manager", "admin"], "../login.html");
  if (!user) return;
  initSidebarToggle();

  const container = document.getElementById("view-container");
  const titleEl = document.getElementById("page-title");
  document.getElementById("btn-logout-top").onclick = () => handleLogout("../login.html");
  document.getElementById("btn-logout-side").onclick = () => handleLogout("../login.html");

  const titles = {
    dashboard: "My Dashboard",
    tasks: "My Tasks",
    history: "Task History",
    profile: "My Profile",
  };

  function navigate(view) {
    document.querySelectorAll("#emp-nav .nav-item[data-view]").forEach((b) => {
      b.classList.toggle("active", b.dataset.view === view);
    });
    titleEl.textContent = titles[view] || "My Workspace";
    if (window.__closeMobileSidebar) window.__closeMobileSidebar();
    renderView(view).catch((err) => {
      container.innerHTML = `<div class="alert alert-danger">${esc(err.message)}</div>`;
    });
  }
  document.querySelectorAll("#emp-nav .nav-item[data-view]").forEach((b) => {
    b.onclick = () => navigate(b.dataset.view);
  });

  async function renderView(view) {
    if (view === "dashboard") return renderDashboard();
    if (view === "tasks") return renderMyTasks();
    if (view === "history") return renderHistory();
    if (view === "profile") return renderProfileView(container);
  }

  function taskCardHtml(t) {
    return `<div class="task-card ${t.is_overdue ? "overdue" : ""}">
      <div class="task-card-top">
        <div>
          <h4 class="task-card-title">${esc(t.task_title)}</h4>
          <div class="cell-sub mono">${esc(t.task_id)}</div>
        </div>
        ${priorityBadge(t.priority)}
      </div>
      <p class="task-card-desc">${esc(t.description || "No description provided.")}</p>
      <div class="task-card-meta">
        ${statusBadge(t.status, t.is_overdue)}
        <span>Due: <strong>${esc(t.due_date)}</strong></span>
      </div>
      ${progressBar(t.completion_percentage, t.is_overdue)}
      <div class="flex-gap" style="justify-content:flex-end;margin-top:4px;">
        <button class="btn btn-primary btn-sm" data-update-task="${esc(t.task_id)}">${t.status === "Completed" ? "View Details" : "Update Progress"}</button>
      </div>
    </div>`;
  }

  async function renderDashboard() {
    container.innerHTML = loadingState("Loading your tasks...");
    const data = await apiFetch("/api/employee/dashboard");
    const s = data.stats;
    container.innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card accent-blue"><div class="kpi-label">Total Assigned</div><div class="kpi-value">${s.total_tasks}</div><div class="kpi-foot">Active workbook</div></div>
        <div class="kpi-card accent-amber"><div class="kpi-label">Pending</div><div class="kpi-value">${s.pending_tasks}</div><div class="kpi-foot">${s.in_progress_tasks} in progress</div></div>
        <div class="kpi-card accent-green"><div class="kpi-label">Completed</div><div class="kpi-value">${s.completed_tasks}</div><div class="kpi-foot">Great work!</div></div>
        <div class="kpi-card accent-red"><div class="kpi-label">Overdue</div><div class="kpi-value">${s.overdue_tasks}</div><div class="kpi-foot">Past deadline</div></div>
      </div>
      <div class="card">
        <div class="card-header">
          <h3 class="card-title">Tasks Requiring Action</h3>
          <button class="btn btn-secondary btn-sm" id="em-see-all">See All My Tasks</button>
        </div>
        <div class="card-body">
          ${data.active_tasks.length
            ? `<div class="task-card-grid">${data.active_tasks.map(taskCardHtml).join("")}</div>`
            : emptyState("You're all caught up!", "No pending tasks are currently assigned to you.")}
        </div>
      </div>`;
    container.querySelector("#em-see-all").onclick = () => navigate("tasks");
    container.querySelectorAll("[data-update-task]").forEach((b) => {
      b.onclick = () => openUpdateProgressModal(b.dataset.updateTask, renderDashboard);
    });
  }

  async function renderMyTasks() {
    container.innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">All My Assigned Tasks</h3></div>
        <div class="card-body">
          <div class="toolbar">
            <input type="search" id="et-q" class="grow" placeholder="Search by title or task ID...">
            <select id="et-status" style="width:160px;">
              <option value="">All Status</option>
              <option>Not Started</option>
              <option>In Progress</option>
              <option>On Hold</option>
              <option>Completed</option>
            </select>
          </div>
          <div id="et-box">${loadingState()}</div>
        </div>
      </div>`;
    const draw = async () => {
      const qs = new URLSearchParams({
        q: container.querySelector("#et-q").value.trim(),
        status: container.querySelector("#et-status").value,
      }).toString();
      const data = await apiFetch("/api/tasks?" + qs);
      const box = container.querySelector("#et-box");
      if (!data.tasks.length) { box.innerHTML = emptyState("No tasks found", "No assigned tasks match your filter."); return; }
      box.innerHTML = `<div class="task-card-grid">${data.tasks.map(taskCardHtml).join("")}</div>`;
      box.querySelectorAll("[data-update-task]").forEach((b) => {
        b.onclick = () => openUpdateProgressModal(b.dataset.updateTask, draw);
      });
    };
    container.querySelector("#et-q").oninput = draw;
    container.querySelector("#et-status").onchange = draw;
    await draw();
  }

  async function openUpdateProgressModal(taskId, onDone) {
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
        <h4 style="margin:0 0 6px;font-size:17px;">${esc(t.task_title)}</h4>
        <p style="margin:0 0 14px;color:#475569;line-height:1.6;">${esc(t.description || "No description provided.")}</p>
        <div class="task-card-meta mb-2">
          ${priorityBadge(t.priority)}
          ${statusBadge(t.status, t.is_overdue)}
          <span>Manager: <strong>${esc(t.assigned_manager_name)}</strong></span>
          <span>Due: <strong class="mono">${esc(t.due_date)}</strong></span>
        </div>
        ${t.manager_comments ? `<div class="alert alert-info"><strong>Manager Feedback:</strong> ${esc(t.manager_comments)}</div>` : ""}
        ${!isArchived ? `
          <hr style="border:0;border-top:1px solid #e2e8f0;margin:16px 0;">
          <form id="ep-form" class="field" style="gap:12px;">
            <div class="form-grid">
              <div class="field"><label>Task Status</label><select id="ep-status">
                ${["Not Started", "In Progress", "On Hold", "Completed"].map((s) => `<option ${s === t.status ? "selected" : ""}>${s}</option>`).join("")}
              </select></div>
              <div class="field"><label>Completion Percentage: <strong id="ep-pct-val">${t.completion_percentage}%</strong></label>
                <input type="range" id="ep-pct" min="0" max="100" step="5" value="${t.completion_percentage}" style="margin-top:8px;">
              </div>
            </div>
            <div class="field"><label>Progress Comment</label><textarea id="ep-comment" placeholder="What progress did you make today? Any blockers?"></textarea></div>
            <div style="text-align:right;"><button type="submit" class="btn btn-primary" id="ep-save">Save Progress Update</button></div>
          </form>` : `<div class="alert alert-warning">This task is archived and read-only.</div>`}
        <hr style="border:0;border-top:1px solid #e2e8f0;margin:16px 0;">
        <h4 style="margin:0 0 10px;font-size:14px;">Previous Updates</h4>
        <div class="timeline">${timeline || `<div class="cell-sub">No updates yet.</div>`}</div>`;

      const form = ov.querySelector("#ep-form");
      if (form) {
        const range = ov.querySelector("#ep-pct");
        const valEl = ov.querySelector("#ep-pct-val");
        const stEl = ov.querySelector("#ep-status");
        range.oninput = () => {
          valEl.textContent = range.value + "%";
          if (Number(range.value) === 100) stEl.value = "Completed";
        };
        stEl.onchange = () => {
          if (stEl.value === "Completed") { range.value = 100; valEl.textContent = "100%"; }
        };
        form.onsubmit = async (e) => {
          e.preventDefault();
          const btn = ov.querySelector("#ep-save");
          btn.disabled = true; btn.textContent = "Saving to Drive...";
          try {
            await apiFetch(`/api/tasks/${encodeURIComponent(taskId)}/progress`, {
              method: "POST",
              body: {
                status: stEl.value,
                completion_percentage: Number(range.value),
                comment: ov.querySelector("#ep-comment").value.trim(),
              },
            });
            toast("Progress saved successfully!", "success");
            closeModal();
            if (onDone) onDone();
          } catch (err) { toast(err.message, "error"); btn.disabled = false; btn.textContent = "Save Progress Update"; }
        };
      }
    } catch (err) {
      ov.querySelector(".modal-body").innerHTML = `<div class="alert alert-danger">${esc(err.message)}</div>`;
    }
  }

  async function renderHistory() {
    container.innerHTML = loadingState("Loading task history...");
    const data = await apiFetch("/api/employee/history");
    container.innerHTML = `
      <div class="card">
        <div class="card-header"><h3 class="card-title">Completed Tasks (Including Archives)</h3></div>
        <div class="card-body flush">
          ${data.completed_tasks.length
            ? `<div class="table-wrap"><table><thead><tr><th>Task</th><th>Manager</th><th>Completed / Updated</th><th>Source</th><th></th></tr></thead><tbody>
              ${data.completed_tasks.map((t) => `<tr>
                <td><div class="cell-primary">${esc(t.task_title)}</div><div class="cell-sub mono">${esc(t.task_id)}</div></td>
                <td>${esc(t.assigned_manager_name)}</td>
                <td class="mono">${esc(t.updated_date)}</td>
                <td><span class="badge ${t.workbook_status === "ARCHIVED" ? "badge-amber" : "badge-green"}">${esc(t.workbook_status || "ACTIVE")}</span></td>
                <td><button class="btn btn-secondary btn-sm" data-open-hist="${esc(t.task_id)}">Details</button></td>
              </tr>`).join("")}
              </tbody></table></div>`
            : emptyState("No completed tasks yet", "Tasks you mark Completed will appear here permanently.")}
        </div>
      </div>`;
    container.querySelectorAll("[data-open-hist]").forEach((b) => {
      b.onclick = () => openUpdateProgressModal(b.dataset.openHist, null);
    });
  }

  navigate("dashboard");
})();
