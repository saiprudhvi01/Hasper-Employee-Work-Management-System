/**
 * Runtime API configuration.
 * - Single-service deployment (default): automatically uses the same origin
 *   (window.location.origin), so frontend and backend run together from ONE command
 *   with NO separate API_BASE_URL env var or CORS configuration needed.
 * - Optional split deployment: set window.APP_CONFIG.API_BASE_URL (via build-config.js)
 *   or the meta[name="api-base-url"] tag to point to a separate backend URL.
 */
(function () {
  var configured = (window.APP_CONFIG && window.APP_CONFIG.API_BASE_URL) || "";
  var meta = document.querySelector('meta[name="api-base-url"]');
  if (!configured && meta && meta.content && meta.content.indexOf("__") !== 0) {
    configured = meta.content.trim();
  }
  if (!configured) {
    if (window.location.protocol === "file:") {
      configured = "http://localhost:8000";
    } else {
      configured = window.location.origin;
    }
  }
  window.API_BASE_URL = (configured || "").replace(/\/+$/, "");
})();
