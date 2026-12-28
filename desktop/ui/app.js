(function () {
  "use strict";

  var csrfMeta = document.querySelector('meta[name="piscalemc-csrf"]');
  var CSRF_TOKEN = csrfMeta ? csrfMeta.getAttribute("content") || "" : "";

  var SETTINGS_GROUPS = [
    {
      title: "Gameplay",
      fields: [
        { key: "difficulty", label: "Difficulty", type: "select", options: ["peaceful", "easy", "normal", "hard"] },
        { key: "gamemode", label: "Default Gamemode", type: "select", options: ["survival", "creative", "adventure", "spectator"] },
        { key: "pvp", label: "PvP Combat", type: "bool" },
        { key: "hardcore", label: "Hardcore Mode", type: "bool" },
        { key: "spawn-animals", label: "Spawn Animals", type: "bool" },
        { key: "spawn-monsters", label: "Spawn Monsters", type: "bool" },
        { key: "allow-flight", label: "Allow Flight", type: "bool" },
        { key: "enable-command-block", label: "Command Blocks", type: "bool" }
      ]
    },
    {
      title: "World & Scale",
      fields: [
        { key: "motd", label: "Server MOTD", type: "text" },
        { key: "level-name", label: "World Directory", type: "mono" },
        { key: "max-players", label: "Max Players", type: "number", min: 1, max: 500 },
        { key: "view-distance", label: "View Distance (chunks)", type: "number", min: 2, max: 32 },
        { key: "simulation-distance", label: "Simulation Distance (chunks)", type: "number", min: 2, max: 32 },
        { key: "server-port", label: "Java TCP Port", type: "number", min: 1, max: 65535 }
      ]
    },
    {
      title: "Access & Security",
      fields: [
        { key: "online-mode", label: "Online Mode (Mojang Auth)", type: "bool" },
        { key: "white-list", label: "Whitelist Only", type: "bool" }
      ]
    }
  ];

  var VIEW_TITLES = {
    overview: "Overview",
    console: "Console",
    settings: "Settings",
    players: "Players",
    hardware: "Hardware",
    backups: "Backups",
    tunnel: "Tunnel",
    guides: "Guides"
  };

  var state = {
    activeView: "overview",
    consoleSeq: 0,
    settingsLoaded: {},
    settingsDraft: {},
    pollTimer: null
  };

  function el(id) {
    return document.getElementById(id);
  }

  function make(tag, className, text) {
    var node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function showNotice(text, kind) {
    var box = el("global-notice");
    if (!text) {
      box.className = "notice hidden";
      box.textContent = "";
      return;
    }
    box.className = "notice" + (kind ? " notice-" + kind : "");
    box.textContent = text;
  }

  function apiGet(path) {
    return fetch(path, { credentials: "same-origin" }).then(function (res) {
      return res.json().then(function (body) {
        if (!res.ok) {
          throw new Error(body.error || ("HTTP " + res.status));
        }
        return body;
      });
    });
  }

  function apiPost(path, payload) {
    return fetch(path, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-PiScale-CSRF": CSRF_TOKEN
      },
      body: JSON.stringify(payload || {})
    }).then(function (res) {
      return res.json().then(function (body) {
        if (!res.ok) {
          throw new Error(body.error || ("HTTP " + res.status));
        }
        return body;
      });
    });
  }

  function formatBytes(n) {
    var bytes = Number(n || 0);
    if (bytes < 1024) { return bytes + " B"; }
    if (bytes < 1048576) { return (bytes / 1024).toFixed(1) + " KB"; }
    if (bytes < 1073741824) { return (bytes / 1048576).toFixed(2) + " MB"; }
    return (bytes / 1073741824).toFixed(2) + " GB";
  }

  function formatTime(epochSec) {
    if (!epochSec) { return "—"; }
    var d = new Date(Number(epochSec) * 1000);
    var pad = function (v) { return String(v).padStart(2, "0"); };
    return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()) + " " + pad(d.getHours()) + ":" + pad(d.getMinutes());
  }

  function updateProcessChrome(proc) {
    var badge = el("status-badge");
    var dot = el("status-dot");
    var text = el("status-text");
    var running = Boolean(proc && proc.running);
    var mode = proc ? proc.mode : "idle";

    if (running && mode === "server") {
      badge.className = "badge badge-ok";
      dot.className = "dot dot-ok";
      text.textContent = "Running";
    } else if (running && mode === "sleep-proxy") {
      badge.className = "badge badge-warn";
      dot.className = "dot dot-warn";
      text.textContent = "Sleeping";
    } else {
      badge.className = "badge badge-subtle";
      dot.className = "dot dot-subtle";
      text.textContent = "Stopped";
    }

    el("btn-start").disabled = running;
    el("btn-sleep-proxy").disabled = running;
    el("btn-stop").disabled = !running;
    el("console-status").textContent = running ? (mode + " (pid " + proc.pid + ")") : "Idle";
  }

  function renderOverview(data) {
    var proc = data.process || {};
    var t = data.telemetry;
    var hw = data.hardware || {};
    var proto = data.protocol || {};
    var props = data.properties || {};

    updateProcessChrome(proc);
    el("ov-state").textContent = proc.running ? (proc.mode === "sleep-proxy" ? "Sleeping" : "Running") : "Not running";
    var liveTelemetry = proc.running && proc.mode !== "sleep-proxy" ? t : null;
    el("ov-tps").textContent = (liveTelemetry && liveTelemetry.tps !== undefined && liveTelemetry.tps !== null) ? String(liveTelemetry.tps) : "—";

    if (liveTelemetry && liveTelemetry.memory_used_mb !== undefined && liveTelemetry.memory_max_mb) {
      el("ov-ram").textContent = Math.round(liveTelemetry.memory_used_mb) + " / " + Math.round(liveTelemetry.memory_max_mb) + " MB";
    } else {
      el("ov-ram").textContent = "—";
    }

    if (liveTelemetry && liveTelemetry.players_online !== undefined && liveTelemetry.players_online !== null) {
      el("ov-players").textContent = String(liveTelemetry.players_online);
    } else {
      el("ov-players").textContent = "—";
    }

    el("ov-dir").textContent = data.server_dir || "—";
    el("ov-engine").textContent = (proto.engine || "—") + " / " + (proto.profile || "—") + " (" + (proto.heap_gb || "—") + "G)";
    el("ov-java").textContent = hw.java_banner || "Not found";
    el("ov-host").textContent = (hw.os || "—") + " (" + (hw.arch || "—") + ", " + (hw.ram_mb || "—") + " MB RAM)";
    el("ov-tunnel").textContent = data.tunnel && data.tunnel.installed ? "Installed" : "Missing";
    el("ov-telemetry-note").textContent = liveTelemetry ? "Active telemetry.json" : (t ? "Last run (stopped)" : "No telemetry yet");

    el("ov-port").textContent = props["server-port"] || "25565";
    el("ov-distances").textContent = (props["view-distance"] || "—") + " / " + (props["simulation-distance"] || "—");
    el("ov-flags").textContent = (props.difficulty || "—") + " / PvP: " + (props.pvp || "—") + " / Whitelist: " + (props["white-list"] || "—");
    el("ov-motd").textContent = props.motd || "—";

    var warnBox = el("ov-warnings");
    clearNode(warnBox);
    if (!hw.java_21_ok) {
      warnBox.appendChild(make("div", "notice notice-warn", "Java 21 not found in PATH. Install OpenJDK 21 before starting the server."));
    }
    if (!data.jar_exists) {
      warnBox.appendChild(make("div", "notice notice-warn", "server.jar not found in server directory."));
    }
    if (!data.eula_accepted) {
      warnBox.appendChild(make("div", "notice notice-warn", "eula.txt is not set to eula=true."));
    }

    renderHardware(hw, proto);
  }

  function loadOverview() {
    return apiGet("/api/overview").then(renderOverview).catch(function (err) {
      showNotice("Failed to load overview: " + err.message, "error");
    });
  }

  function pollConsole() {
    return apiGet("/api/console?since=" + state.consoleSeq).then(function (data) {
      updateProcessChrome(data.process);
      var log = el("console-log");
      var lines = data.lines || [];
      if (lines.length === 0) {
        return;
      }
      var empty = log.querySelector(".log-empty");
      if (empty) {
        clearNode(log);
      }
      lines.forEach(function (entry) {
        var row = make("div", "log-line log-" + (entry.stream || "stdout"));
        row.appendChild(make("span", "log-ts", entry.ts || ""));
        row.appendChild(make("span", "log-text", entry.line || ""));
        log.appendChild(row);
      });
      state.consoleSeq = data.last_seq || state.consoleSeq;
      if (el("console-autoscroll").checked) {
        log.scrollTop = log.scrollHeight;
      }
    }).catch(function () {});
  }

  function computeDirtyKeys() {
    var dirty = {};
    Object.keys(state.settingsDraft).forEach(function (k) {
      if (String(state.settingsDraft[k]) !== String(state.settingsLoaded[k] || "")) {
        dirty[k] = state.settingsDraft[k];
      }
    });
    return dirty;
  }

  function updateSaveBar() {
    var count = Object.keys(computeDirtyKeys()).length;
    var bar = el("settings-save-bar");
    if (count > 0) {
      bar.classList.remove("hidden");
      el("settings-dirty-text").textContent = count + (count === 1 ? " unsaved change" : " unsaved changes");
    } else {
      bar.classList.add("hidden");
    }
  }

  function renderSettings() {
    var container = el("settings-container");
    clearNode(container);
    SETTINGS_GROUPS.forEach(function (group) {
      var panel = make("div", "panel");
      var header = make("div", "panel-header");
      header.appendChild(make("span", "section-title", group.title));
      panel.appendChild(header);

      var list = make("div", "kv-list");
      group.fields.forEach(function (field) {
        var row = make("div", "kv-row");
        row.appendChild(make("span", "kv-key", field.label));
        var cur = state.settingsDraft[field.key];
        if (cur === undefined) { cur = ""; }

        if (field.type === "bool") {
          var label = make("label", "switch");
          var input = document.createElement("input");
          input.type = "checkbox";
          input.checked = String(cur).toLowerCase() === "true";
          input.addEventListener("change", function () {
            state.settingsDraft[field.key] = input.checked ? "true" : "false";
            updateSaveBar();
          });
          var track = make("span", "switch-track");
          label.appendChild(input);
          label.appendChild(track);
          row.appendChild(label);
        } else if (field.type === "select") {
          var sel = make("select", "select");
          field.options.forEach(function (opt) {
            var o = make("option", null, opt);
            o.value = opt;
            if (String(cur).toLowerCase() === opt) { o.selected = true; }
            sel.appendChild(o);
          });
          sel.addEventListener("change", function () {
            state.settingsDraft[field.key] = sel.value;
            updateSaveBar();
          });
          row.appendChild(sel);
        } else {
          var inp = make("input", "input" + (field.type === "number" || field.type === "mono" ? " mono" : ""));
          inp.type = field.type === "number" ? "number" : "text";
          if (field.min !== undefined) { inp.min = String(field.min); }
          if (field.max !== undefined) { inp.max = String(field.max); }
          inp.value = String(cur);
          inp.addEventListener("input", function () {
            state.settingsDraft[field.key] = inp.value;
            updateSaveBar();
          });
          row.appendChild(inp);
        }
        list.appendChild(row);
      });
      panel.appendChild(list);
      container.appendChild(panel);
    });
    updateSaveBar();
  }

  function loadSettings() {
    return apiGet("/api/settings").then(function (data) {
      state.settingsLoaded = Object.assign({}, data.properties || {});
      state.settingsDraft = Object.assign({}, data.properties || {});
      renderSettings();
    }).catch(function (err) {
      showNotice("Failed to load settings: " + err.message, "error");
    });
  }

  function renderPlayers(data) {
    var opsList = el("ops-list");
    clearNode(opsList);
    var ops = data.ops || [];
    if (ops.length === 0) {
      opsList.appendChild(make("div", "list-empty", "No operators configured in ops.json."));
    } else {
      ops.forEach(function (entry) {
        var row = make("div", "list-row");
        var left = make("div", "row-actions");
        left.appendChild(make("span", "mono", entry.name || "—"));
        var role = Number(entry.level || 0) >= 4 ? "Owner L4" : "Admin L" + entry.level;
        left.appendChild(make("span", "badge badge-subtle", role));
        row.appendChild(left);
        var rm = make("button", "btn btn-compact btn-danger", "Remove");
        rm.type = "button";
        rm.addEventListener("click", function () {
          apiPost("/api/players/deop", { name: entry.name }).then(renderPlayers).catch(function (e) {
            showNotice(e.message, "error");
          });
        });
        row.appendChild(rm);
        opsList.appendChild(row);
      });
    }

    var wlList = el("wl-list");
    clearNode(wlList);
    var wl = data.whitelist || [];
    if (wl.length === 0) {
      wlList.appendChild(make("div", "list-empty", "Whitelist is empty."));
    } else {
      wl.forEach(function (entry) {
        var row = make("div", "list-row");
        row.appendChild(make("span", "mono", entry.name || "—"));
        var rm = make("button", "btn btn-compact btn-danger", "Remove");
        rm.type = "button";
        rm.addEventListener("click", function () {
          apiPost("/api/players/whitelist-remove", { name: entry.name }).then(renderPlayers).catch(function (e) {
            showNotice(e.message, "error");
          });
        });
        row.appendChild(rm);
        wlList.appendChild(row);
      });
    }
  }

  function loadPlayers() {
    return apiGet("/api/players").then(renderPlayers).catch(function (err) {
      showNotice("Failed to load players: " + err.message, "error");
    });
  }

  function renderRamBar(totalMb, heapGb) {
    var svg = el("hw-ram-svg");
    clearNode(svg);
    var ns = "http://www.w3.org/2000/svg";
    var total = Number(totalMb || 0);
    var heapMb = Number(heapGb || 0) * 1024;
    if (total <= 0 || heapMb <= 0) {
      el("hw-ram-caption").textContent = "—";
      el("hw-heap-legend").textContent = "JVM Heap: —";
      el("hw-os-legend").textContent = "OS & Off-Heap: —";
      return;
    }
    var clampedHeap = Math.min(heapMb, total);
    var heapWidth = Math.round((clampedHeap / total) * 600);
    var rBg = document.createElementNS(ns, "rect");
    rBg.setAttribute("x", "0");
    rBg.setAttribute("y", "0");
    rBg.setAttribute("width", "600");
    rBg.setAttribute("height", "20");
    rBg.setAttribute("fill", "#2F353F");
    svg.appendChild(rBg);

    var rHeap = document.createElementNS(ns, "rect");
    rHeap.setAttribute("x", "0");
    rHeap.setAttribute("y", "0");
    rHeap.setAttribute("width", String(heapWidth));
    rHeap.setAttribute("height", "20");
    rHeap.setAttribute("fill", "#22C55E");
    svg.appendChild(rHeap);

    var osGb = ((total - clampedHeap) / 1024).toFixed(1);
    el("hw-ram-caption").textContent = (total / 1024).toFixed(1) + " GB total";
    el("hw-heap-legend").textContent = "JVM Heap: " + heapGb + " GB";
    el("hw-os-legend").textContent = "OS & Off-Heap: " + osGb + " GB";
  }

  function renderHardware(hw, proto) {
    if (!proto || !proto.name) {
      return;
    }
    el("hw-protocol-badge").textContent = proto.name;
    el("hw-engine-line").textContent = (proto.engine || "—") + " / " + (proto.profile || "—") + " / " + (proto.gc || "—");
    renderRamBar(proto.ram_mb || (hw && hw.ram_mb), proto.heap_gb);

    el("hw-cores").textContent = (proto.physical_cores || "—") + " physical / " + (proto.cores || "—") + " logical";
    el("hw-score").textContent = proto.cpu_score !== null && proto.cpu_score !== undefined ? String(proto.cpu_score) : "Not probed";
    el("hw-fsync").textContent = proto.io_fsync_ms !== null && proto.io_fsync_ms !== undefined ? (proto.io_fsync_ms + " ms") : "Not probed";
    el("hw-distances").textContent = "view=" + proto.view_distance + " sim=" + proto.simulation_distance + " max=" + proto.max_players;
    el("hw-redstone").textContent = proto.redstone_hint || "—";

    var reasons = el("hw-reasons");
    clearNode(reasons);
    (proto.reasons || []).forEach(function (line) {
      reasons.appendChild(make("div", null, "- " + line));
    });
  }

  function renderBackups(data) {
    var archBox = el("backup-archives");
    clearNode(archBox);
    var archives = data.archives || [];
    if (archives.length === 0) {
      archBox.appendChild(make("div", "list-empty", "No backup archives yet."));
    } else {
      archives.forEach(function (item) {
        var row = make("div", "list-row");
        row.appendChild(make("span", "mono", item.name));
        var meta = make("span", "mono muted", formatBytes(item.size_bytes) + "  " + formatTime(item.modified_ts));
        row.appendChild(meta);
        archBox.appendChild(row);
      });
    }

    var manBox = el("backup-manifests");
    clearNode(manBox);
    var manifests = data.manifests || [];
    if (manifests.length === 0) {
      manBox.appendChild(make("div", "list-empty", "No delta manifests found."));
    } else {
      manifests.forEach(function (item) {
        var row = make("div", "list-row");
        row.appendChild(make("span", "mono", item.name));
        var meta = make("span", "mono muted", formatBytes(item.size_bytes) + "  " + formatTime(item.modified_ts));
        row.appendChild(meta);
        manBox.appendChild(row);
      });
    }
  }

  function loadBackups() {
    return apiGet("/api/backups").then(renderBackups).catch(function (err) {
      showNotice("Failed to load backups: " + err.message, "error");
    });
  }

  function loadTunnel() {
    return apiGet("/api/tunnel").then(function (data) {
      var badge = el("tunnel-status-badge");
      if (data.installed) {
        badge.className = "badge badge-ok";
        badge.textContent = "Installed";
      } else {
        badge.className = "badge badge-warn";
        badge.textContent = "Missing";
      }
      el("tunnel-os").textContent = (data.os || "—") + " (" + (data.install_method || "—") + ")";
      el("tunnel-bin").textContent = data.playit_bin || "Not found";
      el("tunnel-cmd").textContent = data.install_cmd || "—";
      el("tunnel-hint").textContent = data.alt_hint || "";

      var tbl = el("tunnel-table");
      clearNode(tbl);
      (data.tunnels || []).forEach(function (t) {
        var row = make("div", "list-row");
        row.appendChild(make("span", null, t.name + " (" + t.protocol + " " + t.port + ")"));
        row.appendChild(make("span", "mono muted", t.target));
        tbl.appendChild(row);
      });
    }).catch(function (err) {
      showNotice("Failed to load tunnel info: " + err.message, "error");
    });
  }

  function loadGuides() {
    return apiGet("/api/guides").then(function (data) {
      var list = el("guides-list");
      clearNode(list);
      (data.guides || []).forEach(function (g) {
        var panel = make("div", "panel");
        var header = make("div", "panel-header");
        header.appendChild(make("span", "section-title", g.title));
        panel.appendChild(header);
        panel.appendChild(make("pre", "guide-body", g.body));
        list.appendChild(panel);
      });
    }).catch(function (err) {
      showNotice("Failed to load guides: " + err.message, "error");
    });
  }

  function switchView(viewName) {
    state.activeView = viewName;
    showNotice("", "");
    el("view-title").textContent = VIEW_TITLES[viewName] || viewName;
    document.querySelectorAll(".nav-item").forEach(function (btn) {
      btn.classList.toggle("active", btn.getAttribute("data-view") === viewName);
    });
    document.querySelectorAll(".view").forEach(function (sec) {
      sec.classList.toggle("hidden", sec.id !== "view-" + viewName);
    });

    if (viewName === "overview" || viewName === "hardware") { loadOverview(); }
    if (viewName === "console") { pollConsole(); }
    if (viewName === "settings") { loadSettings(); }
    if (viewName === "players") { loadPlayers(); }
    if (viewName === "backups") { loadBackups(); }
    if (viewName === "tunnel") { loadTunnel(); }
    if (viewName === "guides") { loadGuides(); }
  }

  // Bind navigation
  document.querySelectorAll(".nav-item").forEach(function (btn) {
    btn.addEventListener("click", function () {
      switchView(btn.getAttribute("data-view"));
    });
  });

  // Topbar actions
  el("btn-start").addEventListener("click", function () {
    apiPost("/api/server/start", {}).then(function (data) {
      updateProcessChrome(data.process);
      showNotice("Server started.", "ok");
      switchView("console");
    }).catch(function (err) {
      showNotice(err.message, "error");
    });
  });

  el("btn-sleep-proxy").addEventListener("click", function () {
    apiPost("/api/server/sleep-proxy", { port: 25565, bedrock_port: 19132 }).then(function (data) {
      updateProcessChrome(data.process);
      showNotice("Sleep proxy started (TCP 25565 / UDP 19132).", "ok");
      switchView("console");
    }).catch(function (err) {
      showNotice(err.message, "error");
    });
  });

  el("btn-stop").addEventListener("click", function () {
    el("btn-stop").disabled = true;
    apiPost("/api/server/stop", {}).then(function (data) {
      updateProcessChrome(data.process);
      showNotice("Process stopped.", "");
    }).catch(function (err) {
      showNotice(err.message, "error");
    });
  });

  el("ov-refresh").addEventListener("click", loadOverview);

  // Console
  el("console-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var inp = el("console-cmd");
    var cmd = inp.value.trim();
    if (!cmd) { return; }
    apiPost("/api/console/cmd", { command: cmd }).then(function () {
      inp.value = "";
      pollConsole();
    }).catch(function (err) {
      showNotice(err.message, "error");
    });
  });

  el("console-clear").addEventListener("click", function () {
    clearNode(el("console-log"));
  });

  // Settings
  el("settings-discard").addEventListener("click", function () {
    state.settingsDraft = Object.assign({}, state.settingsLoaded);
    renderSettings();
  });

  el("settings-save").addEventListener("click", function () {
    var dirty = computeDirtyKeys();
    if (Object.keys(dirty).length === 0) { return; }
    apiPost("/api/settings", { updates: dirty }).then(function (data) {
      state.settingsLoaded = Object.assign({}, data.properties || {});
      state.settingsDraft = Object.assign({}, data.properties || {});
      renderSettings();
      showNotice("Saved server.properties atomically.", "ok");
    }).catch(function (err) {
      showNotice(err.message, "error");
    });
  });

  // Players
  el("op-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var name = el("op-name").value.trim();
    var level = Number(el("op-level").value || 4);
    apiPost("/api/players/op", { name: name, level: level }).then(function (data) {
      el("op-name").value = "";
      renderPlayers(data);
      showNotice("Updated ops.json.", "ok");
    }).catch(function (err) {
      showNotice(err.message, "error");
    });
  });

  el("wl-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var name = el("wl-name").value.trim();
    apiPost("/api/players/whitelist-add", { name: name }).then(function (data) {
      el("wl-name").value = "";
      renderPlayers(data);
      showNotice("Updated whitelist.json.", "ok");
    }).catch(function (err) {
      showNotice(err.message, "error");
    });
  });

  // Hardware
  el("hw-probe-btn").addEventListener("click", function () {
    el("hw-probe-btn").disabled = true;
    showNotice("Running CPU & 4K fsync IO probe...", "");
    apiPost("/api/hardware/probe", {}).then(function (data) {
      renderHardware(data.hardware, data.protocol);
      showNotice("Hardware probe complete.", "ok");
    }).catch(function (err) {
      showNotice(err.message, "error");
    }).finally(function () {
      el("hw-probe-btn").disabled = false;
    });
  });

  el("hw-apply-btn").addEventListener("click", function () {
    apiPost("/api/hardware/apply", {}).then(function (data) {
      showNotice("Applied " + data.applied + " distances/cap to server.properties.", "ok");
    }).catch(function (err) {
      showNotice(err.message, "error");
    });
  });

  // Backups
  el("backup-run-btn").addEventListener("click", function () {
    el("backup-run-btn").disabled = true;
    apiPost("/api/backups/run", {}).then(function (data) {
      renderBackups(data.backups || {});
      showNotice(data.message || "Backup finished.", "ok");
    }).catch(function (err) {
      showNotice(err.message, "error");
    }).finally(function () {
      el("backup-run-btn").disabled = false;
    });
  });

  // Tunnel copy
  el("tunnel-copy").addEventListener("click", function () {
    var cmd = el("tunnel-cmd").textContent || "";
    if (navigator.clipboard && cmd && cmd !== "—") {
      navigator.clipboard.writeText(cmd).then(function () {
        showNotice("Copied install command.", "ok");
      }).catch(function () {});
    }
  });

  // Initial load + gentle poll
  loadOverview();
  state.pollTimer = window.setInterval(function () {
    if (state.activeView === "overview") {
      loadOverview();
    } else if (state.activeView === "console") {
      pollConsole();
    }
  }, 2000);
})();
