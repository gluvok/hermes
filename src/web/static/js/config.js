async function loadSystemConfig() {
  if (!adminAuth) return;
  try {
    const res = await fetch('/api/config', {
      headers: getAuthHeaders()
    });
    if (res.status === 401) {
      lockAdminPanels();
      return;
    }
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();

    document.getElementById('cfg-min-weight').value = data.min_weight ?? '';
    document.getElementById('cfg-serial-port').value = data.serial_port ?? '/dev/ttyAMA0';
    document.getElementById('cfg-serial-baudrate').value = String(data.serial_baudrate ?? '');
    document.getElementById('cfg-stability-duration').value = data.stability_duration ?? 10.0;
    document.getElementById('cfg-stability-tolerance').value = data.stability_tolerance ?? 2.0;
    document.getElementById('cfg-anpr-server-url').value = data.anpr_server_url ?? '';
    document.getElementById('cfg-anpr-crop-padding').value = data.anpr_crop_padding ?? 0;

    // Populate ANPR Cameras
    const anprContainer = document.getElementById('cfg-anpr-cameras-container');
    anprContainer.innerHTML = '';
    const anprUrls = (data.anpr_camera_urls && data.anpr_camera_urls.length > 0)
      ? data.anpr_camera_urls
      : (data.anpr_camera_url ? [data.anpr_camera_url] : []);
    if (anprUrls.length === 0) {
      addAnprCameraField();
    } else {
      anprUrls.forEach((url, i) => addAnprCameraField(url, i + 1));
    }

    // Populate Auxiliary Cameras
    const auxContainer = document.getElementById('cfg-aux-cameras-container');
    auxContainer.innerHTML = '';
    const auxUrls = data.auxiliary_camera_urls || [];
    if (auxUrls.length === 0) {
      addAuxCameraField();
    } else {
      auxUrls.forEach((url, i) => addAuxCameraField(url, i + 1));
    }
    lucide.createIcons();
  } catch (err) {
    console.warn('Config load error:', err);
  }
}

function addAnprCameraField(value = '', camNum = null) {
  const container = document.getElementById('cfg-anpr-cameras-container');
  const idx = container.children.length + 1;
  const num = camNum || idx;
  const labelText = num === 1 ? 'ANPR 1 (Front)' : (num === 2 ? 'ANPR 2 (Rear)' : `ANPR ${num}`);
  const div = document.createElement('div');
  div.className = 'flex items-center gap-2';
  div.innerHTML = `
    <span class="text-xs font-mono text-muted-foreground w-28 shrink-0">${labelText}</span>
    <input type="text" value="${escapeHtml(value)}" placeholder="rtsp://admin:pass@192.168.1.${100 + num}:554/stream"
      class="cfg-anpr-cam-url flex-1 px-3 py-2 rounded-lg bg-background border border-input font-mono text-sm focus:outline-none focus:ring-2 focus:ring-ring transition" />
    <button type="button" onclick="removeAnprField(this)" class="p-2 rounded-lg border border-border hover:bg-destructive/10 hover:border-destructive/30 text-muted-foreground hover:text-destructive transition" title="Remove camera">
      <i data-lucide="trash-2" class="w-4 h-4"></i>
    </button>
  `;
  container.appendChild(div);
  lucide.createIcons();
}

function removeAnprField(btn) {
  const container = document.getElementById('cfg-anpr-cameras-container');
  if (container.children.length <= 1) {
    const input = btn.parentElement.querySelector('input');
    if (input) input.value = '';
    return;
  }
  btn.parentElement.remove();
}

function addAuxCameraField(value = '', camNum = null) {
  const container = document.getElementById('cfg-aux-cameras-container');
  const idx = container.children.length + 1;
  const num = camNum || idx;
  const div = document.createElement('div');
  div.className = 'flex items-center gap-2';
  div.innerHTML = `
    <span class="text-xs font-mono text-muted-foreground w-28 shrink-0">Overview ${num}</span>
    <input type="text" value="${escapeHtml(value)}" placeholder="rtsp://admin:pass@192.168.1.${200 + num}:554/stream"
      class="cfg-aux-cam-url flex-1 px-3 py-2 rounded-lg bg-background border border-input font-mono text-sm focus:outline-none focus:ring-2 focus:ring-ring transition" />
    <button type="button" onclick="this.parentElement.remove()" class="p-2 rounded-lg border border-border hover:bg-destructive/10 hover:border-destructive/30 text-muted-foreground hover:text-destructive transition" title="Remove camera">
      <i data-lucide="trash-2" class="w-4 h-4"></i>
    </button>
  `;
  container.appendChild(div);
  lucide.createIcons();
}

async function saveSystemConfig(event) {
  if (event) event.preventDefault();
  const btn = document.getElementById('config-save-btn');
  const alert = document.getElementById('config-save-alert');
  btn.disabled = true;
  btn.innerHTML = '<i data-lucide="loader-2" class="w-4 h-4 animate-spin"></i> Saving...';
  lucide.createIcons();

  const anprInputs = document.querySelectorAll('.cfg-anpr-cam-url');
  const anprUrls = Array.from(anprInputs).map(el => el.value.trim()).filter(Boolean);

  const auxInputs = document.querySelectorAll('.cfg-aux-cam-url');
  const auxUrls = Array.from(auxInputs).map(el => el.value.trim()).filter(Boolean);

  const durInput = document.getElementById('cfg-stability-duration');
  const tolInput = document.getElementById('cfg-stability-tolerance');
  const durVal = durInput ? parseFloat(durInput.value) : NaN;
  const tolVal = tolInput ? parseFloat(tolInput.value) : NaN;

  const minWeight = parseFloat(document.getElementById('cfg-min-weight').value);
  const cropPadding = parseInt(document.getElementById('cfg-anpr-crop-padding').value, 10);

  const payload = {
    ...(!isNaN(minWeight) ? { min_weight: minWeight } : {}),
    serial_port: document.getElementById('cfg-serial-port').value.trim(),
    serial_baudrate: parseInt(document.getElementById('cfg-serial-baudrate').value) || 1200,
    stability_duration: !isNaN(durVal) ? durVal : 10.0,
    stability_tolerance: !isNaN(tolVal) ? tolVal : 2.0,
    anpr_camera_urls: anprUrls,
    anpr_camera_url: anprUrls.length > 0 ? anprUrls[0] : '',
    auxiliary_camera_urls: auxUrls,
    ...(!isNaN(cropPadding) ? { anpr_crop_padding: cropPadding } : {}),
  };


  try {
    const res = await fetch('/api/config', {
      method: 'POST',
      headers: getAuthHeaders(),
      body: JSON.stringify(payload),
    });
    const resp = await res.json();

    if (res.ok && resp.success) {
      alert.className = 'p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/20 text-emerald-400 block text-xs';
      alert.innerHTML = `<strong>Saved:</strong> ${escapeHtml(resp.message)}`;
    } else if (res.status === 401) {
      alert.className = 'p-3 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive block text-xs';
      alert.innerHTML = `<strong>Unauthorized:</strong> Session expired. Please sign in again.`;
      logoutConfig();
    } else {
      alert.className = 'p-3 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive block text-xs';
      alert.innerHTML = `<strong>Error:</strong> ${escapeHtml(resp.error || resp.message || 'Save failed')}`;
    }
    fetchStatus();
  } catch (err) {
    alert.className = 'p-3 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive block text-xs';
    alert.textContent = 'Error: ' + err.message;
  } finally {
    btn.disabled = false;
    btn.innerHTML = '<i data-lucide="check" class="w-4 h-4"></i> Save Configuration';
    lucide.createIcons();
  }
}
