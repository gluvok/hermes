function renderAnprErrors() {
  const container = document.getElementById("anpr-error-cards");
  if (!container) return;
  container.innerHTML = ANPR_ERROR_CODES_DB.map(e => `
    <div class="p-4 rounded-xl border border-border bg-card space-y-2">
      <div class="flex items-center justify-between">
        <span class="font-mono font-bold text-foreground text-xs">${e.code}</span>
        <span class="px-2 py-0.5 rounded text-xs font-semibold bg-secondary text-secondary-foreground">${e.category}</span>
      </div>
      <p class="text-muted-foreground text-xs leading-relaxed"><strong class="text-foreground">Cause:</strong> ${e.cause}</p>
      <div class="p-2 rounded-lg bg-zinc-950 text-emerald-400 text-xs font-mono">Fix: ${e.fix}</div>
    </div>
  `).join("");
}

function updateScaleUI(data) {
  if (data.scale) {
    const w = (data.scale.current_weight || 0).toFixed(3);
    const ovWeight = document.getElementById("ov-weight");
    const spWeight = document.getElementById("scale-page-weight");
    if (ovWeight) ovWeight.innerHTML = `${w} <span class="text-sm font-normal text-muted-foreground">kg</span>`;
    if (spWeight) spWeight.innerHTML = `${w} <span class="text-2xl font-normal text-zinc-500">kg</span>`;

    const state = data.scale.state || "IDLE";
    let stateClass = "px-2 py-0.5 rounded-full text-xs font-bold bg-secondary text-foreground";
    if (state === "STABLE_RECORDED") {
      stateClass = "px-2 py-0.5 rounded-full text-xs font-bold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20";
    } else if (state === "STABILIZING") {
      stateClass = "px-2 py-0.5 rounded-full text-xs font-bold bg-amber-500/10 text-amber-400 border border-amber-500/20";
    }
    const ovScaleState = document.getElementById("ov-scale-state");
    const scaleStateDetail = document.getElementById("scale-state-detail");
    if (ovScaleState) {
      ovScaleState.textContent = state;
      ovScaleState.className = stateClass;
    }
    if (scaleStateDetail) {
      scaleStateDetail.textContent = "STATE: " + state;
      scaleStateDetail.className = stateClass.replace("px-2 py-0.5", "px-2.5 py-1");
    }
  }
  if (data.config) {
    const thresh = document.getElementById("scale-thresh-disp");
    if (thresh && data.config.min_weight != null) thresh.textContent = `${Number(data.config.min_weight).toFixed(1)} kg`;

    const port = data.config.serial_port || "/dev/ttyAMA0";
    const baud = data.config.serial_baudrate || 1200;
    const dur = (data.config.stability_duration != null) ? data.config.stability_duration : 10.0;
    const tol = (data.config.stability_tolerance != null) ? data.config.stability_tolerance : 2.0;

    const ovPort = document.getElementById("ov-scale-port");
    if (ovPort) ovPort.textContent = `${port} @ ${baud} baud`;

    const ovStability = document.getElementById("ov-stability-label");
    if (ovStability) ovStability.textContent = `${dur}s Stability Machine`;

    const scaleSub = document.getElementById("scale-subtitle-port");
    if (scaleSub) scaleSub.textContent = `UART stream reader (${port} @ ${baud} baud) with ${dur}s stability state machine`;

    const scaleTolDisp = document.getElementById("scale-tolerance-disp");
    if (scaleTolDisp) scaleTolDisp.textContent = `${tol.toFixed(1)}`;
  }
}

function updateCloudAndArgusUI(data) {
  const cloudPill = document.getElementById("cloud-live-status-pill");
  const ovSbBadge = document.getElementById("ov-sb-badge");
  const cloudAuthOk = !(data.cloud && data.cloud.auth_failing);
  const cloudClass = cloudAuthOk
    ? "px-2 py-0.5 rounded-full text-xs font-bold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20"
    : "px-2 py-0.5 rounded-full text-xs font-bold bg-amber-500/10 text-amber-400 border border-amber-500/20";
  const cloudText = cloudAuthOk ? "READY" : "KEY REJECTED";
  if (cloudPill) {
    cloudPill.className = cloudClass.replace("px-2 py-0.5", "px-2.5 py-1");
    cloudPill.textContent = cloudText;
  }
  if (ovSbBadge) {
    ovSbBadge.className = cloudClass;
    ovSbBadge.textContent = cloudText;
  }

  const unsent = Number((data.cloud && data.cloud.unsent_weighments) || 0);
  const unsentVal = document.getElementById("cloud-unsent-val");
  const unsentCard = document.getElementById("cloud-unsent-card");
  if (unsentVal) {
    unsentVal.textContent = String(unsent);
    unsentVal.className = "text-xl font-bold font-mono " + (unsent > 0 ? "text-amber-400" : "text-foreground");
  }
  if (unsentCard) {
    unsentCard.className = "p-4 rounded-xl border space-y-2 " + (unsent > 0
      ? "border-amber-500/40 bg-amber-500/10"
      : "border-border bg-secondary/30");
  }

  const argusBadge = document.getElementById("ov-argus-badge");
  const anprPill = document.getElementById("anpr-live-status-pill");
  const argusOnline = Boolean(data.argus && data.argus.online);
  if (argusBadge) {
    argusBadge.className = argusOnline
      ? "px-2 py-0.5 rounded-full text-xs font-bold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20"
      : "px-2 py-0.5 rounded-full text-xs font-bold bg-destructive/10 text-destructive border border-destructive/20";
    argusBadge.textContent = argusOnline ? "ONLINE" : "OFFLINE";
  }
  if (anprPill) {
    anprPill.className = argusOnline
      ? "px-2.5 py-1 rounded-full text-xs font-bold bg-sky-500/10 text-sky-400 border border-sky-500/20"
      : "px-2.5 py-1 rounded-full text-xs font-bold bg-destructive/10 text-destructive border border-destructive/20";
    anprPill.textContent = argusOnline ? "ARGUS ONLINE" : "ARGUS OFFLINE";
  }
}

function updateNetworkUI(data) {
  const ipDisplay = document.getElementById("network-ip-display");
  const hsBadge = document.getElementById("hotspot-badge");
  const ovWifiBadge = document.getElementById("ov-wifi-badge");
  const wifiPill = document.getElementById("wifi-live-status-pill");
  const ovWifiSsid = document.getElementById("ov-wifi-ssid");

  const isWifiConnected = Boolean(data.wifi && data.wifi.connected);
  const isHotspotActive = Boolean(data.wifi && data.wifi.hotspot_active);

  if (isHotspotActive) {
    if (hsBadge) hsBadge.classList.remove("hidden");
    if (ipDisplay) ipDisplay.textContent = "Hotspot: 10.42.0.1";
  } else {
    if (hsBadge) hsBadge.classList.add("hidden");
    if (ipDisplay) ipDisplay.textContent = isWifiConnected ? "Wi-Fi Connected" : "Local Network";
  }

  let badgeText = "DISCONNECTED";
  let badgeClass = "px-2 py-0.5 rounded-full text-xs font-bold bg-destructive/10 text-destructive border border-destructive/20";
  let displaySsid = "Disconnected";

  if (isWifiConnected) {
    badgeText = "CONNECTED";
    badgeClass = "px-2 py-0.5 rounded-full text-xs font-bold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20";
    displaySsid = (data.config && data.config.wifi_ssid) || "Wi-Fi Connected";
  } else if (isHotspotActive) {
    badgeText = "HOTSPOT ACTIVE";
    badgeClass = "px-2 py-0.5 rounded-full text-xs font-bold bg-amber-500/10 text-amber-400 border border-amber-500/20";
    displaySsid = "Hotspot: hermes";
  }

  if (ovWifiBadge) {
    ovWifiBadge.textContent = badgeText;
    ovWifiBadge.className = badgeClass;
  }
  if (wifiPill) {
    wifiPill.textContent = badgeText;
    wifiPill.className = badgeClass.replace("px-2 py-0.5", "px-2.5 py-1");
  }
  if (ovWifiSsid) ovWifiSsid.textContent = displaySsid;
}

function updateSessionUI(data) {
  if (!data.latest_weighment || !data.latest_weighment.session_id) return;
  const lw = data.latest_weighment;
  const plateEl = document.getElementById("ov-plate");
  if (plateEl) {
    const plateVal = lw.plate || "READY";
    plateEl.textContent = plateVal;
    if (plateVal.startsWith("REJECTED_") || plateVal === "NO_PLATE_DETECTED") {
      plateEl.className = "text-2xl font-extrabold font-mono text-amber-400 mt-1";
    } else if (plateVal === "READY") {
      plateEl.className = "text-2xl font-extrabold font-mono text-sky-400 mt-1";
    } else {
      plateEl.className = "text-2xl font-extrabold font-mono text-emerald-400 mt-1";
    }
  }
  const weightEl = document.getElementById("ov-confirmed-weight");
  const sessionEl = document.getElementById("ov-session-id");
  const timeEl = document.getElementById("ov-last-time");
  if (weightEl) weightEl.textContent = (lw.weight || 0).toFixed(3) + " kg";
  if (sessionEl) sessionEl.textContent = lw.session_id;
  if (timeEl) timeEl.textContent = lw.timestamp ? "Captured at " + lw.timestamp : "Just now";
}

function updateTelemetryUI(data) {
  if (!data.events || data.events.length === 0) return;
  const logDiv = document.getElementById("events-log");
  if (!logDiv) return;
  logDiv.innerHTML = data.events.map(ev => `
    <div class="flex items-start gap-2">
      <span class="text-zinc-600 flex-shrink-0">[${escapeHtml(ev.time || 'NOW')}]</span>
      <span class="text-emerald-400 font-bold flex-shrink-0">[${escapeHtml(ev.source || 'SYSTEM')}]</span>
      <span class="text-zinc-300 break-words">${escapeHtml(ev.message)}</span>
    </div>
  `).join("");
}

async function fetchStatus(manual = false) {
  try {
    const res = await fetch("/api/status", { headers: getAuthHeaders() });
    if (!res.ok) return;
    const data = await res.json();
    updateScaleUI(data);
    updateCloudAndArgusUI(data);
    updateNetworkUI(data);
    updateSessionUI(data);
    updateTelemetryUI(data);
  } catch (err) {
    console.warn("Status fetch error:", err);
  }
}
