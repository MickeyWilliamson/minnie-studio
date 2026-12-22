/* Minnie Primal Memphis Studio — zero-dependency loopback UI (Visual Patchbay + Multi-Agent Chat) */
(() => {
  "use strict";

  const NODE_POS_STORAGE_KEY = "minnie-node-pos-v2";

  const DEFAULT_NODE_POS = {
    pi: { x: 0.14, y: 0.16 },
    gemini: { x: 0.38, y: 0.13 },
    agy: { x: 0.62, y: 0.13 },
    codex: { x: 0.86, y: 0.16 },
    pc: { x: 0.86, y: 0.48 },
    hub: { x: 0.50, y: 0.48 },
    projects: { x: 0.14, y: 0.48 },
    memory: { x: 0.20, y: 0.84 },
    tasks: { x: 0.50, y: 0.84 },
    obsidian: { x: 0.80, y: 0.84 },
  };

  function loadSavedNodePos() {
    try {
      const raw = localStorage.getItem(NODE_POS_STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") {
          return { ...JSON.parse(JSON.stringify(DEFAULT_NODE_POS)), ...parsed };
        }
      }
    } catch {
      // ignore storage parse error
    }
    return JSON.parse(JSON.stringify(DEFAULT_NODE_POS));
  }

  function saveNodePos() {
    try {
      localStorage.setItem(NODE_POS_STORAGE_KEY, JSON.stringify(state.nodePos));
    } catch {
      // ignore quota errors
    }
  }

  const state = {
    activeTab: "nodes",
    activeConvId: null,
    conversations: [],
    convSearch: "",
    health: null,
    roster: [],
    activity: { active: {}, recent_events: [], quotas: {} },
    projectsStatus: null,
    projects: [],
    flows: [],
    sending: false,
    obsidianStatus: null,
    obsidianEnabled: false,
    obsidianNotes: [],
    memCounts: { approved: 0, proposed: 0 },
    taskCounts: { pending: 0, waiting: 0, done: 0, total: 0 },
    selectedNode: "hub",
    nodePos: loadSavedNodePos(),
    wireMode: false,
    wireSteps: [],
    chatTarget: "pi",
    chatRelayMode: false,
    chatSafetyMode: "think",
    attachedNote: null,
    lastBuildSummary: null,
    nodesPollTimer: null,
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

  function extractQuotaPercent(quota) {
    if (!quota || typeof quota !== "object") return null;
    // Live agy usage --json format: command.data.groups[].buckets[].remaining_fraction
    const groups = quota.command && quota.command.data && quota.command.data.groups;
    if (Array.isArray(groups) && groups.length) {
      const primaryGroup =
        groups.find((g) => g && /gemini/i.test(String(g.name || ""))) || groups[0];
      const buckets = primaryGroup && primaryGroup.buckets;
      if (Array.isArray(buckets) && buckets.length) {
        const b5h = buckets.find((b) => b && (b.window === "5h" || /5h/i.test(String(b.id || ""))));
        const pick = b5h || buckets[0];
        if (pick && typeof pick.remaining_fraction === "number") {
          return Math.max(0, Math.min(100, Math.round(pick.remaining_fraction * 100)));
        }
      }
    }
    for (const key of ["fiveHour", "five_hour", "session", "primary"]) {
      const bucket = quota[key];
      if (bucket && typeof bucket === "object") {
        for (const pKey of ["remainingPercent", "remaining_percent", "percentRemaining"]) {
          if (typeof bucket[pKey] === "number") {
            return Math.max(0, Math.min(100, Math.round(bucket[pKey])));
          }
        }
      }
    }
    for (const pKey of ["remainingPercent", "remaining_percent", "percent"]) {
      if (typeof quota[pKey] === "number") {
        return Math.max(0, Math.min(100, Math.round(quota[pKey])));
      }
    }
    return null;
  }

  function accentClassForEndpoint(name, online, optional) {
    if (!online && !optional) return "accent-red";
    if (name === "pi") return "accent-green";
    if (name === "pc") return online ? "accent-blue" : "accent-yellow";
    if (name === "gemini") return "accent-yellow";
    if (name === "agy") return "accent-purple";
    if (name === "codex") return "accent-orange";
    return online ? "accent-blue" : "accent-yellow";
  }

  function pillClassForEndpoint(name, online, optional) {
    if (!online && !optional) return "pill-danger";
    if (!online && optional) return "pill-warn";
    if (name === "pi") return "pill-ok";
    if (name === "pc") return "pill-blue";
    if (name === "gemini") return "pill-warn";
    if (name === "agy") return "pill-purple";
    if (name === "codex") return "pill-orange";
    return "pill-blue";
  }

  function edgeColorForEndpoint(name, online) {
    if (!online) return "#6E788C";
    if (name === "pi") return "#22E57A";
    if (name === "pc") return "#1A8CFF";
    if (name === "gemini") return "#FFD91A";
    if (name === "agy") return "#C83DFF";
    if (name === "codex") return "#FF8A00";
    return "#1A8CFF";
  }

  function getMergedAgents() {
    const eps = (state.health && state.health.endpoints) || {};
    const activeMap = (state.activity && state.activity.active) || {};
    const quotaMap = (state.activity && state.activity.quotas) || {};
    const list = state.roster.length
      ? state.roster
      : Object.keys(eps).map((name) => ({
          endpoint: name,
          label: eps[name].label || name,
          provider: eps[name].provider || "ollama",
          role_name: eps[name].role_name || eps[name].label || name,
          creature: eps[name].creature || "moss-beetle",
          accent_color: eps[name].accent_color || "#1A8CFF",
          supports_build: Boolean(eps[name].supports_build),
          think_model: eps[name].think_model || eps[name].configured_model || "",
          build_model: eps[name].build_model || "",
          description: eps[name].description || "",
          optional: Boolean(eps[name].optional),
        }));

    return list.map((item) => {
      const h = eps[item.endpoint] || {};
      const act = activeMap[item.endpoint] || null;
      const quota = h.quota || item.quota || quotaMap[item.endpoint] || null;
      const usageSummary = h.usage_summary || item.usage_summary || null;
      const fiveHrPct =
        usageSummary && typeof usageSummary.five_hour_pct === "number"
          ? usageSummary.five_hour_pct
          : extractQuotaPercent(quota);
      return {
        ...item,
        ok: Boolean(h.ok),
        recovered: Boolean(h.recovered),
        latency_ms: h.latency_ms,
        base_url: h.base_url || "",
        resolved_model: h.resolved_model || item.think_model || h.configured_model || "auto",
        error: h.error || null,
        active: act,
        working: Boolean(act),
        quota,
        quotaPct: fiveHrPct,
        usageSummary,
      };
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

      if (line.trim().startsWith("```")) {
        const lang = line.trim().slice(3).trim() || "code";
        const codeLines = [];
        i += 1;
        while (i < lines.length && !lines[i].trim().startsWith("```")) {
          codeLines.push(lines[i]);
          i += 1;
        }
        i += 1;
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

      if (!line.trim()) {
        i += 1;
        continue;
      }

      const hMatch = line.match(/^(#{1,3})\s+(.+)$/);
      if (hMatch) {
        const level = Math.min(4, hMatch[1].length + 2);
        const h = el(`h${level}`, "md-h");
        appendInlineMarkdown(h, hMatch[2].trim());
        container.appendChild(h);
        i += 1;
        continue;
      }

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
  function stopNodesPolling() {
    if (state.nodesPollTimer) {
      clearInterval(state.nodesPollTimer);
      state.nodesPollTimer = null;
    }
  }

  function startNodesPolling() {
    stopNodesPolling();
    state.nodesPollTimer = setInterval(async () => {
      if (state.activeTab !== "nodes") return;
      const res = await api("/activity");
      if (res.ok) {
        state.activity = res.data;
        renderNodeMap();
      }
    }, 4000);
  }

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
    if (prevTab === "nodes" && tabName !== "nodes") {
      stopNodesPolling();
    }

    if (tabName === "nodes") {
      refreshAllOverview(true);
      startNodesPolling();
    }
    if (tabName === "terrarium" && window.MinnieTerrarium) {
      refreshAllOverview(true).then(() => window.MinnieTerrarium.activate());
    }
    if (tabName === "chat") {
      renderAgentChips();
      updateComposerModeUI();
      syncProjectSelector();
    }
    if (tabName === "memory") loadMemories();
    if (tabName === "tasks") {
      syncTaskRoutingOptions();
      loadTasks();
    }
    if (tabName === "obsidian") loadObsidian();
  }

  /* ---------- VISUAL PATCHBAY NODE MAP ---------- */
  function ensureNodePosition(id, idx) {
    if (!state.nodePos[id]) {
      const angle = (idx * 0.9) % (Math.PI * 2);
      state.nodePos[id] = {
        x: Math.max(0.14, Math.min(0.86, 0.5 + Math.cos(angle) * 0.34)),
        y: Math.max(0.14, Math.min(0.84, 0.45 + Math.sin(angle) * 0.30)),
      };
    }
    return state.nodePos[id];
  }

  function getNodeSpecs() {
    const agents = getMergedAgents();
    const obs = state.obsidianStatus || {};
    const projSt = state.projectsStatus || {};
    const dirtyRepos = state.projects.filter((p) => p.dirty).length;

    const specs = [
      {
        id: "hub",
        kind: "hub",
        tag: "PATCHBAY HUB",
        accent: "accent-hub",
        pillClass: "pill-blue",
        title: "Minnie Studio",
        sub: `${state.conversations.length} chats · ${state.flows.length} saved flows`,
        online: Boolean(state.health && state.health.ready),
        working: Object.keys((state.activity && state.activity.active) || {}).length > 0,
        edgeColor: "#05070E",
        stats: [
          ["Overall Status", (state.health && state.health.status) || "checking"],
          ["Agents Configured", String(agents.length)],
          ["Saved Flows", String(state.flows.length)],
          ["Saved Chats", String(state.conversations.length)],
        ],
        actions: [
          { label: "Open Studio Chat", cls: "btn btn-primary", fn: () => switchTab("chat") },
          { label: "Open Living Terrarium", cls: "btn btn-green", fn: () => switchTab("terrarium") },
          {
            label: state.wireMode ? "Finish Wiring Flow" : "⚡ Wire New Flow",
            cls: "btn btn-orange",
            fn: () => toggleWireMode(),
          },
        ],
      },
    ];

    for (const agent of agents) {
      const us = agent.usageSummary;
      const usageLine = us ? us.badge_short : agent.quotaPct !== null ? `5h ${agent.quotaPct}%` : "";
      const resetHint5h = us && us.five_hour_reset ? ` (resets ${formatTime(us.five_hour_reset)})` : "";
      const resetHintWk = us && us.weekly_reset ? ` (resets ${formatTime(us.weekly_reset)})` : "";
      specs.push({
        id: agent.endpoint,
        kind: "agent",
        agent,
        tag: agent.working
          ? `${agent.endpoint.toUpperCase()} · ${agent.active.status.toUpperCase()}`
          : agent.ok
            ? `${agent.endpoint.toUpperCase()} · ONLINE`
            : `${agent.endpoint.toUpperCase()} · ${agent.optional ? "OPTIONAL" : "OFFLINE"}`,
        accent: accentClassForEndpoint(agent.endpoint, agent.ok, agent.optional),
        pillClass: pillClassForEndpoint(agent.endpoint, agent.ok, agent.optional),
        title: agent.role_name,
        sub: agent.ok
          ? `${agent.resolved_model}`
          : `${agent.provider} · offline`,
        usageLine,
        online: agent.ok,
        working: agent.working,
        edgeColor: edgeColorForEndpoint(agent.endpoint, agent.ok),
        stats: [
          ["Engine", `${agent.label} (${agent.provider})`],
          ["State", agent.working ? agent.active.status : agent.ok ? "Online" : agent.optional ? "Offline (Optional)" : "Offline"],
          ["Model", agent.resolved_model || "auto"],
          ["Modes", agent.supports_build ? "Think + Build" : "Think only"],
          ...(us
            ? [
                ["5-Hour Window", `${us.five_hour_label}${resetHint5h}`],
                ["Weekly (7d) Window", `${us.weekly_label}${resetHintWk}`],
              ]
            : []),
          ...(agent.ok && agent.latency_ms !== undefined ? [["Latency", `${agent.latency_ms} ms`]] : []),
        ],
        actions: [
          {
            label: `Chat with ${agent.role_name}`,
            cls: "btn btn-primary",
            fn: () => {
              selectChatTarget(agent.endpoint);
              switchTab("chat");
            },
          },
          {
            label: "↻ Probe Health",
            cls: "btn btn-secondary",
            fn: () => refreshAllOverview(false),
          },
        ],
      });
    }

    specs.push(
      {
        id: "projects",
        kind: "projects",
        tag: projSt.enabled && projSt.exists ? "PROJECTS · SAFE" : "PROJECTS · OFF",
        accent: projSt.enabled && projSt.exists ? "accent-orange" : "accent-hub",
        pillClass: projSt.enabled && projSt.exists ? "pill-orange" : "pill-muted",
        title: "GitHub Projects",
        sub:
          projSt.enabled && projSt.exists
            ? `${state.projects.length} repos${dirtyRepos ? ` · ${dirtyRepos} dirty` : ""}`
            : "Configure projects.root_dir",
        online: Boolean(projSt.enabled && projSt.exists),
        working: false,
        edgeColor: "#FF8A00",
        stats: [
          ["Sandbox", projSt.enabled && projSt.exists ? "Enabled" : "Not configured"],
          ["Repositories", String(state.projects.length)],
          ["Safe Branch Prefix", `${projSt.branch_prefix || "minnie"}/`],
        ],
        actions: [
          {
            label: "↻ Refresh Projects",
            cls: "btn btn-secondary",
            fn: () => refreshAllOverview(false),
          },
        ],
      },
      {
        id: "memory",
        kind: "memory",
        tag: "MEMORY",
        accent: "accent-yellow",
        pillClass: "pill-warn",
        title: "Hybrid Memory",
        sub: `${state.memCounts.approved} approved · ${state.memCounts.proposed} proposed`,
        online: true,
        working: false,
        edgeColor: "#FFD91A",
        stats: [
          ["Approved", String(state.memCounts.approved)],
          ["Proposed", String(state.memCounts.proposed)],
          ["Injection", "Approved only"],
        ],
        actions: [
          { label: "Open Memory Manager", cls: "btn btn-yellow", fn: () => switchTab("memory") },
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
        kind: "tasks",
        tag: "TASK QUEUE",
        accent: "accent-orange",
        pillClass: "pill-orange",
        title: "Task Queue",
        sub: `${state.taskCounts.pending} pending · ${state.taskCounts.waiting} wait-PC`,
        online: true,
        working: false,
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
          { label: "Open Task Queue", cls: "btn btn-secondary", fn: () => switchTab("tasks") },
        ],
      },
      {
        id: "obsidian",
        kind: "obsidian",
        tag: obs.enabled && obs.exists ? "VAULT · LIVE" : "VAULT · OFF",
        accent: "accent-purple",
        pillClass: obs.enabled && obs.exists ? "pill-purple" : "pill-muted",
        title: "Obsidian Vault",
        sub:
          obs.enabled && obs.exists
            ? `${obs.note_count} notes · ${obs.minnie_note_count} in ${obs.minnie_subdir}/`
            : "Not configured",
        online: Boolean(obs.enabled && obs.exists),
        working: false,
        edgeColor: "#C83DFF",
        stats: [
          ["Status", obs.enabled && obs.exists ? "Connected" : "Disabled / Missing"],
          ["Vault Notes (RO)", String(obs.note_count || 0)],
          ["Minnie/ Notes (RW)", String(obs.minnie_note_count || 0)],
        ],
        actions: [
          { label: "Open Obsidian Browser", cls: "btn btn-purple", fn: () => switchTab("obsidian") },
        ],
      }
    );

    return specs;
  }

  function toggleWireMode(forceVal) {
    state.wireMode = forceVal !== undefined ? Boolean(forceVal) : !state.wireMode;
    $("wire-banner").hidden = !state.wireMode;
    $("btn-wire-flow").textContent = state.wireMode ? "✓ Done Wiring" : "⚡ Wire Flow";
    if (!state.wireMode) {
      state.wireSteps = [];
    } else {
      state.selectedNode = "hub";
      showToast("Click agent nodes in order to chain a Flow");
    }
    renderNodeMap();
  }

  function renderSavedFlowsInto(container) {
    const card = el("div", "insp-card");
    card.appendChild(el("h3", null, `Saved Patchbay Flows (${state.flows.length})`));
    if (!state.flows.length) {
      card.appendChild(el("p", "meta-text", "Click ⚡ Wire Flow above to chain agents into a reusable pipeline."));
    } else {
      for (const flow of state.flows) {
        const row = el("div", "item-card");
        row.appendChild(el("strong", null, flow.name));
        const chain = (flow.steps || []).map((s) => s.endpoint.toUpperCase()).join(" → ");
        row.appendChild(el("span", "meta-text", chain));
        const promptInp = document.createElement("input");
        promptInp.type = "text";
        promptInp.placeholder = "Prompt to run this flow…";
        row.appendChild(promptInp);
        const btns = el("div", "button-row");
        const runBtn = el("button", "btn btn-primary btn-sm", "▶ Run");
        runBtn.type = "button";
        runBtn.addEventListener("click", async () => {
          const text = promptInp.value.trim();
          if (!text) {
            showToast("Enter a prompt to run this flow");
            promptInp.focus();
            return;
          }
          runBtn.disabled = true;
          runBtn.textContent = "Running…";
          try {
            const res = await api(`/flows/${encodeURIComponent(flow.id)}/run`, {
              method: "POST",
              body: { prompt: text },
            });
            if (res.data && res.data.conversation_id) {
              await openConversation(res.data.conversation_id);
              switchTab("chat");
            }
            if (res.ok) {
              showToast(`Flow "${flow.name}" completed`);
            } else {
              showToast((res.data.error && res.data.error.message) || res.data.error || "Flow failed");
            }
          } finally {
            runBtn.disabled = false;
            runBtn.textContent = "▶ Run";
            await refreshAllOverview(true);
          }
        });
        const delBtn = el("button", "btn btn-danger btn-sm", "Delete");
        delBtn.type = "button";
        delBtn.addEventListener("click", async () => {
          await api(`/flows/${encodeURIComponent(flow.id)}`, { method: "DELETE" });
          showToast(`Deleted flow "${flow.name}"`);
          await refreshAllOverview(true);
        });
        btns.appendChild(runBtn);
        btns.appendChild(delBtn);
        row.appendChild(btns);
        card.appendChild(row);
      }
    }
    container.appendChild(card);
  }

  function renderWireBuilderInto(container) {
    const card = el("div", "insp-card");
    card.appendChild(el("h3", null, "Build Wired Flow"));
    if (!state.wireSteps.length) {
      card.appendChild(el("p", "meta-text", "Click 1 or more agent nodes on the canvas to wire them in sequence."));
      container.appendChild(card);
      return;
    }

    const chainText = state.wireSteps.map((s, idx) => `${idx + 1}. ${s.endpoint.toUpperCase()}`).join("  →  ");
    card.appendChild(el("strong", null, chainText));

    const form = el("form", "stack-form");
    const nameInp = document.createElement("input");
    nameInp.type = "text";
    nameInp.placeholder = "Flow name (e.g. Idea → Architect → Code)";
    nameInp.required = true;
    form.appendChild(nameInp);

    const outNote = document.createElement("input");
    outNote.type = "text";
    outNote.placeholder = "Optional output note in Minnie/ (e.g. studio-flow.md)";
    form.appendChild(outNote);

    const saveBtn = el("button", "btn btn-orange btn-sm", "Save Flow");
    saveBtn.type = "submit";
    form.appendChild(saveBtn);

    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const res = await api("/flows", {
        method: "POST",
        body: {
          name: nameInp.value.trim(),
          steps: state.wireSteps.map((s) => ({ endpoint: s.endpoint, mode: "think", instruction: "" })),
          output_obsidian_note: outNote.value.trim() || null,
        },
      });
      if (res.ok) {
        showToast(`Saved flow "${res.data.name}"`);
        toggleWireMode(false);
        await refreshAllOverview(true);
      } else {
        showToast(res.data.error || "Could not save flow");
      }
    });
    card.appendChild(form);
    container.appendChild(card);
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

    const extra = $("insp-extra");
    extra.replaceChildren();

    if (state.wireMode) {
      renderWireBuilderInto(extra);
    }

    if (spec.kind === "hub") {
      renderSavedFlowsInto(extra);
    } else if (spec.kind === "agent" && spec.agent) {
      const us = spec.agent.usageSummary;
      if (us) {
        const uCard = el("div", "insp-card quota-bars-card");
        uCard.appendChild(el("h3", null, "Quota & Usage Windows"));
        const addBar = (label, pct, resetIso) => {
          const item = el("div", "quota-bar-item");
          const head = el("div", "quota-bar-head");
          head.appendChild(el("span", null, label));
          head.appendChild(
            el("span", null, `${pct}% left${resetIso ? ` · resets ${formatTime(resetIso)}` : ""}`)
          );
          item.appendChild(head);
          const track = el("div", "quota-bar-track");
          const fill = el("div", `quota-bar-fill${pct <= 20 ? " is-low" : pct <= 45 ? " is-warn" : ""}`);
          fill.style.width = `${pct}%`;
          track.appendChild(fill);
          item.appendChild(track);
          uCard.appendChild(item);
        };
        if (typeof us.five_hour_pct === "number") {
          addBar("5-Hour Rolling Limit", us.five_hour_pct, us.five_hour_reset);
        }
        if (typeof us.weekly_pct === "number") {
          addBar("Weekly Limit", us.weekly_pct, us.weekly_reset);
        }
        if (us.note) {
          uCard.appendChild(el("p", "meta-text", us.note));
        }
        extra.appendChild(uCard);
      }

      const card = el("div", "insp-card");
      card.appendChild(el("h3", null, "Studio Role"));
      const form = el("form", "stack-form");
      const roleInp = document.createElement("input");
      roleInp.type = "text";
      roleInp.value = spec.agent.role_name || "";
      roleInp.placeholder = "Role title";
      form.appendChild(roleInp);
      const descInp = document.createElement("input");
      descInp.type = "text";
      descInp.value = spec.agent.description || "";
      descInp.placeholder = "Short description";
      form.appendChild(descInp);
      const saveBtn = el("button", "btn btn-yellow btn-sm", "Update Role");
      saveBtn.type = "submit";
      form.appendChild(saveBtn);
      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const res = await api(`/roster/${encodeURIComponent(spec.agent.endpoint)}`, {
          method: "POST",
          body: { role_name: roleInp.value.trim(), description: descInp.value.trim() },
        });
        if (res.ok) {
          showToast(`Updated ${spec.agent.endpoint.toUpperCase()} Studio Role`);
          await refreshAllOverview(true);
        } else {
          showToast(res.data.error || "Could not update role");
        }
      });
      card.appendChild(form);
      extra.appendChild(card);
    } else if (spec.kind === "projects") {
      const card = el("div", "insp-card");
      card.appendChild(el("h3", null, "Sandboxed Repos"));
      if (!state.projects.length) {
        card.appendChild(
          el("p", "meta-text", "No git repos found yet. Set projects.root_dir in config.json on your Pi.")
        );
      } else {
        for (const repo of state.projects) {
          const item = el("div", "item-card");
          item.appendChild(el("strong", null, repo.name));
          item.appendChild(
            el(
              "span",
              "meta-text",
              `branch: ${repo.branch}${repo.dirty ? ` · ${repo.changed_count} changed` : " · clean"}`
            )
          );
          const row = el("div", "button-row");
          const previews = Array.isArray(repo.preview_files) ? repo.preview_files : [];
          for (const htmlFile of previews.slice(0, 3)) {
            const prevLink = el("a", "btn btn-green btn-sm", `👁 Preview ${htmlFile} ↗`);
            prevLink.href = `/preview/${encodeURIComponent(repo.name)}/${htmlFile.split("/").map(encodeURIComponent).join("/")}`;
            prevLink.target = "_blank";
            prevLink.rel = "noopener noreferrer";
            row.appendChild(prevLink);
          }
          if (repo.is_safe_branch) {
            const pushBtn = el("button", "btn btn-orange btn-sm", "⬆ Push Branch");
            pushBtn.type = "button";
            pushBtn.addEventListener("click", async () => {
              pushBtn.disabled = true;
              const res = await api(`/projects/${encodeURIComponent(repo.name)}/push`, {
                method: "POST",
                body: {},
              });
              pushBtn.disabled = false;
              if (res.ok) {
                showToast(`Pushed ${res.data.branch} to GitHub`);
                await refreshAllOverview(true);
              } else {
                showToast(res.data.error || "Push failed");
              }
            });
            row.appendChild(pushBtn);
            if (repo.pr_url) {
              const prLink = el("a", "btn btn-primary btn-sm", "Open PR ↗");
              prLink.href = repo.pr_url;
              prLink.target = "_blank";
              prLink.rel = "noopener noreferrer";
              row.appendChild(prLink);
            }
          }
          item.appendChild(row);
          card.appendChild(item);
        }
      }
      extra.appendChild(card);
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

    const hubPos = ensureNodePosition("hub", 0);
    const hx = hubPos.x * w;
    const hy = hubPos.y * h;

    for (const spec of specs) {
      if (spec.id === "hub") continue;
      const p = ensureNodePosition(spec.id, 1);
      const tx = p.x * w;
      const ty = p.y * h;
      const mx = (hx + tx) / 2;
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", `M ${hx} ${hy} C ${mx} ${hy}, ${mx} ${ty}, ${tx} ${ty}`);
      path.setAttribute(
        "class",
        `edge-line ${spec.working ? "edge-working" : spec.online ? "edge-active" : "edge-offline"}`
      );
      path.setAttribute("stroke", spec.working ? "#FF8A00" : spec.edgeColor);
      svg.appendChild(path);
    }

    // Draw draft wired flow cables when in Wire Flow mode
    if (state.wireMode && state.wireSteps.length > 1) {
      for (let i = 0; i < state.wireSteps.length - 1; i += 1) {
        const p1 = ensureNodePosition(state.wireSteps[i].endpoint, i);
        const p2 = ensureNodePosition(state.wireSteps[i + 1].endpoint, i + 1);
        const x1 = p1.x * w;
        const y1 = p1.y * h;
        const x2 = p2.x * w;
        const y2 = p2.y * h;
        const cx = (x1 + x2) / 2;
        const wire = document.createElementNS("http://www.w3.org/2000/svg", "path");
        wire.setAttribute("d", `M ${x1} ${y1} Q ${cx} ${Math.min(y1, y2) - 42}, ${x2} ${y2}`);
        wire.setAttribute("class", "edge-line edge-flow-wire");
        wire.setAttribute("stroke", "#FF8A00");
        svg.appendChild(wire);
      }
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
    specs.forEach((spec, idx) => {
      const pos = ensureNodePosition(spec.id, idx);
      const wiredIdx = state.wireSteps.findIndex((s) => s.endpoint === spec.id);
      const card = el(
        "div",
        `studio-node${state.selectedNode === spec.id ? " is-selected" : ""}${spec.working ? " is-working" : ""}${wiredIdx >= 0 ? " is-wired" : ""}`
      );
      card.dataset.nodeId = spec.id;
      const leftPx = Math.max(10, Math.min(w - 206, pos.x * w - 98));
      const topPx = Math.max(10, Math.min(h - 92, pos.y * h - 42));
      card.style.left = `${leftPx}px`;
      card.style.top = `${topPx}px`;

      if (wiredIdx >= 0) {
        card.appendChild(el("span", "wire-step-badge", String(wiredIdx + 1)));
      }

      const top = el("div", `node-top ${spec.accent}`);
      top.appendChild(el("span", null, spec.tag));
      top.appendChild(el("span", "dot"));
      card.appendChild(top);

      const body = el("div", "node-body");
      body.appendChild(el("div", "node-title", spec.title));
      body.appendChild(el("div", "node-sub", spec.sub));
      if (spec.usageLine) {
        body.appendChild(el("div", "node-usage", spec.usageLine));
      }
      card.appendChild(body);

      card.addEventListener("pointerdown", (ev) => {
        const startX = ev.clientX;
        const startY = ev.clientY;
        const origLeft = parseFloat(card.style.left);
        const origTop = parseFloat(card.style.top);
        let moved = false;
        card.setPointerCapture(ev.pointerId);

        const onMove = (mEv) => {
          if (Math.abs(mEv.clientX - startX) > 4 || Math.abs(mEv.clientY - startY) > 4) {
            moved = true;
          }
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
          if (moved) {
            saveNodePos();
            return;
          }
          // Click behavior: wire step if Wire Mode is active on an agent node
          if (state.wireMode && spec.kind === "agent") {
            if (state.wireSteps.length < 8) {
              state.wireSteps.push({ endpoint: spec.id });
              renderNodeMap();
            } else {
              showToast("Maximum 8 steps per flow");
            }
            return;
          }
          state.selectedNode = spec.id;
          renderNodeInspector(specs);
          document.querySelectorAll(".studio-node").forEach((n) => {
            n.classList.toggle("is-selected", n.dataset.nodeId === spec.id);
          });
        };

        card.addEventListener("pointermove", onMove);
        card.addEventListener("pointerup", onUp);
        card.addEventListener("pointercancel", onUp);
      });

      layer.appendChild(card);
    });

    drawNodeEdges(specs);
    renderNodeInspector(specs);
  }

  /* ---------- HEALTH, ROSTER, PROJECTS & OVERVIEW ---------- */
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
        const cls = `pill ${pillClassForEndpoint(name, Boolean(info.ok), Boolean(info.optional))}`;
        const pill = el("span", cls);
        pill.appendChild(el("span", "dot"));
        const statusWord = info.ok
          ? info.recovered
            ? "recovered"
            : `${info.latency_ms}ms`
          : info.optional
            ? "opt"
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
          node.textContent = "All agents ready";
        } else if (data.status === "degraded") {
          node.className = "pill pill-warn";
          node.textContent = "Core ready · Optional offline";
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

  async function fetchStudioMeta() {
    const [rosterRes, actRes, projRes, flowRes] = await Promise.all([
      api("/roster"),
      api("/activity"),
      api("/projects"),
      api("/flows"),
    ]);
    if (rosterRes.ok && Array.isArray(rosterRes.data.agents)) {
      state.roster = rosterRes.data.agents;
      if (!state.roster.some((a) => a.endpoint === state.chatTarget) && state.roster.length) {
        state.chatTarget = state.roster[0].endpoint;
      }
    }
    if (actRes.ok) state.activity = actRes.data;
    if (projRes.ok) {
      state.projectsStatus = projRes.data.status || null;
      state.projects = projRes.data.projects || [];
    }
    if (flowRes.ok) state.flows = flowRes.data.flows || [];
  }

  async function refreshAllOverview(quiet = true) {
    await Promise.all([
      refreshHealth(quiet),
      fetchStudioMeta(),
      loadConversations(),
      updateBadgesAndCounts(),
      fetchObsidianStatusOnly(),
    ]);
    renderAgentChips();
    updateComposerModeUI();
    syncProjectSelector();
    syncTaskRoutingOptions();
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

  /* ---------- MULTI-AGENT CHAT CHIPS, MODES & DRAWER ---------- */
  function setMobileDrawer(open) {
    const layout = $("chat-layout");
    const backdrop = $("sidebar-backdrop");
    if (!layout || !backdrop) return;
    layout.classList.toggle("drawer-open", open);
    backdrop.hidden = !open;
  }

  function selectChatTarget(ep) {
    state.chatTarget = ep;
    state.chatRelayMode = false;
    const agent = getMergedAgents().find((a) => a.endpoint === ep);
    if (!agent || !agent.supports_build) {
      state.chatSafetyMode = "think";
    }
    renderAgentChips();
    updateComposerModeUI();
    const inp = $("chat-input");
    if (inp) inp.focus();
  }

  function renderAgentChips() {
    const row = $("agent-chips-row");
    if (!row) return;
    const agents = getMergedAgents();
    row.replaceChildren();

    for (const agent of agents) {
      const selected = !state.chatRelayMode && state.chatTarget === agent.endpoint;
      const chip = el("button", `agent-chip${selected ? " is-selected" : ""}`);
      chip.type = "button";
      chip.setAttribute("aria-pressed", selected ? "true" : "false");
      const us = agent.usageSummary;
      if (us) {
        chip.title = `${agent.label}\n5-Hour: ${us.five_hour_label}\nWeekly: ${us.weekly_label}`;
      }
      const dot = el("span", "dot");
      dot.style.background = agent.working ? "#FF8A00" : agent.ok ? "#22E57A" : "#6E788C";
      chip.appendChild(dot);
      chip.appendChild(el("span", null, agent.role_name));
      chip.appendChild(el("span", "chip-handle", `@${agent.endpoint}`));
      if (us && us.chip_badge) {
        chip.appendChild(el("span", "chip-quota", us.chip_badge));
      } else if (agent.quotaPct !== null) {
        chip.appendChild(el("span", "chip-quota", `5h ${agent.quotaPct}%`));
      }
      chip.addEventListener("click", () => selectChatTarget(agent.endpoint));
      row.appendChild(chip);
    }

    if (agents.length >= 2) {
      const relayChip = el(
        "button",
        `agent-chip is-relay${state.chatRelayMode ? " is-selected" : ""}`
      );
      relayChip.type = "button";
      relayChip.setAttribute("aria-pressed", state.chatRelayMode ? "true" : "false");
      relayChip.textContent = "⇄ Relay";
      relayChip.addEventListener("click", () => {
        state.chatRelayMode = !state.chatRelayMode;
        if (state.chatRelayMode) state.chatSafetyMode = "think";
        renderAgentChips();
        updateComposerModeUI();
      });
      row.appendChild(relayChip);
    }

    // Populate relay target dropdown cleanly
    const relaySel = $("chat-relay-target");
    if (relaySel) {
      const prev = relaySel.value;
      relaySel.replaceChildren();
      for (const a of agents) {
        if (a.endpoint === state.chatTarget) continue;
        const opt = document.createElement("option");
        opt.value = a.endpoint;
        opt.textContent = `${a.role_name} (@${a.endpoint})`;
        relaySel.appendChild(opt);
      }
      if (prev && Array.from(relaySel.options).some((o) => o.value === prev)) {
        relaySel.value = prev;
      }
    }
  }

  function syncProjectSelector() {
    const sel = $("chat-project");
    if (!sel) return;
    const prev = sel.value;
    sel.replaceChildren();
    const blank = document.createElement("option");
    blank.value = "";
    blank.textContent = state.projects.length ? "Select project…" : "No repos in projects.root_dir";
    sel.appendChild(blank);
    for (const p of state.projects) {
      const opt = document.createElement("option");
      opt.value = p.name;
      opt.textContent = `${p.name} (${p.branch})`;
      sel.appendChild(opt);
    }
    if (prev && Array.from(sel.options).some((o) => o.value === prev)) {
      sel.value = prev;
    } else if (state.projects.length === 1) {
      sel.value = state.projects[0].name;
    }
  }

  function updateComposerModeUI() {
    const agents = getMergedAgents();
    const agent = agents.find((a) => a.endpoint === state.chatTarget) || agents[0];
    const canBuild = Boolean(!state.chatRelayMode && agent && agent.supports_build);
    if (!canBuild && state.chatSafetyMode === "build") {
      state.chatSafetyMode = "think";
    }

    const thinkBtn = $("btn-mode-think");
    const buildBtn = $("btn-mode-build");
    const form = $("chat-form");
    const projWrap = $("project-picker-wrap");
    const relayWrap = $("relay-picker-wrap");
    const note = $("chat-status-note");

    if (thinkBtn) thinkBtn.classList.toggle("is-active", state.chatSafetyMode === "think");
    if (buildBtn) {
      buildBtn.disabled = !canBuild;
      buildBtn.classList.toggle("is-active", state.chatSafetyMode === "build");
      buildBtn.title = canBuild
        ? "Allow agent to edit files on a safe minnie/ branch inside the selected project"
        : "Select Antigravity (@agy) or Codex (@codex) to enable Build mode";
    }
    if (form) form.classList.toggle("is-build-mode", state.chatSafetyMode === "build");
    if (projWrap) projWrap.hidden = state.chatSafetyMode !== "build";
    if (relayWrap) relayWrap.hidden = !state.chatRelayMode;

    if (note && !state.sending) {
      if (state.chatRelayMode) {
        const tgt = $("chat-relay-target") ? $("chat-relay-target").value : "";
        note.textContent = `Relay mode: ${state.chatTarget.toUpperCase()} → ${(tgt || "?").toUpperCase()}.`;
      } else if (state.chatSafetyMode === "build") {
        note.textContent = `BUILD MODE active for ${agent ? agent.role_name : state.chatTarget} — edits run on a safe minnie/ branch.`;
      } else {
        note.textContent = `Think mode (read-only) · Target: ${agent ? agent.role_name : state.chatTarget} (@${state.chatTarget}). Direct calls never silently reroute.`;
      }
    }
  }

  function syncAttachedNoteUI() {
    const pill = $("attached-note-pill");
    const label = $("attached-note-label");
    if (!pill || !label) return;
    if (state.attachedNote) {
      label.textContent = `📎 ${state.attachedNote}`;
      pill.hidden = false;
    } else {
      pill.hidden = true;
    }
  }

  async function toggleNotePicker() {
    const pop = $("note-picker-popover");
    if (!pop) return;
    if (!pop.hidden) {
      pop.hidden = true;
      return;
    }
    if (!state.obsidianEnabled) {
      showToast("Obsidian vault is not configured on this host");
      return;
    }
    pop.hidden = false;
    const res = await api("/obsidian/notes");
    state.obsidianNotes = (res.data && res.data.notes) || [];
    renderNotePickerList();
    $("note-picker-filter").focus();
  }

  function renderNotePickerList() {
    const list = $("note-picker-list");
    const q = ($("note-picker-filter").value || "").trim().toLowerCase();
    if (!list) return;
    list.replaceChildren();
    const matches = state.obsidianNotes.filter((p) => !q || p.toLowerCase().includes(q)).slice(0, 30);
    if (!matches.length) {
      list.appendChild(el("p", "empty-hint", "No matching Obsidian notes."));
      return;
    }
    for (const p of matches) {
      const btn = el("button", "conv-item", p);
      btn.type = "button";
      btn.addEventListener("click", () => {
        state.attachedNote = p;
        syncAttachedNoteUI();
        $("note-picker-popover").hidden = true;
        showToast(`Attached ${p} (read-only)`);
      });
      list.appendChild(btn);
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
    renderConversationList();
  }

  function renderConversationList() {
    const list = $("conversation-list");
    if (!list) return;
    const q = (state.convSearch || "").trim().toLowerCase();
    const items = state.conversations.filter(
      (c) => !q || (c.title || c.id).toLowerCase().includes(q)
    );
    list.replaceChildren();
    if (!items.length) {
      list.appendChild(el("p", "empty-hint", q ? "No matching chats." : "No saved conversations yet."));
      return;
    }
    for (const conv of items) {
      const btn = el("button", `conv-item${conv.id === state.activeConvId ? " is-active" : ""}`);
      btn.type = "button";
      btn.appendChild(el("span", "conv-item-title", conv.title || conv.id));
      btn.appendChild(
        el("span", "conv-item-meta", `${conv.message_count} msgs · ${formatTime(conv.updated_at)}`)
      );
      btn.addEventListener("click", () => {
        openConversation(conv.id);
        setMobileDrawer(false);
      });
      list.appendChild(btn);
    }
  }

  function syncChatHeaderButtons() {
    const hasConv = Boolean(state.activeConvId);
    if ($("btn-rename-chat")) $("btn-rename-chat").hidden = !hasConv;
    if ($("btn-delete-chat")) $("btn-delete-chat").hidden = !hasConv;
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
    syncChatHeaderButtons();
    renderMessages(data.messages || []);
    await loadConversations();
  }

  function startNewChat() {
    state.activeConvId = null;
    state.lastBuildSummary = null;
    $("chat-title").textContent = "New conversation";
    $("chat-id-label").textContent = "Not saved yet — send a message to start";
    syncChatHeaderButtons();
    const box = $("chat-messages");
    box.replaceChildren();
    const card = el("div", "welcome-card");
    card.appendChild(el("h3", null, "New Studio Session"));
    card.appendChild(
      el(
        "p",
        null,
        "Pick an Agent Chip below or type @pi, @pc, @gemini, @agy, or @codex. Stay in safe Think mode or switch to Build on a sandboxed GitHub repo."
      )
    );
    box.appendChild(card);
    renderConversationList();
    setMobileDrawer(false);
    $("chat-input").focus();
  }

  function renderBuildDiffCard(box, summary) {
    if (!summary) return;
    const card = el("div", "diff-card");
    const head = el("div", "diff-card-head");
    const left = el("div", "msg-badges");
    left.appendChild(el("span", "pill pill-orange", `BUILD DIFF · ${summary.project}`));
    left.appendChild(el("span", "pill pill-blue", `branch: ${summary.branch}`));
    head.appendChild(left);

    const actionsRight = el("div", "button-row");
    const previews = Array.isArray(summary.preview_files) ? summary.preview_files : [];
    if (previews.length) {
      const firstHtml = previews[0];
      const prevLink = el("a", "btn btn-green btn-sm", `👁 Preview ${firstHtml} ↗`);
      prevLink.href = `/preview/${encodeURIComponent(summary.project)}/${firstHtml.split("/").map(encodeURIComponent).join("/")}`;
      prevLink.target = "_blank";
      prevLink.rel = "noopener noreferrer";
      actionsRight.appendChild(prevLink);
    }

    const prLinkSlot = el("span", "button-row");
    const attachPrLink = (url) => {
      if (!url) return;
      prLinkSlot.replaceChildren();
      const prLink = el("a", "btn btn-primary btn-sm", "Open PR on GitHub ↗");
      prLink.href = url;
      prLink.target = "_blank";
      prLink.rel = "noopener noreferrer";
      prLinkSlot.appendChild(prLink);
    };

    if (summary.can_push) {
      const pushBtn = el("button", "btn btn-orange btn-sm", "⬆ Push Branch to GitHub");
      pushBtn.type = "button";
      pushBtn.addEventListener("click", async () => {
        pushBtn.disabled = true;
        pushBtn.textContent = "Pushing…";
        const res = await api(`/projects/${encodeURIComponent(summary.project)}/push`, {
          method: "POST",
          body: { message: `Minnie Studio build on ${summary.branch}` },
        });
        if (res.ok) {
          showToast(`Pushed ${res.data.branch} (${res.data.commit})`);
          pushBtn.textContent = "✓ Pushed";
          attachPrLink(res.data.pr_url || summary.pr_url);
          await refreshAllOverview(true);
        } else {
          showToast(res.data.error || "Push failed");
          pushBtn.disabled = false;
          pushBtn.textContent = "⬆ Push Branch to GitHub";
        }
      });
      actionsRight.appendChild(pushBtn);
    }
    actionsRight.appendChild(prLinkSlot);
    head.appendChild(actionsRight);
    card.appendChild(head);

    if (summary.files && summary.files.length) {
      const ul = el("ul", "diff-files");
      for (const f of summary.files.slice(0, 20)) {
        ul.appendChild(el("li", null, `[${f.status}] ${f.path}`));
      }
      card.appendChild(ul);
    } else {
      card.appendChild(el("p", "meta-text", "No working tree file changes detected."));
    }

    if (summary.diff_preview || summary.stat) {
      card.appendChild(el("pre", "diff-pre", summary.diff_preview || summary.stat));
    }
    box.appendChild(card);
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
        msg.sender === "user"
          ? "pill pill-muted"
          : `pill ${pillClassForEndpoint(msg.sender, true, true)}`;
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
        if (msg.sender !== "pi") {
          const actions = el("div", "msg-actions");
          const switchBtn = el("button", "btn btn-green btn-sm", "Switch to Pi");
          switchBtn.type = "button";
          switchBtn.addEventListener("click", () => {
            selectChatTarget("pi");
            showToast("Target switched to Pi");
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

    if (state.lastBuildSummary && state.lastBuildSummary.convId === state.activeConvId) {
      renderBuildDiffCard(box, state.lastBuildSummary.summary);
    }
    box.scrollTop = box.scrollHeight;
  }

  function parseMentionTarget(rawText) {
    const match = rawText.match(/^@([a-zA-Z0-9_-]+)\s+([\s\S]+)$/);
    if (!match) return { target: state.chatTarget, text: rawText };
    const handle = match[1].toLowerCase();
    const known = getMergedAgents().some((a) => a.endpoint === handle);
    if (!known) return { target: state.chatTarget, text: rawText };
    return { target: handle, text: match[2].trim() };
  }

  async function handleSendChat(ev) {
    ev.preventDefault();
    if (state.sending) return;
    const input = $("chat-input");
    const rawText = input.value.trim();
    if (!rawText) return;

    const parsed = parseMentionTarget(rawText);
    const target = parsed.target;
    const text = parsed.text;
    if (!text) return;

    if (target !== state.chatTarget) {
      state.chatTarget = target;
      renderAgentChips();
    }

    const mode = state.chatSafetyMode;
    const project = mode === "build" ? ($("chat-project").value || "").trim() : null;
    if (mode === "build" && !project) {
      showToast("Select a sandboxed project before sending in Build mode");
      return;
    }

    const btn = $("btn-send");
    const note = $("chat-status-note");
    state.sending = true;
    btn.disabled = true;
    btn.textContent = "Working…";
    note.textContent = state.chatRelayMode
      ? `Relaying ${target.toUpperCase()} → ${($("chat-relay-target").value || "").toUpperCase()}…`
      : mode === "build"
        ? `${target.toUpperCase()} is building inside ${project} on a safe minnie/ branch…`
        : `${target.toUpperCase()} is thinking…`;

    try {
      let res;
      if (state.chatRelayMode) {
        const relayTo = $("chat-relay-target").value;
        res = await api("/relay", {
          method: "POST",
          body: {
            from: target,
            to: relayTo,
            message: text,
            round_trip: Boolean($("chat-roundtrip") && $("chat-roundtrip").checked),
            conversation_id: state.activeConvId,
          },
        });
      } else {
        res = await api("/send", {
          method: "POST",
          body: {
            to: target,
            message: text,
            conversation_id: state.activeConvId,
            mode,
            project,
            obsidian_note: state.attachedNote,
          },
        });
      }

      if (res.data && res.data.git_summary) {
        state.lastBuildSummary = {
          convId: res.data.conversation_id,
          summary: res.data.git_summary,
        };
      }
      if (res.data && res.data.conversation_id) {
        input.value = "";
        state.attachedNote = null;
        syncAttachedNoteUI();
        await openConversation(res.data.conversation_id);
      }
      if (!res.ok) {
        showToast((res.data.error && res.data.error.message) || res.data.error || "Request failed");
      } else if (res.data.recovered) {
        showToast(`${res.data.target.toUpperCase()} recovered and replied`);
      }
      await refreshAllOverview(true);
    } catch {
      showToast("Network error contacting local Minnie server");
    } finally {
      state.sending = false;
      btn.disabled = false;
      btn.textContent = "Send";
      updateComposerModeUI();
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
  function syncTaskRoutingOptions() {
    const sel = $("task-routing");
    if (!sel) return;
    const prev = sel.value || "auto";
    const agents = getMergedAgents();
    if (!agents.length) return;
    sel.replaceChildren();
    const autoOpt = document.createElement("option");
    autoOpt.value = "auto";
    autoOpt.textContent = "Auto (PC if online, else Pi)";
    sel.appendChild(autoOpt);
    for (const a of agents) {
      const opt = document.createElement("option");
      opt.value = a.endpoint;
      opt.textContent = `${a.role_name} (${a.endpoint.toUpperCase()})`;
      sel.appendChild(opt);
    }
    if (Array.from(sel.options).some((o) => o.value === prev)) {
      sel.value = prev;
    }
  }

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
    state.obsidianNotes = (notesRes.data && notesRes.data.notes) || [];
    renderObsidianNotes(state.obsidianNotes);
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
      saveNodePos();
      renderNodeMap();
      showToast("Node layout reset");
    });
    $("btn-wire-flow").addEventListener("click", () => toggleWireMode());
    $("btn-wire-clear").addEventListener("click", () => {
      state.wireSteps = [];
      renderNodeMap();
    });
    $("btn-wire-cancel").addEventListener("click", () => toggleWireMode(false));

    window.addEventListener("resize", () => {
      if (state.activeTab === "nodes") renderNodeMap();
    });

    // Chat drawer, search, rename, delete
    $("btn-new-chat").addEventListener("click", startNewChat);
    $("btn-open-sidebar").addEventListener("click", () => setMobileDrawer(true));
    $("btn-close-sidebar").addEventListener("click", () => setMobileDrawer(false));
    $("sidebar-backdrop").addEventListener("click", () => setMobileDrawer(false));
    $("conv-search").addEventListener("input", (ev) => {
      state.convSearch = ev.target.value || "";
      renderConversationList();
    });
    $("btn-rename-chat").addEventListener("click", async () => {
      if (!state.activeConvId) return;
      const current = $("chat-title").textContent || "";
      const next = window.prompt("Rename conversation:", current);
      if (!next || !next.trim()) return;
      const res = await api(`/conversations/${encodeURIComponent(state.activeConvId)}`, {
        method: "PATCH",
        body: { title: next.trim() },
      });
      if (res.ok) {
        $("chat-title").textContent = res.data.title;
        showToast("Conversation renamed");
        await loadConversations();
      } else {
        showToast(res.data.error || "Could not rename");
      }
    });
    $("btn-delete-chat").addEventListener("click", async () => {
      if (!state.activeConvId) return;
      if (!window.confirm("Delete this saved conversation?")) return;
      const res = await api(`/conversations/${encodeURIComponent(state.activeConvId)}`, {
        method: "DELETE",
      });
      if (res.ok) {
        showToast("Conversation deleted");
        startNewChat();
        await loadConversations();
      } else {
        showToast(res.data.error || "Could not delete");
      }
    });

    // Mode toggle & attachments
    $("btn-mode-think").addEventListener("click", () => {
      state.chatSafetyMode = "think";
      updateComposerModeUI();
    });
    $("btn-mode-build").addEventListener("click", () => {
      state.chatSafetyMode = "build";
      updateComposerModeUI();
    });
    $("chat-relay-target").addEventListener("change", updateComposerModeUI);
    $("btn-attach-note").addEventListener("click", toggleNotePicker);
    $("note-picker-filter").addEventListener("input", renderNotePickerList);
    $("btn-clear-note").addEventListener("click", () => {
      state.attachedNote = null;
      syncAttachedNoteUI();
    });

    // Live @mention chip highlight while typing
    $("chat-input").addEventListener("input", () => {
      const m = ($("chat-input").value || "").match(/^@([a-zA-Z0-9_-]+)\s/);
      if (m) {
        const handle = m[1].toLowerCase();
        if (handle !== state.chatTarget && getMergedAgents().some((a) => a.endpoint === handle)) {
          state.chatTarget = handle;
          state.chatRelayMode = false;
          renderAgentChips();
          updateComposerModeUI();
        }
      }
    });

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
    startNodesPolling();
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
    selectChatTarget,
  };

  document.addEventListener("DOMContentLoaded", init);
})();
