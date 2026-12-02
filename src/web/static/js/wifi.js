async function saveWifi(event) {
  event.preventDefault();
  const ssid = document.getElementById("wifi-ssid").value.trim();
  const password = document.getElementById("wifi-password").value;
  const alert = document.getElementById("wifi-alert");
  const btn = document.getElementById("save-wifi-btn");

  if (!ssid) {
    alert.className = "p-3 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive block text-xs";
    alert.textContent = "Please enter or select a Wi-Fi SSID.";
    return;
  }

  btn.disabled = true;
  btn.textContent = `Connecting to ${ssid}...`;

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), 14000);

  try {
    const res = await fetch("/api/wifi", {
      method: "POST",
      headers: getAuthHeaders(),
      body: JSON.stringify({ ssid, password }),
      signal: controller.signal
    });
    clearTimeout(timeoutId);
    const resp = await res.json();

    if (res.ok && resp.success) {
      alert.className = "p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/20 text-emerald-400 block text-xs";
      alert.innerHTML = `<strong>Success:</strong> Connected to ${escapeHtml(ssid)}.`;
      await fetchSavedNetworks();
    } else if (res.status === 401) {
      lockAdminPanels();
      alert.className = "p-3 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive block text-xs";
      alert.textContent = "Unauthorized: Superadmin session expired. Please sign in.";
    } else {
      alert.className = "p-3 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive block text-xs";
      alert.textContent = `Warning: ${resp.message || resp.error || 'Connection failed'}`;
    }
    fetchStatus();
  } catch (err) {
    clearTimeout(timeoutId);
    alert.className = "p-3 rounded-lg bg-amber-500/10 border border-amber-500/20 text-amber-400 block text-xs";
    alert.innerHTML = `<strong>Connection initiated:</strong> Hermes is connecting to '<strong>${escapeHtml(ssid)}</strong>'. If you were connected via the <code>hermes</code> hotspot, please reconnect your device to '<strong>${escapeHtml(ssid)}</strong>' or your facility network to continue.`;
    fetchSavedNetworks();
    fetchStatus();
  } finally {
    btn.disabled = false;
    btn.textContent = 'Save & Connect';
  }
}

async function clearWifi() {
  if (!confirm("Clear stored Wi-Fi credentials?")) return;
  const alert = document.getElementById("wifi-alert");
  try {
    const res = await fetch("/api/wifi/clear", {
      method: "POST",
      headers: getAuthHeaders(),
    });
    const resp = await res.json();
    if (res.ok && resp.success) {
      document.getElementById("wifi-ssid").value = "";
      document.getElementById("wifi-password").value = "";
      document.getElementById("wifi-password").placeholder = "••••••••";
      document.getElementById("wifi-vault-badge")?.classList.add("hidden");
      alert.className = "p-3 rounded-lg bg-amber-500/10 border border-amber-500/20 text-amber-400 block text-xs";
      alert.textContent = resp.message || "Wi-Fi credentials cleared.";
      await fetchSavedNetworks();
    } else if (res.status === 401) {
      lockAdminPanels();
      alert.className = "p-3 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive block text-xs";
      alert.textContent = "Unauthorized: Superadmin session expired. Please sign in.";
    }
    fetchStatus();
  } catch (err) {
    alert.className = "p-3 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive block text-xs";
    alert.textContent = 'Error: ' + err.message;
  }
}

async function fetchSavedNetworks() {
  try {
    if (!adminAuth) return;
    const res = await fetch("/api/wifi/saved", { headers: getAuthHeaders() });
    const data = await res.json();
    const section = document.getElementById("saved-wifi-section");
    const container = document.getElementById("saved-wifi-chips");
    const clearBtn = document.getElementById("clear-wifi-btn");
    if (!section || !container) return;

    const hasSaved = Boolean(res.ok && data.success && data.networks && data.networks.length > 0);
    if (clearBtn) clearBtn.classList.toggle("hidden", !hasSaved);

    if (hasSaved) {
      section.classList.remove("hidden");
      // Built with DOM APIs: an HTML-escaped SSID inside an inline onclick string is
      // decoded by the attribute parser before the JS runs, so escaping is not enough.
      container.replaceChildren(...data.networks.map(n => {
        const chip = document.createElement("div");
        chip.className = "inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-secondary/80 hover:bg-secondary border border-border text-xs text-foreground cursor-pointer transition";
        chip.addEventListener("click", () => selectSavedNetwork(n.ssid));
        chip.insertAdjacentHTML("beforeend", '<i data-lucide="wifi" class="w-3.5 h-3.5 text-emerald-400"></i>');
        const name = document.createElement("span");
        name.className = "font-medium";
        name.textContent = n.ssid;
        const del = document.createElement("button");
        del.type = "button";
        del.title = "Forget network";
        del.className = "ml-1 text-muted-foreground hover:text-destructive transition p-0.5 rounded";
        del.addEventListener("click", (e) => deleteSavedNetwork(e, n.ssid));
        del.insertAdjacentHTML("beforeend", '<i data-lucide="x" class="w-3 h-3"></i>');
        chip.append(name, del);
        return chip;
      }));
      lucide.createIcons();
    } else {
      section.classList.add("hidden");
      container.innerHTML = "";
    }
  } catch (e) {
    console.debug("Failed to fetch saved networks", e);
    const clearBtn = document.getElementById("clear-wifi-btn");
    if (clearBtn) clearBtn.classList.add("hidden");
  }
}

function selectSavedNetwork(ssid) {
  const ssidInput = document.getElementById("wifi-ssid");
  const passInput = document.getElementById("wifi-password");
  const badge = document.getElementById("wifi-vault-badge");
  if (ssidInput) ssidInput.value = ssid;
  if (passInput) {
    passInput.value = "";
    passInput.placeholder = "•••••••• (Using saved vault password)";
  }
  if (badge) badge.classList.remove("hidden");
  lucide.createIcons();
}

async function deleteSavedNetwork(event, ssid) {
  event.stopPropagation();
  if (!confirm(`Forget network "${ssid}" from saved vault?`)) return;
  try {
    const res = await fetch(`/api/wifi/saved/${encodeURIComponent(ssid)}`, {
      method: "DELETE",
      headers: getAuthHeaders(),
    });
    if (res.ok) {
      const currentSsid = document.getElementById("wifi-ssid")?.value;
      if (currentSsid === ssid) {
        document.getElementById("wifi-ssid").value = "";
        document.getElementById("wifi-password").value = "";
        document.getElementById("wifi-password").placeholder = "••••••••";
        document.getElementById("wifi-vault-badge")?.classList.add("hidden");
      }
      await fetchSavedNetworks();
    } else if (res.status === 401) {
      lockAdminPanels();
    }
  } catch (e) {
    console.error("Error forgetting network", e);
  }
}
