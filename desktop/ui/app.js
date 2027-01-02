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
    addons: "Mod Browser",
    remote: "Phone Remote",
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
    pollTimer: null,
    tpsHistory: [],
    remotePin: "",
    remotePinRevealed: false,
    lastDnsPlan: null,
    browser: {
      projectType: "plugin",
      sort: "downloads",
      category: "",
      offset: 0,
      limit: 10,
      totalHits: 0,
      loadedOnce: false,
      installedKeys: {}
    }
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

  function renderTpsSparkline() {
    var svg = el("ov-tps-svg");
    var caption = el("ov-spark-caption");
    if (!svg || !caption) { return; }
    clearNode(svg);
    var ns = "http://www.w3.org/2000/svg";
    var w = 600;
    var h = 72;
    var padY = 6;
    var usableH = h - padY * 2;

    // Reference lines: 20 TPS (top) and 15 TPS (warning threshold)
    [20, 15].forEach(function (refTps) {
      var refY = Math.round(padY + ((20 - refTps) / 20) * usableH);
      var line = document.createElementNS(ns, "line");
      line.setAttribute("x1", "0");
      line.setAttribute("y1", String(refY));
      line.setAttribute("x2", String(w));
      line.setAttribute("y2", String(refY));
      line.setAttribute("stroke", "#23272E");
      line.setAttribute("stroke-width", "1");
      if (refTps === 15) {
        line.setAttribute("stroke-dasharray", "4 4");
      }
      svg.appendChild(line);
    });

    var samples = state.tpsHistory;
    if (samples.length === 0) {
      caption.textContent = "Waiting for live samples";
      return;
    }

    var latest = samples[samples.length - 1];
    var minVal = latest;
    samples.forEach(function (v) {
      if (v < minVal) { minVal = v; }
    });
    var strokeColor = latest < 15 ? "#EF4444" : (latest < 18 ? "#EAB308" : "#22C55E");

    var points = [];
    if (samples.length === 1) {
      var singleY = padY + ((20 - latest) / 20) * usableH;
      points.push("0," + singleY.toFixed(1));
      points.push(w + "," + singleY.toFixed(1));
    } else {
      samples.forEach(function (val, idx) {
        var x = (idx / (samples.length - 1)) * w;
        var y = padY + ((20 - val) / 20) * usableH;
        points.push(x.toFixed(1) + "," + y.toFixed(1));
      });
    }

    var poly = document.createElementNS(ns, "polyline");
    poly.setAttribute("fill", "none");
    poly.setAttribute("stroke", strokeColor);
    poly.setAttribute("stroke-width", "2");
    poly.setAttribute("stroke-linejoin", "round");
    poly.setAttribute("stroke-linecap", "round");
    poly.setAttribute("points", points.join(" "));
    svg.appendChild(poly);

    caption.textContent = "Latest: " + latest.toFixed(1) + " TPS (min " + minVal.toFixed(1) + " / " + samples.length + " samples)";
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
    if (liveTelemetry && liveTelemetry.tps !== undefined && liveTelemetry.tps !== null) {
      var parsedTps = Number(liveTelemetry.tps);
      if (isFinite(parsedTps)) {
        var clamped = Math.max(0, Math.min(20, parsedTps));
        state.tpsHistory.push(clamped);
        if (state.tpsHistory.length > 30) {
          state.tpsHistory.shift();
        }
      }
    } else if (!proc.running) {
      state.tpsHistory = [];
    }
    renderTpsSparkline();
    el("ov-tps").textContent = (liveTelemetry && liveTelemetry.tps !== undefined && liveTelemetry.tps !== null) ? String(liveTelemetry.tps) : "—";

    var memUsed = null;
    var memMax = null;
    if (liveTelemetry) {
      if (liveTelemetry.memory_used_mb !== undefined && liveTelemetry.memory_used_mb !== null) {
        memUsed = Number(liveTelemetry.memory_used_mb);
      } else if (liveTelemetry.jvm_mb && liveTelemetry.jvm_mb.used !== undefined && liveTelemetry.jvm_mb.used !== null) {
        memUsed = Number(liveTelemetry.jvm_mb.used);
      }
      if (liveTelemetry.memory_max_mb !== undefined && liveTelemetry.memory_max_mb !== null) {
        memMax = Number(liveTelemetry.memory_max_mb);
      } else if (liveTelemetry.jvm_mb) {
        var jvmMax = liveTelemetry.jvm_mb.max || liveTelemetry.jvm_mb.total;
        if (jvmMax !== undefined && jvmMax !== null) {
          memMax = Number(jvmMax);
        }
      }
    }
    if (memUsed !== null && memMax !== null && isFinite(memUsed) && isFinite(memMax) && memMax > 0) {
      el("ov-ram").textContent = Math.round(memUsed) + " / " + Math.round(memMax) + " MB";
    } else {
      el("ov-ram").textContent = "—";
    }

    var playersVal = null;
    if (liveTelemetry) {
      if (liveTelemetry.players_online !== undefined && liveTelemetry.players_online !== null) {
        playersVal = liveTelemetry.players_online;
      } else if (liveTelemetry.online_players !== undefined && liveTelemetry.online_players !== null) {
        playersVal = liveTelemetry.online_players;
      }
    }
    if (playersVal !== null) {
      el("ov-players").textContent = String(playersVal);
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
      if (data.reset) {
        clearNode(log);
        state.consoleSeq = 0;
      }
      var lines = data.lines || [];
      if (lines.length === 0) {
        var emptyOnly = log.querySelector(".log-empty");
        if (emptyOnly) {
          var proc = data.process || {};
          if (proc.running && proc.mode === "server") {
            emptyOnly.textContent = "Server is running — waiting for console output...";
          } else if (proc.running && proc.mode === "sleep-proxy") {
            emptyOnly.textContent = "Sleep proxy active — waiting for a player to join...";
          } else {
            emptyOnly.textContent = "Not running";
          }
        }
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

  function renderAutoShutoff(minutes) {
    var sel = el("auto-shutoff-select");
    var badge = el("auto-shutoff-badge");
    if (!sel || !badge) { return; }
    var val = Number(minutes);
    if (!isFinite(val) || val < 0) { val = 60; }
    sel.value = String(val);
    if (val === 0) {
      badge.className = "badge badge-subtle";
      badge.textContent = "Off";
    } else if (val >= 60 && val % 60 === 0) {
      var hrs = val / 60;
      badge.className = "badge badge-ok";
      badge.textContent = hrs + (hrs === 1 ? " hour" : " hours");
    } else {
      badge.className = "badge badge-ok";
      badge.textContent = val + " min";
    }
  }

  function renderMaintenanceLock(info) {
    var badge = el("maintenance-lock-badge");
    var btn = el("maintenance-lock-toggle-btn");
    var input = el("maintenance-lock-reason");
    if (!badge || !btn || !input) { return; }
    var locked = Boolean(info && info.locked);
    state.maintenanceLocked = locked;
    if (info && typeof info.reason === "string" && info.reason.trim()) {
      input.value = info.reason;
    }
    if (locked) {
      badge.className = "badge badge-warn";
      badge.textContent = "Locked";
      btn.textContent = "Unlock Server";
      btn.className = "btn btn-compact btn-secondary";
    } else {
      badge.className = "badge badge-subtle";
      badge.textContent = "Unlocked";
      btn.textContent = "Lock Server";
      btn.className = "btn btn-compact btn-primary";
    }
  }

  function loadSettings() {
    return apiGet("/api/settings").then(function (data) {
      state.settingsLoaded = Object.assign({}, data.properties || {});
      state.settingsDraft = Object.assign({}, data.properties || {});
      if (data.idle_shutoff_minutes !== undefined) {
        renderAutoShutoff(data.idle_shutoff_minutes);
      }
      if (data.maintenance_lock !== undefined) {
        renderMaintenanceLock(data.maintenance_lock);
      }
      renderSettings();
    }).catch(function (err) {
      showNotice("Failed to load settings: " + err.message, "error");
    });
  }

  function renderPlayers(data) {
    if (data.whitelist_enabled !== undefined) {
      var wlOn = Boolean(data.whitelist_enabled);
      el("wl-toggle-switch").checked = wlOn;
      var wlBadge = el("wl-toggle-badge");
      wlBadge.textContent = wlOn ? "ON" : "OFF";
      wlBadge.className = wlOn ? "badge badge-ok" : "badge badge-subtle";
    }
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

  var BROWSE_CATEGORIES = [
    { slug: "", label: "All" },
    { slug: "optimization", label: "Optimization" },
    { slug: "worldgen", label: "Worldgen" },
    { slug: "utility", label: "Utility" },
    { slug: "management", label: "Management" },
    { slug: "adventure", label: "Adventure" },
    { slug: "technology", label: "Technology" },
    { slug: "storage", label: "Storage" },
    { slug: "equipment", label: "Equipment" }
  ];

  function formatDownloads(n) {
    var v = Number(n || 0);
    if (v >= 1000000) { return (v / 1000000).toFixed(1) + "M"; }
    if (v >= 1000) { return (v / 1000).toFixed(1) + "K"; }
    return String(v);
  }

  function renderCategoryChips() {
    var row = el("addon-category-row");
    if (!row) { return; }
    clearNode(row);
    BROWSE_CATEGORIES.forEach(function (cat) {
      var chip = make("button", "cat-chip" + (state.browser.category === cat.slug ? " active" : ""), cat.label);
      chip.type = "button";
      chip.addEventListener("click", function () {
        state.browser.category = cat.slug;
        state.browser.offset = 0;
        renderCategoryChips();
        runAddonSearch();
      });
      row.appendChild(chip);
    });
  }

  function renderAddonRows(containerId, items, kind) {
    var box = el(containerId);
    clearNode(box);
    if (!items || items.length === 0) {
      box.appendChild(make("div", "list-empty", "None installed in " + kind + "/."));
      return;
    }
    items.forEach(function (item) {
      var row = make("div", "list-row");
      var left = make("div", "addon-meta");
      var head = make("div", "addon-head");
      head.appendChild(make("span", "mono", item.name || item.filename));
      if (item.version && item.version !== "unknown") {
        head.appendChild(make("span", "badge badge-subtle mono", item.version));
      }
      if (item.loader && item.loader !== "unknown") {
        head.appendChild(make("span", "badge badge-ok", item.loader));
      }
      if (!item.enabled) {
        head.appendChild(make("span", "badge badge-warn", "Disabled"));
      }
      left.appendChild(head);
      left.appendChild(make("div", "addon-desc mono", item.filename + "  (" + formatBytes(item.size_bytes) + ")"));
      row.appendChild(left);

      var actions = make("div", "row-actions");
      var toggle = make("button", "btn btn-compact btn-secondary", item.enabled ? "Disable" : "Enable");
      toggle.type = "button";
      toggle.addEventListener("click", function () {
        apiPost("/api/addons/toggle", {
          kind: kind,
          filename: item.filename,
          enabled: !item.enabled
        }).then(function (data) {
          renderAddons(data.addons || {});
          showNotice((item.enabled ? "Disabled " : "Enabled ") + item.filename + ".", "ok");
        }).catch(function (err) {
          showNotice(err.message, "error");
        });
      });
      var rm = make("button", "btn btn-compact btn-danger", "Remove");
      rm.type = "button";
      rm.addEventListener("click", function () {
        apiPost("/api/addons/remove", {
          kind: kind,
          filename: item.filename
        }).then(function (data) {
          renderAddons(data.addons || {});
          showNotice("Removed " + item.filename + ".", "");
        }).catch(function (err) {
          showNotice(err.message, "error");
        });
      });
      actions.appendChild(toggle);
      actions.appendChild(rm);
      row.appendChild(actions);
      box.appendChild(row);
    });
  }

  function renderAddons(data) {
    var keys = {};
    ["plugins", "mods", "datapacks"].forEach(function (k) {
      (data[k] || []).forEach(function (item) {
        if (item.name) { keys[String(item.name).toLowerCase()] = true; }
        if (item.filename) { keys[String(item.filename).toLowerCase()] = true; }
      });
    });
    state.browser.installedKeys = keys;

    renderAddonRows("addons-plugins-list", data.plugins || [], "plugins");
    renderAddonRows("addons-mods-list", data.mods || [], "mods");
    renderAddonRows("addons-datapacks-list", data.datapacks || [], "datapacks");

    var curatedRow = el("addon-curated-row");
    clearNode(curatedRow);
    curatedRow.appendChild(make("span", "muted small-inline", "Quick picks:"));
    (data.curated || []).forEach(function (c) {
      var btn = make("button", "btn btn-compact btn-secondary", c.name + " (" + c.loader + ")");
      btn.type = "button";
      btn.title = c.summary || "";
      btn.addEventListener("click", function () {
        var targetType = (c.loader === "paper" || c.loader === "folia") ? "plugin" : "mod";
        setBrowserProjectType(targetType, false);
        el("addon-search-q").value = c.slug;
        el("addon-search-loader").value = c.loader;
        state.browser.category = "";
        state.browser.offset = 0;
        renderCategoryChips();
        runAddonSearch();
      });
      curatedRow.appendChild(btn);
    });
  }

  function setBrowserProjectType(ptype, triggerSearch) {
    state.browser.projectType = ptype;
    state.browser.offset = 0;
    document.querySelectorAll(".seg-tab").forEach(function (btn) {
      var active = btn.getAttribute("data-ptype") === ptype;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    var loaderSel = el("addon-search-loader");
    if (ptype === "plugin" && (loaderSel.value !== "paper" && loaderSel.value !== "folia")) {
      loaderSel.value = "paper";
    } else if (ptype === "mod" && (loaderSel.value !== "fabric" && loaderSel.value !== "neoforge")) {
      loaderSel.value = "fabric";
    } else if (ptype === "datapack") {
      loaderSel.value = "datapack";
    }
    el("addon-detail-panel").classList.add("hidden");
    if (triggerSearch) {
      runAddonSearch();
    }
  }

  function loadAddons() {
    renderCategoryChips();
    return apiGet("/api/addons").then(function (data) {
      renderAddons(data);
      if (!state.browser.loadedOnce) {
        state.browser.loadedOnce = true;
        runAddonSearch();
      }
    }).catch(function (err) {
      showNotice("Failed to load addons: " + err.message, "error");
    });
  }

  function isHitInstalled(hit) {
    var keys = state.browser.installedKeys || {};
    var t = String(hit.title || "").toLowerCase();
    var s = String(hit.slug || "").toLowerCase();
    return Boolean(keys[t] || keys[s]);
  }

  function installAddonRequest(payload, btn) {
    btn.disabled = true;
    btn.textContent = "Installing...";
    return apiPost("/api/addons/install", payload).then(function (res) {
      renderAddons(res.addons || {});
      showNotice(res.message || "Installed successfully.", "ok");
      btn.textContent = "Installed";
    }).catch(function (err) {
      btn.disabled = false;
      btn.textContent = "Install";
      showNotice(err.message, "error");
    });
  }

  function openProjectDetail(projectId) {
    var loader = el("addon-search-loader").value;
    var ver = el("addon-search-ver").value.trim() || "1.21.4";
    var panel = el("addon-detail-panel");
    var list = el("detail-versions-list");
    var note = el("detail-note");
    panel.classList.remove("hidden");
    el("detail-title").textContent = "Loading...";
    el("detail-desc").textContent = "";
    el("detail-server-badge").textContent = "—";
    el("detail-license").textContent = "—";
    note.classList.add("hidden");
    clearNode(list);
    list.appendChild(make("div", "list-empty", "Fetching versions from Modrinth..."));

    var url = "/api/addons/project?id=" + encodeURIComponent(projectId)
      + "&loader=" + encodeURIComponent(loader)
      + "&version=" + encodeURIComponent(ver)
      + "&type=" + encodeURIComponent(state.browser.projectType);
    return apiGet(url).then(function (data) {
      var proj = data.project || {};
      el("detail-title").textContent = proj.title || projectId;
      el("detail-desc").textContent = proj.description || "";
      var srv = String(proj.server_side || "unknown");
      el("detail-server-badge").textContent = "server: " + srv;
      el("detail-server-badge").className = srv === "unsupported" ? "badge badge-warn" : "badge badge-ok";
      el("detail-license").textContent = proj.license || "unknown";

      if (data.exact_version_match === false) {
        note.textContent = "No exact release found for Minecraft " + ver + ". Showing other compatible versions.";
        note.classList.remove("hidden");
      }

      clearNode(list);
      var versions = data.versions || [];
      if (versions.length === 0) {
        list.appendChild(make("div", "list-empty", "No downloadable versions available for this loader."));
        return;
      }
      versions.forEach(function (v) {
        var row = make("div", "list-row");
        var left = make("div", "addon-meta");
        var head = make("div", "addon-head");
        head.appendChild(make("span", "mono", v.version_number || v.name));
        head.appendChild(make("span", "badge badge-subtle", v.version_type || "release"));
        head.appendChild(make("span", "muted mono", (v.loaders || []).join(", ")));
        left.appendChild(head);
        var gv = (v.game_versions || []).slice(0, 4).join(", ");
        left.appendChild(make("div", "addon-desc mono", (v.filename || "") + "  (" + formatBytes(v.size_bytes) + ")  MC: " + gv));
        row.appendChild(left);

        var inst = make("button", "btn btn-compact btn-primary", "Install");
        inst.type = "button";
        inst.addEventListener("click", function () {
          installAddonRequest({
            project_id: proj.slug || projectId,
            version_id: v.version_id,
            loader: loader,
            mc_version: ver,
            project_type: proj.project_type || state.browser.projectType
          }, inst);
        });
        row.appendChild(inst);
        list.appendChild(row);
      });
    }).catch(function (err) {
      clearNode(list);
      list.appendChild(make("div", "list-empty", "Failed to load versions: " + err.message));
    });
  }

  function updatePaginationChrome() {
    var total = Number(state.browser.totalHits || 0);
    var limit = Number(state.browser.limit || 10);
    var offset = Number(state.browser.offset || 0);
    var curPage = Math.floor(offset / limit) + 1;
    var totalPages = Math.max(1, Math.ceil(total / limit));
    el("addon-prev-btn").disabled = offset <= 0;
    el("addon-next-btn").disabled = offset + limit >= total;
    el("addon-page-info").textContent = "Page " + curPage + " of " + totalPages + " (" + formatDownloads(total) + " results)";
  }

  function runAddonSearch() {
    var q = el("addon-search-q").value.trim();
    var loader = el("addon-search-loader").value;
    var ver = el("addon-search-ver").value.trim() || "1.21.4";
    var sort = el("addon-search-sort").value || "downloads";
    var serverOnly = el("addon-server-only").checked ? "1" : "0";
    var box = el("addon-search-results");
    clearNode(box);
    box.appendChild(make("div", "list-empty", "Browsing Modrinth..."));
    var url = "/api/addons/search?q=" + encodeURIComponent(q)
      + "&loader=" + encodeURIComponent(loader)
      + "&version=" + encodeURIComponent(ver)
      + "&type=" + encodeURIComponent(state.browser.projectType)
      + "&sort=" + encodeURIComponent(sort)
      + "&category=" + encodeURIComponent(state.browser.category)
      + "&offset=" + encodeURIComponent(String(state.browser.offset))
      + "&limit=" + encodeURIComponent(String(state.browser.limit))
      + "&server_only=" + serverOnly;
    return apiGet(url).then(function (data) {
      state.browser.totalHits = Number(data.total_hits || 0);
      updatePaginationChrome();
      clearNode(box);
      var hits = data.hits || [];
      if (hits.length === 0) {
        box.appendChild(make("div", "list-empty", "No matching releases found for " + data.project_type + " / " + loader + " " + ver + "."));
        return;
      }
      hits.forEach(function (hit) {
        var row = make("div", "list-row");
        var left = make("div", "addon-meta");
        var head = make("div", "addon-head");
        head.appendChild(make("span", null, hit.title));
        if (hit.author) {
          head.appendChild(make("span", "muted small-inline", "by " + hit.author));
        }
        head.appendChild(make("span", "badge badge-subtle mono", hit.project_type || state.browser.projectType));
        if (hit.server_side && hit.server_side !== "unknown") {
          head.appendChild(make("span", hit.server_side === "unsupported" ? "badge badge-warn" : "badge badge-ok", "server:" + hit.server_side));
        }
        if (isHitInstalled(hit)) {
          head.appendChild(make("span", "badge badge-ok", "Installed"));
        }
        head.appendChild(make("span", "muted mono", formatDownloads(hit.downloads) + " dl"));
        left.appendChild(head);
        left.appendChild(make("div", "addon-desc", hit.description || ""));
        row.appendChild(left);

        var actions = make("div", "row-actions");
        var verBtn = make("button", "btn btn-compact btn-secondary", "Versions");
        verBtn.type = "button";
        verBtn.addEventListener("click", function () {
          openProjectDetail(hit.slug || hit.project_id);
        });
        var inst = make("button", "btn btn-compact btn-primary", "Install");
        inst.type = "button";
        inst.addEventListener("click", function () {
          installAddonRequest({
            project_id: hit.slug || hit.project_id,
            loader: loader,
            mc_version: ver,
            project_type: hit.project_type || state.browser.projectType
          }, inst);
        });
        actions.appendChild(verBtn);
        actions.appendChild(inst);
        row.appendChild(actions);
        box.appendChild(row);
      });
    }).catch(function (err) {
      clearNode(box);
      box.appendChild(make("div", "list-empty", "Browse failed: " + err.message));
    });
  }

  function renderRemoteStatus(data) {
    var badge = el("remote-status-badge");
    var running = Boolean(data && data.running);
    if (running) {
      badge.className = "badge badge-ok";
      badge.textContent = "Running in Background";
    } else {
      badge.className = "badge badge-subtle";
      badge.textContent = "Stopped";
    }
    el("remote-url").textContent = (data && data.url) ? data.url : "—";
    el("remote-pid").textContent = running && data.pid ? String(data.pid) : "—";
    state.remotePin = (data && data.pin) ? String(data.pin) : "";
    el("remote-pin").textContent = state.remotePin ? (state.remotePinRevealed ? state.remotePin : "••••••••") : "Generated on start";
    el("remote-reveal-pin").textContent = state.remotePinRevealed ? "Hide" : "Reveal";
    el("remote-start-btn").disabled = running;
    el("remote-stop-btn").disabled = !running;
    if (data && data.idle_hibernate_minutes !== undefined) {
      el("remote-idle-select").value = String(data.idle_hibernate_minutes);
    }
  }

  function loadRemoteStatus() {
    return apiGet("/api/remote/status").then(renderRemoteStatus).catch(function (err) {
      showNotice("Failed to load remote status: " + err.message, "error");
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

      var lanIp = data.lan_ip || "127.0.0.1";
      el("fb-lan-java").textContent = lanIp + ":25565";
      el("fb-lan-bedrock").textContent = lanIp + ":19132";
      var fbBox = el("tunnel-fallbacks-list");
      clearNode(fbBox);
      (data.fallbacks || []).forEach(function (fb) {
        var row = make("div", "list-row");
        var left = make("div", "addon-meta");
        var head = make("div", "addon-head");
        head.appendChild(make("span", null, fb.name || ""));
        if (fb.tag) {
          head.appendChild(make("span", "badge badge-subtle", fb.tag));
        }
        left.appendChild(head);
        left.appendChild(make("div", "addon-desc", fb.detail || ""));
        row.appendChild(left);
        fbBox.appendChild(row);
      });
    }).catch(function (err) {
      showNotice("Failed to load tunnel info: " + err.message, "error");
    }).then(function () {
      return loadPublicShare();
    });
  }

  function renderPublicShare(ps) {
    if (!ps) { return; }
    state.publicShare = ps;
    var mk = ps.minekube || {};
    var playit = ps.playit || {};
    var geyser = ps.geyser || {};
    var mcxbox = ps.mcxbox || {};
    var audit = ps.security_audit || {};

    var mkBadge = el("ps-mk-badge");
    if (mk.connected && mk.public_address) {
      mkBadge.className = "badge badge-ok";
      mkBadge.textContent = "Connected";
    } else if (mk.installed && mk.geyser_conflict) {
      mkBadge.className = "badge badge-warn";
      mkBadge.textContent = "Geyser Conflict";
    } else if (mk.installed) {
      mkBadge.className = "badge badge-warn";
      mkBadge.textContent = "Installed (Restart Needed)";
    } else {
      mkBadge.className = "badge badge-subtle";
      mkBadge.textContent = "Not Installed";
    }

    var mkAddrRow = el("ps-mk-addr-row");
    state.minekubeOpenUrl = mk.claim_url || mk.dashboard_url || "";
    if (mk.public_address) {
      mkAddrRow.classList.remove("hidden");
      el("ps-mk-addr").textContent = mk.public_address;
      el("ps-mk-open-btn").textContent = mk.claim_url ? "Claim & Custom Domain" : "Open Dashboard";
      if (!el("ps-inv-java").value.trim()) { el("ps-inv-java").value = mk.public_address; }
      if (!el("ps-inv-bedrock").value.trim()) { el("ps-inv-bedrock").value = mk.public_address; }
    } else if (mk.installed && mk.claim_url) {
      mkAddrRow.classList.remove("hidden");
      el("ps-mk-addr").textContent = "Claim link ready";
      el("ps-mk-open-btn").textContent = "Claim Endpoint";
    } else {
      mkAddrRow.classList.add("hidden");
    }

    var pBadge = el("ps-playit-badge");
    if (playit.running) {
      pBadge.className = "badge badge-ok";
      pBadge.textContent = "Running" + (playit.pid ? " (pid " + playit.pid + ")" : "");
    } else if (playit.installed) {
      pBadge.className = "badge badge-warn";
      pBadge.textContent = "Installed (Stopped)";
    } else {
      pBadge.className = "badge badge-subtle";
      pBadge.textContent = "Not Installed";
    }
    el("ps-playit-start-btn").disabled = Boolean(playit.running);
    el("ps-playit-stop-btn").disabled = !Boolean(playit.running);

    var claimRow = el("ps-claim-row");
    if (playit.claim_url) {
      claimRow.classList.remove("hidden");
      el("ps-claim-url").textContent = playit.claim_url;
    } else {
      claimRow.classList.add("hidden");
    }

    var detBox = el("ps-detected-tunnels");
    var detList = el("ps-detected-list");
    var tunnels = playit.tunnels || [];
    if (tunnels.length > 0) {
      detBox.classList.remove("hidden");
      detList.textContent = tunnels.join("  |  ");
      if (!el("ps-udp-endpoint").value.trim()) {
        var udpCand = tunnels.find(function (t) { return String(t).indexOf(":") !== -1; });
        if (udpCand) { el("ps-udp-endpoint").value = udpCand; }
      }
    } else {
      detBox.classList.add("hidden");
    }

    var mBadge = el("ps-mcxbox-badge");
    if (mcxbox.authenticated) {
      mBadge.className = "badge badge-ok";
      mBadge.textContent = "Linked & Live";
    } else if (mcxbox.installed) {
      mBadge.className = "badge badge-warn";
      mBadge.textContent = mcxbox.device_code ? "Waiting for Sign-In" : "Installed (Restart Needed)";
    } else {
      mBadge.className = "badge badge-subtle";
      mBadge.textContent = "Not Installed";
    }

    var codeRow = el("ps-mcxbox-code-row");
    if (mcxbox.device_code && mcxbox.device_url) {
      codeRow.classList.remove("hidden");
      el("ps-mcxbox-code").textContent = mcxbox.device_code;
      state.mcxboxDeviceUrl = mcxbox.device_url;
    } else {
      codeRow.classList.add("hidden");
    }

    var gBadge = el("ps-geyser-badge");
    if (!geyser.exists) {
      gBadge.className = "badge badge-subtle";
      gBadge.textContent = "No Geyser Config";
    } else if (geyser.ip_leak_risk) {
      gBadge.className = "badge badge-warn";
      gBadge.textContent = "STUN Leak Active";
    } else if (geyser.signaling_mode === "nxs") {
      gBadge.className = "badge badge-ok";
      gBadge.textContent = "Warden NXS Protected";
    } else {
      gBadge.className = "badge badge-subtle";
      gBadge.textContent = "Mode: " + (geyser.signaling_mode || "default");
    }

    var wardenRow = el("ps-warden-row");
    var wardenUrl = geyser.operator_link || ps.warden_panel_url || "";
    if (wardenUrl && (geyser.operator_link || geyser.signaling_mode === "nxs")) {
      wardenRow.classList.remove("hidden");
      el("ps-warden-url").textContent = wardenUrl;
      state.wardenUrl = wardenUrl;
    } else {
      wardenRow.classList.add("hidden");
    }

    var sBadge = el("ps-security-badge");
    var score = Number(audit.score || 0);
    var maxScore = Number(audit.max_score || 6);
    if (audit.safe) {
      sBadge.className = "badge badge-ok";
      sBadge.textContent = score + " / " + maxScore + " Safe";
    } else {
      sBadge.className = "badge badge-warn";
      sBadge.textContent = score + " / " + maxScore + " Hardening Needed";
    }
  }

  function loadPublicShare() {
    return apiGet("/api/tunnel/public-share").then(renderPublicShare).catch(function () {});
  }

  var VISUAL_TOURS = [
    {
      id: "first-setup",
      title: "First-Time Server Setup",
      summary: "Probe your hardware, apply safe distances, then boot the server.",
      steps: [
        { view: "hardware", selector: ".nav-item[data-view='hardware']", label: "Hardware Tab", title: "Open Hardware", desc: "Start here so PiScaleMC detects your physical cores, RAM, and drive speed." },
        { view: "hardware", selector: "#hw-probe-btn", label: "Run Probe", title: "Run Hardware Probe", desc: "Click to run the 4K fsync disk test and single-thread CPU micro-bench." },
        { view: "hardware", selector: "#hw-apply-btn", label: "Apply Config", title: "Apply Recommended Settings", desc: "Writes safe view-distance, simulation-distance, and max-players into server.properties." },
        { view: "overview", selector: "#btn-start", label: "Start Server", title: "Start Your Server", desc: "Launch the server with auto-sized G1GC heap flags and monitor live console output." }
      ]
    },
    {
      id: "zero-install-public",
      title: "1-Click Zero-Install Public Setup",
      summary: "Install playit.gg, add MCXboxBroadcast, protect Geyser, and share a 1-tap invite.",
      steps: [
        { view: "tunnel", selector: "#ps-mk-install-btn", label: "Minekube Connect", title: "1-Click Install Minekube Connect", desc: "Installs connect-spigot.jar so Java and Bedrock friends join on default ports with zero apps and hidden home IP." },
        { view: "tunnel", selector: "#ps-playit-start-btn", label: "Install & Start", title: "Optional: playit.gg Relay", desc: "Alternative standalone relay if you prefer running Geyser locally." },
        { view: "tunnel", selector: "#ps-mcxbox-install-btn", label: "Friends Addon", title: "Install MCXboxBroadcast", desc: "Adds the official Geyser extension so console and mobile friends join from the Friends tab." },
        { view: "tunnel", selector: "#ps-geyser-apply-btn", label: "Protect Geyser", title: "Enable Warden NXS", desc: "Turns off STUN discovery and points Bedrock signaling at your playit UDP tunnel." },
        { view: "tunnel", selector: "#ps-harden-btn", label: "Harden 6/6", title: "Enforce Security Hardening", desc: "Locks online-mode, whitelist, hide-online-players, and disables RCON/query." },
        { view: "tunnel", selector: "#ps-invite-btn", label: "Friend Invite", title: "Generate 1-Tap Invite", desc: "Creates a copyable invite message, minecraft:// URI, and offline invite.html card." }
      ]
    },
    {
      id: "public-tunnel",
      title: "Let Friends Join (No Port Forwarding)",
      summary: "Use playit.gg + dual Java/Bedrock Sleep Proxy without touching your router.",
      steps: [
        { view: "tunnel", selector: ".nav-item[data-view='tunnel']", label: "Tunnel Tab", title: "Open Public Tunnel", desc: "Check whether playit.gg is installed on this computer." },
        { view: "tunnel", selector: "#tunnel-copy", label: "Copy Install", title: "Copy Install Command", desc: "Run this once to install playit, then add Java TCP 25565 and Bedrock UDP 19132 tunnels." },
        { view: "overview", selector: "#btn-sleep-proxy", label: "Sleep Proxy", title: "Enable Sleep-on-Empty", desc: "Parks on TCP 25565 and UDP 19132 using ~10 MB RAM and wakes Minecraft when a friend joins." }
      ]
    },
    {
      id: "admins-players",
      title: "Make Yourself Owner & Manage Whitelist",
      summary: "Grant Level 4 Owner access and lock the server to invited friends.",
      steps: [
        { view: "players", selector: ".nav-item[data-view='players']", label: "Players Tab", title: "Open Players", desc: "Manage ops.json and whitelist.json without hand-editing JSON." },
        { view: "players", selector: "#op-form", label: "Add Owner", title: "Add Owner or Admin", desc: "Enter a Minecraft username and choose Owner (Level 4) or Admin (Level 3)." },
        { view: "players", selector: "#wl-form", label: "Whitelist", title: "Invite Whitelisted Friends", desc: "Add friend usernames here, then turn Whitelist on inside Settings." }
      ]
    },
    {
      id: "settings-tune",
      title: "Change PvP, Difficulty & Server Name",
      summary: "Edit server.properties with toggles and atomic saving.",
      steps: [
        { view: "settings", selector: ".nav-item[data-view='settings']", label: "Settings Tab", title: "Open Settings", desc: "All core server.properties options are grouped into clean switches and inputs." },
        { view: "settings", selector: "#settings-container", label: "Toggle Options", title: "Adjust Rules & MOTD", desc: "Change PvP, Whitelist, Difficulty, or your server MOTD — unsaved changes appear in the bottom Save bar." },
        { view: "overview", selector: "#btn-stop", label: "Restart", title: "Apply Changes", desc: "Stop and Start the server after saving so Paper or Folia loads the updated properties." }
      ]
    },
    {
      id: "delta-backups",
      title: "Create Tiny Delta Backups",
      summary: "Pack only player-edited chunks into a compact archive.",
      steps: [
        { view: "backups", selector: ".nav-item[data-view='backups']", label: "Backups Tab", title: "Open Backups", desc: "Inspect your saved delta archives and PSDM dirty-chunk manifests." },
        { view: "backups", selector: "#backup-run-btn", label: "Run Backup", title: "Run Delta Backup", desc: "Click once to pack dirty chunks safely (locked against double-clicks)." },
        { view: "backups", selector: "#backup-archives", label: "Verify Archive", title: "Check Saved Archive", desc: "Every completed .tar.gz delta archive appears here with exact size and timestamp." }
      ]
    },
    {
      id: "addons-and-phone",
      title: "Import Mods & Link Your Phone",
      summary: "Add plugins/mods/.mrpack files and run headlessly in the background.",
      steps: [
        { view: "addons", selector: ".nav-item[data-view='addons']", label: "Addons Tab", title: "Open Addons", desc: "Import local .jar/.mrpack/.zip files or search Modrinth with SHA-512 verification." },
        { view: "addons", selector: "#addon-search-form", label: "Search Mods", title: "Find Plugins or Mods", desc: "Pick Paper/Folia for plugins or Fabric/NeoForge for mods, then install in one click." },
        { view: "remote", selector: "#remote-start-btn", label: "Phone Mode", title: "Start Background Remote", desc: "Launch silent phone controls with no taskbar icon and auto-sleep when empty." }
      ]
    },
    {
      id: "custom-domain-free",
      title: "Connect Your Own Domain for Free (No playit.gg Premium)",
      summary: "Unwrap *.gl.joinmc.link and add standard SRV + CNAME records at Name.com or Cloudflare.",
      steps: [
        { view: "tunnel", selector: "#dns-plan-form", label: "Enter Tunnel", title: "Enter Domain & Free Tunnel", desc: "Type your domain (e.g. play.example.com), pick your DNS provider, and paste your free playit.gg Java address." },
        { view: "tunnel", selector: "#dns-generate-btn", label: "Unwrap SRV", title: "Generate Free DNS Records", desc: "Unwraps *.gl.joinmc.link automatically and outputs copy-paste SRV (Java) + CNAME (Bedrock) records." },
        { view: "tunnel", selector: "#dns-verify-btn", label: "Verify DNS", title: "Verify Live DNS", desc: "After saving records at your registrar, click Verify Live DNS to confirm resolution." }
      ]
    },
    {
      id: "no-domain-fallbacks",
      title: "No Domain, Phone, or Can't Run playit.gg",
      summary: "Use Same Wi-Fi LAN, free playit.gg address, Tailscale, DuckDNS, or Phone Remote.",
      steps: [
        { view: "tunnel", selector: "#tunnel-fallbacks-panel", label: "Fallbacks", title: "Check Free Fallback Options", desc: "Copy your live LAN IP for same Wi-Fi play, or pick Tailscale/DuckDNS/Oracle Free VM." },
        { view: "remote", selector: ".nav-item[data-view='remote']", label: "Phone Remote", title: "Control From Phone", desc: "iOS suspends background servers, so use your phone as the encrypted remote controller over Wi-Fi or Tailscale." }
      ]
    }
  ];

  var tourState = { activeTour: null, stepIndex: 0 };

  function buildFlowDiagramSvg(tourId, steps) {
    var ns = "http://www.w3.org/2000/svg";
    var markerId = "flow-arrow-head-" + tourId;
    var count = steps.length;
    var boxW = 156;
    var boxH = 34;
    var gap = 42;
    var padX = 14;
    var totalW = padX * 2 + count * boxW + Math.max(0, count - 1) * gap;
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", "flow-svg");
    svg.setAttribute("viewBox", "0 0 " + totalW + " 54");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "Visual step flow diagram");

    var defs = document.createElementNS(ns, "defs");
    var marker = document.createElementNS(ns, "marker");
    marker.setAttribute("id", markerId);
    marker.setAttribute("viewBox", "0 0 10 10");
    marker.setAttribute("refX", "8");
    marker.setAttribute("refY", "5");
    marker.setAttribute("markerWidth", "6");
    marker.setAttribute("markerHeight", "6");
    marker.setAttribute("orient", "auto");
    var poly = document.createElementNS(ns, "polygon");
    poly.setAttribute("points", "0,1 9,5 0,9");
    poly.setAttribute("fill", "#22C55E");
    marker.appendChild(poly);
    defs.appendChild(marker);
    svg.appendChild(defs);

    steps.forEach(function (step, idx) {
      var x = padX + idx * (boxW + gap);
      var y = 10;

      var rect = document.createElementNS(ns, "rect");
      rect.setAttribute("x", String(x));
      rect.setAttribute("y", String(y));
      rect.setAttribute("width", String(boxW));
      rect.setAttribute("height", String(boxH));
      rect.setAttribute("rx", "6");
      rect.setAttribute("fill", "#181B20");
      rect.setAttribute("stroke", idx === 0 ? "#22C55E" : "#2F353F");
      rect.setAttribute("stroke-width", "1.2");
      svg.appendChild(rect);

      var num = document.createElementNS(ns, "text");
      num.setAttribute("x", String(x + 12));
      num.setAttribute("y", String(y + 21));
      num.setAttribute("fill", "#34D399");
      num.setAttribute("font-family", "ui-monospace, Consolas, monospace");
      num.setAttribute("font-size", "11");
      num.setAttribute("font-weight", "600");
      num.textContent = String(idx + 1);
      svg.appendChild(num);

      var lbl = document.createElementNS(ns, "text");
      lbl.setAttribute("x", String(x + 28));
      lbl.setAttribute("y", String(y + 21));
      lbl.setAttribute("fill", "#E6E8EC");
      lbl.setAttribute("font-family", "ui-sans-serif, system-ui, sans-serif");
      lbl.setAttribute("font-size", "12");
      lbl.setAttribute("font-weight", "500");
      lbl.textContent = step.label;
      svg.appendChild(lbl);

      if (idx < count - 1) {
        var line = document.createElementNS(ns, "line");
        line.setAttribute("x1", String(x + boxW + 4));
        line.setAttribute("y1", String(y + boxH / 2));
        line.setAttribute("x2", String(x + boxW + gap - 6));
        line.setAttribute("y2", String(y + boxH / 2));
        line.setAttribute("stroke", "#22C55E");
        line.setAttribute("stroke-width", "1.5");
        line.setAttribute("marker-end", "url(#" + markerId + ")");
        svg.appendChild(line);
      }
    });
    return svg;
  }

  function positionTourStep() {
    if (!tourState.activeTour) { return; }
    var step = tourState.activeTour.steps[tourState.stepIndex];
    var target = document.querySelector(step.selector);
    if (!target) { return; }
    target.scrollIntoView({ block: "nearest", inline: "nearest" });

    var r = target.getBoundingClientRect();
    var pad = 6;
    var top = Math.max(4, Math.round(r.top - pad));
    var left = Math.max(4, Math.round(r.left - pad));
    var width = Math.max(24, Math.round(r.width + pad * 2));
    var height = Math.max(24, Math.round(r.height + pad * 2));
    var right = left + width;
    var bottom = top + height;
    var vw = window.innerWidth;
    var vh = window.innerHeight;

    var sTop = el("tour-scrim-top");
    sTop.style.top = "0px";
    sTop.style.left = "0px";
    sTop.style.width = vw + "px";
    sTop.style.height = top + "px";

    var sBot = el("tour-scrim-bottom");
    sBot.style.top = bottom + "px";
    sBot.style.left = "0px";
    sBot.style.width = vw + "px";
    sBot.style.height = Math.max(0, vh - bottom) + "px";

    var sLeft = el("tour-scrim-left");
    sLeft.style.top = top + "px";
    sLeft.style.left = "0px";
    sLeft.style.width = left + "px";
    sLeft.style.height = height + "px";

    var sRight = el("tour-scrim-right");
    sRight.style.top = top + "px";
    sRight.style.left = right + "px";
    sRight.style.width = Math.max(0, vw - right) + "px";
    sRight.style.height = height + "px";

    var hl = el("tour-highlight");
    hl.style.top = top + "px";
    hl.style.left = left + "px";
    hl.style.width = width + "px";
    hl.style.height = height + "px";

    var card = el("tour-card");
    var cardW = Math.min(312, vw - 24);
    var cardH = card.offsetHeight || 156;
    var cardLeft;
    var cardTop;
    var arrowStartX;
    var arrowStartY;
    var arrowEndX;
    var arrowEndY;

    if (vw - right >= cardW + 44) {
      cardLeft = right + 34;
      cardTop = Math.max(12, Math.min(vh - cardH - 12, top));
      arrowStartX = cardLeft;
      arrowStartY = Math.min(cardTop + 28, bottom - 8);
      arrowEndX = right + 4;
      arrowEndY = Math.max(top + 8, Math.min(bottom - 8, arrowStartY));
    } else if (vh - bottom >= cardH + 44) {
      cardLeft = Math.max(12, Math.min(vw - cardW - 12, left));
      cardTop = bottom + 34;
      arrowStartX = Math.max(cardLeft + 24, Math.min(cardLeft + cardW - 24, left + width / 2));
      arrowStartY = cardTop;
      arrowEndX = arrowStartX;
      arrowEndY = bottom + 4;
    } else {
      cardLeft = Math.max(12, Math.min(vw - cardW - 12, left));
      cardTop = Math.max(12, top - cardH - 34);
      arrowStartX = Math.max(cardLeft + 24, Math.min(cardLeft + cardW - 24, left + width / 2));
      arrowStartY = cardTop + cardH;
      arrowEndX = arrowStartX;
      arrowEndY = top - 4;
    }

    card.style.left = Math.round(cardLeft) + "px";
    card.style.top = Math.round(cardTop) + "px";

    var svg = el("tour-arrow-svg");
    clearNode(svg);
    var ns = "http://www.w3.org/2000/svg";
    var defs = document.createElementNS(ns, "defs");
    var marker = document.createElementNS(ns, "marker");
    marker.setAttribute("id", "tour-pointer-head");
    marker.setAttribute("viewBox", "0 0 10 10");
    marker.setAttribute("refX", "8");
    marker.setAttribute("refY", "5");
    marker.setAttribute("markerWidth", "7");
    marker.setAttribute("markerHeight", "7");
    marker.setAttribute("orient", "auto");
    var poly = document.createElementNS(ns, "polygon");
    poly.setAttribute("points", "0,1 9,5 0,9");
    poly.setAttribute("fill", "#22C55E");
    marker.appendChild(poly);
    defs.appendChild(marker);
    svg.appendChild(defs);

    var line = document.createElementNS(ns, "line");
    line.setAttribute("x1", String(Math.round(arrowStartX)));
    line.setAttribute("y1", String(Math.round(arrowStartY)));
    line.setAttribute("x2", String(Math.round(arrowEndX)));
    line.setAttribute("y2", String(Math.round(arrowEndY)));
    line.setAttribute("stroke", "#22C55E");
    line.setAttribute("stroke-width", "2");
    line.setAttribute("marker-end", "url(#tour-pointer-head)");
    svg.appendChild(line);
  }

  function renderTourStep() {
    if (!tourState.activeTour) { return; }
    var steps = tourState.activeTour.steps;
    var idx = tourState.stepIndex;
    var step = steps[idx];

    el("tour-step-badge").textContent = "STEP " + (idx + 1) + " / " + steps.length;
    el("tour-title").textContent = step.title;
    el("tour-desc").textContent = step.desc;
    el("tour-prev").disabled = idx === 0;
    el("tour-next").textContent = idx === steps.length - 1 ? "Done" : "Next";

    if (state.activeView !== step.view) {
      switchView(step.view);
    }
    el("tour-layer").classList.remove("hidden");
    window.requestAnimationFrame(function () {
      window.setTimeout(positionTourStep, 60);
    });
  }

  function startTour(tourId) {
    var found = null;
    VISUAL_TOURS.forEach(function (t) {
      if (t.id === tourId) { found = t; }
    });
    if (!found) { return; }
    tourState.activeTour = found;
    tourState.stepIndex = 0;
    renderTourStep();
  }

  function closeTour() {
    tourState.activeTour = null;
    tourState.stepIndex = 0;
    el("tour-layer").classList.add("hidden");
  }

  el("tour-close").addEventListener("click", closeTour);
  el("tour-prev").addEventListener("click", function () {
    if (tourState.activeTour && tourState.stepIndex > 0) {
      tourState.stepIndex -= 1;
      renderTourStep();
    }
  });
  el("tour-next").addEventListener("click", function () {
    if (!tourState.activeTour) { return; }
    if (tourState.stepIndex < tourState.activeTour.steps.length - 1) {
      tourState.stepIndex += 1;
      renderTourStep();
    } else {
      closeTour();
    }
  });
  window.addEventListener("resize", function () {
    if (tourState.activeTour) { positionTourStep(); }
  });
  window.addEventListener("keydown", function (ev) {
    if (!tourState.activeTour) { return; }
    if (ev.key === "Escape") {
      closeTour();
    } else if (ev.key === "ArrowRight") {
      el("tour-next").click();
    } else if (ev.key === "ArrowLeft") {
      el("tour-prev").click();
    }
  });

  function renderVisualGuides() {
    var box = el("guides-visual-list");
    clearNode(box);
    VISUAL_TOURS.forEach(function (tour) {
      var row = make("div", "tour-row");
      var head = make("div", "tour-row-head");
      var left = make("div", null);
      left.appendChild(make("div", "tour-row-title", tour.title));
      left.appendChild(make("div", "tour-row-sub", tour.summary));
      head.appendChild(left);

      var btn = make("button", "btn btn-primary", "Show Me (" + tour.steps.length + " steps)");
      btn.type = "button";
      btn.setAttribute("data-tour-id", tour.id);
      btn.addEventListener("click", function () {
        startTour(tour.id);
      });
      head.appendChild(btn);
      row.appendChild(head);
      row.appendChild(buildFlowDiagramSvg(tour.id, tour.steps));
      box.appendChild(row);
    });
  }

  function loadGuides() {
    renderVisualGuides();
    return apiGet("/api/guides").then(function (data) {
      var list = el("guides-list");
      clearNode(list);
      (data.guides || []).forEach(function (g) {
        var panel = make("div", "panel");
        var header = make("div", "panel-header guide-toggle-row");
        header.appendChild(make("span", "section-title", g.title + " — Quick Notes"));
        var toggle = make("button", "btn btn-compact btn-secondary", "Expand");
        toggle.type = "button";
        header.appendChild(toggle);
        var body = make("pre", "guide-body hidden", g.body);
        toggle.addEventListener("click", function () {
          var isHidden = body.classList.toggle("hidden");
          toggle.textContent = isHidden ? "Expand" : "Hide";
        });
        panel.appendChild(header);
        panel.appendChild(body);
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
    if (viewName === "addons") { loadAddons(); }
    if (viewName === "remote") { loadRemoteStatus(); }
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

  el("auto-shutoff-save-btn").addEventListener("click", function () {
    var btn = el("auto-shutoff-save-btn");
    var minutes = Number(el("auto-shutoff-select").value || 0);
    btn.disabled = true;
    apiPost("/api/settings/auto-shutoff", { minutes: minutes }).then(function (data) {
      renderAutoShutoff(data.idle_shutoff_minutes);
      var label = data.idle_shutoff_minutes === 0 ? "turned off" : ("set to " + data.idle_shutoff_minutes + " min");
      showNotice("Auto-shutoff " + label + (data.remote_synced ? " (live on Phone Remote)." : "."), "ok");
    }).catch(function (err) {
      showNotice(err.message, "error");
    }).finally(function () {
      btn.disabled = false;
    });
  });

  function updateMaintenanceLock(nextLocked) {
    var toggleBtn = el("maintenance-lock-toggle-btn");
    var saveBtn = el("maintenance-lock-save-reason-btn");
    var reason = (el("maintenance-lock-reason").value || "").trim();
    if (toggleBtn) { toggleBtn.disabled = true; }
    if (saveBtn) { saveBtn.disabled = true; }
    apiPost("/api/settings/maintenance-lock", {
      locked: nextLocked,
      reason: reason
    }).then(function (data) {
      renderMaintenanceLock(data.maintenance_lock);
      showNotice(
        data.maintenance_lock.locked
          ? "Maintenance lock ON — server will not auto-wake."
          : "Maintenance lock OFF — players can auto-wake the server.",
        "ok"
      );
    }).catch(function (err) {
      showNotice(err.message, "error");
    }).finally(function () {
      if (toggleBtn) { toggleBtn.disabled = false; }
      if (saveBtn) { saveBtn.disabled = false; }
    });
  }

  el("maintenance-lock-toggle-btn").addEventListener("click", function () {
    updateMaintenanceLock(!Boolean(state.maintenanceLocked));
  });

  el("maintenance-lock-save-reason-btn").addEventListener("click", function () {
    updateMaintenanceLock(Boolean(state.maintenanceLocked));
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

  el("wl-toggle-switch").addEventListener("change", function () {
    var wantOn = Boolean(el("wl-toggle-switch").checked);
    el("wl-toggle-switch").disabled = true;
    apiPost("/api/players/whitelist-toggle", { enabled: wantOn }).then(function (data) {
      renderPlayers(data);
      var msg = data.whitelist_enabled ? "Whitelist turned ON." : "Whitelist turned OFF.";
      if (!data.live_applied) {
        msg += " Restart server if running via Phone Remote.";
      }
      showNotice(msg, data.whitelist_enabled ? "ok" : "");
    }).catch(function (err) {
      el("wl-toggle-switch").checked = !wantOn;
      showNotice(err.message, "error");
    }).finally(function () {
      el("wl-toggle-switch").disabled = false;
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

  // Addons / Mod Browser
  el("addon-refresh-btn").addEventListener("click", loadAddons);
  el("addon-search-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    state.browser.offset = 0;
    runAddonSearch();
  });
  document.querySelectorAll(".seg-tab").forEach(function (btn) {
    btn.addEventListener("click", function () {
      setBrowserProjectType(btn.getAttribute("data-ptype"), true);
    });
  });
  el("addon-search-sort").addEventListener("change", function () {
    state.browser.offset = 0;
    runAddonSearch();
  });
  el("addon-search-loader").addEventListener("change", function () {
    state.browser.offset = 0;
    runAddonSearch();
  });
  el("addon-server-only").addEventListener("change", function () {
    state.browser.offset = 0;
    runAddonSearch();
  });
  el("detail-close-btn").addEventListener("click", function () {
    el("addon-detail-panel").classList.add("hidden");
  });
  el("addon-prev-btn").addEventListener("click", function () {
    state.browser.offset = Math.max(0, state.browser.offset - state.browser.limit);
    runAddonSearch();
  });
  el("addon-next-btn").addEventListener("click", function () {
    if (state.browser.offset + state.browser.limit < state.browser.totalHits) {
      state.browser.offset += state.browser.limit;
      runAddonSearch();
    }
  });

  el("addon-import-btn").addEventListener("click", function () {
    var input = el("addon-file");
    if (!input.files || !input.files[0]) {
      showNotice("Pick a .jar, .mrpack, or .zip file first.", "warn");
      return;
    }
    var file = input.files[0];
    var targetKind = el("addon-target").value;
    var btn = el("addon-import-btn");
    btn.disabled = true;
    var reader = new FileReader();
    reader.onload = function () {
      var resStr = String(reader.result || "");
      var comma = resStr.indexOf(",");
      var b64 = comma >= 0 ? resStr.slice(comma + 1) : resStr;
      apiPost("/api/addons/import", {
        filename: file.name,
        content_b64: b64,
        target_kind: targetKind
      }).then(function (data) {
        input.value = "";
        renderAddons(data.addons || {});
        showNotice(data.message || "Imported addon.", "ok");
      }).catch(function (err) {
        showNotice(err.message, "error");
      }).finally(function () {
        btn.disabled = false;
      });
    };
    reader.onerror = function () {
      btn.disabled = false;
      showNotice("Could not read selected file.", "error");
    };
    reader.readAsDataURL(file);
  });

  el("addon-path-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var p = el("addon-local-path").value.trim();
    if (!p) { return; }
    apiPost("/api/addons/import", {
      file_path: p,
      target_kind: el("addon-target").value
    }).then(function (data) {
      el("addon-local-path").value = "";
      renderAddons(data.addons || {});
      showNotice(data.message || "Imported addon from path.", "ok");
    }).catch(function (err) {
      showNotice(err.message, "error");
    });
  });

  // Phone Remote
  el("remote-start-btn").addEventListener("click", function () {
    el("remote-start-btn").disabled = true;
    var idleMin = Number(el("remote-idle-select").value || 10);
    apiPost("/api/remote/start", { port: 8787, idle_hibernate: idleMin }).then(function (data) {
      state.remotePinRevealed = true;
      renderRemoteStatus(data);
      showNotice("Background Phone Mode started. You can close this window anytime.", "ok");
    }).catch(function (err) {
      el("remote-start-btn").disabled = false;
      showNotice(err.message, "error");
    });
  });

  el("remote-stop-btn").addEventListener("click", function () {
    el("remote-stop-btn").disabled = true;
    apiPost("/api/remote/stop", {}).then(function (data) {
      renderRemoteStatus(data);
      showNotice("Background Phone Mode stopped.", "");
    }).catch(function (err) {
      showNotice(err.message, "error");
    });
  });

  el("remote-reveal-pin").addEventListener("click", function () {
    state.remotePinRevealed = !state.remotePinRevealed;
    el("remote-pin").textContent = state.remotePin ? (state.remotePinRevealed ? state.remotePin : "••••••••") : "Generated on start";
    el("remote-reveal-pin").textContent = state.remotePinRevealed ? "Hide" : "Reveal";
  });

  el("remote-copy-url").addEventListener("click", function () {
    var u = el("remote-url").textContent || "";
    if (navigator.clipboard && u && u !== "—") {
      navigator.clipboard.writeText(u).then(function () {
        showNotice("Copied phone URL.", "ok");
      }).catch(function () {});
    }
  });

  el("remote-copy-pin").addEventListener("click", function () {
    if (navigator.clipboard && state.remotePin) {
      navigator.clipboard.writeText(state.remotePin).then(function () {
        showNotice("Copied access PIN.", "ok");
      }).catch(function () {});
    }
  });

  el("remote-rotate-pin").addEventListener("click", function () {
    apiPost("/api/remote/rotate-pin", {}).then(function (data) {
      state.remotePinRevealed = true;
      renderRemoteStatus(data);
      showNotice("Generated a new PIN.", "ok");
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

  // 1-Click Zero-Install Public Setup handlers
  el("ps-mk-install-btn").addEventListener("click", function () {
    var btn = el("ps-mk-install-btn");
    btn.disabled = true;
    showNotice("Downloading SHA-256 verified Minekube Connect (connect-spigot.jar)...", "");
    apiPost("/api/tunnel/minekube/install", { disable_local_geyser: true }).then(function (data) {
      renderPublicShare(data.public_share);
      var res = data.result || {};
      var extra = (res.disabled_plugins && res.disabled_plugins.length > 0)
        ? " Disabled " + res.disabled_plugins.join(", ") + " to avoid conflicts."
        : "";
      showNotice("Installed connect-spigot.jar (" + (res.version || "latest") + ")." + extra + " Restart server to go live.", "ok");
    }).catch(function (err) {
      showNotice(err.message, "error");
    }).finally(function () {
      btn.disabled = false;
    });
  });

  el("ps-mk-copy-addr-btn").addEventListener("click", function () {
    copyDnsValue(el("ps-mk-addr").textContent || "", el("ps-mk-copy-addr-btn"), "Copy", "Copied Minekube Connect address.");
  });
  el("ps-mk-open-btn").addEventListener("click", function () {
    if (state.minekubeOpenUrl) {
      window.open(state.minekubeOpenUrl, "_blank", "noopener,noreferrer");
    }
  });

  el("ps-playit-start-btn").addEventListener("click", function () {
    var btn = el("ps-playit-start-btn");
    btn.disabled = true;
    showNotice("Installing and starting playit.gg agent...", "");
    apiPost("/api/tunnel/playit/start", { auto_install: true }).then(function (data) {
      renderPublicShare(data.public_share);
      showNotice("playit.gg started. Waiting for claim link...", "ok");
      window.setTimeout(loadPublicShare, 2500);
      window.setTimeout(loadPublicShare, 5500);
    }).catch(function (err) {
      btn.disabled = false;
      showNotice(err.message, "error");
    });
  });

  el("ps-playit-stop-btn").addEventListener("click", function () {
    var btn = el("ps-playit-stop-btn");
    btn.disabled = true;
    apiPost("/api/tunnel/playit/stop", {}).then(function (data) {
      renderPublicShare(data.public_share);
      showNotice("playit.gg stopped.", "");
    }).catch(function (err) {
      showNotice(err.message, "error");
    });
  });

  el("ps-claim-copy-btn").addEventListener("click", function () {
    copyDnsValue(el("ps-claim-url").textContent || "", el("ps-claim-copy-btn"), "Copy", "Copied playit.gg claim link.");
  });
  el("ps-claim-open-btn").addEventListener("click", function () {
    var u = el("ps-claim-url").textContent || "";
    if (u && u !== "—") {
      window.open(u, "_blank", "noopener,noreferrer");
    }
  });

  el("ps-mcxbox-install-btn").addEventListener("click", function () {
    var btn = el("ps-mcxbox-install-btn");
    btn.disabled = true;
    showNotice("Downloading SHA-512 verified MCXboxBroadcast...", "");
    apiPost("/api/tunnel/mcxbox/install", {}).then(function (data) {
      renderPublicShare(data.public_share);
      var fn = (data.result && data.result.filename) || "MCXboxBroadcastExtension.jar";
      showNotice("Installed " + fn + ". Restart the server once to get the Microsoft link code.", "ok");
    }).catch(function (err) {
      showNotice(err.message, "error");
    }).finally(function () {
      btn.disabled = false;
    });
  });

  el("ps-mcxbox-copy-btn").addEventListener("click", function () {
    copyDnsValue(el("ps-mcxbox-code").textContent || "", el("ps-mcxbox-copy-btn"), "Copy Code", "Copied Microsoft device code.");
  });
  el("ps-mcxbox-open-btn").addEventListener("click", function () {
    if (state.mcxboxDeviceUrl) {
      window.open(state.mcxboxDeviceUrl, "_blank", "noopener,noreferrer");
    }
  });

  el("ps-geyser-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var endpoint = el("ps-udp-endpoint").value.trim();
    var wrPort = Number(el("ps-webrtc-port").value || 19133);
    if (!endpoint) {
      showNotice("Enter your playit.gg UDP host:port first.", "warn");
      return;
    }
    var btn = el("ps-geyser-apply-btn");
    btn.disabled = true;
    apiPost("/api/tunnel/geyser-nxs", {
      playit_udp_endpoint: endpoint,
      webrtc_port: wrPort
    }).then(function (data) {
      renderPublicShare(data.public_share);
      showNotice("Geyser updated for Warden NXS + hidden IP. Restart server once to apply.", "ok");
    }).catch(function (err) {
      showNotice(err.message, "error");
    }).finally(function () {
      btn.disabled = false;
    });
  });

  el("ps-warden-copy-btn").addEventListener("click", function () {
    copyDnsValue(el("ps-warden-url").textContent || "", el("ps-warden-copy-btn"), "Copy", "Copied Warden link.");
  });
  el("ps-warden-open-btn").addEventListener("click", function () {
    if (state.wardenUrl) {
      window.open(state.wardenUrl, "_blank", "noopener,noreferrer");
    }
  });

  el("ps-harden-btn").addEventListener("click", function () {
    var btn = el("ps-harden-btn");
    btn.disabled = true;
    apiPost("/api/tunnel/harden", {}).then(function (data) {
      renderPublicShare(data.public_share);
      var a = data.security_audit || {};
      showNotice("Security hardening enforced (" + a.score + "/" + a.max_score + ").", "ok");
    }).catch(function (err) {
      showNotice(err.message, "error");
    }).finally(function () {
      btn.disabled = false;
    });
  });

  el("ps-invite-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var btn = el("ps-invite-btn");
    btn.disabled = true;
    apiPost("/api/tunnel/invite", {
      server_name: el("ps-inv-name").value.trim() || "Minecraft Server",
      java_address: el("ps-inv-java").value.trim(),
      bedrock_address: el("ps-inv-bedrock").value.trim(),
      bedrock_port: Number(el("ps-inv-port").value || 19132),
      xbox_gamertag: el("ps-inv-xbox").value.trim()
    }).then(function (inv) {
      state.lastInvite = inv;
      el("ps-invite-results").classList.remove("hidden");
      el("ps-invite-text").value = inv.copy_text || "";
      if (inv.bedrock_uri) {
        el("ps-invite-uri-wrap").classList.remove("hidden");
        el("ps-invite-uri").textContent = inv.bedrock_uri;
      } else {
        el("ps-invite-uri-wrap").classList.add("hidden");
      }
      showNotice("Friend invite generated.", "ok");
    }).catch(function (err) {
      showNotice(err.message, "error");
    }).finally(function () {
      btn.disabled = false;
    });
  });

  el("ps-invite-copy-text-btn").addEventListener("click", function () {
    copyDnsValue(el("ps-invite-text").value || "", el("ps-invite-copy-text-btn"), "Copy Invite Message", "Copied invite message.");
  });
  el("ps-invite-copy-uri-btn").addEventListener("click", function () {
    copyDnsValue(el("ps-invite-uri").textContent || "", el("ps-invite-copy-uri-btn"), "Copy URI", "Copied 1-tap Bedrock URI.");
  });
  el("ps-invite-download-btn").addEventListener("click", function () {
    var inv = state.lastInvite;
    if (!inv || !inv.invite_html) { return; }
    var blob = new Blob([inv.invite_html], { type: "text/html;charset=utf-8" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = "invite.html";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    window.setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
    showNotice("Downloaded invite.html.", "ok");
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
  el("fb-copy-java").addEventListener("click", function () {
    var v = el("fb-lan-java").textContent || "";
    if (navigator.clipboard && v && v !== "—") {
      navigator.clipboard.writeText(v).then(function () {
        showNotice("Copied Java LAN address.", "ok");
      }).catch(function () {});
    }
  });
  el("fb-copy-bedrock").addEventListener("click", function () {
    var v = el("fb-lan-bedrock").textContent || "";
    if (navigator.clipboard && v && v !== "—") {
      navigator.clipboard.writeText(v).then(function () {
        showNotice("Copied Bedrock LAN address.", "ok");
      }).catch(function () {});
    }
  });

  function copyDnsValue(value, btn, defaultLabel, noticeMsg) {
    if (!value) { return; }
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      navigator.clipboard.writeText(String(value)).then(function () {
        btn.textContent = "Copied";
        showNotice(noticeMsg, "ok");
        window.setTimeout(function () {
          btn.textContent = defaultLabel;
        }, 1200);
      }).catch(function () {
        showNotice("Clipboard write failed. Select and copy manually.", "warn");
      });
    } else {
      showNotice("Clipboard API unavailable. Select and copy manually.", "warn");
    }
  }

  function makeDnsCopyField(label, value, copyLabel) {
    var wrap = make("div", "dns-kv");
    var left = make("div", "dns-kv-left");
    left.appendChild(make("span", "dns-kv-key", label));
    left.appendChild(make("code", "dns-kv-val mono", value));
    wrap.appendChild(left);
    var btn = make("button", "btn btn-compact btn-secondary", copyLabel);
    btn.type = "button";
    btn.addEventListener("click", function () {
      copyDnsValue(value, btn, copyLabel, "Copied " + label + ".");
    });
    wrap.appendChild(btn);
    return wrap;
  }

  function renderDnsPlan(plan) {
    var box = el("dns-plan-results");
    var badge = el("dns-status-badge");
    var upstreamNote = el("dns-upstream-note");
    var connectList = el("dns-connect-list");
    var recordsList = el("dns-records-list");
    var warningsList = el("dns-warnings-list");

    box.classList.remove("hidden");
    badge.className = "badge badge-ok";
    badge.textContent = plan.provider || "ready";

    var up = plan.upstream_resolution || {};
    upstreamNote.textContent = up.note || ("Target: " + (up.host || "—") + (up.port ? (":" + up.port) : ""));

    clearNode(connectList);
    if (plan.java_connect) {
      var jr = make("div", "kv-row");
      jr.appendChild(make("span", "kv-key", "Java Connect Address"));
      jr.appendChild(make("span", "kv-val mono", plan.java_connect));
      connectList.appendChild(jr);
    }
    if (plan.bedrock_connect) {
      var br = make("div", "kv-row");
      br.appendChild(make("span", "kv-key", "Bedrock Connect Address"));
      br.appendChild(make("span", "kv-val mono", plan.bedrock_connect));
      connectList.appendChild(br);
    }

    clearNode(recordsList);
    (plan.records || []).forEach(function (rec) {
      var row = make("div", "dns-record-row");
      var head = make("div", "dns-record-head");
      var left = make("div", "addon-head");
      left.appendChild(make("span", "badge badge-ok mono", rec.type || "DNS"));
      left.appendChild(make("span", null, rec.purpose || "Record"));
      if (rec.priority !== null && rec.priority !== undefined) {
        left.appendChild(make("span", "badge badge-subtle mono", "PRI " + rec.priority));
      }
      if (rec.ttl) {
        left.appendChild(make("span", "badge badge-subtle mono", "TTL " + rec.ttl));
      }
      if (rec.proxy_status && rec.proxy_status !== "N/A") {
        left.appendChild(make("span", "badge badge-warn", rec.proxy_status));
      }
      head.appendChild(left);
      row.appendChild(head);

      var fields = make("div", "dns-record-fields");
      fields.appendChild(makeDnsCopyField("Host", String(rec.display_host || rec.host || ""), "Copy Host"));
      fields.appendChild(makeDnsCopyField("Answer", String(rec.answer || ""), "Copy Answer"));
      if (rec.target && String(rec.target) !== String(rec.answer || "")) {
        fields.appendChild(makeDnsCopyField("Target", String(rec.target), "Copy Target"));
      }
      row.appendChild(fields);
      if (rec.note) {
        row.appendChild(make("div", "muted small-inline", rec.note));
      }
      recordsList.appendChild(row);
    });

    clearNode(warningsList);
    var warnings = plan.warnings || [];
    if (warnings.length === 0) {
      warningsList.classList.add("hidden");
    } else {
      warningsList.classList.remove("hidden");
      warnings.forEach(function (w) {
        warningsList.appendChild(make("div", "notice notice-warn", w));
      });
    }
  }

  function renderDnsVerify(result) {
    var box = el("dns-verify-results");
    var badge = el("dns-verify-badge");
    var list = el("dns-verify-checks");
    box.classList.remove("hidden");

    if (result.ok) {
      badge.className = "badge badge-ok";
      badge.textContent = "PASS";
    } else {
      badge.className = "badge badge-error";
      badge.textContent = "FAIL";
    }

    clearNode(list);
    if (result.summary) {
      var sumRow = make("div", "list-row");
      sumRow.appendChild(make("span", "mono", result.summary));
      list.appendChild(sumRow);
    }
    (result.checks || []).forEach(function (chk) {
      var row = make("div", "list-row");
      var left = make("div", "addon-meta");
      var head = make("div", "addon-head");
      head.appendChild(make("span", chk.ok ? "badge badge-ok" : "badge badge-error", chk.ok ? "PASS" : "FAIL"));
      head.appendChild(make("span", null, chk.name || "Check"));
      left.appendChild(head);
      if (chk.detail) {
        left.appendChild(make("div", "addon-desc mono", chk.detail));
      }
      row.appendChild(left);
      list.appendChild(row);
    });
  }

  el("dns-plan-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var btn = el("dns-generate-btn");
    btn.disabled = true;
    var payload = {
      custom_domain: el("dns-custom-domain").value.trim(),
      java_endpoint: el("dns-java-endpoint").value.trim(),
      bedrock_endpoint: el("dns-bedrock-endpoint").value.trim(),
      provider: el("dns-provider").value || "name.com"
    };
    apiPost("/api/tunnel/dns-plan", payload).then(function (plan) {
      state.lastDnsPlan = plan;
      renderDnsPlan(plan);
      showNotice("Generated free DNS records for " + (plan.custom_domain || "custom domain") + ".", "ok");
    }).catch(function (err) {
      showNotice(err.message, "error");
    }).finally(function () {
      btn.disabled = false;
    });
  });

  el("dns-verify-btn").addEventListener("click", function () {
    var domain = el("dns-custom-domain").value.trim();
    if (!domain) {
      showNotice("Enter your custom domain (e.g. play.example.com) first.", "warn");
      return;
    }
    var btn = el("dns-verify-btn");
    btn.disabled = true;
    var payload = { custom_domain: domain };
    var last = state.lastDnsPlan;
    if (last && String(last.custom_domain || "").toLowerCase() === domain.toLowerCase()) {
      var up = last.upstream_resolution || {};
      if (up.host) { payload.expected_java_host = up.host; }
      if (up.port) { payload.expected_java_port = up.port; }
      var recs = last.records || [];
      recs.forEach(function (r) {
        if (r.type === "CNAME" && r.fqdn) {
          payload.bedrock_domain = r.fqdn;
        }
      });
    }
    apiPost("/api/tunnel/dns-verify", payload).then(function (res) {
      renderDnsVerify(res);
      showNotice(res.summary || "Live DNS check complete.", res.ok ? "ok" : "warn");
    }).catch(function (err) {
      showNotice(err.message, "error");
    }).finally(function () {
      btn.disabled = false;
    });
  });

  // Initial load + gentle poll
  loadOverview();
  state.pollTimer = window.setInterval(function () {
    if (state.activeView === "overview") {
      loadOverview();
    } else if (state.activeView === "console") {
      pollConsole();
    } else if (state.activeView === "tunnel" && state.publicShare && state.publicShare.playit && state.publicShare.playit.running) {
      loadPublicShare();
    }
  }, 2000);
})();
