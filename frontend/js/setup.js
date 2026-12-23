(async function () {
  const banner = document.getElementById("setup-banner");
  const stepsBox = document.getElementById("setup-steps");
  let setupToken = "";

  async function load() {
    stepsBox.innerHTML = loadingState("Checking Google Drive connection status...");
    let st;
    try {
      st = await apiFetch("/api/setup/status", { skipAuthRedirect: true });
    } catch (err) {
      banner.innerHTML = `<div class="alert alert-danger">${esc(err.message)}</div>`;
      stepsBox.innerHTML = "";
      return;
    }

    banner.innerHTML = "";
    if (st.drive_error) {
      banner.innerHTML += `<div class="alert alert-danger"><strong>Google Drive Error:</strong> ${esc(st.drive_error)}</div>`;
    }
    if (st.setup_complete) {
      banner.innerHTML += `<div class="alert alert-success"><strong>Setup Complete!</strong> Your Google Drive folders, Excel workbooks, and Administrator account are ready. <a href="login.html"><strong>Proceed to Login &rarr;</strong></a></div>`;
    }

    const tokenField = st.setup_token_required
      ? `<div class="field mb-2">
          <label>Setup Token (matches <code>SETUP_TOKEN</code> in backend env vars)</label>
          <input type="password" id="setup-token-input" value="${esc(setupToken)}" placeholder="Enter your SETUP_TOKEN">
        </div>`
      : "";

    stepsBox.innerHTML = `
      ${!st.setup_complete ? `<div class="card"><div class="card-body">${tokenField || '<div class="cell-sub">No setup token configured. Set <code>SETUP_TOKEN</code> in Render environment variables for extra protection during initial setup.</div>'}</div></div>` : ""}

      <div class="step-item">
        <div class="step-head">
          <div class="step-title"><span class="step-num ${st.refresh_token_configured ? "done" : ""}">${st.refresh_token_configured ? "✓" : "1"}</span>Connect Personal Google Drive (OAuth 2.0)</div>
          ${st.refresh_token_configured ? `<span class="badge badge-green">Connected</span>` : `<span class="badge badge-amber">Action Required</span>`}
        </div>
        ${!st.oauth_client_configured
          ? `<div class="alert alert-warning mb-0">Set <code>GOOGLE_CLIENT_ID</code>, <code>GOOGLE_CLIENT_SECRET</code>, and <code>GOOGLE_REDIRECT_URI</code> (<code>${esc(st.redirect_uri)}</code>) in your backend environment variables, then refresh this page.</div>`
          : `<p class="cell-sub" style="margin:0 0 12px;">
              ${st.account_email ? `Connected account: <strong>${esc(st.account_email)}</strong>. ` : ""}
              Redirect URI configured: <code>${esc(st.redirect_uri)}</code>. Uses minimum scope <code>drive.file</code>.
            </p>
            <button class="btn ${st.refresh_token_configured ? "btn-secondary" : "btn-primary"}" id="btn-oauth-connect">
              ${st.refresh_token_configured ? "Reconnect Google Account" : "Connect Google Account"}
            </button>`}
      </div>

      <div class="step-item">
        <div class="step-head">
          <div class="step-title"><span class="step-num ${st.drive_initialized ? "done" : ""}">${st.drive_initialized ? "✓" : "2"}</span>Initialize Folders &amp; Excel Workbooks</div>
          ${st.drive_initialized ? `<span class="badge badge-green">Ready</span>` : `<span class="badge badge-gray">Pending</span>`}
        </div>
        <p class="cell-sub" style="margin:0 0 12px;">
          Creates <code>Employee_Work_Management/</code> with <code>System/</code> (<code>Master_Index.xlsx</code>, <code>Storage_Config.xlsx</code>, <code>Operation_Journal.xlsx</code>, <code>Activity_Log.xlsx</code>), <code>Active_Data/Employee_Data_001.xlsx</code>, and <code>Archives/</code>.
        </p>
        ${st.drive_initialized
          ? `<div class="alert alert-success mb-0">Active workbook: <strong>${esc(st.active_workbook)}</strong> &middot; Root Folder ID: <code>${esc(st.root_folder_id)}</code></div>`
          : `<button class="btn btn-primary" id="btn-init-drive" ${!st.refresh_token_configured ? "disabled" : ""}>Create Drive Folders &amp; Workbooks</button>`}
      </div>

      <div class="step-item">
        <div class="step-head">
          <div class="step-title"><span class="step-num ${st.admin_exists ? "done" : ""}">${st.admin_exists ? "✓" : "3"}</span>Create First Administrator Account</div>
          ${st.admin_exists ? `<span class="badge badge-green">Locked (Admin Exists)</span>` : `<span class="badge badge-gray">Pending</span>`}
        </div>
        ${st.admin_exists
          ? `<div class="alert alert-info mb-0">An administrator account has already been created. This step is permanently locked for security. <a href="login.html"><strong>Sign In &rarr;</strong></a></div>`
          : `<form id="admin-setup-form" class="form-grid" style="${!st.drive_initialized ? "opacity:.55;pointer-events:none;" : ""}">
              <div class="field"><label>Organization Name</label><input type="text" id="org-name" placeholder="e.g. Acme Operations"></div>
              <div class="field"><label>Full Name</label><input type="text" id="adm-name" required></div>
              <div class="field"><label>Email</label><input type="email" id="adm-email" required></div>
              <div class="field"><label>Phone</label><input type="text" id="adm-phone" placeholder="Optional"></div>
              <div class="field"><label>Admin Username</label><input type="text" id="adm-user" placeholder="e.g. admin" minlength="3" required></div>
              <div class="field"><label>Admin Password (min 8 chars)</label><input type="password" id="adm-pass" minlength="8" required></div>
              <div class="full"><button type="submit" class="btn btn-primary" id="btn-create-admin">Create Administrator Account</button></div>
            </form>`}
      </div>
    `;

    const tokEl = document.getElementById("setup-token-input");
    if (tokEl) tokEl.oninput = () => (setupToken = tokEl.value.trim());

    const btnOauth = document.getElementById("btn-oauth-connect");
    if (btnOauth) {
      btnOauth.onclick = async () => {
        try {
          const qs = setupToken ? `?setup_token=${encodeURIComponent(setupToken)}` : "";
          const res = await apiFetch("/api/setup/oauth/start" + qs, { skipAuthRedirect: true });
          window.location.href = res.authorization_url;
        } catch (err) {
          toast(err.message, "error");
        }
      };
    }

    const btnInit = document.getElementById("btn-init-drive");
    if (btnInit) {
      btnInit.onclick = async () => {
        btnInit.disabled = true;
        btnInit.textContent = "Creating Excel workbooks...";
        try {
          const qs = setupToken ? `?setup_token=${encodeURIComponent(setupToken)}` : "";
          const res = await apiFetch("/api/setup/initialize-drive" + qs, { method: "POST", skipAuthRedirect: true });
          toast(res.message, "success");
          load();
        } catch (err) {
          toast(err.message, "error");
          btnInit.disabled = false;
          btnInit.textContent = "Create Drive Folders & Workbooks";
        }
      };
    }

    const adminForm = document.getElementById("admin-setup-form");
    if (adminForm) {
      adminForm.onsubmit = async (e) => {
        e.preventDefault();
        const b = document.getElementById("btn-create-admin");
        b.disabled = true;
        b.textContent = "Creating account...";
        try {
          const res = await apiFetch("/api/setup/create-admin", {
            method: "POST",
            skipAuthRedirect: true,
            body: {
              setup_token: setupToken,
              organization_name: document.getElementById("org-name").value.trim(),
              full_name: document.getElementById("adm-name").value.trim(),
              email: document.getElementById("adm-email").value.trim(),
              phone: document.getElementById("adm-phone").value.trim(),
              username: document.getElementById("adm-user").value.trim(),
              password: document.getElementById("adm-pass").value,
            },
          });
          toast(res.message, "success", 5000);
          load();
        } catch (err) {
          toast(err.message, "error");
          b.disabled = false;
          b.textContent = "Create Administrator Account";
        }
      };
    }
  }

  load();
})();
