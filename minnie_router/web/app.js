/* Minnie Local Studio — zero-dependency loopback UI */
(() => {
  "use strict";

  const state = {
    activeTab: "chat",
    activeConvId: null,
    conversations: [],
    health: null,
    sending: false,
    obsidianEnabled: false,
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

  /* ---------- THEME ---------- */
  function initTheme() {
    const saved = localStorage.getItem("minnie-theme");
    if (saved === "light" || saved === "dark") {
      document.documentElement.dataset.theme = saved;
    }
    $("btn-theme").addEventListener("click", () => {
      const current = document.documentElement.dataset.theme;
      const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
      const next = current ? (current === "dark" ? "light" : "dark") : prefersDark ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      localStorage.setItem("minnie-theme", next);
    });
  }

  /* ---------- TABS ---------- */
  function switchTab(tabName) {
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
    if (tabName === "memory") loadMemories();
    if (tabName === "tasks") loadTasks();
    if (tabName === "obsidian") loadObsidian();
  }

  /* ---------- HEALTH ---------- */
  async function refreshHealth(quiet = false) {
    const pills = $("endpoint-pills");
    const overall = $("overall-pill");
    try {
      const { data } = await api("/health");
      state.health = data;
      pills.replaceChildren();
      const endpoints = data.endpoints || {};
      for (const [name, info] of Object.entries(endpoints)) {
        const cls = info.ok
          ? "pill pill-ok"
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
            ? "offline (optional)"
            : "offline";
        pill.appendChild(document.createTextNode(`${name.toUpperCase()}: ${statusWord}`));
        pill.title = info.ok
          ? `${info.label} · Model: ${info.resolved_model || info.configured_model}`
          : `${info.label} · ${(info.error && info.error.message) || "Unavailable"}`;
        pills.appendChild(pill);
      }

      if (data.status === "ok") {
        overall.className = "pill pill-ok";
        overall.textContent = "All models ready";
      } else if (data.status === "degraded") {
        overall.className = "pill pill-warn";
        overall.textContent = "Pi ready · PC offline";
      } else {
        overall.className = "pill pill-danger";
        overall.textContent = "Required model offline";
      }
      if (!quiet) showToast("Health status refreshed");
    } catch (err) {
      pills.replaceChildren(el("span", "pill pill-danger", "Router unreachable"));
      overall.className = "pill pill-danger";
      overall.textContent = "Disconnected";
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
        msg.sender === "pc" ? "pill pill-pc" : msg.sender === "pi" ? "pill pill-ok" : "pill pill-muted";
      badges.appendChild(el("span", pillCls, `${senderLabel}${targetLabel}`));
      if (msg.model) badges.appendChild(el("span", null, msg.model));
      if (msg.latency_ms !== null && msg.latency_ms !== undefined) {
        badges.appendChild(el("span", null, `${msg.latency_ms} ms`));
      }
      if (msg.relay_from) {
        badges.appendChild(el("span", "pill pill-muted", `relay from ${msg.relay_from}`));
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
          const switchBtn = el("button", "btn btn-secondary btn-sm", "Switch route to Pi");
          switchBtn.type = "button";
          switchBtn.addEventListener("click", () => {
            $("chat-mode").value = "pi";
            showToast("Route switched to Pi");
          });
          actions.appendChild(switchBtn);
          card.appendChild(actions);
        }
      } else {
        card.appendChild(el("div", "msg-body", msg.content || ""));
        if (msg.content && msg.content.trim()) {
          const actions = el("div", "msg-actions");
          const saveMemBtn = el("button", "btn btn-sm", "+ Propose Memory");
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
              updateBadges();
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
    } catch (err) {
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
        const appBtn = el("button", "btn btn-primary btn-sm", "Approve");
        appBtn.type = "button";
        appBtn.addEventListener("click", async () => {
          await api(`/memories/${encodeURIComponent(mem.id)}/approve`, { method: "POST", body: {} });
          showToast("Memory approved");
          loadMemories();
          updateBadges();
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
          updateBadges();
        });
        actions.appendChild(rejBtn);
      }
      const delBtn = el("button", "btn btn-danger btn-sm", "Delete");
      delBtn.type = "button";
      delBtn.addEventListener("click", async () => {
        await api(`/memories/${encodeURIComponent(mem.id)}`, { method: "DELETE" });
        showToast("Memory deleted");
        loadMemories();
        updateBadges();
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
      await updateBadges();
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
      badges.appendChild(el("span", "pill pill-muted", `route: ${task.routing}`));
      if (task.used_endpoint) {
        badges.appendChild(el("span", "pill pill-pc", `ran on ${task.used_endpoint}`));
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
        card.appendChild(el("div", "task-result", task.result));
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
          updateBadges();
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
      await updateBadges();
    } else {
      showToast(res.data.error || "Could not enqueue task");
    }
  }

  async function handleRunNextTask() {
    const btn = $("btn-run-next");
    btn.disabled = true;
    btn.textContent = "Running…";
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
      await updateBadges();
      await refreshHealth(true);
    } finally {
      btn.disabled = false;
      btn.textContent = "▶ Run Next Task";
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
    banner.appendChild(el("span", "pill pill-ok", "Connected"));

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
    perm.className = data.writable ? "pill pill-ok" : "pill pill-muted";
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

  /* ---------- BADGES ---------- */
  async function updateBadges() {
    try {
      const [memRes, taskRes] = await Promise.all([
        api("/memories?status=proposed"),
        api("/tasks"),
      ]);
      const proposedCount = (memRes.data.memories || []).length;
      const bProp = $("badge-proposed");
      bProp.textContent = String(proposedCount);
      bProp.hidden = proposedCount === 0;

      const activeTasks = (taskRes.data.tasks || []).filter(
        (t) => t.status === "pending" || t.status === "waiting_for_pc"
      ).length;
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

    $("btn-refresh-health").addEventListener("click", () => refreshHealth(false));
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

    refreshHealth(true);
    loadConversations();
    updateBadges();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
