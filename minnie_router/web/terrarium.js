/* Minnie Living Glass Terrarium — Zero-dependency interactive botanical SVG habitat */
(() => {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";

  const CREATURE_OPTIONS = [
    ["moss-beetle", "Moss Beetle (Steadfast Keeper)"],
    ["terracotta-owl", "Terracotta Owl (Cozy Watcher)"],
    ["sun-firefly", "Sunbeam Firefly (Quick Muse)"],
    ["crystal-fern", "Crystal Fern Spirit (Architect)"],
    ["mycelium-weaver", "Mycelium Weaver (Crafter)"],
  ];

  const HABITAT_SLOTS = {
    pi: { x: 255, y: 348 },
    pc: { x: 622, y: 244 },
    gemini: { x: 446, y: 158 },
    agy: { x: 454, y: 312 },
    codex: { x: 642, y: 360 },
  };

  const FALLBACK_SLOTS = [
    { x: 310, y: 245 },
    { x: 545, y: 215 },
    { x: 365, y: 365 },
    { x: 540, y: 365 },
  ];

  const LIGHT_PALETTES = {
    day: {
      skyTop: "#f9f3e4",
      skyMid: "#e3ebd9",
      skyBot: "#c7d8be",
      beamOpacity: "0.34",
      starsOpacity: "0",
      glassTint: "rgba(255, 252, 244, 0.20)",
    },
    dusk: {
      skyTop: "#f3d5bc",
      skyMid: "#e5b699",
      skyBot: "#9b937d",
      beamOpacity: "0.26",
      starsOpacity: "0.28",
      glassTint: "rgba(255, 224, 190, 0.16)",
    },
    night: {
      skyTop: "#1a2828",
      skyMid: "#243937",
      skyBot: "#2c463d",
      beamOpacity: "0.06",
      starsOpacity: "0.88",
      glassTint: "rgba(186, 220, 206, 0.08)",
    },
  };

  const tState = {
    selection: { kind: "agent", id: "pi" },
    lightMode: localStorage.getItem("minnie-terrarium-light") || "auto",
    mist: localStorage.getItem("minnie-terrarium-mist") === "on",
    motionPaused: localStorage.getItem("minnie-terrarium-motion") === "paused",
    roster: [],
    activity: { active: {}, recent_events: [], quotas: {} },
    proposedMemories: [],
    approvedMemories: [],
    tasks: [],
    lastReplies: {},
    sending: false,
    pollTimer: null,
  };

  function svgEl(tag, attrs = {}, text) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v !== undefined && v !== null) node.setAttribute(k, String(v));
    }
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function studio() {
    return window.MinnieStudio;
  }

  function resolveLightMode() {
    if (tState.lightMode !== "auto") return tState.lightMode;
    const hr = new Date().getHours();
    if (hr >= 6 && hr < 17) return "day";
    if (hr >= 17 && hr < 20) return "dusk";
    return "night";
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

  function extractWeeklyQuotaPercent(quota) {
    const groups = quota && quota.command && quota.command.data && quota.command.data.groups;
    if (!Array.isArray(groups) || !groups.length) return null;
    const primaryGroup =
      groups.find((g) => g && /gemini/i.test(String(g.name || ""))) || groups[0];
    const buckets = primaryGroup && primaryGroup.buckets;
    if (!Array.isArray(buckets)) return null;
    const bw = buckets.find((b) => b && (b.window === "weekly" || /weekly/i.test(String(b.id || ""))));
    if (bw && typeof bw.remaining_fraction === "number") {
      return Math.max(0, Math.min(100, Math.round(bw.remaining_fraction * 100)));
    }
    return null;
  }

  function getMergedAgents() {
    const s = studio();
    const healthEps = (s && s.getState().health && s.getState().health.endpoints) || {};
    const activeMap = (tState.activity && tState.activity.active) || {};
    const quotaMap = (tState.activity && tState.activity.quotas) || {};

    const sourceList = tState.roster.length
      ? tState.roster
      : Object.keys(healthEps).map((k) => ({
          endpoint: k,
          label: healthEps[k].label || k,
          provider: healthEps[k].provider || "ollama",
          role_name: healthEps[k].role_name || healthEps[k].label || k,
          creature: healthEps[k].creature || "moss-beetle",
          accent_color: healthEps[k].accent_color || "#4d7c52",
          supports_build: Boolean(healthEps[k].supports_build),
          think_model: healthEps[k].think_model || healthEps[k].configured_model || "",
          build_model: healthEps[k].build_model || "",
          description: healthEps[k].description || "",
          optional: Boolean(healthEps[k].optional),
        }));

    return sourceList.map((item) => {
      const h = healthEps[item.endpoint] || {};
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
        latency_ms: h.latency_ms,
        resolved_model: h.resolved_model || item.think_model || h.configured_model || "—",
        error: h.error || null,
        active: act,
        working: Boolean(act),
        quota,
        quotaPct: fiveHrPct,
        usageSummary,
      };
    });
  }

  async function refreshTerrariumData(quiet = true) {
    const s = studio();
    if (!s) return;
    try {
      const [rosterRes, actRes, propRes, appRes, taskRes] = await Promise.all([
        s.api("/roster"),
        s.api("/activity"),
        s.api("/memories?status=proposed"),
        s.api("/memories?status=approved"),
        s.api("/tasks"),
      ]);
      if (rosterRes.ok && Array.isArray(rosterRes.data.agents)) {
        tState.roster = rosterRes.data.agents;
      }
      if (actRes.ok) {
        tState.activity = actRes.data;
      }
      if (propRes.ok) {
        tState.proposedMemories = propRes.data.memories || [];
      }
      if (appRes.ok) {
        tState.approvedMemories = appRes.data.memories || [];
      }
      if (taskRes.ok) {
        tState.tasks = taskRes.data.tasks || [];
      }
    } catch {
      if (!quiet) s.showToast("Could not refresh Terrarium ecology");
    }
    renderTerrarium();
  }

  /* ---------- CREATURE SVG ILLUSTRATIONS ---------- */
  function buildCreatureArtwork(creature, online, working, quotaPct) {
    const g = svgEl("g");

    // Soft working / aura ring behind creature
    if (working) {
      g.appendChild(
        svgEl("circle", {
          cx: 0,
          cy: -18,
          r: 36,
          fill: "rgba(226, 162, 59, 0.28)",
          stroke: "#e2a23b",
          "stroke-width": 2,
          class: "t-anim-working",
        })
      );
      for (let i = 0; i < 3; i += 1) {
        g.appendChild(
          svgEl("circle", {
            cx: -14 + i * 14,
            cy: -36 - i * 4,
            r: 2.8,
            fill: "#f7d47c",
            class: "t-anim-spore",
            style: `animation-delay: ${i * 0.7}s`,
          })
        );
      }
    } else if (online) {
      g.appendChild(
        svgEl("circle", {
          cx: 0,
          cy: -18,
          r: 28,
          fill: "rgba(205, 218, 176, 0.22)",
        })
      );
    }

    // Focus / selection ring
    g.appendChild(
      svgEl("ellipse", {
        cx: 0,
        cy: -16,
        rx: 34,
        ry: 28,
        class: "t-focus-ring",
      })
    );

    if (creature === "terracotta-owl") {
      // Cozy terracotta studio owl
      g.appendChild(svgEl("ellipse", { cx: 0, cy: -22, rx: 20, ry: 22, fill: "#c66446", stroke: "#5c2f21", "stroke-width": 2 }));
      g.appendChild(svgEl("ellipse", { cx: 0, cy: -16, rx: 13, ry: 13, fill: "#f2dec3" }));
      // Ear tufts
      g.appendChild(svgEl("path", { d: "M -15 -37 L -20 -47 L -7 -41 Z", fill: "#a44b31", stroke: "#5c2f21", "stroke-width": 1.6 }));
      g.appendChild(svgEl("path", { d: "M 15 -37 L 20 -47 L 7 -41 Z", fill: "#a44b31", stroke: "#5c2f21", "stroke-width": 1.6 }));
      // Wings
      g.appendChild(svgEl("path", { d: "M -19 -24 Q -26 -14 -16 -5", fill: "none", stroke: "#8a3c25", "stroke-width": 3, "stroke-linecap": "round" }));
      g.appendChild(svgEl("path", { d: "M 19 -24 Q 26 -14 16 -5", fill: "none", stroke: "#8a3c25", "stroke-width": 3, "stroke-linecap": "round" }));
      // Eyes: bright awake vs peaceful closed arcs
      if (online) {
        g.appendChild(svgEl("circle", { cx: -7, cy: -26, r: 5, fill: "#fff8e8", stroke: "#4b2c1d", "stroke-width": 1.4 }));
        g.appendChild(svgEl("circle", { cx: 7, cy: -26, r: 5, fill: "#fff8e8", stroke: "#4b2c1d", "stroke-width": 1.4 }));
        g.appendChild(svgEl("circle", { cx: -7, cy: -26, r: 2.3, fill: "#2b2119" }));
        g.appendChild(svgEl("circle", { cx: 7, cy: -26, r: 2.3, fill: "#2b2119" }));
      } else {
        g.appendChild(svgEl("path", { d: "M -11 -25 Q -7 -21 -3 -25", fill: "none", stroke: "#4b2c1d", "stroke-width": 2, "stroke-linecap": "round" }));
        g.appendChild(svgEl("path", { d: "M 3 -25 Q 7 -21 11 -25", fill: "none", stroke: "#4b2c1d", "stroke-width": 2, "stroke-linecap": "round" }));
        g.appendChild(svgEl("text", { x: 16, y: -38, fill: "#7d5b44", "font-size": 11, "font-weight": 800, class: "t-anim-zzz" }, "z"));
        g.appendChild(svgEl("text", { x: 24, y: -46, fill: "#9b7a60", "font-size": 9, "font-weight": 800, class: "t-anim-zzz", style: "animation-delay: 0.9s" }, "z"));
      }
      // Beak
      g.appendChild(svgEl("path", { d: "M -3 -21 L 3 -21 L 0 -16 Z", fill: "#e2a23b" }));
      return g;
    }

    if (creature === "sun-firefly") {
      // Sunbeam Firefly (Gemini Light Chat)
      const glow = online ? "#f7cb56" : "#cbb898";
      g.appendChild(svgEl("circle", { cx: 0, cy: -18, r: 21, fill: online ? "rgba(247, 203, 86, 0.34)" : "rgba(180, 165, 140, 0.14)" }));
      // Delicate wings
      g.appendChild(svgEl("ellipse", { cx: -13, cy: -24, rx: 12, ry: 6, transform: "rotate(-22 -13 -24)", fill: "rgba(255, 250, 234, 0.85)", stroke: "#9c7b41", "stroke-width": 1.3 }));
      g.appendChild(svgEl("ellipse", { cx: 13, cy: -24, rx: 12, ry: 6, transform: "rotate(22 13 -24)", fill: "rgba(255, 250, 234, 0.85)", stroke: "#9c7b41", "stroke-width": 1.3 }));
      // Body + glowing tail lantern
      g.appendChild(svgEl("ellipse", { cx: 0, cy: -22, rx: 6, ry: 9, fill: "#59412d" }));
      g.appendChild(svgEl("circle", { cx: 0, cy: -11, r: 8, fill: glow, stroke: "#8f611b", "stroke-width": 1.5 }));
      g.appendChild(svgEl("circle", { cx: -2, cy: -13, r: 2.2, fill: "#fffdf2" }));
      return g;
    }

    if (creature === "crystal-fern") {
      // Crystal Fern Spirit (Antigravity) + radial quota aura ring
      const ringPct = quotaPct !== null ? quotaPct : online ? 100 : 18;
      const r = 27;
      const circ = 2 * Math.PI * r;
      const dash = (circ * ringPct) / 100;
      g.appendChild(
        svgEl("circle", {
          cx: 0,
          cy: -22,
          r,
          fill: "none",
          stroke: "rgba(135, 102, 166, 0.22)",
          "stroke-width": 3.5,
        })
      );
      g.appendChild(
        svgEl("circle", {
          cx: 0,
          cy: -22,
          r,
          fill: "none",
          stroke: online ? "#8c64b0" : "#b7a58f",
          "stroke-width": 3.5,
          "stroke-dasharray": `${dash.toFixed(1)} ${circ.toFixed(1)}`,
          "stroke-linecap": "round",
          transform: "rotate(-90 0 -22)",
        })
      );
      // Leaf fronds around crystal core
      g.appendChild(svgEl("path", { d: "M -2 -8 Q -22 -16 -18 -34 Q -8 -26 -2 -14 Z", fill: "#699363", stroke: "#2c5236", "stroke-width": 1.4 }));
      g.appendChild(svgEl("path", { d: "M 2 -8 Q 22 -16 18 -34 Q 8 -26 2 -14 Z", fill: "#82a876", stroke: "#2c5236", "stroke-width": 1.4 }));
      // Faceted botanical crystal spirit
      g.appendChild(
        svgEl("polygon", {
          points: "0,-42 11,-24 6,-6 -6,-6 -11,-24",
          fill: online ? "#b38cd6" : "#b9b0a6",
          stroke: "#4c3563",
          "stroke-width": 1.8,
        })
      );
      g.appendChild(svgEl("polygon", { points: "0,-42 5,-24 0,-10 -5,-24", fill: "rgba(255,250,245,0.45)" }));
      if (online) {
        g.appendChild(svgEl("circle", { cx: -3.5, cy: -22, r: 1.7, fill: "#2b2119" }));
        g.appendChild(svgEl("circle", { cx: 3.5, cy: -22, r: 1.7, fill: "#2b2119" }));
      }
      return g;
    }

    if (creature === "mycelium-weaver") {
      // Mycelium Weaver (Codex) — warm woven-cap mushroom/loom spirit
      g.appendChild(svgEl("ellipse", { cx: 0, cy: -11, rx: 11, ry: 11, fill: "#f2e4ca", stroke: "#63462c", "stroke-width": 1.7 }));
      // Wide woven ochre cap
      g.appendChild(svgEl("path", { d: "M -23 -18 Q 0 -43 23 -18 Q 0 -12 -23 -18 Z", fill: online ? "#d4843d" : "#a9927a", stroke: "#613919", "stroke-width": 1.8 }));
      g.appendChild(svgEl("circle", { cx: -8, cy: -25, r: 2.6, fill: "#f8ecd3" }));
      g.appendChild(svgEl("circle", { cx: 5, cy: -28, r: 3.2, fill: "#f8ecd3" }));
      g.appendChild(svgEl("circle", { cx: 12, cy: -22, r: 2.1, fill: "#f8ecd3" }));
      // Delicate woven golden threads
      g.appendChild(svgEl("path", { d: "M -14 -8 Q -22 -2 -18 4 M 14 -8 Q 22 -2 18 4", fill: "none", stroke: "#c99846", "stroke-width": 1.6, "stroke-linecap": "round" }));
      if (online) {
        g.appendChild(svgEl("circle", { cx: -4, cy: -11, r: 1.8, fill: "#2b2119" }));
        g.appendChild(svgEl("circle", { cx: 4, cy: -11, r: 1.8, fill: "#2b2119" }));
      } else {
        g.appendChild(svgEl("path", { d: "M -6 -11 L -2 -11 M 2 -11 L 6 -11", stroke: "#5c4332", "stroke-width": 1.8, "stroke-linecap": "round" }));
      }
      return g;
    }

    // Default: moss-beetle (Pi — Always-On Keeper)
    g.appendChild(svgEl("ellipse", { cx: 0, cy: -14, rx: 22, ry: 15, fill: online ? "#3f7a4d" : "#788578", stroke: "#203e27", "stroke-width": 2 }));
    g.appendChild(svgEl("path", { d: "M -20 -14 Q 0 -24 20 -14", fill: "none", stroke: "#203e27", "stroke-width": 1.5 }));
    // Little sprout on its back!
    g.appendChild(svgEl("path", { d: "M 0 -28 Q 0 -38 7 -41", fill: "none", stroke: "#2d5c37", "stroke-width": 2, "stroke-linecap": "round" }));
    g.appendChild(svgEl("ellipse", { cx: 9, cy: -41, rx: 6, ry: 3.2, transform: "rotate(-22 9 -41)", fill: "#98b772", stroke: "#2d5c37", "stroke-width": 1.2 }));
    g.appendChild(svgEl("ellipse", { cx: -5, cy: -38, rx: 5, ry: 2.8, transform: "rotate(26 -5 -38)", fill: "#b7cf8b", stroke: "#2d5c37", "stroke-width": 1.2 }));
    // Warm lantern dot
    g.appendChild(svgEl("circle", { cx: -9, cy: -16, r: 4, fill: online ? "#f2cb63" : "#b8b1a3" }));
    // Eyes & tiny antennae
    g.appendChild(svgEl("circle", { cx: 13, cy: -15, r: 2.2, fill: "#fffaf0" }));
    g.appendChild(svgEl("circle", { cx: 13.7, cy: -15, r: 1.1, fill: "#1e1a16" }));
    g.appendChild(svgEl("path", { d: "M 19 -18 Q 25 -24 28 -22 M 19 -13 Q 26 -14 29 -10", fill: "none", stroke: "#2d4c32", "stroke-width": 1.6, "stroke-linecap": "round" }));
    return g;
  }

  /* ---------- FULL SVG HABITAT RENDER ---------- */
  function renderTerrariumSvg(svg, agents) {
    svg.replaceChildren();
    const light = resolveLightMode();
    const pal = LIGHT_PALETTES[light] || LIGHT_PALETTES.day;
    const s = studio();
    const st = s ? s.getState() : {};
    const obs = st.obsidianStatus || {};
    const pendingTasks = tState.tasks.filter((t) => t.status === "pending" || t.status === "waiting_for_pc");

    // Defs: gradients & dome clip path
    const defs = svgEl("defs");
    const skyGrad = svgEl("linearGradient", { id: "t-sky-grad", x1: "0%", y1: "0%", x2: "0%", y2: "100%" });
    skyGrad.appendChild(svgEl("stop", { offset: "0%", "stop-color": pal.skyTop }));
    skyGrad.appendChild(svgEl("stop", { offset: "58%", "stop-color": pal.skyMid }));
    skyGrad.appendChild(svgEl("stop", { offset: "100%", "stop-color": pal.skyBot }));
    defs.appendChild(skyGrad);

    const soilGrad = svgEl("linearGradient", { id: "t-soil-grad", x1: "0%", y1: "0%", x2: "0%", y2: "100%" });
    soilGrad.appendChild(svgEl("stop", { offset: "0%", "stop-color": "#5c402c" }));
    soilGrad.appendChild(svgEl("stop", { offset: "48%", "stop-color": "#3d2a1d" }));
    soilGrad.appendChild(svgEl("stop", { offset: "100%", "stop-color": "#251810" }));
    defs.appendChild(soilGrad);

    const clayGrad = svgEl("linearGradient", { id: "t-clay-grad", x1: "0%", y1: "0%", x2: "100%", y2: "0%" });
    clayGrad.appendChild(svgEl("stop", { offset: "0%", "stop-color": "#ad4f35" }));
    clayGrad.appendChild(svgEl("stop", { offset: "50%", "stop-color": "#cf6f50" }));
    clayGrad.appendChild(svgEl("stop", { offset: "100%", "stop-color": "#9b432b" }));
    defs.appendChild(clayGrad);

    const clip = svgEl("clipPath", { id: "t-dome-clip" });
    clip.appendChild(
      svgEl("path", {
        d: "M 95 450 L 95 255 C 95 95 245 34 450 34 C 655 34 805 95 805 255 L 805 450 Z",
      })
    );
    defs.appendChild(clip);
    svg.appendChild(defs);

    // Warm desk surface behind the glass cloche
    svg.appendChild(svgEl("rect", { x: 0, y: 0, width: 900, height: 540, fill: light === "night" ? "#212724" : "#ece2d0" }));
    svg.appendChild(svgEl("ellipse", { cx: 450, cy: 492, rx: 385, ry: 28, fill: "rgba(44, 30, 18, 0.16)" }));

    // Everything inside the glass dome
    const domeContent = svgEl("g", { "clip-path": "url(#t-dome-clip)" });
    domeContent.appendChild(svgEl("rect", { x: 85, y: 24, width: 730, height: 435, fill: "url(#t-sky-grad)" }));

    // Soft diagonal sunbeams
    const beams = svgEl("g", { opacity: pal.beamOpacity });
    beams.appendChild(svgEl("polygon", { points: "170,30 320,30 490,410 310,410", fill: "#fff7dc" }));
    beams.appendChild(svgEl("polygon", { points: "410,30 520,30 690,410 580,410", fill: "#fff7dc" }));
    domeContent.appendChild(beams);

    // Night firefly stars
    if (Number(pal.starsOpacity) > 0) {
      const stars = svgEl("g", { opacity: pal.starsOpacity });
      [
        [235, 118, 2.2],
        [330, 88, 1.8],
        [540, 96, 2.4],
        [665, 134, 1.9],
        [395, 146, 1.5],
        [605, 168, 2.0],
      ].forEach(([cx, cy, r]) => {
        stars.appendChild(svgEl("circle", { cx, cy, r, fill: "#f7dfa0" }));
      });
      domeContent.appendChild(stars);
    }

    // Background ferns swaying softly
    const bgFerns = svgEl("g", { opacity: "0.78" });
    bgFerns.appendChild(
      svgEl("path", {
        d: "M 160 390 Q 150 280 218 205 Q 195 288 188 390 Z",
        fill: "#6a9563",
        class: "t-anim-fern",
      })
    );
    bgFerns.appendChild(
      svgEl("path", {
        d: "M 730 390 Q 750 270 676 188 Q 705 282 706 390 Z",
        fill: "#5b8658",
        class: "t-anim-fern",
        style: "animation-delay: 1.2s",
      })
    );
    bgFerns.appendChild(
      svgEl("path", {
        d: "M 420 385 Q 408 265 470 198 Q 452 285 452 385 Z",
        fill: "#7da671",
        class: "t-anim-fern",
        style: "animation-delay: 0.6s",
      })
    );
    domeContent.appendChild(bgFerns);

    // Driftwood perch branch (for PC Owl & Task vine)
    domeContent.appendChild(
      svgEl("path", {
        d: "M 515 375 C 545 310 582 265 658 250 C 700 242 745 224 785 204",
        fill: "none",
        stroke: "#6c4c34",
        "stroke-width": 16,
        "stroke-linecap": "round",
      })
    );
    domeContent.appendChild(
      svgEl("path", {
        d: "M 522 368 C 550 312 586 270 658 254",
        fill: "none",
        stroke: "#8b6647",
        "stroke-width": 5,
        "stroke-linecap": "round",
      })
    );

    // Rolling moss mounds
    domeContent.appendChild(svgEl("path", { d: "M 90 368 Q 225 316 378 356 Q 525 322 668 356 Q 748 338 815 362 L 815 412 L 90 412 Z", fill: "#467549" }));
    domeContent.appendChild(svgEl("path", { d: "M 90 382 Q 255 344 430 374 Q 605 346 815 378 L 815 415 L 90 415 Z", fill: "#699862" }));

    // Central mossy boulder (Pi's stone)
    domeContent.appendChild(svgEl("ellipse", { cx: 255, cy: 360, rx: 52, ry: 22, fill: "#7a776d", stroke: "#524f47", "stroke-width": 1.6 }));
    domeContent.appendChild(svgEl("path", { d: "M 212 355 Q 252 334 295 352 Q 255 348 212 355 Z", fill: "#8eb272" }));

    // Layered soil cross-section at the bottom of the dome
    domeContent.appendChild(svgEl("path", { d: "M 90 388 Q 275 374 455 390 Q 645 376 815 388 L 815 456 L 90 456 Z", fill: "url(#t-soil-grad)" }));

    // Subtle glowing underground mycelium roots connecting the studio ecology!
    const roots = svgEl("g", { opacity: "0.52" });
    roots.appendChild(svgEl("path", { d: "M 178 398 Q 260 426 365 412 Q 468 432 588 414 Q 685 426 742 396", fill: "none", stroke: "#d9b778", "stroke-width": 1.8, "stroke-dasharray": "5 5" }));
    roots.appendChild(svgEl("path", { d: "M 255 386 Q 320 416 454 398 Q 545 420 642 394", fill: "none", stroke: "#b7cf8b", "stroke-width": 1.5, "stroke-dasharray": "3 6" }));
    // Tiny soil pebbles
    [
      [155, 422, 6, 3.5],
      [285, 434, 8, 4.5],
      [420, 426, 5, 3],
      [560, 436, 7, 4],
      [710, 424, 6, 3.5],
    ].forEach(([cx, cy, rx, ry]) => {
      roots.appendChild(svgEl("ellipse", { cx, cy, rx, ry, fill: "#6e5540", opacity: "0.7" }));
    });
    domeContent.appendChild(roots);

    // ----- INTERACTIVE MEMORY MUSHROOMS (Lower Left) -----
    const memGroup = svgEl("g", {
      transform: "translate(168, 376)",
      class: `t-interactive t-creature-group${tState.selection.kind === "memory" ? " is-selected" : ""}`,
      role: "button",
      tabindex: "0",
      "aria-label": `Memory Soil: ${tState.approvedMemories.length} approved, ${tState.proposedMemories.length} proposed`,
    });
    memGroup.appendChild(svgEl("ellipse", { cx: 0, cy: -12, rx: 38, ry: 24, class: "t-focus-ring" }));
    // Proposed glowing mushrooms + approved cream toadstools
    const hasProp = tState.proposedMemories.length > 0;
    const drawMush = (mx, my, scale, capColor) => {
      const mg = svgEl("g", { transform: `translate(${mx}, ${my}) scale(${scale})` });
      mg.appendChild(svgEl("rect", { x: -4, y: -14, width: 8, height: 15, rx: 3, fill: "#f2e5c6", stroke: "#694e36", "stroke-width": 1.4 }));
      mg.appendChild(svgEl("path", { d: "M -15 -12 Q 0 -30 15 -12 Z", fill: capColor, stroke: "#694e36", "stroke-width": 1.5 }));
      mg.appendChild(svgEl("circle", { cx: -4, cy: -18, r: 2, fill: "#fff8e8" }));
      mg.appendChild(svgEl("circle", { cx: 5, cy: -16, r: 1.6, fill: "#fff8e8" }));
      return mg;
    };
    memGroup.appendChild(drawMush(-16, 4, 0.88, "#d5bfa0"));
    memGroup.appendChild(drawMush(14, 6, 0.78, "#c99f74"));
    const mainMush = drawMush(0, 2, 1.05, hasProp ? "#e6a43c" : "#c46345");
    if (hasProp) {
      memGroup.appendChild(svgEl("circle", { cx: 0, cy: -14, r: 22, fill: "rgba(230, 164, 60, 0.28)", class: "t-anim-working" }));
    }
    memGroup.appendChild(mainMush);
    const memPill = svgEl("g", { class: "t-label-pill", transform: "translate(0, 26)" });
    memPill.appendChild(svgEl("rect", { x: -48, y: -11, width: 96, height: 22, rx: 11 }));
    memPill.appendChild(svgEl("text", { x: 0, y: 3, "text-anchor": "middle", class: "t-label-name" }, `Memory (${tState.approvedMemories.length}${hasProp ? `+${tState.proposedMemories.length}` : ""})`));
    memGroup.appendChild(memPill);
    const selectMem = () => {
      tState.selection = { kind: "memory", id: "memory" };
      renderTerrarium();
    };
    memGroup.addEventListener("click", selectMem);
    memGroup.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        selectMem();
      }
    });
    domeContent.appendChild(memGroup);

    // ----- INTERACTIVE TASK SEED PODS (Upper Right Hanging Vine) -----
    const taskGroup = svgEl("g", {
      transform: "translate(716, 152)",
      class: `t-interactive t-creature-group${tState.selection.kind === "tasks" ? " is-selected" : ""}`,
      role: "button",
      tabindex: "0",
      "aria-label": `Task Vine: ${pendingTasks.length} active tasks`,
    });
    taskGroup.appendChild(svgEl("ellipse", { cx: 0, cy: 14, rx: 42, ry: 32, class: "t-focus-ring" }));
    taskGroup.appendChild(svgEl("path", { d: "M -28 -26 Q 0 -8 30 -24", fill: "none", stroke: "#48734b", "stroke-width": 3, "stroke-linecap": "round" }));
    const podCount = Math.max(1, Math.min(3, pendingTasks.length || 1));
    for (let i = 0; i < podCount; i += 1) {
      const px = (i - (podCount - 1) / 2) * 22;
      const pod = svgEl("g", { transform: `translate(${px}, 0)`, class: "t-anim-sway", style: `animation-delay: ${i * 0.5}s` });
      pod.appendChild(svgEl("line", { x1: 0, y1: -16, x2: 0, y2: 4, stroke: "#48734b", "stroke-width": 1.8 }));
      pod.appendChild(
        svgEl("path", {
          d: "M 0 0 C 9 10 9 22 0 26 C -9 22 -9 10 0 0 Z",
          fill: pendingTasks.length > 0 ? "#e8aa42" : "#b8c98a",
          stroke: "#5c4329",
          "stroke-width": 1.5,
        })
      );
      pod.appendChild(svgEl("circle", { cx: -2, cy: 12, r: 2, fill: "#fffaf0", opacity: "0.8" }));
      taskGroup.appendChild(pod);
    }
    const taskPill = svgEl("g", { class: "t-label-pill", transform: "translate(0, 44)" });
    taskPill.appendChild(svgEl("rect", { x: -46, y: -11, width: 92, height: 22, rx: 11 }));
    taskPill.appendChild(svgEl("text", { x: 0, y: 3, "text-anchor": "middle", class: "t-label-name" }, `Seeds (${pendingTasks.length})`));
    taskGroup.appendChild(taskPill);
    const selectTasks = () => {
      tState.selection = { kind: "tasks", id: "tasks" };
      renderTerrarium();
    };
    taskGroup.addEventListener("click", selectTasks);
    taskGroup.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        selectTasks();
      }
    });
    domeContent.appendChild(taskGroup);

    // ----- INTERACTIVE OBSIDIAN QUARTZ CRYSTAL (Lower Right) -----
    const obsGroup = svgEl("g", {
      transform: "translate(746, 368)",
      class: `t-interactive t-creature-group${tState.selection.kind === "obsidian" ? " is-selected" : ""}`,
      role: "button",
      tabindex: "0",
      "aria-label": `Obsidian Crystal: ${obs.note_count || 0} notes`,
    });
    obsGroup.appendChild(svgEl("ellipse", { cx: 0, cy: -16, rx: 36, ry: 28, class: "t-focus-ring" }));
    const obsLive = Boolean(obs.enabled && obs.exists);
    obsGroup.appendChild(svgEl("polygon", { points: "-16,4 -10,-26 0,-18 2,4", fill: obsLive ? "#7c5c9c" : "#96909c", stroke: "#3c2852", "stroke-width": 1.5 }));
    obsGroup.appendChild(svgEl("polygon", { points: "-4,6 4,-38 16,-24 14,6", fill: obsLive ? "#9f7ac2" : "#aca6b2", stroke: "#3c2852", "stroke-width": 1.6 }));
    obsGroup.appendChild(svgEl("polygon", { points: "10,4 20,-18 26,-6 22,4", fill: obsLive ? "#bfa0de" : "#bdb7c2", stroke: "#3c2852", "stroke-width": 1.4 }));
    const obsPill = svgEl("g", { class: "t-label-pill", transform: "translate(-4, 24)" });
    obsPill.appendChild(svgEl("rect", { x: -46, y: -11, width: 92, height: 22, rx: 11 }));
    obsPill.appendChild(svgEl("text", { x: 0, y: 3, "text-anchor": "middle", class: "t-label-name" }, `Vault (${obs.note_count || 0})`));
    obsGroup.appendChild(obsPill);
    const selectObs = () => {
      tState.selection = { kind: "obsidian", id: "obsidian" };
      renderTerrarium();
    };
    obsGroup.addEventListener("click", selectObs);
    obsGroup.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        selectObs();
      }
    });
    domeContent.appendChild(obsGroup);

    // ----- AGENT CREATURES -----
    let fallbackIdx = 0;
    for (const agent of agents) {
      const slot = HABITAT_SLOTS[agent.endpoint] || FALLBACK_SLOTS[fallbackIdx++ % FALLBACK_SLOTS.length];
      const isSelected = tState.selection.kind === "agent" && tState.selection.id === agent.endpoint;
      const animClass = agent.creature === "sun-firefly" ? "t-anim-fly" : "t-anim-breathe";

      const grp = svgEl("g", {
        transform: `translate(${slot.x}, ${slot.y})`,
        class: `t-interactive t-creature-group${isSelected ? " is-selected" : ""}${agent.ok ? "" : " is-offline"}`,
        role: "button",
        tabindex: "0",
        "aria-label": `${agent.role_name} (${agent.endpoint}) — ${agent.working ? agent.active.status : agent.ok ? "online" : "sleeping"}`,
      });

      const animWrap = svgEl("g", { class: agent.ok || agent.working ? animClass : "" });
      animWrap.appendChild(buildCreatureArtwork(agent.creature, agent.ok, agent.working, agent.quotaPct));
      grp.appendChild(animWrap);

      // Nameplate pill underneath creature
      const pill = svgEl("g", { class: "t-label-pill", transform: "translate(0, 22)" });
      pill.appendChild(svgEl("rect", { x: -64, y: -13, width: 128, height: 32, rx: 12 }));
      // Status indicator dot
      pill.appendChild(
        svgEl("circle", {
          cx: -52,
          cy: -2,
          r: 4,
          fill: agent.working ? "#e2a23b" : agent.ok ? "#4d7c52" : "#b89c80",
        })
      );
      pill.appendChild(svgEl("text", { x: -42, y: 1, class: "t-label-name" }, agent.role_name.slice(0, 16)));
      const us = agent.usageSummary;
      const subTxt = agent.working
        ? `${agent.active.status === "building" ? "Building" : "Thinking"}…`
        : !agent.ok
          ? `${agent.endpoint.toUpperCase()} · resting`
          : us && us.tier === "subscription_quota"
            ? us.badge_short.slice(0, 18)
            : us && us.tier === "local_free"
              ? `${agent.endpoint.toUpperCase()} · ∞ free`
              : us && us.chip_badge
                ? `${agent.endpoint.toUpperCase()} · ${us.chip_badge}`.slice(0, 19)
                : `${agent.endpoint.toUpperCase()} · awake`;
      pill.appendChild(svgEl("text", { x: -42, y: 13, class: "t-label-sub" }, subTxt));
      grp.appendChild(pill);

      const selectAgent = () => {
        tState.selection = { kind: "agent", id: agent.endpoint };
        renderTerrarium();
      };
      grp.addEventListener("click", selectAgent);
      grp.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          selectAgent();
        }
      });
      domeContent.appendChild(grp);
    }

    // Optional soft glass mist overlay
    const mist = svgEl("g", { class: "t-mist-overlay" });
    mist.appendChild(svgEl("rect", { x: 85, y: 24, width: 730, height: 435, fill: "rgba(255, 252, 245, 0.24)" }));
    [
      [180, 160, 3],
      [215, 225, 2.2],
      [685, 190, 3.2],
      [740, 260, 2.5],
      [340, 110, 2.4],
      [590, 130, 2.8],
    ].forEach(([cx, cy, r]) => {
      mist.appendChild(svgEl("circle", { cx, cy, r, fill: "rgba(255,255,255,0.68)" }));
    });
    domeContent.appendChild(mist);

    svg.appendChild(domeContent);

    // Glass dome outline & specular highlights
    svg.appendChild(
      svgEl("path", {
        d: "M 95 450 L 95 255 C 95 95 245 34 450 34 C 655 34 805 95 805 255 L 805 450 Z",
        fill: pal.glassTint,
        stroke: "#6f5c4a",
        "stroke-width": 3,
      })
    );
    // Curved glass reflection strokes
    svg.appendChild(
      svgEl("path", {
        d: "M 122 250 C 124 134 226 70 356 54",
        fill: "none",
        stroke: "rgba(255, 252, 245, 0.62)",
        "stroke-width": 7,
        "stroke-linecap": "round",
      })
    );
    svg.appendChild(
      svgEl("path", {
        d: "M 776 244 C 774 166 734 114 662 84",
        fill: "none",
        stroke: "rgba(255, 252, 245, 0.34)",
        "stroke-width": 4,
        "stroke-linecap": "round",
      })
    );
    // Brass finial knob on top of glass cloche
    svg.appendChild(svgEl("circle", { cx: 450, cy: 23, r: 10, fill: "#c69244", stroke: "#69491a", "stroke-width": 2 }));

    // Terracotta planter dish base
    svg.appendChild(svgEl("rect", { x: 76, y: 444, width: 748, height: 22, rx: 10, fill: "url(#t-clay-grad)", stroke: "#6b2f1d", "stroke-width": 2.2 }));
    svg.appendChild(svgEl("path", { d: "M 96 466 L 804 466 L 782 504 Q 778 512 768 512 L 132 512 Q 122 512 118 504 Z", fill: "url(#t-clay-grad)", stroke: "#6b2f1d", "stroke-width": 2.2 }));
  }

  /* ---------- CALM EARTHY DRAWER RENDER ---------- */
  function renderDrawer(container, agents) {
    const s = studio();
    const el = s.el;
    container.replaceChildren();

    if (tState.selection.kind === "memory") {
      renderMemoryDrawer(container, el, s);
      return;
    }
    if (tState.selection.kind === "tasks") {
      renderTasksDrawer(container, el, s);
      return;
    }
    if (tState.selection.kind === "obsidian") {
      renderObsidianDrawer(container, el, s);
      return;
    }

    const agent = agents.find((a) => a.endpoint === tState.selection.id) || agents[0];
    if (!agent) {
      container.appendChild(el("p", "terrarium-subtitle", "Loading Terrarium inhabitants…"));
      return;
    }

    const head = el("div", "t-drawer-head");
    const titles = el("div");
    titles.appendChild(el("h3", "t-drawer-title", agent.role_name));
    titles.appendChild(el("p", "t-drawer-sub", `${agent.label} (${agent.endpoint.toUpperCase()})`));
    head.appendChild(titles);

    const statusBadge = agent.working
      ? el("span", "t-badge t-badge-working", agent.active.status === "building" ? "Building…" : "Thinking…")
      : agent.ok
        ? el("span", "t-badge t-badge-online", "Awake")
        : el("span", "t-badge t-badge-sleep", agent.optional ? "Resting (Opt)" : "Offline");
    head.appendChild(statusBadge);
    container.appendChild(head);

    if (agent.description) {
      container.appendChild(el("p", "terrarium-subtitle", agent.description));
    }

    // Engine transparency grid
    const grid = el("div", "t-meta-grid");
    const addMeta = (label, val) => {
      const card = el("div", "t-meta-card");
      card.appendChild(el("span", "t-meta-label", label));
      card.appendChild(el("span", "t-meta-value", val));
      grid.appendChild(card);
    };
    addMeta("Engine", agent.provider);
    addMeta("Model", agent.resolved_model || agent.think_model || "—");
    addMeta("Modes", agent.supports_build ? "Think + Build" : "Think only");
    addMeta("Latency", agent.ok && agent.latency_ms !== undefined ? `${agent.latency_ms} ms` : "—");
    container.appendChild(grid);

    // Unified 5-Hour & Weekly Usage / Energy box for ALL agents
    const us = agent.usageSummary;
    if (us) {
      const qBox = el("div", "t-quota-box");
      if (typeof us.five_hour_pct === "number") {
        const r5 = el("div", "t-quota-row");
        r5.appendChild(el("span", null, "5-Hour Energy"));
        r5.appendChild(el("span", null, `${us.five_hour_pct}% remaining`));
        qBox.appendChild(r5);
        const tr5 = el("div", "t-quota-track");
        const f5 = el("div", "t-quota-fill");
        f5.style.width = `${us.five_hour_pct}%`;
        tr5.appendChild(f5);
        qBox.appendChild(tr5);
      } else {
        const r5 = el("div", "t-quota-row");
        r5.appendChild(el("span", null, "5-Hour Window"));
        r5.appendChild(el("span", null, us.five_hour_label));
        qBox.appendChild(r5);
      }

      if (typeof us.weekly_pct === "number") {
        const rw = el("div", "t-quota-row");
        rw.appendChild(el("span", null, "Weekly Energy"));
        rw.appendChild(el("span", null, `${us.weekly_pct}% remaining`));
        qBox.appendChild(rw);
        const trw = el("div", "t-quota-track");
        const fw = el("div", "t-quota-fill");
        fw.style.width = `${us.weekly_pct}%`;
        trw.appendChild(fw);
        qBox.appendChild(trw);
      } else {
        const rw = el("div", "t-quota-row");
        rw.appendChild(el("span", null, "Weekly (7d) Window"));
        rw.appendChild(el("span", null, us.weekly_label));
        qBox.appendChild(rw);
      }

      if (us.note) {
        qBox.appendChild(el("div", "terrarium-subtitle", us.note));
      }
      container.appendChild(qBox);
    } else if (agent.quotaPct !== null) {
      const weeklyPct = extractWeeklyQuotaPercent(agent.quota);
      const qBox = el("div", "t-quota-box");
      const qRow = el("div", "t-quota-row");
      qRow.appendChild(el("span", null, "Subscription Energy (5h)"));
      qRow.appendChild(
        el(
          "span",
          null,
          weeklyPct !== null ? `${agent.quotaPct}% · Weekly ${weeklyPct}%` : `${agent.quotaPct}% remaining`
        )
      );
      qBox.appendChild(qRow);
      const track = el("div", "t-quota-track");
      const fill = el("div", "t-quota-fill");
      fill.style.width = `${agent.quotaPct}%`;
      track.appendChild(fill);
      qBox.appendChild(track);
      container.appendChild(qBox);
    }

    if (!agent.ok && agent.error && agent.error.message) {
      const note = el("div", "t-reply-card is-error", agent.error.message);
      container.appendChild(note);
    }

    // Quick Seed Prompt ("Whisper to <Role>")
    const chatSec = el("div", "t-section");
    chatSec.appendChild(el("h4", "t-section-title", `Plant a Seed for ${agent.role_name}`));
    const form = el("form", "t-section");
    const input = document.createElement("textarea");
    input.rows = 3;
    input.placeholder = `Whisper a quick thought or question to ${agent.role_name} (Think mode)…`;
    input.required = true;
    form.appendChild(input);

    const btnRow = el("div", "t-btn-row");
    const sendBtn = el("button", "t-btn", tState.sending ? "Listening…" : "Send Seed");
    sendBtn.type = "submit";
    sendBtn.disabled = tState.sending;
    btnRow.appendChild(sendBtn);

    const openChatBtn = el("button", "t-btn t-btn-soft", "Open Full Chat");
    openChatBtn.type = "button";
    openChatBtn.addEventListener("click", () => {
      if (s.selectChatTarget) s.selectChatTarget(agent.endpoint);
      s.switchTab("chat");
    });
    btnRow.appendChild(openChatBtn);
    form.appendChild(btnRow);

    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const text = input.value.trim();
      if (!text || tState.sending) return;
      tState.sending = true;
      renderTerrarium();
      try {
        const res = await s.api("/send", {
          method: "POST",
          body: {
            to: agent.endpoint,
            message: text,
            mode: "think",
          },
        });
        if (res.ok && res.data.reply_message) {
          tState.lastReplies[agent.endpoint] = {
            ok: true,
            text: res.data.reply_message.content,
            model: res.data.model,
            convId: res.data.conversation_id,
          };
          s.showToast(`${agent.role_name} replied`);
        } else {
          const msg = (res.data.error && res.data.error.message) || res.data.error || "Agent unavailable";
          tState.lastReplies[agent.endpoint] = { ok: false, text: msg };
          s.showToast(msg);
        }
      } catch {
        tState.lastReplies[agent.endpoint] = { ok: false, text: "Could not reach Minnie server." };
      } finally {
        tState.sending = false;
        await s.refreshAllOverview(true);
        await refreshTerrariumData(true);
      }
    });
    chatSec.appendChild(form);

    const last = tState.lastReplies[agent.endpoint];
    if (last) {
      const replyBox = el("div", `t-reply-card${last.ok ? "" : " is-error"}`);
      if (last.ok) {
        s.renderMarkdownInto(replyBox, last.text);
      } else {
        replyBox.textContent = last.text;
      }
      chatSec.appendChild(replyBox);
    }
    container.appendChild(chatSec);

    // Customize Studio Role & Creature Spirit
    const details = document.createElement("details");
    details.className = "t-details";
    const summary = document.createElement("summary");
    summary.textContent = "Customize Studio Role & Spirit";
    details.appendChild(summary);

    const dBody = el("form", "t-details-body");
    const roleInput = document.createElement("input");
    roleInput.type = "text";
    roleInput.value = agent.role_name || "";
    roleInput.placeholder = "Studio Role (e.g. Creative Architect)";
    dBody.appendChild(roleInput);

    const creatureSelect = document.createElement("select");
    for (const [val, label] of CREATURE_OPTIONS) {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = label;
      if (val === agent.creature) opt.selected = true;
      creatureSelect.appendChild(opt);
    }
    dBody.appendChild(creatureSelect);

    const descInput = document.createElement("input");
    descInput.type = "text";
    descInput.value = agent.description || "";
    descInput.placeholder = "Short studio note";
    dBody.appendChild(descInput);

    const saveBtn = el("button", "t-btn t-btn-clay t-btn-sm", "Save Role");
    saveBtn.type = "submit";
    dBody.appendChild(saveBtn);

    dBody.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const res = await s.api(`/roster/${encodeURIComponent(agent.endpoint)}`, {
        method: "POST",
        body: {
          role_name: roleInput.value.trim(),
          creature: creatureSelect.value,
          description: descInput.value.trim(),
        },
      });
      if (res.ok) {
        s.showToast(`Updated ${agent.endpoint.toUpperCase()} Studio Role`);
        await s.refreshAllOverview(true);
        await refreshTerrariumData(true);
      } else {
        s.showToast(res.data.error || "Could not save Studio Role");
      }
    });
    details.appendChild(dBody);
    container.appendChild(details);
  }

  function renderMemoryDrawer(container, el, s) {
    const head = el("div", "t-drawer-head");
    const titles = el("div");
    titles.appendChild(el("h3", "t-drawer-title", "Memory Soil"));
    titles.appendChild(
      el(
        "p",
        "t-drawer-sub",
        `${tState.approvedMemories.length} rooted · ${tState.proposedMemories.length} glowing sprouts awaiting approval`
      )
    );
    head.appendChild(titles);
    head.appendChild(el("span", "t-badge t-badge-clay", "Memories"));
    container.appendChild(head);

    if (tState.proposedMemories.length > 0) {
      container.appendChild(el("h4", "t-section-title", "Proposed Sprouts"));
      const list = el("div", "t-list");
      for (const mem of tState.proposedMemories.slice(0, 6)) {
        const card = el("div", "t-list-item");
        card.appendChild(el("div", null, mem.content));
        const row = el("div", "t-btn-row");
        const appBtn = el("button", "t-btn t-btn-sm", "Approve");
        appBtn.type = "button";
        appBtn.addEventListener("click", async () => {
          await s.api(`/memories/${encodeURIComponent(mem.id)}/approve`, { method: "POST", body: {} });
          s.showToast("Memory rooted into soil");
          await s.refreshAllOverview(true);
          await refreshTerrariumData(true);
        });
        const rejBtn = el("button", "t-btn t-btn-soft t-btn-sm", "Archive");
        rejBtn.type = "button";
        rejBtn.addEventListener("click", async () => {
          await s.api(`/memories/${encodeURIComponent(mem.id)}/reject`, { method: "POST", body: {} });
          s.showToast("Memory archived");
          await s.refreshAllOverview(true);
          await refreshTerrariumData(true);
        });
        row.appendChild(appBtn);
        row.appendChild(rejBtn);
        card.appendChild(row);
        list.appendChild(card);
      }
      container.appendChild(list);
    }

    container.appendChild(el("h4", "t-section-title", "Plant a New Memory"));
    const form = el("form", "t-section");
    const ta = document.createElement("textarea");
    ta.rows = 2;
    ta.placeholder = "Something Minnie should always remember…";
    ta.required = true;
    form.appendChild(ta);
    const row = el("div", "t-btn-row");
    const saveBtn = el("button", "t-btn t-btn-sm", "Plant Approved");
    saveBtn.type = "submit";
    const openBtn = el("button", "t-btn t-btn-soft t-btn-sm", "Open Memory Tab");
    openBtn.type = "button";
    openBtn.addEventListener("click", () => s.switchTab("memory"));
    row.appendChild(saveBtn);
    row.appendChild(openBtn);
    form.appendChild(row);
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      if (!ta.value.trim()) return;
      const res = await s.api("/memories", {
        method: "POST",
        body: { content: ta.value.trim(), category: "note", status: "approved" },
      });
      if (res.ok) {
        s.showToast("Planted approved memory");
        await s.refreshAllOverview(true);
        await refreshTerrariumData(true);
      }
    });
    container.appendChild(form);
  }

  function renderTasksDrawer(container, el, s) {
    const active = tState.tasks.filter((t) => t.status === "pending" || t.status === "waiting_for_pc");
    const head = el("div", "t-drawer-head");
    const titles = el("div");
    titles.appendChild(el("h3", "t-drawer-title", "Task Seed Pods"));
    titles.appendChild(el("p", "t-drawer-sub", `${active.length} waiting to sprout`));
    head.appendChild(titles);
    head.appendChild(el("span", "t-badge t-badge-working", "Queue"));
    container.appendChild(head);

    const actRow = el("div", "t-btn-row");
    const runBtn = el("button", "t-btn", "▶ Tend Next Seed");
    runBtn.type = "button";
    runBtn.addEventListener("click", async () => {
      runBtn.disabled = true;
      runBtn.textContent = "Tending…";
      const res = await s.api("/tasks/run-next", { method: "POST", body: {} });
      if (res.ok && res.data.ran) {
        s.showToast(`Task "${res.data.task.title}" → ${res.data.task.status}`);
      } else {
        s.showToast((res.data && res.data.reason) || "No eligible tasks right now");
      }
      await s.refreshAllOverview(true);
      await refreshTerrariumData(true);
    });
    const openBtn = el("button", "t-btn t-btn-soft", "Open Tasks Tab");
    openBtn.type = "button";
    openBtn.addEventListener("click", () => s.switchTab("tasks"));
    actRow.appendChild(runBtn);
    actRow.appendChild(openBtn);
    container.appendChild(actRow);

    const list = el("div", "t-list");
    if (!active.length) {
      list.appendChild(el("p", "terrarium-subtitle", "No pending task seeds right now."));
    } else {
      for (const task of active.slice(0, 6)) {
        const card = el("div", "t-list-item");
        const top = el("div", "t-list-item-head");
        top.appendChild(el("strong", null, task.title));
        top.appendChild(el("span", "t-badge t-badge-sleep", `${task.routing} · ${task.status}`));
        card.appendChild(top);
        card.appendChild(el("div", "terrarium-subtitle", task.prompt.slice(0, 140)));
        list.appendChild(card);
      }
    }
    container.appendChild(list);
  }

  function renderObsidianDrawer(container, el, s) {
    const obs = (s.getState().obsidianStatus) || {};
    const live = Boolean(obs.enabled && obs.exists);
    const head = el("div", "t-drawer-head");
    const titles = el("div");
    titles.appendChild(el("h3", "t-drawer-title", "Obsidian Crystal"));
    titles.appendChild(
      el(
        "p",
        "t-drawer-sub",
        live ? `${obs.note_count} vault notes · ${obs.minnie_note_count} in ${obs.minnie_subdir}/` : "Vault not configured on this host"
      )
    );
    head.appendChild(titles);
    head.appendChild(el("span", "t-badge t-badge-amethyst", live ? "Connected" : "Offline"));
    container.appendChild(head);

    if (live) {
      const form = el("form", "t-section");
      form.appendChild(el("h4", "t-section-title", "Quick Field Note → Minnie/terrarium-notes.md"));
      const ta = document.createElement("textarea");
      ta.rows = 3;
      ta.placeholder = "Jot a creative thought to sync to your phone…";
      ta.required = true;
      form.appendChild(ta);
      const row = el("div", "t-btn-row");
      const saveBtn = el("button", "t-btn", "Save Field Note");
      saveBtn.type = "submit";
      const openBtn = el("button", "t-btn t-btn-soft", "Open Obsidian Tab");
      openBtn.type = "button";
      openBtn.addEventListener("click", () => s.switchTab("obsidian"));
      row.appendChild(saveBtn);
      row.appendChild(openBtn);
      form.appendChild(row);
      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        if (!ta.value.trim()) return;
        const res = await s.api("/obsidian/notes", {
          method: "POST",
          body: {
            filename: "terrarium-notes.md",
            content: `\n- ${ta.value.trim()}\n`,
            append: true,
          },
        });
        if (res.ok) {
          ta.value = "";
          s.showToast("Field note appended to Minnie/terrarium-notes.md");
          await s.refreshAllOverview(true);
          renderTerrarium();
        } else {
          s.showToast(res.data.error || "Could not write note");
        }
      });
      container.appendChild(form);
    } else {
      const openBtn = el("button", "t-btn t-btn-soft", "Open Obsidian Tab");
      openBtn.type = "button";
      openBtn.addEventListener("click", () => s.switchTab("obsidian"));
      container.appendChild(openBtn);
    }
  }

  /* ---------- MAIN MOUNT & RENDER ---------- */
  function renderTerrarium() {
    const panel = document.getElementById("panel-terrarium");
    const svg = document.getElementById("terrarium-svg");
    const drawer = document.getElementById("terrarium-drawer");
    const pills = document.getElementById("terrarium-eco-pills");
    if (!panel || !svg || !drawer) return;

    const effLight = resolveLightMode();
    panel.dataset.light = effLight;
    panel.dataset.mist = tState.mist ? "on" : "off";
    panel.dataset.motion = tState.motionPaused ? "paused" : "running";

    // Sync control button states
    panel.querySelectorAll("[data-t-light]").forEach((btn) => {
      btn.classList.toggle("is-active", btn.dataset.tLight === tState.lightMode);
    });
    const mistBtn = document.getElementById("btn-terrarium-mist");
    if (mistBtn) mistBtn.classList.toggle("is-active", tState.mist);
    const motionBtn = document.getElementById("btn-terrarium-motion");
    if (motionBtn) {
      motionBtn.textContent = tState.motionPaused ? "▶ Resume Motion" : "⏸ Pause Motion";
    }

    const agents = getMergedAgents();
    renderTerrariumSvg(svg, agents);
    renderDrawer(drawer, agents);

    // Quick ecology jump pills under the dome
    if (pills && studio()) {
      const el = studio().el;
      pills.replaceChildren();
      for (const a of agents) {
        const b = el("button", "t-eco-pill");
        b.type = "button";
        const dot = el("span", "t-eco-dot");
        dot.style.background = a.working ? "#e2a23b" : a.ok ? "#4d7c52" : "#b89c80";
        b.appendChild(dot);
        b.appendChild(document.createTextNode(a.role_name));
        b.addEventListener("click", () => {
          tState.selection = { kind: "agent", id: a.endpoint };
          renderTerrarium();
        });
        pills.appendChild(b);
      }
    }
  }

  function startActivityPolling() {
    stopActivityPolling();
    tState.pollTimer = setInterval(async () => {
      const s = studio();
      if (!s || s.getState().activeTab !== "terrarium") return;
      const res = await s.api("/activity");
      if (res.ok) {
        tState.activity = res.data;
        renderTerrarium();
      }
    }, 4500);
  }

  function stopActivityPolling() {
    if (tState.pollTimer) {
      clearInterval(tState.pollTimer);
      tState.pollTimer = null;
    }
  }

  function initTerrarium() {
    const panel = document.getElementById("panel-terrarium");
    if (!panel) return;

    panel.querySelectorAll("[data-t-light]").forEach((btn) => {
      btn.addEventListener("click", () => {
        tState.lightMode = btn.dataset.tLight;
        localStorage.setItem("minnie-terrarium-light", tState.lightMode);
        renderTerrarium();
      });
    });

    const mistBtn = document.getElementById("btn-terrarium-mist");
    if (mistBtn) {
      mistBtn.addEventListener("click", () => {
        tState.mist = !tState.mist;
        localStorage.setItem("minnie-terrarium-mist", tState.mist ? "on" : "off");
        renderTerrarium();
      });
    }

    const motionBtn = document.getElementById("btn-terrarium-motion");
    if (motionBtn) {
      motionBtn.addEventListener("click", () => {
        tState.motionPaused = !tState.motionPaused;
        localStorage.setItem("minnie-terrarium-motion", tState.motionPaused ? "paused" : "running");
        renderTerrarium();
      });
    }

    window.MinnieTerrarium = {
      activate: async () => {
        await refreshTerrariumData(true);
        startActivityPolling();
      },
      deactivate: stopActivityPolling,
      refresh: () => refreshTerrariumData(true),
    };
  }

  document.addEventListener("DOMContentLoaded", initTerrarium);
})();
