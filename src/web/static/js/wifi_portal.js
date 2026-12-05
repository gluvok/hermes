let adminAuth = sessionStorage.getItem('hermes_admin') || '';

function checkAuth() {
  if (adminAuth) {
    unlockAdmin();
  } else {
    lockAdmin();
  }
}

function unlockAdmin() {
  const overlay = document.getElementById('admin-login-overlay');
  const card = overlay?.querySelector('.modal-card');
  const panel = document.getElementById('wifi-panel');
  if (panel) panel.classList.remove('panel-locked');

  if (overlay && card && window.HermesMotion) {
    HermesMotion.springTo('wifi-modal', {
      from: 1,
      to: 0,
      dampingRatio: 1.0,
      response: 0.26,
      precision: 0.01,
      onUpdate: (v) => {
        overlay.style.opacity = String(v);
        card.style.transform = `scale(${0.94 + 0.06 * v})`;
      },
      onComplete: () => {
        overlay.classList.add('hidden');
      },
    });
  } else if (overlay) {
    overlay.classList.add('hidden');
  }

  const badge = document.getElementById('auth-status-badge');
  badge.textContent = 'UNLOCKED';
  badge.style.color = '#34d399';
  badge.style.borderColor = 'rgba(16, 185, 129, 0.3)';
  badge.style.background = 'rgba(16, 185, 129, 0.12)';
  loadStatus();
  loadNetworks();
}

function lockAdmin() {
  adminAuth = '';
  sessionStorage.removeItem('hermes_admin');
  const overlay = document.getElementById('admin-login-overlay');
  const card = overlay?.querySelector('.modal-card');
  const panel = document.getElementById('wifi-panel');
  if (panel) panel.classList.add('panel-locked');

  if (overlay) {
    overlay.classList.remove('hidden');
    if (card && window.HermesMotion) {
      HermesMotion.springTo('wifi-modal', {
        from: 0,
        to: 1,
        dampingRatio: 1.0,
        response: 0.32,
        precision: 0.01,
        onUpdate: (v) => {
          overlay.style.opacity = String(v);
          card.style.transform = `scale(${0.94 + 0.06 * v})`;
        },
      });
    }
  }
  const badge = document.getElementById('auth-status-badge');
  badge.textContent = 'LOCKED';
  badge.style.color = '#71717a';
  badge.style.borderColor = '#27272a';
  badge.style.background = '#18181b';
}

async function handleLogin(e) {
  e.preventDefault();
  const pwd = document.getElementById('admin-pass').value;
  const err = document.getElementById('login-error');
  const btn = document.getElementById('login-btn');
  btn.disabled = true;
  btn.textContent = 'Authenticating...';
  err.classList.add('hidden');
  try {
    // No login endpoint: the secret is checked on every request. Verify them on a protected one.
    const candidate = encodeURIComponent(pwd);  // header values must be Latin-1; the server decodes it
    const res = await fetch('/api/wifi/saved', {headers: {'X-Admin-Secret': candidate}});
    const data = res.ok ? {} : await res.json().catch(() => ({}));
    if (res.ok) {
      adminAuth = candidate;
      sessionStorage.setItem('hermes_admin', adminAuth);
      if (window.HermesMotion) HermesMotion.haptic('success');
      unlockAdmin();
    } else {
      if (window.HermesMotion) HermesMotion.haptic('error');
      err.classList.remove('hidden');
      err.textContent = data.error || 'Invalid credentials';
    }
  } catch (e) {
    if (window.HermesMotion) HermesMotion.haptic('error');
    err.classList.remove('hidden');
    err.textContent = 'Connection error: ' + e.message;
  } finally {
    btn.disabled = false;
    btn.textContent = 'Sign In';
  }
}

function togglePass(id) {
  const el = document.getElementById(id);
  el.type = el.type === 'password' ? 'text' : 'password';
}

function getSignalBars(rssi) {
  // rssi is negative dBm (e.g. -45 is strong, -80 is weak)
  const bars = rssi > -55 ? 4 : rssi > -67 ? 3 : rssi > -78 ? 2 : 1;
  let html = '<span class="signal-bar">';
  for (let i = 1; i <= 4; i++) {
    const h = 3 + i * 2.2;
    const act = i <= bars ? 'active' : '';
    html += `<span class="bar ${act}" style="height:${h}px"></span>`;
  }
  html += '</span>';
  return html;
}

async function loadNetworks() {
  const listEl = document.getElementById('networks-list');
  listEl.innerHTML = '<div style="padding:10px;font-size:0.75rem;color:#71717a;text-align:center">Scanning for networks...</div>';
  try {
    const res = await fetch('/api/networks');
    const data = await res.json();
    const nets = data.networks || [];
    if (nets.length === 0) {
      listEl.innerHTML = '<div style="padding:10px;font-size:0.75rem;color:#71717a;text-align:center">No networks discovered</div>';
      return;
    }
    listEl.innerHTML = '';
    nets.forEach(net => {
      const item = document.createElement('div');
      item.className = 'network-item';
      const signal = net.signal || -60;
      const sec = net.security || 'WPA2';
      const name = document.createElement('div');
      name.className = 'network-name';
      const ssidEl = document.createElement('span');
      ssidEl.textContent = net.ssid;
      name.appendChild(ssidEl);
      const meta = document.createElement('div');
      meta.className = 'network-meta';
      const secEl = document.createElement('span');
      secEl.textContent = sec;
      meta.appendChild(secEl);
      meta.insertAdjacentHTML('beforeend', getSignalBars(signal)); // numeric-only markup
      item.append(name, meta);
      item.onclick = () => {
        document.getElementById('wifi-ssid').value = net.ssid;
        document.getElementById('wifi-password').focus();
      };
      listEl.appendChild(item);
    });
  } catch (e) {
    listEl.innerHTML = '<div style="padding:10px;font-size:0.75rem;color:#ef4444;text-align:center">Failed to scan networks</div>';
  }
}

async function loadStatus() {
  try {
    const res = await fetch('/api/status', adminAuth ? {headers: {'X-Admin-Secret': adminAuth}} : {});
    const data = await res.json();
    const pill = document.getElementById('status-pill');
    if (data.connected) {
      pill.textContent = 'ONLINE';
      pill.className = 'status-badge online';
    } else if (data.hotspot) {
      pill.textContent = 'HOTSPOT AP ACTIVE';
      pill.className = 'status-badge hotspot';
    }
    if (data.saved && data.saved.length > 0) {
      const container = document.getElementById('saved-chips');
      container.innerHTML = '';
      data.saved.forEach(net => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'chip';
        btn.textContent = net.ssid;
        btn.onclick = () => {
          document.getElementById('wifi-ssid').value = net.ssid;
          document.getElementById('vault-badge').classList.remove('hidden');
          document.getElementById('wifi-password').focus();
        };
        container.appendChild(btn);
      });
      document.getElementById('saved-section').classList.remove('hidden');
    } else {
      document.getElementById('saved-section').classList.add('hidden');
    }
  } catch (e) {}
}

async function connectWifi(e) {
  e.preventDefault();
  const ssid = document.getElementById('wifi-ssid').value.trim();
  const password = document.getElementById('wifi-password').value;
  const btn = document.getElementById('submit-btn');
  const alert = document.getElementById('alert');
  btn.disabled = true;
  btn.textContent = `Connecting to ${ssid}...`;
  alert.className = 'alert-box info';
  alert.textContent = `Connecting to '${ssid}' via NetworkManager...`;
  try {
    const ctrl = new AbortController();
    const timeout = setTimeout(() => ctrl.abort(), 65000);
    const res = await fetch('/api/wifi', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Admin-Secret': adminAuth},
      body: JSON.stringify({ssid, password}),
      signal: ctrl.signal
    });
    clearTimeout(timeout);
    if (res.status === 401) {
      lockAdmin();
      return;
    }
    const data = await res.json();
    if (data.success) {
      if (window.HermesMotion) HermesMotion.haptic('success');
      alert.className = 'alert-box success';
      alert.textContent = data.message || `Successfully connected to '${ssid}'!`;
    } else {
      if (window.HermesMotion) HermesMotion.haptic('error');
      alert.className = 'alert-box error';
      alert.textContent = data.message || 'Connection failed.';
    }
  } catch (err) {
    alert.className = 'alert-box info';
    alert.textContent = `Connecting to '${ssid}'. If your phone was connected to the Pi hotspot, please reconnect your phone to '${ssid}'.`;
  } finally {
    btn.disabled = false;
    btn.textContent = 'Save & Connect';
    loadStatus();
  }
}

async function clearSaved() {
  if (!confirm('Clear all saved Wi-Fi networks from vault?')) return;
  try {
    const res = await fetch('/api/wifi/clear', {
      method: 'POST',
      headers: {'X-Admin-Secret': adminAuth}
    });
    if (res.status === 401) {
      lockAdmin();
      return;
    }
    document.getElementById('wifi-ssid').value = '';
    document.getElementById('wifi-password').value = '';
    document.getElementById('vault-badge').classList.add('hidden');
    loadStatus();
  } catch (e) {}
}

checkAuth();
