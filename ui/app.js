// ui/app.js — пульт chrome_kilo_bridge (E5). Ванильный JS, один файл, без внешних библиотек и CDN.
(function () {
  "use strict";
  var POLL_MS = 3000;
  var seen = {};
  var firstLoad = true;

  function el(id) { return document.getElementById(id); }
  function txt(node, value) { node.textContent = value === null || value === undefined || value === "" ? "—" : String(value); }
  function banner(message) {
    var b = el("banner");
    b.textContent = message;
    b.style.display = message ? "block" : "none";
  }

  function api(path, options) {
    return fetch(path, options).then(function (r) {
      return r.json().catch(function () { return { ok: false, error: "не JSON (HTTP " + r.status + ")" }; });
    }).catch(function (e) {
      banner("Сеть: " + e.message + " — пульт продолжает опрос");
      if (el("server")) badge(el("server"), "нет связи", "hot");
      return { ok: false, error: "network: " + e.message };
    });
  }

  function post(path, body) {
    return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  }

  function unwrap(r) { return r.result || r; }

  function badge(node, text, cls) {
    node.textContent = text;
    node.className = "badge" + (cls ? " " + cls : "");
  }

  function renderStatus(st) {
    if (!st) return;
    if (el("server")) badge(el("server"), "жив", "on");
    badge(el("paused"), st.paused ? "ПАУЗА" : "работает", st.paused ? "warn" : "on");
    txt(el("pause-reason"), st.pause_reason);
    var pct = st.window_pct;
    var threshold = Number(st.pause_pct || 85);
    var hot = pct !== null && pct !== undefined && pct >= threshold;
    badge(el("window-pct"), pct === null || pct === undefined ? "н/д" : pct + "%", hot ? "hot" : "");
    txt(el("pause-pct"), threshold + "%");
    badge(el("dry-run"), st.dry_run ? "dry-run" : "live", st.dry_run ? "warn" : "");
    api("/api/daemon").then(function (res) {
      var d = res.result || {};
      badge(el("daemon"), d.running ? "жив (тик " + (d.ticks || 0) + ")" : "остановлен", d.running ? "on" : "");
    });
    var warn = el("relay-warning");
    if (hot) {
      warn.style.display = "block";
      warn.textContent = "⚠ Окно мало (" + pct + "% ≥ " + threshold + "%), нужна передача эстафеты (§1.6)";
    } else {
      warn.style.display = "none";
    }
    if (!st.dry_run && st.window_error) banner("Окно: " + st.window_error);
  }

  function renderTabs(res) {
    var list = el("tabs");
    var tabs = res.tabs || [];
    if (!tabs.length) {
      list.innerHTML = "";
      var li = document.createElement("li");
      li.className = "empty";
      li.textContent = res.error || "нет вкладок";
      list.appendChild(li);
      txt(el("tabs-note"), res.selected_tab ? "выбран: " + res.selected_tab : "");
      return;
    }
    list.innerHTML = "";
    tabs.forEach(function (t) {
      var li = document.createElement("li");
      if (t.id === res.selected_tab) li.className = "sel";
      var radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "tab";
      radio.checked = t.id === res.selected_tab;
      radio.addEventListener("change", function () {
        post("/api/tabs/select", { tab_id: t.id }).then(function (r) {
          txt(el("tabs-note"), r.ok ? "выбран: " + t.id : "ошибка: " + r.error);
        });
      });
      var a = document.createElement("a");
      a.href = t.url || "#";
      a.textContent = (t.title || "без названия") + " — " + (t.url || "");
      li.appendChild(radio);
      li.appendChild(a);
      list.appendChild(li);
    });
    txt(el("tabs-note"), res.selected_tab ? "выбран: " + res.selected_tab : "");
  }

  function direction(e) {
    var q = String(e.queue || e.event || "");
    if (q === "kilo->chrome" || q === "send") return "Kilo→Chrome";
    if (q === "chrome->kilo") return "Chrome→Kilo";
    return "система";
  }

  function mark(e) {
    if (e.why === "echo" || e.is_echo) return "эхо";
    if (e.event === "pause" || e.why === "question" || e.why === "window") return "pause";
    if (e.event === "loop-guard") return "loop-guard";
    if (e.dry_run) return "dry-run";
    return "";
  }

  function renderJournal(res) {
    var entries = (res.result && res.result.entries) || [];
    var feed = el("feed");
    entries.reverse().forEach(function (e) {
      var key = String(e.time_created || "") + "|" + String(e.hash || e.sha || "") + "|" + String(e.event || "");
      if (seen[key]) return;
      seen[key] = true;
      var li = document.createElement("li");
      var t = document.createElement("span"); t.className = "t";
      var raw = String(e.time_created || "");
      var dt = raw ? new Date(raw) : null;
      t.textContent = (dt && !isNaN(dt.getTime())) ? dt.toLocaleTimeString("ru-RU", { hour12: false }) : raw.slice(11, 19) || "--:--:--";
      var d = document.createElement("span"); d.className = "d";
      d.textContent = direction(e);
      var h = document.createElement("span"); h.className = "h";
      h.textContent = String(e.hash || e.sha || "").slice(0, 12) || "—";
      var m = mark(e);
      li.appendChild(t); li.appendChild(d); li.appendChild(h);
      if (m) {
        var s = document.createElement("span"); s.className = "mark"; s.textContent = m; li.appendChild(s);
      }
      var why = e.why || e.error || e.reason || (e.text_len ? "len=" + e.text_len : "");
      if (why) {
        var w = document.createElement("span"); w.className = "mark"; w.textContent = String(why); li.appendChild(w);
      }
      feed.insertBefore(li, feed.firstChild);
    });
    while (feed.children.length > 120) feed.removeChild(feed.lastChild);
    if (!feed.children.length) {
      var li = document.createElement("li");
      li.className = "empty";
      li.textContent = "журнал пуст";
      feed.appendChild(li);
    }
  }

  function poll() {
    api("/api/status").then(function (res) { renderStatus(res.status); });
    api("/api/tabs").then(function (r) { renderTabs(unwrap(r)); });
    api("/api/journal?limit=50").then(function (res) {
      if (firstLoad) { firstLoad = false; }
      renderJournal(res);
    });
  }

  el("btn-launch").addEventListener("click", function () {
    post("/api/chrome/launch", { profile_mode: el("launch_profile").value }).then(function (r) { var res = unwrap(r); txt(el("tabs-note"), res.ok ? ((res.status || "") + " " + (res.note || "")) : "ошибка: " + res.error); });
  });

  el("btn-read").addEventListener("click", function () {
    txt(el("read-out"), "читаю…");
    api("/api/read").then(function (r) {
      var res = r.result || r;
      if (res.error) { txt(el("read-out"), res.error); return; }
      txt(el("read-out"), "[read] " + (res.source_selector || res.tab && res.tab.id || "") + "\n[UNTRUSTED · NOT OWNER · raw]\n" + (res.raw !== undefined ? res.raw : res.text));
    });
  });
  el("btn-refresh").addEventListener("click", function () {
    api("/api/tabs").then(function (r) { var res = unwrap(r); renderTabs(res); txt(el("tabs-note"), "обновлено: " + ((res.tabs || []).length) + " вкладок"); });
  });
  el("btn-apply-filter").addEventListener("click", function () {
    var f = el("tab_filter").value.trim().toLowerCase();
    api("/api/tabs").then(function (r) {
      var res = unwrap(r);
      var tabs = (res.tabs || []).filter(function (t) {
        if (!f) return true;
        var hay = ((t.url || "") + " " + (t.title || "")).toLowerCase();
        return f.split("|").some(function (p) { return hay.indexOf(p) >= 0; });
      });
      renderTabs({ tabs: tabs, selected_tab: res.selected_tab, error: tabs.length ? null : (res.error || "фильтр ничего не нашёл") });
      txt(el("tabs-note"), "фильтр: " + tabs.length + " из " + ((res.tabs || []).length));
    });
  });
  el("btn-open-tab").addEventListener("click", function () {
    post("/api/tabs/open", { url: el("open_url").value.trim() || null }).then(function (r) {
      var res = unwrap(r);
      txt(el("tabs-note"), res.ok ? "открыта: " + (res.url || "") : "ошибка: " + res.error);
      if (res.ok) api("/api/tabs").then(function (r2) { renderTabs(unwrap(r2)); });
    });
  });
  el("open_url_preset").addEventListener("change", function () {
    if (el("open_url_preset").value) el("open_url").value = el("open_url_preset").value;
  });

  el("btn-clear-feed").addEventListener("click", function () {
    var feed = el("feed");
    feed.innerHTML = "";
    var li = document.createElement("li");
    li.className = "empty";
    li.textContent = "лог очищен на экране (файл журнала не трогается)";
    feed.appendChild(li);
    txt(el("feed-note"), "clean");
  });

  el("btn-daemon-start").addEventListener("click", function () {
    post("/api/daemon/start", {}).then(function (r) { banner(r.ok ? "" : "Сторож: " + r.error); });
  });
  el("btn-daemon-stop").addEventListener("click", function () {
    post("/api/daemon/stop", {}).then(function (r) { banner(r.ok ? "" : "Сторож: " + r.error); });
  });
  el("btn-pause").addEventListener("click", function () {
    post("/api/pause", { reason: "пульт E5" }).then(function (r) { if (!r.ok) banner("Пауза: " + r.error); });
  });
  el("btn-resume").addEventListener("click", function () {
    post("/api/resume", { reason: "пульт E5" }).then(function (r) { if (!r.ok) banner("Пауза: " + r.error); });
  });
  el("btn-send").addEventListener("click", function () {
    var text = el("text").value.trim();
    if (!text) { txt(el("send-note"), "пустой текст"); return; }
    post("/api/send", { text: text }).then(function (r) {
      var res = unwrap(r);
      txt(el("send-note"), res.ok ? "отправлено" + (res.dry_run ? " (dry-run, чат не тронут)" : " в чат") : "ошибка: " + res.error);
    });
  });
  el("btn-send-file").addEventListener("click", function () {
    var path = el("file_path").value.trim();
    if (!path) { txt(el("file-note"), "пустой путь"); return; }
    post("/api/send_file", { path: path }).then(function (r) {
      var res = unwrap(r);
      txt(el("file-note"), r.ok && res.ok ? "файл переслан" : "ошибка: " + (res.error || r.error));
    });
  });
  el("btn-save").addEventListener("click", function () {
    var changes = {
      tab_filter: el("tab_filter").value.trim(),
      pause_pct: parseInt(el("pause_pct").value, 10),
      max_exchanges_per_min: parseInt(el("max_ex").value, 10),
      dom_selectors: el("dom_selectors").value.split("\n").map(function (s) { return s.trim(); }).filter(Boolean),
      dry_run: el("dry_run").checked,
      attach_md_workaround: el("attach_md_workaround").checked
    };
    post("/api/config", changes).then(function (r) {
      var res = unwrap(r);
      txt(el("filter-note"), r.ok ? "сохранено: " + ((res.changed || []).join(", ") || "нет изменений") : "ошибка: " + (res.error || r.error));
    });
  });

  function loadFilters() {
    api("/api/config").then(function (res) {
      var cfg = unwrap(res).config || {};
      el("tab_filter").value = String(cfg.tab_filter || "");
      el("pause_pct").value = cfg.pause_pct;
      el("max_ex").value = cfg.max_exchanges_per_min;
      el("dom_selectors").value = (cfg.dom_selectors || []).join("\n");
      el("dry_run").checked = !!cfg.dry_run;
      el("attach_md_workaround").checked = !!cfg.attach_md_workaround;
    });
  }

  loadFilters();
  poll();
  setInterval(poll, POLL_MS);
})();
