(function () {
  "use strict";

  function getCookie(name) {
    let cookieValue = null;
    if (document.cookie && document.cookie !== "") {
      const cookies = document.cookie.split(";");
      for (let i = 0; i < cookies.length; i++) {
        const cookie = cookies[i].trim();
        if (cookie.substring(0, name.length + 1) === name + "=") {
          cookieValue = decodeURIComponent(cookie.substring(name.length + 1));
          break;
        }
      }
    }
    return cookieValue;
  }

  window.SGT = window.SGT || {};
  window.SGT.csrfToken = function () {
    return getCookie("csrftoken") || document.querySelector('meta[name="csrf-token"]')?.content || "";
  };

  window.SGT.escapeHtml = function (str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  };

  window.SGT.toast = function (message, type = "info", duration = 3800) {
    let container = document.getElementById("sgtToastContainer");
    if (!container) {
      container = document.createElement("div");
      container.id = "sgtToastContainer";
      container.className = "sgt-toast-container";
      document.body.appendChild(container);
    }
    const icons = {
      success: "bi-check-circle-fill text-success",
      error: "bi-exclamation-triangle-fill text-danger",
      info: "bi-info-circle-fill text-primary",
    };
    const el = document.createElement("div");
    el.className = `sgt-toast toast-${type}`;
    el.innerHTML = `<i class="bi ${icons[type] || icons.info} fs-5"></i><span>${window.SGT.escapeHtml(message)}</span>`;
    container.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transform = "translateX(20px)";
      el.style.transition = "all 0.2s ease";
      setTimeout(() => el.remove(), 220);
    }, duration);
  };

  window.SGT.formatINR = function (num) {
    const val = Number(num || 0);
    return val.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };

  // Theme toggle (Light / Dark) with localStorage persistence
  window.SGT.applyTheme = function (theme) {
    const t = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", t);
    localStorage.setItem("sgt_theme", t);
    const icon = document.getElementById("sgtThemeIcon");
    if (icon) {
      icon.className = t === "dark" ? "bi bi-sun text-warning" : "bi bi-moon";
    }
    window.dispatchEvent(new CustomEvent("sgt:themechange", { detail: { theme: t } }));
  };

  window.SGT.toggleTheme = function () {
    const current = document.documentElement.getAttribute("data-theme") || "light";
    window.SGT.applyTheme(current === "dark" ? "light" : "dark");
  };

  // Mobile sidebar toggle
  window.SGT.toggleSidebar = function () {
    const sb = document.getElementById("sgtSidebar");
    const bd = document.getElementById("sgtBackdrop");
    if (sb && bd) {
      sb.classList.toggle("open");
      bd.classList.toggle("show");
    }
  };

  // Notification bell polling
  let pollTimer = null;
  let lastReadyIds = new Set();
  let firstLoad = true;

  function renderNotifications(data) {
    const badge = document.getElementById("sgtBellBadge");
    const list = document.getElementById("sgtNotifList");
    const unread = data.unread_count || 0;
    const generating = data.generating_count || 0;

    if (badge) {
      if (unread > 0) {
        badge.textContent = unread > 9 ? "9+" : String(unread);
        badge.classList.remove("d-none");
        badge.classList.toggle("pulse", generating > 0);
      } else {
        badge.classList.add("d-none");
        badge.classList.remove("pulse");
      }
    }
    const mobileDot = document.getElementById("sgtMobileBellDot");
    if (mobileDot) {
      mobileDot.classList.toggle("d-none", unread === 0);
    }

    if (!list) return;
    const items = data.notifications || [];
    if (items.length === 0) {
      list.innerHTML = `
        <div class="text-center py-4 px-3 text-muted">
          <i class="bi bi-bell-slash fs-3 d-block mb-1 opacity-50"></i>
          <div class="small fw-semibold">No reports generated yet</div>
          <div class="small">Exports will appear here for download.</div>
        </div>`;
      return;
    }

    list.innerHTML = items.map((n) => {
      let iconClass = "bg-soft-primary bi-file-earmark-pdf-fill";
      if (n.report_format === "excel") iconClass = "bg-soft-success bi-file-earmark-excel-fill";
      if (n.report_format === "csv") iconClass = "bg-soft-cyan bi-filetype-csv";

      let statusHtml = "";
      let actionHtml = "";
      if (n.status === "pending" || n.status === "processing") {
        statusHtml = `<span class="sgt-badge sgt-badge-processing"><span class="spinner-border spinner-border-sm me-1" style="width:10px;height:10px;"></span>Generating...</span>`;
      } else if (n.status === "ready") {
        statusHtml = `<span class="sgt-badge sgt-badge-ready">Ready • ${n.human_size}</span>`;
        actionHtml = `<a href="${n.download_url}" class="btn btn-sm btn-sgt-primary py-1 px-2 mt-2 d-inline-flex align-items-center gap-1" style="font-size:11.5px;">
                        <i class="bi bi-download"></i> Download
                      </a>`;
      } else {
        statusHtml = `<span class="sgt-badge sgt-badge-failed">Failed</span>`;
      }

      // Notify user when a background report newly finishes
      if (!firstLoad && n.status === "ready" && !n.is_read && !lastReadyIds.has(n.id)) {
        window.SGT.toast(`Report ready: ${n.title} — click the bell icon to download!`, "success", 5000);
      }
      if (n.status === "ready") lastReadyIds.add(n.id);

      const esc = window.SGT.escapeHtml;
      return `
        <div class="sgt-notif-item ${n.is_read ? "" : "unread"}">
          <div class="sgt-notif-icon ${iconClass.split(" ")[0]}">
            <i class="bi ${iconClass.split(" ")[1]}"></i>
          </div>
          <div class="flex-grow-1 min-w-0">
            <div class="d-flex justify-content-between align-items-start gap-2">
              <div class="fw-semibold text-truncate" style="font-size:13px;">${esc(n.title)}</div>
              <small class="text-muted text-nowrap" style="font-size:11px;">${esc(n.created_at)}</small>
            </div>
            <div class="text-muted text-truncate" style="font-size:11.5px;">${esc(n.filters_summary || "")}</div>
            <div class="mt-1 d-flex align-items-center gap-2 flex-wrap">
              ${statusHtml}
              ${n.row_count ? `<small class="text-muted">${Number(n.row_count)} rows</small>` : ""}
            </div>
            ${actionHtml}
          </div>
        </div>`;
    }).join("");

    firstLoad = false;
  }

  window.SGT.fetchNotifications = function () {
    const bell = document.getElementById("sgtBellBtn");
    if (!bell) return;
    fetch("/api/notifications/", { headers: { "X-Requested-With": "XMLHttpRequest" } })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!data || !data.ok) return;
        renderNotifications(data);
        const nextDelay = data.generating_count > 0 ? 2000 : 18000;
        clearTimeout(pollTimer);
        pollTimer = setTimeout(window.SGT.fetchNotifications, nextDelay);
      })
      .catch(() => {
        clearTimeout(pollTimer);
        pollTimer = setTimeout(window.SGT.fetchNotifications, 25000);
      });
  };

  window.SGT.markAllRead = function () {
    fetch("/api/notifications/read/", {
      method: "POST",
      headers: {
        "X-CSRFToken": window.SGT.csrfToken(),
        "Content-Type": "application/json",
      },
      body: JSON.stringify({}),
    }).then(() => window.SGT.fetchNotifications());
  };

  // Trigger background report generation
  window.SGT.generateReport = function (format, extraParams = {}) {
    const payload = Object.assign({ format }, extraParams);
    fetch("/api/reports/generate/", {
      method: "POST",
      headers: {
        "X-CSRFToken": window.SGT.csrfToken(),
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
      },
      body: JSON.stringify(payload),
    })
      .then((r) => r.json())
      .then((data) => {
        if (data.ok) {
          window.SGT.toast(data.message, "info", 4200);
          const badge = document.getElementById("sgtBellBadge");
          if (badge) badge.classList.add("pulse");
          clearTimeout(pollTimer);
          pollTimer = setTimeout(window.SGT.fetchNotifications, 900);
        } else {
          window.SGT.toast(data.error || "Could not queue report.", "error");
        }
      })
      .catch(() => window.SGT.toast("Network error queuing report.", "error"));
  };

  // Inline Status Update handler
  window.SGT.updateEntryStatus = function (selectEl, entryId, onSuccess) {
    const newStatus = selectEl.value;
    const prevClass = selectEl.getAttribute("data-prev-status") || "pending";
    selectEl.disabled = true;

    fetch("/api/entries/status/", {
      method: "POST",
      headers: {
        "X-CSRFToken": window.SGT.csrfToken(),
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
      },
      body: JSON.stringify({ id: entryId, status: newStatus }),
    })
      .then((r) => r.json())
      .then((data) => {
        selectEl.disabled = false;
        if (data.ok) {
          selectEl.classList.remove("sgt-status-pending", "sgt-status-done", "sgt-status-cancel");
          selectEl.classList.add(`sgt-status-${data.new_status}`);
          selectEl.setAttribute("data-prev-status", data.new_status);
          window.SGT.toast(data.message, "success");
          if (typeof onSuccess === "function") onSuccess(data);
        } else {
          selectEl.value = prevClass;
          window.SGT.toast(data.error || "Failed to update status.", "error");
        }
      })
      .catch(() => {
        selectEl.disabled = false;
        selectEl.value = prevClass;
        window.SGT.toast("Network error updating status.", "error");
      });
  };

  document.addEventListener("DOMContentLoaded", function () {
    // Sync theme icon with saved preference
    const savedTheme = document.documentElement.getAttribute("data-theme") || "light";
    const icon = document.getElementById("sgtThemeIcon");
    if (icon) {
      icon.className = savedTheme === "dark" ? "bi bi-sun text-warning" : "bi bi-moon";
    }
    // Initialize tooltips if Bootstrap is present
    if (window.bootstrap && window.bootstrap.Tooltip) {
      document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach((el) => {
        new window.bootstrap.Tooltip(el);
      });
    }
    // Start polling notifications
    window.SGT.fetchNotifications();
  });
})();
