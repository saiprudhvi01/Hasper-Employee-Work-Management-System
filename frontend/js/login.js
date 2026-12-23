(function () {
  const alertBox = document.getElementById("login-alert");
  const form = document.getElementById("login-form");
  const btn = document.getElementById("login-btn");

  const params = new URLSearchParams(window.location.search);
  if (params.get("expired")) {
    alertBox.innerHTML = `<div class="alert alert-warning">Your session expired. Please sign in again.</div>`;
  }

  // Check if backend needs setup
  apiFetch("/api/setup/status", { skipAuthRedirect: true })
    .then((st) => {
      if (st.drive_error) {
        alertBox.innerHTML = `<div class="alert alert-danger">${esc(st.drive_error)} <a href="setup.html">Reconnect Google Drive</a></div>`;
      } else if (!st.setup_complete) {
        alertBox.innerHTML = `<div class="alert alert-info">First-time setup is not complete yet. <a href="setup.html"><strong>Launch Setup Wizard &rarr;</strong></a></div>`;
      }
    })
    .catch((err) => {
      alertBox.innerHTML = `<div class="alert alert-warning">${esc(err.message)}</div>`;
    });

  form.onsubmit = async (e) => {
    e.preventDefault();
    alertBox.innerHTML = "";
    const username = document.getElementById("username").value.trim();
    const password = document.getElementById("password").value;
    btn.disabled = true;
    btn.textContent = "Signing in...";
    try {
      const data = await apiFetch("/api/auth/login", {
        method: "POST",
        skipAuthRedirect: true,
        body: { username, password },
      });
      AuthSession.setSession(data.access_token, data.user);
      const role = (data.user.role || "").toLowerCase();
      if (role === "admin") window.location.href = "admin/index.html";
      else if (role === "md") window.location.href = "md/index.html";
      else if (role === "manager") window.location.href = "manager/index.html";
      else window.location.href = "employee/index.html";
    } catch (err) {
      alertBox.innerHTML = `<div class="alert alert-danger">${esc(err.message)}</div>`;
      btn.disabled = false;
      btn.textContent = "Sign In";
    }
  };

  document.getElementById("forgot-link").onclick = (e) => {
    e.preventDefault();
    const overlay = openModal({
      title: "Forgot Password / Admin Reset",
      bodyHtml: `
        <p style="margin-top:0;color:#475569;font-size:13.5px;line-height:1.6;">
          For security, passwords are hashed and cannot be viewed. Submit a reset request below — your Administrator will see it in the Activity Log and assign you a temporary password.
        </p>
        <form id="reset-req-form" class="field" style="gap:12px;">
          <div class="field"><label>Your Username</label><input type="text" id="rr-username" required></div>
          <div class="field"><label>Optional Note (e.g. contact phone)</label><input type="text" id="rr-note" placeholder="Optional"></div>
          <button type="submit" class="btn btn-primary">Send Reset Request to Admin</button>
        </form>
      `,
    });
    overlay.querySelector("#reset-req-form").onsubmit = async (ev) => {
      ev.preventDefault();
      try {
        const res = await apiFetch("/api/auth/forgot-password-request", {
          method: "POST",
          skipAuthRedirect: true,
          body: {
            username: overlay.querySelector("#rr-username").value.trim(),
            note: overlay.querySelector("#rr-note").value.trim(),
          },
        });
        toast(res.message, "success", 6000);
        closeModal();
      } catch (err) {
        toast(err.message, "error");
      }
    };
  };
})();
