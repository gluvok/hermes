let activeTab = "overview";
let liveErrorCounts = {};
let adminAuth = sessionStorage.getItem("hermes_admin") || "";

const ANPR_ERROR_CODES_DB = [
  { code: "NO_PLATE_DETECTED", category: "ANPR Engine", cause: "Vehicle on scale, but no valid license plate detected in ANPR frame(s).", fix: "Inspect ANPR camera alignment, focus, or clean license plate." },
  { code: "ANPR_TIMEOUT", category: "Inference", cause: "Argus microservice took longer than timeout threshold to compute.", fix: "Check Argus service status and CPU utilization." },
  { code: "ANPR_CONNECTION_ERROR", category: "Network", cause: "Cannot reach Argus inference microservice on configured endpoint.", fix: "Verify Argus service is running on port 8000." },
  { code: "EMPTY_IMAGE", category: "Capture", cause: "Camera stream returned empty or unreadable frame data.", fix: "Verify RTSP / HTTP camera stream accessibility." }
];

function getAuthHeaders() {
  const headers = { "Content-Type": "application/json" };
  if (adminAuth) {
    headers["X-Admin-Secret"] = adminAuth;
  }
  return headers;
}

function escapeHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}
