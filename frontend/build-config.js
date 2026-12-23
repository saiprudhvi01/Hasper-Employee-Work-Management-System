/**
 * Zero-dependency Render Static Site build helper.
 * Reads API_BASE_URL from environment variables and writes js/runtime-config.js.
 * Usage on Render Static Site:
 *   Build Command: node build-config.js
 *   Publish Directory: .
 *   Root Directory: frontend
 */
const fs = require("fs");
const path = require("path");

const apiBaseUrl = (process.env.API_BASE_URL || "").trim().replace(/\/+$/, "");
const outDir = path.join(__dirname, "js");
if (!fs.existsSync(outDir)) fs.mkdirSync(outDir, { recursive: true });

const content = `// Auto-generated at build time. Do not commit secrets here.
window.APP_CONFIG = {
  API_BASE_URL: ${JSON.stringify(apiBaseUrl)}
};
`;

fs.writeFileSync(path.join(outDir, "runtime-config.js"), content, "utf8");
console.log("Generated frontend/js/runtime-config.js with API_BASE_URL =", apiBaseUrl || "(empty - will use localhost fallback only in local dev)");
