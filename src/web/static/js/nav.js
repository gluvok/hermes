function toggleMobileSidebar() {
  const sidebar = document.getElementById("main-sidebar");
  const backdrop = document.getElementById("sidebar-backdrop");
  const isOpen = !sidebar.classList.contains("-translate-x-full");
  if (isOpen) {
    sidebar.classList.add("-translate-x-full");
    backdrop.classList.add("hidden");
  } else {
    sidebar.classList.remove("-translate-x-full");
    backdrop.classList.remove("hidden");
  }
}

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
  const sidebar = document.getElementById("main-sidebar");
  const backdrop = document.getElementById("sidebar-backdrop");
  if (window.innerWidth < 1024) {
    sidebar?.classList.add("-translate-x-full");
    backdrop?.classList.add("hidden");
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
        ? "w-full flex items-center gap-3 px-3 py-2 rounded-lg text-xs font-semibold bg-sidebar-accent text-sidebar-accent-foreground transition shadow-sm"
        : "w-full flex items-center gap-3 px-3 py-2 rounded-lg text-xs font-medium text-muted-foreground hover:bg-sidebar-accent/50 hover:text-foreground transition";
    }
  });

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
