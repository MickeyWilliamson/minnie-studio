/* Minnie Primal Memphis Studio — zero-dependency loopback UI */
(() => {
  "use strict";

  const DEFAULT_NODE_POS = {
    pi: { x: 0.16, y: 0.18 },
    pc: { x: 0.84, y: 0.18 },
    hub: { x: 0.50, y: 0.46 },
    memory: { x: 0.18, y: 0.80 },
    tasks: { x: 0.50, y: 0.84 },
    obsidian: { x: 0.82, y: 0.80 },
  };

  const state = {
    activeTab: "nodes",
    activeConvId: null,
    conversations: [],
    health: null,
    sending: false,
    obsidianStatus: null,
    obsidianEnabled: false,
    memCounts: { approved: 0, proposed: 0 },
    taskCounts: { pending: 0, waiting: 0, done: 0, total: 0 },
    selectedNode: "hub",
    nodePos: JSON.parse(JSON.stringify(DEFAULT_NODE_POS)),
  };

  const $ = (id) => document.getElementById(id);

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  let toastTimer = null;
  function showToast(msg) {
    const toast = $("toast");
    toast.textContent = msg;
    toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toast.hidden = true;
    }, 3200);
  }

  async function api(path, options = {}) {
    const opts = { ...options };
    if (opts.body && typeof opts.body !== "string") {
      opts.headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
      opts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(path, opts);
    const data = await resp.json().catch(() => ({}));
    return { status: resp.status, ok: resp.ok, data };
  }

  function formatTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
  }

  /* ---------- SAFE DOM MARKDOWN RENDERER (ZERO innerHTML) ---------- */
  function appendInlineMarkdown(parent, text) {
    const tokenRe = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)/g;
    let last = 0;
    let match;
    while ((match = tokenRe.exec(text)) !== null) {
      if (match.index > last) {
        parent.appendChild(document.createTextNode(text.slice(last, match.index)));
      }
      const tok = match[0];
      if (tok.startsWith("`")) {
        parent.appendChild(el("code", null, tok.slice(1, -1)));
      } else if (tok.startsWith("**")) {
        parent.appendChild(el("strong", null, tok.slice(2, -2)));
      } else if (tok.startsWith("*")) {
        parent.appendChild(el("em", null, tok.slice(1, -1)));
      }
      last = tokenRe.lastIndex;
    }
    if (last < text.length) {
      parent.appendChild(document.createTextNode(text.slice(last)));
    }
  }

  function renderMarkdownInto(container, rawText) {
    container.replaceChildren();
    const text = String(rawText || "").replace(/\r\n/g, "\n");
    if (!text.trim()) return;

    const lines = text.split("\n");
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];

      // Fenced code block
      if (line.trim().startsWith("```")) {
        const lang = line.trim().slice(3).trim() || "code";
        const codeLines = [];
        i += 1;
        while (i < lines.length && !lines[i].trim().startsWith("```")) {
          codeLines.push(lines[i]);
          i += 1;
        }
        i += 1; // skip closing fence
        const codeStr = codeLines.join("\n");
        const wrap = el("div", "md-code-wrap");
        const bar = el("div", "md-code-bar");
        bar.appendChild(el("span", null, lang.toUpperCase()));
        const copyBtn = el("button", "md-copy-btn", "Copy");
        copyBtn.type = "button";
        copyBtn.addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText(codeStr);
            copyBtn.textContent = "Copied!";
            setTimeout(() => (copyBtn.textContent = "Copy"), 1500);
          } catch {
            showToast("Could not access clipboard");
          }
        });
        bar.appendChild(copyBtn);
        wrap.appendChild(bar);
        wrap.appendChild(el("pre", "md-pre", codeStr));
        container.appendChild(wrap);
        continue;
      }

      // Blank line
      if (!line.trim()) {
        i += 1;
        continue;
      }

      // Heading
      const hMatch = line.match(/^(#{1,3})\s+(.+)$/);
      if (hMatch) {
        const level = Math.min(4, hMatch[1].length + 2);
        const h = el(`h${level}`, "md-h");
        appendInlineMarkdown(h, hMatch[2].trim());
        container.appendChild(h);
        i += 1;
        continue;
      }

      // Unordered list
      if (/^\s*[-*]\s+/.test(line)) {
        const ul = el("ul", "md-list");
        while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
          const li = el("li");
          appendInlineMarkdown(li, lines[i].replace(/^\s*[-*]\s+/, ""));
          ul.appendChild(li);
          i += 1;
        }
        container.appendChild(ul);
        continue;
      }

      // Ordered list
      if (/^\s*\d+\.\s+/.test(line)) {
        const ol = el("ol", "md-list");
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          const li = el("li");
          appendInlineMarkdown(li, lines[i].replace(/^\s*\d+\.\s+/, ""));
          ol.appendChild(li);
          i += 1;
        }
        container.appendChild(ol);
        continue;
      }

      // Paragraph
      const pLines = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !lines[i].trim().startsWith("```") &&
        !/^(#{1,3})\s+/.test(lines[i]) &&
        !/^\s*[-*]\s+/.test(lines[i]) &&
        !/^\s*\d+\.\s+/.test(lines[i])
      ) {
        pLines.push(lines[i]);
        i += 1;
      }
      const p = el("p", "md-p");
      pLines.forEach((pl, idx) => {
        if (idx > 0) p.appendChild(document.createElement("br"));
        appendInlineMarkdown(p, pl);
      });
      container.appendChild(p);
    }
  }

  /* ---------- THEME (BRIGHT MEMPHIS DEFAULT) ---------- */
  function initTheme() {
    const saved = localStorage.getItem("minnie-theme");
    if (saved === "dark" || saved === "light") {
      document.documentElement.dataset.theme = saved;
    }
    $("btn-theme").addEventListener("click", () => {
      const current = document.documentElement.dataset.theme || "light";
      const next = current === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      localStorage.setItem("minnie-theme", next);
      showToast(next === "dark" ? "Obsidian Deep dark theme" : "Primal Memphis bright theme");
    });
  }

  /* ---------- TABS ---------- */
  function switchTab(tabName) {
    const prevTab = state.activeTab;
    state.activeTab = tabName;
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      const active = btn.dataset.tab === tabName;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    document.querySelectorAll(".panel").forEach((panel) => {
      const active = panel.id === `panel-${tabName}`;
      panel.classList.toggle("is-active", active);
      panel.hidden = !active;
    });
    if (prevTab === "terrarium" && tabName !== "terrarium" && window.MinnieTerrarium) {
      window.MinnieTerrarium.deactivate();
    }
    if (tabName === "nodes") {
      refreshAllOverview(true);
    }
    if (tabName === "terrarium" && window.MinnieTerrarium) {
      refreshAllOverview(true).then(() => window.MinnieTerrarium.activate());
    }
    if (tabName === "memory") loadMemories();
    if (tabName === "tasks") loadTasks();
    if (tabName === "obsidian") loadObsidian();
  }

  /* ---------- LIVE STUDIO NODE MAP ---------- */
  function getNodeSpecs() {
    const eps = (state.health && state.health.endpoints) || {};
    const pi = eps.pi || {};
    const pc = eps.pc || {};
    const obs = state.obsidianStatus || {};

    return [
      {
        id: "hub",
        tag: "ROUTER HUB",
        accent: "accent-hub",
        pillClass: "pill-blue",
        title: "Minnie Studio",
        sub: `${state.conversations.length} saved chats · SQLite`,
        online: Boolean(state.health && state.health.ready),
        edgeColor: "#05070E",
        stats: [
          ["Overall Status", (state.health && state.health.status) || "checking"],
          ["Saved Conversations", String(state.conversations.length)],
          ["Storage", "SQLite (WAL mode)"],
        ],
        actions: [
          {
            label: "Open Chat",
            cls: "btn btn-primary",
            fn: () => switchTab("chat"),
          },
          {
            label: "Quick Relay: Pi → PC",
            cls: "btn btn-yellow",
            fn: () => {
              $("chat-mode").value = "relay_pi_pc";
              switchTab("chat");
              $("chat-input").focus();
            },
          },
          {
            label: "↻ Probe All Endpoints",
            cls: "btn btn-secondary",
            fn: () => refreshAllOverview(false),
          },
        ],
      },
      {
        id: "pi",
        tag: pi.ok ? "PI · ONLINE" : "PI · OFFLINE",
        accent: pi.ok ? "accent-green" : "accent-red",
        pillClass: pi.ok ? "pill-ok" : "pill-danger",
        title: "Pi Ollama",
        sub: pi.ok ? `${pi.resolved_model || pi.configured_model} · ${pi.latency_ms}ms` : "Required local model",
        online: Boolean(pi.ok),
        edgeColor: pi.ok ? "#22E57A" : "#FF3347",
        stats: [
          ["State", pi.ok ? "Online (Always-on)" : "Offline"],
          ["Model", pi.resolved_model || pi.configured_model || "—"],
          ["Latency", pi.ok ? `${pi.latency_ms} ms` : "—"],
          ["Endpoint", pi.base_url || "http://127.0.0.1:11434"],
        ],
        actions: [
          {
            label: "Chat with Pi",
            cls: "btn btn-green",
            fn: () => {
              $("chat-mode").value = "pi";
              switchTab("chat");
              $("chat-input").focus();
            },
          },
          {
            label: "↻ Check Pi Health",
            cls: "btn btn-secondary",
            fn: () => refreshAllOverview(false),
          },
        ],
      },
      {
        id: "pc",
        tag: pc.ok ? "PC · ONLINE" : "PC · OPTIONAL",
        accent: pc.ok ? "accent-blue" : "accent-yellow",
        pillClass: pc.ok ? "pill-blue" : "pill-warn",
        title: "PC LM Studio",
        sub: pc.ok ? `${pc.resolved_model || pc.configured_model} · ${pc.latency_ms}ms` : "Optional · Offline",
        online: Boolean(pc.ok),
        edgeColor: pc.ok ? "#1A8CFF" : "#FFD91A",
        stats: [
          ["State", pc.ok ? (pc.recovered ? "Online (Recovered)" : "Online") : "Offline (Optional)"],
          ["Model", pc.resolved_model || pc.configured_model || "auto"],
          ["Latency", pc.ok ? `${pc.latency_ms} ms` : "—"],
          ["Policy", "Direct calls never silently reroute"],
        ],
        actions: [
          {
            label: "Chat with PC",
            cls: "btn btn-primary",
            fn: () => {
              $("chat-mode").value = "pc";
              switchTab("chat");
              $("chat-input").focus();
            },
          },
          {
            label: "↻ Check PC Connection",
            cls: "btn btn-secondary",
            fn: () => refreshAllOverview(false),
          },
        ],
      },
      {
        id: "memory",
        tag: "MEMORY",
        accent: "accent-yellow",
        pillClass: "pill-warn",
        title: "Hybrid Memory",
        sub: `${state.memCounts.approved} approved · ${state.memCounts.proposed} proposed`,
        online: true,
        edgeColor: "#FFD91A",
        stats: [
          ["Approved Memories", String(state.memCounts.approved)],
          ["Proposed (Waiting)", String(state.memCounts.proposed)],
          ["Prompt Injection", "Approved only"],
        ],
        actions: [
          {
            label: "Open Memory Manager",
            cls: "btn btn-yellow",
            fn: () => switchTab("memory"),
          },
          {
            label: `Review Proposed (${state.memCounts.proposed})`,
            cls: "btn btn-secondary",
            fn: () => {
              $("mem-filter-status").value = "proposed";
              switchTab("memory");
            },
          },
        ],
      },
      {
        id: "tasks",
        tag: "TASK QUEUE",
        accent: "accent-orange",
        pillClass: "pill-orange",
        title: "Task Queue",
        sub: `${state.taskCounts.pending} pending · ${state.taskCounts.waiting} wait-PC`,
        online: true,
        edgeColor: "#FF8A00",
        stats: [
          ["Pending", String(state.taskCounts.pending)],
          ["Waiting for PC", String(state.taskCounts.waiting)],
          ["Completed", String(state.taskCounts.done)],
        ],
        actions: [
          {
            label: "▶ Run Next Eligible Task",
            cls: "btn btn-orange",
            fn: async () => {
              await handleRunNextTask();
              await refreshAllOverview(true);
            },
          },
          {
            label: "Open Task Queue",
            cls: "btn btn-secondary",
            fn: () => switchTab("tasks"),
          },
        ],
      },
      {
        id: "obsidian",
        tag: obs.enabled && obs.exists ? "VAULT · LIVE" : "VAULT · OFF",
        accent: "accent-purple",
        pillClass: obs.enabled && obs.exists ? "pill-purple" : "pill-muted",
        title: "Obsidian Vault",
        sub:
          obs.enabled && obs.exists
            ? `${obs.note_count} notes · ${obs.minnie_note_count} in ${obs.minnie_subdir}/`
            : "Not configured",
        online: Boolean(obs.enabled && obs.exists),
        edgeColor: "#C83DFF",
        stats: [
          ["Status", obs.enabled && obs.exists ? "Connected" : "Disabled / Missing"],
          ["Vault Notes (Read-Only)", String(obs.note_count || 0)],
          ["Minnie/ Notes (Writable)", String(obs.minnie_note_count || 0)],
        ],
        actions: [
          {
            label: "Open Obsidian Browser",
            cls: "btn btn-purple",
            fn: () => switchTab("obsidian"),
          },
        ],
      },
    ];
  }

  function renderNodeInspector(specs) {
    const spec = specs.find((s) => s.id === state.selectedNode) || specs[0];
    const badge = $("insp-badge");
    badge.className = `pill ${spec.pillClass}`;
    badge.textContent = spec.tag;
    $("insp-title").textContent = spec.title;
    $("insp-subtitle").textContent = spec.sub;

    const statsBox = $("insp-stats");
    statsBox.replaceChildren();
    for (const [k, v] of spec.stats) {
      const row = el("div", "stat-row");
      row.appendChild(el("span", "meta-text", k));
      row.appendChild(el("strong", null, v));
      statsBox.appendChild(row);
    }

    const actBox = $("insp-actions");
    actBox.replaceChildren();
    for (const act of spec.actions) {
      const btn = el("button", act.cls, act.label);
      btn.type = "button";
      btn.addEventListener("click", act.fn);
      actBox.appendChild(btn);
    }
  }

  function drawNodeEdges(specs) {
    const wrap = $("node-canvas-wrap");
    const svg = $("node-edges-svg");
    if (!wrap || !svg) return;
    const rect = wrap.getBoundingClientRect();
    const w = Math.max(rect.width, 320);
    const h = Math.max(rect.height, 360);
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
    svg.replaceChildren();

    const hubPos = state.nodePos.hub;
    const hx = hubPos.x * w;
    const hy = hubPos.y * h;

    for (const spec of specs) {
      if (spec.id === "hub") continue;
      const p = state.nodePos[spec.id];
      const tx = p.x * w;
      const ty = p.y * h;
      const mx = (hx + tx) / 2;
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", `M ${hx} ${hy} C ${mx} ${hy}, ${mx} ${ty}, ${tx} ${ty}`);
      path.setAttribute(
        "class",
        `edge-line ${spec.online ? "edge-active" : "edge-offline"}`
      );
      path.setAttribute("stroke", spec.edgeColor);
      svg.appendChild(path);
    }
  }

  function renderNodeMap() {
    const wrap = $("node-canvas-wrap");
    const layer = $("node-layer");
    if (!wrap || !layer) return;

    const specs = getNodeSpecs();
    const rect = wrap.getBoundingClientRect();
    const w = Math.max(rect.width, 320);
    const h = Math.max(rect.height, 360);

    layer.replaceChildren();
    for (const spec of specs) {
      const pos = state.nodePos[spec.id];
      const card = el(
        "div",
        `studio-node${state.selectedNode === spec.id ? " is-selected" : ""}`
      );
      card.dataset.nodeId = spec.id;
      const leftPx = Math.max(10, Math.min(w - 206, pos.x * w - 98));
      const topPx = Math.max(10, Math.min(h - 92, pos.y * h - 42));
      card.style.left = `${leftPx}px`;
      card.style.top = `${topPx}px`;

      const top = el("div", `node-top ${spec.accent}`);
      top.appendChild(el("span", null, spec.tag));
      top.appendChild(el("span", "dot"));
      card.appendChild(top);

      const body = el("div", "node-body");
      body.appendChild(el("div", "node-title", spec.title));
      body.appendChild(el("div", "node-sub", spec.sub));
      card.appendChild(body);

      // Drag & click handling
      card.addEventListener("pointerdown", (ev) => {
        state.selectedNode = spec.id;
        renderNodeInspector(specs);
        document.querySelectorAll(".studio-node").forEach((n) => {
          n.classList.toggle("is-selected", n.dataset.nodeId === spec.id);
        });

        const startX = ev.clientX;
        const startY = ev.clientY;
        const origLeft = parseFloat(card.style.left);
        const origTop = parseFloat(card.style.top);
        card.setPointerCapture(ev.pointerId);

        const onMove = (mEv) => {
          const r = wrap.getBoundingClientRect();
          const nl = Math.max(8, Math.min(r.width - 204, origLeft + (mEv.clientX - startX)));
          const nt = Math.max(8, Math.min(r.height - 90, origTop + (mEv.clientY - startY)));
          card.style.left = `${nl}px`;
          card.style.top = `${nt}px`;
          state.nodePos[spec.id] = {
            x: (nl + 98) / Math.max(r.width, 1),
            y: (nt + 42) / Math.max(r.height, 1),
          };
          drawNodeEdges(specs);
        };

        const onUp = () => {
          card.removeEventListener("pointermove", onMove);
          card.removeEventListener("pointerup", onUp);
          card.removeEventListener("pointercancel", onUp);
        };

        card.addEventListener("pointermove", onMove);
        card.addEventListener("pointerup", onUp);
        card.addEventListener("pointercancel", onUp);
      });

      layer.appendChild(card);
    }

    drawNodeEdges(specs);
    renderNodeInspector(specs);
  }

  /* ---------- HEALTH & OVERVIEW ---------- */
  async function refreshHealth(quiet = false) {
    const pills = $("endpoint-pills");
    const overall = $("overall-pill");
    const nodesOverall = $("nodes-overall-pill");
    try {
      const { data } = await api("/health");
      state.health = data;
      pills.replaceChildren();
      const endpoints = data.endpoints || {};
      for (const [name, info] of Object.entries(endpoints)) {
        const cls = info.ok
          ? name === "pc"
            ? "pill pill-blue"
            : "pill pill-ok"
          : info.optional
            ? "pill pill-warn"
            : "pill pill-danger";
        const pill = el("span", cls);
        pill.appendChild(el("span", "dot"));
        const statusWord = info.ok
          ? info.recovered
            ? "recovered"
            : `${info.latency_ms}ms`
          : info.optional
            ? "offline (opt)"
            : "offline";
        pill.appendChild(document.createTextNode(`${name.toUpperCase()}: ${statusWord}`));
        pill.title = info.ok
          ? `${info.label} · Model: ${info.resolved_model || info.configured_model}`
          : `${info.label} · ${(info.error && info.error.message) || "Unavailable"}`;
        pills.appendChild(pill);
      }

      const setOverall = (node) => {
        if (!node) return;
        if (data.status === "ok") {
          node.className = "pill pill-ok";
          node.textContent = "All models ready";
        } else if (data.status === "degraded") {
          node.className = "pill pill-warn";
          node.textContent = "Pi ready · PC offline";
        } else {
          node.className = "pill pill-danger";
          node.textContent = "Required model offline";
        }
      };
      setOverall(overall);
      setOverall(nodesOverall);

      if (!quiet) showToast("Health status refreshed");
    } catch {
      pills.replaceChildren(el("span", "pill pill-danger", "Router unreachable"));
      overall.className = "pill pill-danger";
      overall.textContent = "Disconnected";
      if (nodesOverall) {
        nodesOverall.className = "pill pill-danger";
        nodesOverall.textContent = "Disconnected";
      }
    }
  }

  async function refreshAllOverview(quiet = true) {
    await Promise.all([
      refreshHealth(quiet),
      loadConversations(),
      updateBadgesAndCounts(),
      fetchObsidianStatusOnly(),
    ]);
    if (state.activeTab === "nodes") {
      renderNodeMap();
    }
    if (state.activeTab === "terrarium" && window.MinnieTerrarium) {
      window.MinnieTerrarium.refresh();
    }
  }

  async function fetchObsidianStatusOnly() {
    try {
      const { ok, data } = await api("/obsidian/status");
      if (ok) {
        state.obsidianStatus = data;
        state.obsidianEnabled = Boolean(data.enabled && data.exists);
      }
    } catch {
      // ignore
    }
  }

  /* ---------- CONVERSATIONS & CHAT ---------- */
  async function loadConversations() {
    const list = $("conversation-list");
    const { ok, data } = await api("/conversations");
    if (!ok) {
      list.replaceChildren(el("p", "empty-hint", "Failed to load conversations."));
      return;
    }
    state.conversations = data.conversations || [];
    list.replaceChildren();
    if (state.conversations.length === 0) {
      list.appendChild(el("p", "empty-hint", "No saved conversations yet."));
      return;
    }
    for (const conv of state.conversations) {
      const btn = el("button", `conv-item${conv.id === state.activeConvId ? " is-active" : ""}`);
      btn.type = "button";
      btn.appendChild(el("span", "conv-item-title", conv.title || conv.id));
      btn.appendChild(
        el("span", "conv-item-meta", `${conv.message_count} msgs · ${formatTime(conv.updated_at)}`)
      );
      btn.addEventListener("click", () => openConversation(conv.id));
      list.appendChild(btn);
    }
  }

  async function openConversation(convId) {
    const { ok, data } = await api(`/conversations/${encodeURIComponent(convId)}`);
    if (!ok) {
      showToast(data.error || "Could not open conversation");
      return;
    }
    state.activeConvId = data.id;
    $("chat-title").textContent = data.title || data.id;
    $("chat-id-label").textContent = `ID: ${data.id}`;
    renderMessages(data.messages || []);
    await loadConversations();
  }

  function startNewChat() {
    state.activeConvId = null;
    $("chat-title").textContent = "New conversation";
    $("chat-id-label").textContent = "Not saved yet — send a message to start";
    const box = $("chat-messages");
    box.replaceChildren();
    const card = el("div", "welcome-card");
    card.appendChild(el("h3", null, "New conversation"));
    card.appendChild(
      el(
        "p",
        null,
        "Pick Pi, PC, or a relay mode below. Direct PC requests fail clearly if PC is offline instead of silently switching to Pi."
      )
    );
    box.appendChild(card);
    loadConversations();
    $("chat-input").focus();
  }

  function renderMessages(messages) {
    const box = $("chat-messages");
    box.replaceChildren();
    if (!messages.length) {
      box.appendChild(el("p", "empty-hint", "No messages in this conversation yet."));
      return;
    }
    for (const msg of messages) {
      const isErr = msg.role === "error" || Boolean(msg.error);
      const isUser = msg.role === "user";
      const cls = isErr ? "msg msg-error" : isUser ? "msg msg-user" : "msg msg-assistant";
      const card = el("article", cls);

      const head = el("div", "msg-head");
      const badges = el("div", "msg-badges");
      const senderLabel = msg.sender === "user" ? "You" : (msg.sender || "?").toUpperCase();
      const targetLabel = msg.target ? ` → ${msg.target.toUpperCase()}` : "";
      const pillCls =
        msg.sender === "pc" ? "pill pill-blue" : msg.sender === "pi" ? "pill pill-ok" : "pill pill-muted";
      badges.appendChild(el("span", pillCls, `${senderLabel}${targetLabel}`));
      if (msg.model) badges.appendChild(el("span", null, msg.model));
      if (msg.latency_ms !== null && msg.latency_ms !== undefined) {
        badges.appendChild(el("span", null, `${msg.latency_ms} ms`));
      }
      if (msg.relay_from) {
        badges.appendChild(el("span", "pill pill-warn", `relay from ${msg.relay_from}`));
      }
      head.appendChild(badges);
      head.appendChild(el("span", null, formatTime(msg.timestamp)));
      card.appendChild(head);

      if (isErr && msg.error) {
        card.appendChild(
          el("div", "msg-body", `Error (${msg.error.kind || "error"}): ${msg.error.message || ""}`)
        );
        if (msg.error.hint) {
          card.appendChild(el("div", "meta-text", msg.error.hint));
        }
        if (msg.sender === "pc") {
          const actions = el("div", "msg-actions");
          const switchBtn = el("button", "btn btn-green btn-sm", "Switch route to Pi");
          switchBtn.type = "button";
          switchBtn.addEventListener("click", () => {
            $("chat-mode").value = "pi";
            showToast("Route switched to Pi");
          });
          actions.appendChild(switchBtn);
          card.appendChild(actions);
        }
      } else {
        const body = el("div", "msg-body");
        if (isUser) {
          body.style.whiteSpace = "pre-wrap";
          body.textContent = msg.content || "";
        } else {
          renderMarkdownInto(body, msg.content || "");
        }
        card.appendChild(body);
        if (msg.content && msg.content.trim()) {
          const actions = el("div", "msg-actions");
          const saveMemBtn = el("button", "btn btn-yellow btn-sm", "+ Propose Memory");
          saveMemBtn.type = "button";
          saveMemBtn.addEventListener("click", async () => {
            const snippet = msg.content.trim().slice(0, 280);
            const res = await api("/memories", {
              method: "POST",
              body: {
                content: snippet,
                category: "note",
                status: "proposed",
                source_conv_id: state.activeConvId,
              },
            });
            if (res.ok) {
              showToast("Added to Proposed Memories for approval");
              updateBadgesAndCounts();
            } else {
              showToast(res.data.error || "Could not save memory");
            }
          });
          actions.appendChild(saveMemBtn);
          card.appendChild(actions);
        }
      }
      box.appendChild(card);
    }
    box.scrollTop = box.scrollHeight;
  }

  async function handleSendChat(ev) {
    ev.preventDefault();
    if (state.sending) return;
    const input = $("chat-input");
    const text = input.value.trim();
    if (!text) return;

    const mode = $("chat-mode").value;
    const btn = $("btn-send");
    const note = $("chat-status-note");

    state.sending = true;
    btn.disabled = true;
    btn.textContent = "Working…";
    note.textContent =
      mode === "pi"
        ? "Waiting for Pi Ollama (local CPU replies can take 10–60s)…"
        : mode === "pc"
          ? "Sending to Windows PC (LM Studio)…"
          : "Relaying between Pi and PC…";

    try {
      let res;
      if (mode === "pi" || mode === "pc") {
        res = await api("/send", {
          method: "POST",
          body: {
            to: mode,
            message: text,
            conversation_id: state.activeConvId,
          },
        });
      } else if (mode === "relay_pi_pc" || mode === "roundtrip_pi_pc") {
        res = await api("/relay", {
          method: "POST",
          body: {
            from: "pi",
            to: "pc",
            message: text,
            round_trip: mode === "roundtrip_pi_pc",
            conversation_id: state.activeConvId,
          },
        });
      } else {
        res = await api("/relay", {
          method: "POST",
          body: {
            from: "pc",
            to: "pi",
            message: text,
            round_trip: false,
            conversation_id: state.activeConvId,
          },
        });
      }

      if (res.data && res.data.conversation_id) {
        input.value = "";
        await openConversation(res.data.conversation_id);
      }
      if (!res.ok) {
        showToast((res.data.error && res.data.error.message) || res.data.error || "Request failed");
      } else if (res.data.recovered) {
        showToast(`${res.data.target.toUpperCase()} recovered and replied`);
      }
      await refreshHealth(true);
    } catch {
      showToast("Network error contacting local Minnie server");
    } finally {
      state.sending = false;
      btn.disabled = false;
      btn.textContent = "Send";
      note.textContent = "Direct PC requests never silently reroute to Pi.";
    }
  }

  /* ---------- MEMORY ---------- */
  async function loadMemories() {
    const status = $("mem-filter-status").value;
    const q = $("mem-search").value.trim();
    const params = new URLSearchParams({ status });
    if (q) params.set("q", q);

    const list = $("memory-list");
    const { ok, data } = await api(`/memories?${params.toString()}`);
    if (!ok) {
      list.replaceChildren(el("p", "empty-hint", data.error || "Failed to load memories."));
      return;
    }
    const items = data.memories || [];
    list.replaceChildren();
    if (!items.length) {
      list.appendChild(el("p", "empty-hint", "No memories match this filter."));
      return;
    }
    for (const mem of items) {
      const card = el("div", "item-card");
      const top = el("div", "item-card-top");
      const left = el("div", "msg-badges");
      const statusCls =
        mem.status === "approved"
          ? "pill pill-ok"
          : mem.status === "proposed"
            ? "pill pill-warn"
            : "pill pill-muted";
      left.appendChild(el("span", statusCls, mem.status));
      left.appendChild(el("span", "pill pill-muted", mem.category));
      for (const tag of mem.tags || []) {
        left.appendChild(el("span", "meta-text", `#${tag}`));
      }
      top.appendChild(left);
      top.appendChild(el("span", "meta-text", formatTime(mem.updated_at)));
      card.appendChild(top);

      card.appendChild(el("div", "msg-body", mem.content));

      const actions = el("div", "button-row");
      if (mem.status !== "approved") {
        const appBtn = el("button", "btn btn-green btn-sm", "Approve");
        appBtn.type = "button";
        appBtn.addEventListener("click", async () => {
          await api(`/memories/${encodeURIComponent(mem.id)}/approve`, { method: "POST", body: {} });
          showToast("Memory approved");
          loadMemories();
          updateBadgesAndCounts();
        });
        actions.appendChild(appBtn);
      }
      if (mem.status === "proposed") {
        const rejBtn = el("button", "btn btn-secondary btn-sm", "Reject");
        rejBtn.type = "button";
        rejBtn.addEventListener("click", async () => {
          await api(`/memories/${encodeURIComponent(mem.id)}/reject`, { method: "POST", body: {} });
          showToast("Memory archived");
          loadMemories();
          updateBadgesAndCounts();
        });
        actions.appendChild(rejBtn);
      }
      const delBtn = el("button", "btn btn-danger btn-sm", "Delete");
      delBtn.type = "button";
      delBtn.addEventListener("click", async () => {
        await api(`/memories/${encodeURIComponent(mem.id)}`, { method: "DELETE" });
        showToast("Memory deleted");
        loadMemories();
        updateBadgesAndCounts();
      });
      actions.appendChild(delBtn);
      card.appendChild(actions);
      list.appendChild(card);
    }
  }

  async function saveMemory(status) {
    const content = $("mem-content").value.trim();
    if (!content) return;
    const category = $("mem-category").value;
    const tags = $("mem-tags")
      .value.split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    const res = await api("/memories", {
      method: "POST",
      body: { content, category, status, tags },
    });
    if (res.ok) {
      $("mem-content").value = "";
      $("mem-tags").value = "";
      $("mem-filter-status").value = status;
      showToast(`Saved ${status} memory`);
      await loadMemories();
      await updateBadgesAndCounts();
    } else {
      showToast(res.data.error || "Could not save memory");
    }
  }

  /* ---------- TASKS ---------- */
  async function loadTasks() {
    const status = $("task-filter-status").value;
    const query = status && status !== "all" ? `?status=${encodeURIComponent(status)}` : "";
    const list = $("task-list");
    const { ok, data } = await api(`/tasks${query}`);
    if (!ok) {
      list.replaceChildren(el("p", "empty-hint", data.error || "Failed to load tasks."));
      return;
    }
    const items = data.tasks || [];
    list.replaceChildren();
    if (!items.length) {
      list.appendChild(el("p", "empty-hint", "No tasks in this view."));
      return;
    }
    for (const task of items) {
      const card = el("div", "item-card");
      const top = el("div", "item-card-top");
      const badges = el("div", "msg-badges");
      const stCls =
        task.status === "done"
          ? "pill pill-ok"
          : task.status === "waiting_for_pc" || task.status === "pending"
            ? "pill pill-warn"
            : task.status === "failed"
              ? "pill pill-danger"
              : "pill pill-muted";
      badges.appendChild(el("span", stCls, task.status));
      badges.appendChild(el("span", "pill pill-orange", `route: ${task.routing}`));
      if (task.used_endpoint) {
        badges.appendChild(el("span", "pill pill-blue", `ran on ${task.used_endpoint}`));
      }
      if (task.write_obsidian_note) {
        badges.appendChild(el("span", "meta-text", `→ Minnie/${task.write_obsidian_note}`));
      }
      top.appendChild(badges);
      top.appendChild(el("span", "meta-text", formatTime(task.updated_at)));
      card.appendChild(top);

      card.appendChild(el("strong", null, task.title));
      card.appendChild(el("div", "meta-text", task.prompt));

      if (task.result) {
        const resBox = el("div", "task-result");
        renderMarkdownInto(resBox, task.result);
        card.appendChild(resBox);
      }
      if (task.error && task.error.message) {
        card.appendChild(el("div", "meta-text", `Note: ${task.error.message}`));
      }

      if (task.status === "pending" || task.status === "waiting_for_pc") {
        const actions = el("div", "button-row");
        const cancelBtn = el("button", "btn btn-danger btn-sm", "Cancel");
        cancelBtn.type = "button";
        cancelBtn.addEventListener("click", async () => {
          await api(`/tasks/${encodeURIComponent(task.id)}/cancel`, { method: "POST", body: {} });
          showToast("Task cancelled");
          loadTasks();
          updateBadgesAndCounts();
        });
        actions.appendChild(cancelBtn);
        card.appendChild(actions);
      }
      list.appendChild(card);
    }
  }

  async function handleAddTask(ev) {
    ev.preventDefault();
    const title = $("task-title").value.trim();
    const prompt = $("task-prompt").value.trim();
    if (!title || !prompt) return;
    const routing = $("task-routing").value;
    const priority = parseInt($("task-priority").value || "0", 10) || 0;
    const write_obsidian_note = $("task-note").value.trim() || null;

    const res = await api("/tasks", {
      method: "POST",
      body: { title, prompt, routing, priority, write_obsidian_note },
    });
    if (res.ok) {
      $("task-title").value = "";
      $("task-prompt").value = "";
      $("task-note").value = "";
      showToast(`Queued task (${routing})`);
      await loadTasks();
      await updateBadgesAndCounts();
    } else {
      showToast(res.data.error || "Could not enqueue task");
    }
  }

  async function handleRunNextTask() {
    const btn = $("btn-run-next");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Running…";
    }
    try {
      const res = await api("/tasks/run-next", { method: "POST", body: {} });
      if (!res.ok) {
        showToast(res.data.error || "Failed to run task");
      } else if (!res.data.ran) {
        showToast(
          res.data.reason === "all_waiting_for_pc"
            ? "Queued PC tasks are waiting for PC to come online"
            : "No pending tasks to run"
        );
      } else {
        const t = res.data.task;
        showToast(`Task "${t.title}" → ${t.status}`);
      }
      await loadTasks();
      await updateBadgesAndCounts();
      await refreshHealth(true);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "▶ Run Next Task";
      }
    }
  }

  /* ---------- OBSIDIAN ---------- */
  async function loadObsidian() {
    const banner = $("obsidian-status-banner");
    const list = $("obsidian-note-list");
    const { ok, data } = await api("/obsidian/status");
    if (!ok) {
      banner.textContent = "Could not query Obsidian status.";
      return;
    }
    state.obsidianStatus = data;
    state.obsidianEnabled = Boolean(data.enabled && data.exists);
    $("btn-obs-write").disabled = !state.obsidianEnabled;

    banner.replaceChildren();
    if (!data.enabled) {
      banner.appendChild(
        el(
          "span",
          "meta-text",
          'Obsidian vault is not configured yet. Set "obsidian.vault_path" in config.json and restart the server.'
        )
      );
      banner.appendChild(el("span", "pill pill-muted", "Disabled"));
      list.replaceChildren(el("p", "empty-hint", "Vault not configured."));
      return;
    }
    if (!data.exists) {
      banner.appendChild(el("span", "meta-text", `Configured path not found: ${data.vault_path}`));
      banner.appendChild(el("span", "pill pill-danger", "Missing path"));
      list.replaceChildren(el("p", "empty-hint", "Vault folder not found on disk."));
      return;
    }

    banner.appendChild(
      el(
        "span",
        "meta-text",
        `Vault: ${data.vault_path} · ${data.note_count} notes (${data.minnie_note_count} in ${data.minnie_subdir}/)`
      )
    );
    banner.appendChild(el("span", "pill pill-purple", "Connected"));

    const notesRes = await api("/obsidian/notes");
    renderObsidianNotes((notesRes.data && notesRes.data.notes) || []);
  }

  function renderObsidianNotes(paths) {
    const list = $("obsidian-note-list");
    list.replaceChildren();
    if (!paths.length) {
      list.appendChild(el("p", "empty-hint", "No Markdown notes found."));
      return;
    }
    for (const relPath of paths) {
      const btn = el("button", "conv-item");
      btn.type = "button";
      btn.appendChild(el("span", "conv-item-title", relPath));
      btn.addEventListener("click", () => readObsidianNote(relPath));
      list.appendChild(btn);
    }
  }

  async function readObsidianNote(relPath) {
    const { ok, data } = await api(`/obsidian/read?path=${encodeURIComponent(relPath)}`);
    if (!ok) {
      showToast(data.error || "Could not read note");
      return;
    }
    $("viewer-path").textContent = data.path;
    const perm = $("viewer-perm");
    perm.hidden = false;
    perm.className = data.writable ? "pill pill-ok" : "pill pill-purple";
    perm.textContent = data.writable ? "Writable (Minnie/)" : "Read-Only";
    $("viewer-content").textContent = data.content || "";
  }

  async function handleObsidianSearch(ev) {
    ev.preventDefault();
    if (!state.obsidianEnabled) return;
    const q = $("obsidian-search-input").value.trim();
    if (!q) {
      loadObsidian();
      return;
    }
    const { ok, data } = await api(`/obsidian/search?q=${encodeURIComponent(q)}`);
    if (!ok) {
      showToast(data.error || "Search failed");
      return;
    }
    const matches = data.matches || [];
    const list = $("obsidian-note-list");
    list.replaceChildren();
    if (!matches.length) {
      list.appendChild(el("p", "empty-hint", "No matching notes."));
      return;
    }
    for (const m of matches) {
      const btn = el("button", "conv-item");
      btn.type = "button";
      btn.appendChild(el("span", "conv-item-title", m.path));
      btn.appendChild(el("span", "conv-item-meta", m.snippet));
      btn.addEventListener("click", () => readObsidianNote(m.path));
      list.appendChild(btn);
    }
  }

  async function handleObsidianWrite(ev) {
    ev.preventDefault();
    const filename = $("obs-filename").value.trim();
    const content = $("obs-content").value.trim();
    const append = $("obs-append").checked;
    if (!filename || !content) return;

    const res = await api("/obsidian/notes", {
      method: "POST",
      body: { filename, content, append },
    });
    if (res.ok) {
      $("obs-content").value = "";
      showToast(`Saved ${res.data.path}`);
      await loadObsidian();
      await readObsidianNote(res.data.path);
    } else {
      showToast(res.data.error || "Could not write note");
    }
  }

  /* ---------- BADGES & COUNTS ---------- */
  async function updateBadgesAndCounts() {
    try {
      const [memAppRes, memPropRes, taskRes] = await Promise.all([
        api("/memories?status=approved"),
        api("/memories?status=proposed"),
        api("/tasks"),
      ]);
      const approvedCount = (memAppRes.data.memories || []).length;
      const proposedCount = (memPropRes.data.memories || []).length;
      state.memCounts = { approved: approvedCount, proposed: proposedCount };

      const bProp = $("badge-proposed");
      bProp.textContent = String(proposedCount);
      bProp.hidden = proposedCount === 0;

      const allTasks = taskRes.data.tasks || [];
      const pending = allTasks.filter((t) => t.status === "pending").length;
      const waiting = allTasks.filter((t) => t.status === "waiting_for_pc").length;
      const done = allTasks.filter((t) => t.status === "done").length;
      state.taskCounts = { pending, waiting, done, total: allTasks.length };

      const activeTasks = pending + waiting;
      const bTasks = $("badge-tasks");
      bTasks.textContent = String(activeTasks);
      bTasks.hidden = activeTasks === 0;
    } catch {
      // Ignore badge poll errors
    }
  }

  /* ---------- INIT ---------- */
  function init() {
    initTheme();

    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    $("btn-refresh-health").addEventListener("click", () => refreshAllOverview(false));
    $("btn-nodes-refresh").addEventListener("click", () => refreshAllOverview(false));
    $("btn-nodes-reset").addEventListener("click", () => {
      state.nodePos = JSON.parse(JSON.stringify(DEFAULT_NODE_POS));
      renderNodeMap();
      showToast("Node layout reset");
    });

    window.addEventListener("resize", () => {
      if (state.activeTab === "nodes") renderNodeMap();
    });

    $("btn-new-chat").addEventListener("click", startNewChat);
    $("chat-form").addEventListener("submit", handleSendChat);
    $("chat-input").addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey) {
        ev.preventDefault();
        $("chat-form").requestSubmit();
      }
    });

    $("memory-form").addEventListener("submit", (ev) => {
      ev.preventDefault();
      saveMemory("approved");
    });
    $("btn-mem-propose").addEventListener("click", () => saveMemory("proposed"));
    $("mem-filter-status").addEventListener("change", loadMemories);
    $("mem-search").addEventListener("input", loadMemories);

    $("task-form").addEventListener("submit", handleAddTask);
    $("task-filter-status").addEventListener("change", loadTasks);
    $("btn-run-next").addEventListener("click", handleRunNextTask);

    $("obsidian-search-form").addEventListener("submit", handleObsidianSearch);
    $("obsidian-write-form").addEventListener("submit", handleObsidianWrite);

    refreshAllOverview(true);
  }

  window.MinnieStudio = {
    api,
    el,
    showToast,
    renderMarkdownInto,
    getState: () => state,
    refreshAllOverview,
    switchTab,
    openConversation,
    selectChatTarget: (ep) => {
      const modeSel = $("chat-mode");
      if (modeSel && Array.from(modeSel.options).some((o) => o.value === ep)) {
        modeSel.value = ep;
      }
      const inp = $("chat-input");
      if (inp) inp.focus();
    },
  };

  document.addEventListener("DOMContentLoaded", init);
})();
