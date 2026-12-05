const SIDEBAR_WIDTH = 256;
let sidebarX = -SIDEBAR_WIDTH;
let sidebarOpen = false;

function applySidebarPosition(x) {
  const sidebar = document.getElementById("main-sidebar");
  const backdrop = document.getElementById("sidebar-backdrop");
  if (!sidebar || window.innerWidth >= 1024) return;

  sidebarX = x;
  sidebar.classList.remove("-translate-x-full");
  sidebar.style.transform = `translate3d(${x}px, 0, 0)`;

  if (backdrop) {
    const progress = Math.max(0, Math.min(1, (x + SIDEBAR_WIDTH) / SIDEBAR_WIDTH));
    backdrop.style.opacity = String(progress);
    backdrop.classList.toggle("hidden", progress <= 0.005);
  }
}

function openMobileSidebar(velocity = 0, fromGesture = false) {
  const sidebar = document.getElementById("main-sidebar");
  if (!sidebar || window.innerWidth >= 1024) return;
  sidebarOpen = true;
  if (!window.HermesMotion) {
    applySidebarPosition(0);
    return;
  }
  HermesMotion.springTo("sidebar", {
    from: sidebarX,
    to: 0,
    velocity,
    dampingRatio: fromGesture ? 0.85 : 1.0,
    response: 0.3,
    onUpdate: applySidebarPosition,
  });
}

function closeMobileSidebar(velocity = 0, fromGesture = false) {
  const sidebar = document.getElementById("main-sidebar");
  if (!sidebar || window.innerWidth >= 1024) return;
  sidebarOpen = false;
  if (!window.HermesMotion) {
    applySidebarPosition(-SIDEBAR_WIDTH);
    return;
  }
  HermesMotion.springTo("sidebar", {
    from: sidebarX,
    to: -SIDEBAR_WIDTH,
    velocity,
    dampingRatio: fromGesture ? 0.85 : 1.0,
    response: 0.3,
    onUpdate: applySidebarPosition,
  });
}

function toggleMobileSidebar() {
  if (sidebarOpen) {
    closeMobileSidebar();
  } else {
    openMobileSidebar();
  }
}

function initSidebarGestures() {
  const sidebar = document.getElementById("main-sidebar");
  const edgeZone = document.getElementById("sidebar-edge-zone");
  if (!sidebar || !window.HermesMotion) return;

  const tracker = HermesMotion.createVelocityTracker();
  let dragging = false;
  let intentLocked = false;
  let startX = 0;
  let startY = 0;
  let grabOffset = 0;

  function onPointerDown(e, isEdge) {
    if (window.innerWidth >= 1024 || e.button !== 0) return;
    if (isEdge && sidebarOpen) return;
    const active = HermesMotion.stop("sidebar");
    if (active) sidebarX = active.value;
    dragging = true;
    intentLocked = false;
    startX = e.clientX;
    startY = e.clientY;
    grabOffset = sidebarX - e.clientX;
    tracker.reset();
    tracker.push(e.clientX, e.clientY);
    e.currentTarget.setPointerCapture(e.pointerId);
  }

  function onPointerMove(e) {
    if (!dragging) return;
    const dx = e.clientX - startX;
    const dy = e.clientY - startY;
    if (!intentLocked) {
      if (Math.hypot(dx, dy) < 10) return;
      if (Math.abs(dy) > Math.abs(dx)) {
        dragging = false;
        return;
      }
      intentLocked = true;
    }
    tracker.push(e.clientX, e.clientY);
    const rawX = e.clientX + grabOffset;
    const clamped = rawX > 0
      ? HermesMotion.rubberband(rawX, SIDEBAR_WIDTH)
      : Math.max(-SIDEBAR_WIDTH, rawX);
    applySidebarPosition(clamped);
  }

  function onPointerEnd() {
    if (!dragging) return;
    dragging = false;
    if (!intentLocked) return;
    const { vx } = tracker.velocity();
    const projected = sidebarX + HermesMotion.project(vx, 0.996);
    if (projected > -SIDEBAR_WIDTH / 2) {
      openMobileSidebar(vx, true);
    } else {
      closeMobileSidebar(vx, true);
    }
  }

  sidebar.addEventListener("pointerdown", (e) => onPointerDown(e, false));
  sidebar.addEventListener("pointermove", onPointerMove);
  sidebar.addEventListener("pointerup", onPointerEnd);
  sidebar.addEventListener("pointercancel", onPointerEnd);

  if (edgeZone) {
    edgeZone.addEventListener("pointerdown", (e) => onPointerDown(e, true));
    edgeZone.addEventListener("pointermove", onPointerMove);
    edgeZone.addEventListener("pointerup", onPointerEnd);
    edgeZone.addEventListener("pointercancel", onPointerEnd);
  }

  window.addEventListener("resize", () => {
    if (window.innerWidth >= 1024) {
      HermesMotion.stop("sidebar");
      sidebar.style.transform = "";
      sidebar.classList.add("-translate-x-full");
      sidebarOpen = false;
      sidebarX = -SIDEBAR_WIDTH;
      document.getElementById("sidebar-backdrop")?.classList.add("hidden");
    }
  });
}

function initScrollHeaderElevation() {
  const scrollArea = document.getElementById("main-scroll-area");
  const header = document.getElementById("top-header");
  if (!scrollArea || !header) return;
  scrollArea.addEventListener("scroll", () => {
    header.classList.toggle("is-scrolled", scrollArea.scrollTop > 4);
  }, { passive: true });
}

document.addEventListener("DOMContentLoaded", () => {
  initSidebarGestures();
  initScrollHeaderElevation();
});

function updateBreadcrumb(tabId) {
  const groups = {
    overview: "Platform",
    scale: "Platform",
    anpr: "Platform",
    cloud: "Communications",
    telemetry: "Communications",
    wifi: "Admin Panel",
    config: "Admin Panel",
  };
  const titles = {
    overview: "Overview",
    scale: "Scale Indicator",
    anpr: "ANPR & Cameras",
    cloud: "Cloud Transfer",
    wifi: "Wi-Fi Setup",
    telemetry: "Telemetry Logs",
    config: "System Config",
  };
  const parentEl = document.getElementById("breadcrumb-parent");
  if (parentEl) parentEl.textContent = groups[tabId] || "Platform";
  const curTab = document.getElementById("breadcrumb-current-tab");
  if (curTab) curTab.textContent = titles[tabId] || tabId;
}

function switchTab(tabId, updateHash = true) {
  if (tabId === "admin") tabId = "config";
  activeTab = tabId;
  if (updateHash && window.location.hash.replace(/^#\/?/, "") !== tabId) {
    window.location.hash = tabId;
  }

  // Close mobile sidebar if open
  if (window.innerWidth < 1024 && sidebarOpen) {
    closeMobileSidebar();
  }

  updateBreadcrumb(tabId);

  // Toggle views
  const tabs = ["overview", "scale", "anpr", "cloud", "wifi", "telemetry", "config"];
  tabs.forEach(t => {
    const view = document.getElementById("view-" + t);
    const navBtn = document.getElementById("nav-item-" + t);
    if (view) view.classList.toggle("hidden", t !== tabId);
    if (navBtn) {
      navBtn.className = t === tabId
        ? "tactile-press w-full flex items-center gap-3 px-3 py-2 rounded-lg text-xs font-semibold bg-sidebar-accent text-sidebar-accent-foreground shadow-sm"
        : "tactile-press w-full flex items-center gap-3 px-3 py-2 rounded-lg text-xs font-medium text-muted-foreground hover:bg-sidebar-accent/50 hover:text-foreground";
    }
  });

  const activeView = document.getElementById("view-" + tabId);
  if (activeView && window.HermesMotion) {
    HermesMotion.springTo("view", {
      from: 0,
      to: 1,
      dampingRatio: 1.0,
      response: 0.28,
      precision: 0.01,
      onUpdate: (v) => {
        activeView.style.opacity = String(v);
        activeView.style.transform = `translate3d(0, ${(1 - v) * 6}px, 0)`;
      },
      onComplete: () => {
        activeView.style.opacity = "";
        activeView.style.transform = "";
      },
    });
  }

  if (tabId === "config" || tabId === "wifi") {
    if (adminAuth) {
      unlockAdminPanels();
    } else {
      showAdminLoginModal(tabId);
    }
  } else {
    hideAdminLoginModal();
  }

  lucide.createIcons();
}

function getTabFromUrl() {
  const hash = window.location.hash.replace(/^#\/?/, "");
  if (["scale", "anpr", "cloud", "wifi", "telemetry", "config", "admin"].includes(hash)) {
    return hash === "admin" ? "config" : hash;
  }
  const path = window.location.pathname.replace(/^\//, "");
  if (["scale", "anpr", "cloud", "wifi", "telemetry", "config", "admin"].includes(path)) {
    return path === "admin" ? "config" : path;
  }
  if (window.location.hostname.includes("config")) {
    return "config";
  }
  return "overview";
}

function syncTabFromUrl() {
  const target = getTabFromUrl();
  if (target !== activeTab) {
    switchTab(target, false);
  }
}
