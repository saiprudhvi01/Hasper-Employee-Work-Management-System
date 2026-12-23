/**
 * API client using ephemeral sessionStorage strictly for the JWT auth token.
 * NO permanent application data is ever stored in localStorage or sessionStorage.
 */
const AuthSession = {
  KEY_TOKEN: "ewm_access_token",
  KEY_USER: "ewm_session_user",

  getToken() {
    return sessionStorage.getItem(this.KEY_TOKEN) || "";
  },
  setSession(token, user) {
    sessionStorage.setItem(this.KEY_TOKEN, token);
    sessionStorage.setItem(this.KEY_USER, JSON.stringify(user || {}));
  },
  getUser() {
    try {
      return JSON.parse(sessionStorage.getItem(this.KEY_USER) || "null");
    } catch {
      return null;
    }
  },
  clear() {
    sessionStorage.removeItem(this.KEY_TOKEN);
    sessionStorage.removeItem(this.KEY_USER);
  },
};

function apiUrl(path) {
  const base = window.API_BASE_URL;
  if (!base) {
    throw new Error(
      "API_BASE_URL is not configured. Set API_BASE_URL in Render Static Site environment variables and redeploy."
    );
  }
  return base + (path.startsWith("/") ? path : "/" + path);
}

async function apiFetch(path, options = {}) {
  const headers = Object.assign({ Accept: "application/json" }, options.headers || {});
  const token = AuthSession.getToken();
  if (token) {
    headers["Authorization"] = "Bearer " + token;
  }
  if (options.body && typeof options.body !== "string" && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(options.body);
  }

  let res;
  try {
    res = await fetch(apiUrl(path), Object.assign({}, options, { headers }));
  } catch (err) {
    throw new Error(
      "Cannot reach the backend server. If using Render Free Tier, wait 30-60 seconds for it to wake up and try again."
    );
  }

  if (res.status === 401 && !options.skipAuthRedirect) {
    AuthSession.clear();
    const loginPath = window.location.pathname.includes("/admin/") ||
      window.location.pathname.includes("/manager/") ||
      window.location.pathname.includes("/employee/")
      ? "../login.html"
      : "login.html";
    window.location.href = loginPath + "?expired=1";
    throw new Error("Session expired. Redirecting to login...");
  }

  const contentType = res.headers.get("content-type") || "";
  const isJson = contentType.includes("application/json");
  const data = isJson ? await res.json().catch(() => ({})) : await res.text().catch(() => "");

  if (!res.ok) {
    let msg = "";
    if (isJson && data && data.detail) {
      msg = data.detail;
    } else if (typeof data === "string" && data && !data.trim().startsWith("<!DOCTYPE") && !data.trim().startsWith("<html")) {
      msg = data.slice(0, 300);
    } else if (res.status === 502 || res.status === 503 || res.status === 504) {
      msg = `Server is restarting or temporarily busy (HTTP ${res.status}). Please wait a few seconds and try again.`;
    } else {
      msg = `Request failed (HTTP ${res.status})`;
    }
    const err = new Error(msg);
    err.status = res.status;
    throw err;
  }
  return data;
}

async function apiDownload(path, fallbackFilename) {
  const headers = {};
  const token = AuthSession.getToken();
  if (token) headers["Authorization"] = "Bearer " + token;
  const res = await fetch(apiUrl(path), { headers });
  if (!res.ok) {
    const txt = await res.json().catch(() => ({}));
    throw new Error(txt.detail || `Download failed (HTTP ${res.status})`);
  }
  const blob = await res.blob();
  const disp = res.headers.get("content-disposition") || "";
  const match = disp.match(/filename="?([^";]+)"?/i);
  const filename = (match && match[1]) || fallbackFilename || "report.xlsx";
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}
