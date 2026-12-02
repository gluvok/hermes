window.addEventListener("hashchange", syncTabFromUrl);
window.addEventListener("popstate", syncTabFromUrl);

// Initialize view from URL hash or path
switchTab(getTabFromUrl(), false);

// Wi-Fi form auto-dismiss vault badge on input
document.getElementById("wifi-ssid")?.addEventListener("input", () => {
  document.getElementById("wifi-vault-badge")?.classList.add("hidden");
});
document.getElementById("wifi-password")?.addEventListener("input", (e) => {
  document.getElementById("wifi-vault-badge")?.classList.add("hidden");
  if (e.target.value.length === 0) {
    e.target.placeholder = "••••••••";
  }
});

renderAnprErrors();
checkExistingAuth();
fetchStatus();
fetchSavedNetworks();
setInterval(fetchStatus, 1000);
lucide.createIcons();
