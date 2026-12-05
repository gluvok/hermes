function showAdminLoginModal(tabId) {
  const targetTab = tabId || activeTab || "wifi";
  const overlay = document.getElementById("admin-login-overlay");
  const title = document.getElementById("admin-login-title");
  const desc = document.getElementById("admin-login-desc");
  const footer = document.getElementById("admin-login-footer");
  const svg = document.getElementById("admin-logo-svg");
  if (!overlay) return;

  const isWifi = targetTab === "wifi";
  if (title) title.textContent = isWifi ? "Wi-Fi Administration" : "System Configuration";
  if (desc) {
    desc.textContent = isWifi
      ? "Enter the superadmin password to configure facility network"
      : "Enter the superadmin password to configure hardware parameters";
  }
  if (footer) {
    footer.textContent = isWifi
      ? "Protected Wi-Fi network panel • Superadmin password required"
      : "Protected hardware settings • Superadmin password required";
  }
  if (svg) {
    const color = isWifi ? "#f59e0b" : "#38bdf8";
    svg.innerHTML = `
      <circle cx="100" cy="28" r="16" fill="${color}"/>
      <path d="M100 50 L100 70" stroke="${color}" stroke-width="12" stroke-linecap="round"/>
      <path d="M56 160 L100 60 L144 160" stroke="#f59e0b" stroke-width="14" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
      <path d="M42 160 L100 40 L158 160" stroke="#f59e0b" stroke-width="12" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
      <rect x="36" y="155" width="128" height="14" rx="7" fill="${color}"/>
    `;
  }
  overlay.classList.remove("hidden");
  const backdrop = document.getElementById("admin-login-backdrop");
  const card = document.getElementById("admin-login-card");
  if (card && window.HermesMotion) {
    HermesMotion.springTo("admin-modal", {
      from: 0,
      to: 1,
      dampingRatio: 1.0,
      response: 0.32,
      precision: 0.01,
      onUpdate: (v) => {
        if (backdrop) backdrop.style.opacity = String(v);
        card.style.opacity = String(v);
        card.style.transform = `scale(${0.94 + 0.06 * v})`;
      },
    });
  } else {
    if (backdrop) backdrop.style.opacity = "1";
    if (card) {
      card.style.opacity = "1";
      card.style.transform = "scale(1)";
    }
  }
  lucide.createIcons();
}

function hideAdminLoginModal() {
  const overlay = document.getElementById("admin-login-overlay");
  if (!overlay || overlay.classList.contains("hidden")) return;
  const backdrop = document.getElementById("admin-login-backdrop");
  const card = document.getElementById("admin-login-card");
  if (card && window.HermesMotion) {
    HermesMotion.springTo("admin-modal", {
      from: 1,
      to: 0,
      dampingRatio: 1.0,
      response: 0.24,
      precision: 0.01,
      onUpdate: (v) => {
        if (backdrop) backdrop.style.opacity = String(v);
        card.style.opacity = String(v);
        card.style.transform = `scale(${0.94 + 0.06 * v})`;
      },
      onComplete: () => {
        overlay.classList.add("hidden");
      },
    });
  } else {
    overlay.classList.add("hidden");
  }
}

function unlockAdminPanels() {
  hideAdminLoginModal();
  const cPanel = document.getElementById('config-panel');
  if (cPanel) cPanel.classList.remove('opacity-25', 'pointer-events-none', 'select-none', 'filter', 'blur-sm');

  const wPanel = document.getElementById('wifi-panel');
  if (wPanel) wPanel.classList.remove('opacity-25', 'pointer-events-none', 'select-none', 'filter', 'blur-sm');

  loadSystemConfig();
  fetchSavedNetworks();
  lucide.createIcons();
}

function lockAdminPanels() {
  adminAuth = "";
  sessionStorage.removeItem('hermes_admin');

  const cPanel = document.getElementById('config-panel');
  if (cPanel) cPanel.classList.add('opacity-25', 'pointer-events-none', 'select-none', 'filter', 'blur-sm');

  const wPanel = document.getElementById('wifi-panel');
  if (wPanel) wPanel.classList.add('opacity-25', 'pointer-events-none', 'select-none', 'filter', 'blur-sm');

  const pass = document.getElementById('admin-login-password');
  const err = document.getElementById('admin-login-error');
  if (pass) pass.value = '';
  if (err) err.classList.add('hidden');

  if (activeTab === "wifi" || activeTab === "config") {
    showAdminLoginModal(activeTab);
  }
  lucide.createIcons();
}

function checkExistingAuth() {
  if (adminAuth) {
    unlockAdminPanels();
  } else {
    lockAdminPanels();
  }
}

async function performLogin(password, errorEl, btn) {
  if (!btn) return;
  btn.disabled = true;
  btn.textContent = 'Authenticating...';

  try {
    // No login endpoint: the secret is checked on every request. Verify them on a protected one.
    const candidate = encodeURIComponent(password);  // header values must be Latin-1; the server decodes it
    const res = await fetch('/api/config', { headers: { 'X-Admin-Secret': candidate } });
    const resp = res.ok ? {} : await res.json().catch(() => ({}));

    if (res.ok) {
      adminAuth = candidate;
      sessionStorage.setItem('hermes_admin', adminAuth);
      if (errorEl) errorEl.classList.add('hidden');
      if (window.HermesMotion) HermesMotion.haptic('success');
      unlockAdminPanels();
    } else {
      if (window.HermesMotion) HermesMotion.haptic('error');
      if (errorEl) {
        errorEl.classList.remove('hidden');
        errorEl.innerHTML = `<strong>Login Failed:</strong> ${escapeHtml(resp.error || 'Invalid credentials')}`;
      }
    }
  } catch (err) {
    if (window.HermesMotion) HermesMotion.haptic('error');
    if (errorEl) {
      errorEl.classList.remove('hidden');
      errorEl.textContent = 'Error: ' + err.message;
    }
  } finally {
    btn.disabled = false;
    btn.textContent = 'Sign In';
  }
}

async function handleAdminLogin(event) {
  event.preventDefault();
  const password = document.getElementById('admin-login-password').value;
  const errorEl = document.getElementById('admin-login-error');
  const btn = document.getElementById('admin-login-btn');
  await performLogin(password, errorEl, btn);
}

function logoutConfig() {
  lockAdminPanels();  // nothing to revoke server-side: forgetting the secret is the sign-out
}

function toggleAdminPasswordVisibility() {
  const input = document.getElementById('admin-login-password');
  const icon = document.getElementById('admin-eye-icon');
  if (input) {
    const isPassword = input.type === 'password';
    input.type = isPassword ? 'text' : 'password';
    if (icon) {
      icon.setAttribute('data-lucide', isPassword ? 'eye-off' : 'eye');
      lucide.createIcons();
    }
  }
}

function toggleWifiFormPasswordVisibility() {
  const input = document.getElementById('wifi-password');
  const icon = document.getElementById('wifi-eye-icon');
  if (input) {
    const isPassword = input.type === 'password';
    input.type = isPassword ? 'text' : 'password';
    if (icon) {
      icon.setAttribute('data-lucide', isPassword ? 'eye-off' : 'eye');
      lucide.createIcons();
    }
  }
}
