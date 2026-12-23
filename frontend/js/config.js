/**
 * Runtime API configuration.
 * - In production on Render Static Site, set the API_BASE_URL environment variable
 *   and the build script writes frontend/js/runtime-config.js automatically.
 * - Never hardcode localhost into production deployments.
 */
(function () {
  var configured = (window.APP_CONFIG && window.APP_CONFIG.API_BASE_URL) || "";
  var meta = document.querySelector('meta[name="api-base-url"]');
  if (!configured && meta && meta.content && meta.content.indexOf("__") !== 0) {
    configured = meta.content.trim();
  }
  if (!configured) {
    var host = window.location.hostname;
    if (host === "localhost" || host === "127.0.0.1") {
      configured = "http://localhost:8000";
    }
  }
  window.API_BASE_URL = (configured || "").replace(/\/+$/, "");
})();
