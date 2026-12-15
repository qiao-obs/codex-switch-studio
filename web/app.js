/* Codex Switch Studio — Frontend Controller */
(() => {
  "use strict";

  const TOKEN = window.__SWITCH_TOKEN__ || "";
  const state = {
    overview: null,
    diagnostics: null,
    activeTab: "deck",
    selectedPlan: null, // { target_mode, slot_id, clear_official_auth, data }
    selectedSnapId: null,
    selectedSnapPinned: false,
    busy: false,
  };

  const TAB_META = {
    deck: ["模式切换台", "外科手术级局部修改 · 仅调整顶部 4 个路由键与 auth.json，尾部零改动"],
    config: ["全景配置透视", "只读剖析你的 config.toml：中转站、模型目录、MCP 服务器、插件与信任目录"],
    auth: ["凭证与账号库", "本地只读解析 auth.json 与官方 OAuth JWT，支持多槽位无损存档"],
    diagnostics: ["会话与网络诊断", "历史会话分桶雷达、代理与中转/官方双链路测速、磁盘占用体检"],
    snapshots: ["时光机快照", "切换前自动备份 + 永久置顶黄金基线，随时逐行 Diff 并一键无损回滚"],
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  async function api(path, opts = {}) {
    const headers = {
      "X-Switch-Token": TOKEN,
      ...(opts.body ? { "Content-Type": "application/json" } : {}),
    };
    const resp = await fetch(path, {
      method: opts.method || "GET",
      headers,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
      cache: "no-store",
    });
    const json = await resp.json().catch(() => ({ ok: false, error: `HTTP ${resp.status}` }));
    if (!resp.ok || json.ok === false) {
      throw new Error(json.error || `请求失败 (${resp.status})`);
    }
    return json.data !== undefined ? json.data : json;
  }

  function toast(message, type = "info", duration = 3600) {
    const stack = $("#toastStack");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    stack.appendChild(el);
    requestAnimationFrame(() => el.classList.add("visible"));
    let timer = setTimeout(dismiss, duration);
    el.addEventListener("mouseenter", () => clearTimeout(timer));
    el.addEventListener("mouseleave", () => { timer = setTimeout(dismiss, 1400); });
    function dismiss() {
      el.classList.remove("visible");
      setTimeout(() => el.remove(), 260);
    }
  }

  function confirmDialog(title, body, confirmLabel = "确认执行") {
    return new Promise((resolve) => {
      const backdrop = $("#confirmModal");
      $("#modalTitle").textContent = title;
      $("#modalBody").textContent = body;
      const btnOk = $("#modalConfirm");
      const btnCancel = $("#modalCancel");
      btnOk.textContent = confirmLabel;
      backdrop.classList.add("open");
      backdrop.setAttribute("aria-hidden", "false");

      const cleanup = (result) => {
        backdrop.classList.remove("open");
        backdrop.setAttribute("aria-hidden", "true");
        btnOk.removeEventListener("click", onOk);
        btnCancel.removeEventListener("click", onCancel);
        backdrop.removeEventListener("click", onBackdrop);
        document.removeEventListener("keydown", onEsc);
        resolve(result);
      };
      const onOk = () => cleanup(true);
      const onCancel = () => cleanup(false);
      const onBackdrop = (e) => { if (e.target === backdrop) cleanup(false); };
      const onEsc = (e) => { if (e.key === "Escape") cleanup(false); };

      btnOk.addEventListener("click", onOk);
      btnCancel.addEventListener("click", onCancel);
      backdrop.addEventListener("click", onBackdrop);
      document.addEventListener("keydown", onEsc);
    });
  }

  function renderDiffHtml(lines) {
    if (!lines || lines.length === 0) {
      return '<span class="diff-muted">config.toml 无文本差异（与当前内容完全一致）。</span>';
    }
    return lines
      .map((line) => {
        let cls = "diff-line";
        if (line.startsWith("+") && !line.startsWith("+++")) cls += " diff-add";
        else if (line.startsWith("-") && !line.startsWith("---")) cls += " diff-del";
        else if (line.startsWith("@@") || line.startsWith("---") || line.startsWith("+++")) cls += " diff-hunk";
        return `<span class="${cls}">${esc(line)}</span>`;
      })
      .join("");
  }

  function formatDurationSec(sec) {
    if (sec == null) return "未知";
    if (sec <= 0) return "已过期（Codex 下次会自动用 refresh_token 刷新）";
    const d = Math.floor(sec / 86400);
    const h = Math.floor((sec % 86400) / 3600);
    const m = Math.floor((sec % 3600) / 60);
    if (d > 0) return `剩余 ${d} 天 ${h} 小时`;
    if (h > 0) return `剩余 ${h} 小时 ${m} 分钟`;
    return `剩余 ${m} 分钟`;
  }

  /* ==================== TAB NAVIGATION ==================== */
  function switchTab(tab) {
    if (!TAB_META[tab]) return;
    state.activeTab = tab;
    $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
    $$(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
    $("#pageTitle").textContent = TAB_META[tab][0];
    $("#pageSubtitle").textContent = TAB_META[tab][1];
    if (tab === "diagnostics" && !state.diagnostics) {
      loadDiagnostics(false);
    }
  }

  /* ==================== RENDERING ==================== */
  function renderOverview() {
    const ov = state.overview;
    if (!ov) return;
    const { live, config, processes, slots, snapshots, sessions, audit_log } = ov;
    const isRelay = live.mode === "relay";

    // Sidebar status card
    const dot = $("#sidebarModeDot");
    dot.className = `pulse-dot ${isRelay ? "relay" : "official"}`;
    $("#sidebarModeLabel").textContent = isRelay ? `中转站 · ${live.provider_name || "custom"}` : "官方 ChatGPT 账号";
    $("#sidebarModeSub").textContent = live.subtitle || "";
    $("#navSnapCount").textContent = String(snapshots.length);

    // Process widget
    const procDot = $("#procDot");
    procDot.className = `proc-dot ${processes.running ? "running" : ""}`;
    $("#procStatusText").textContent = processes.running
      ? `Codex 运行中 (${processes.count} 进程 · ${processes.total_memory_mb} MB)`
      : "Codex 桌面端未运行";

    // Hero card
    const heroCard = $("#heroCard");
    heroCard.classList.toggle("is-official", !isRelay);
    const modeBadge = $("#heroModeBadge");
    modeBadge.className = `badge ${isRelay ? "badge-relay" : "badge-official"}`;
    modeBadge.textContent = isRelay ? "⚡ 中转站模式" : "✦ 官方账号模式";
    $("#heroTailLock").textContent = `🔒 尾部锁 ${config.stats.tail_sha256.slice(0, 10)}`;
    const tomlBadge = $("#heroTomlBadge");
    tomlBadge.className = `badge ${config.toml_valid ? "badge-neutral" : "badge-danger"}`;
    tomlBadge.textContent = config.toml_valid
      ? `TOML 正常 · ${config.stats.line_count} 行`
      : "TOML 语法异常";

    $("#heroTitle").textContent = live.title;
    $("#heroSubtitle").textContent = `${live.subtitle} · 凭证：${live.auth.label}`;

    $("#metricModel").textContent = live.routing.model || "(官方默认)";
    $("#metricEffort").textContent = live.routing.model_reasoning_effort || "(界面默认)";
    $("#metricThreads").textContent = sessions.available ? `${sessions.total_threads} 条` : "—";
    $("#metricSnaps").textContent = `${snapshots.length} 份`;

    // Mode cards active state
    $("#cardOfficial").classList.toggle("is-current", !isRelay);
    $("#cardRelay").classList.toggle("is-current", isRelay);
    $("#tagOfficialActive").hidden = isRelay;
    $("#tagRelayActive").hidden = !isRelay;

    // Populate slot selectors
    const offSelect = $("#selectOfficialSlot");
    const prevOff = offSelect.value || slots.active_official_slot;
    offSelect.innerHTML = slots.official
      .map((s) => `<option value="${esc(s.id)}">${esc(s.label)} (${s.has_auth ? "已存登录态" : "待首次登录"})</option>`)
      .join("");
    if (slots.official.some((s) => s.id === prevOff)) offSelect.value = prevOff;

    const relSelect = $("#selectRelaySlot");
    const prevRel = relSelect.value || slots.active_relay_slot;
    if (slots.relay.length) {
      relSelect.innerHTML = slots.relay
        .map((s) => `<option value="${esc(s.id)}">${esc(s.label)} (${esc((s.routing && s.routing.model) || "custom")})</option>`)
        .join("");
      if (slots.relay.some((s) => s.id === prevRel)) relSelect.value = prevRel;
      $("#btnPreviewRelay").disabled = false;
    } else {
      relSelect.innerHTML = '<option value="">尚未存档中转站槽位</option>';
      $("#btnPreviewRelay").disabled = true;
    }

    updateSlotStatusBoxes();
    renderAuditList(audit_log);
    renderConfigInspector();
    renderAuthTab();
    renderSessionsIntoDiagnostics(sessions);
    renderSnapshotsTab();
  }

  function updateSlotStatusBoxes() {
    if (!state.overview) return;
    const { slots } = state.overview;
    const offSlot = slots.official.find((s) => s.id === $("#selectOfficialSlot").value) || slots.official[0];
    const relSlot = slots.relay.find((s) => s.id === $("#selectRelaySlot").value) || slots.relay[0];

    if (offSlot) {
      const oauth = offSlot.oauth_summary;
      if (offSlot.has_auth && oauth) {
        $("#officialSlotStatus").innerHTML = `
          <div><strong>已存档官方 OAuth 登录态</strong>：${esc(oauth.email || "已认证账号")} ${oauth.plan_type ? `<span class="badge badge-official">${esc(String(oauth.plan_type).toUpperCase())}</span>` : ""}</div>
          <div class="hint-line">切入时将直接恢复此登录态（免重新登录），或勾选下方重新登录新号。</div>
        `;
        $("#rowFreshLogin").style.display = "inline-flex";
      } else {
        $("#officialSlotStatus").innerHTML = `
          <div><strong>首次切入引导</strong>：保险库尚未保存官方 OAuth 凭证。</div>
          <div class="hint-line">切换后会先安全存档你的中转站 Key，再清空 live auth.json；重启桌面端即可直接点击 Sign in with ChatGPT 登录。</div>
        `;
        $("#chkFreshLogin").checked = false;
        $("#rowFreshLogin").style.display = "none";
      }
    }

    if (relSlot) {
      const r = relSlot.routing || {};
      $("#relaySlotStatus").innerHTML = `
        <div><strong>路由：</strong><code>${esc(r.model_provider || "custom")}</code> · <strong>模型：</strong><code>${esc(r.model || "—")}</code> · <strong>强度：</strong><code>${esc(r.model_reasoning_effort || "—")}</code></div>
        <div class="hint-line">凭证：${relSlot.has_auth ? "✅ 已备份中转站 auth.json" : "使用 config.toml 内置 bearer token"} · 更新于 ${esc(relSlot.updated_at || "")}</div>
      `;
    } else {
      $("#relaySlotStatus").innerHTML = `
        <div><strong>尚未存档中转站槽位</strong>：你当前以官方模式初始化。</div>
        <div class="hint-line">当你在 <code>~/.codex/config.toml</code> 配好自定义中转站后，点击右下角「另存当前为新槽位」即可加入双模式切换。</div>
      `;
    }
  }

  function renderAuditList(logs) {
    const box = $("#auditList");
    if (!logs || logs.length === 0) {
      box.innerHTML = '<div class="empty-hint">暂无变更记录（当前仅做了只读检测与初始黄金基线保护）。</div>';
      return;
    }
    const labels = {
      switch: "模式切换",
      rollback: "时光机回滚",
      manual_snapshot: "手动快照",
      capture_slot: "存档槽位",
    };
    box.innerHTML = logs
      .slice(0, 8)
      .map((item) => {
        let desc = "";
        if (item.action === "switch") {
          desc = `${item.from_mode} → ${item.to_mode}（槽位: ${item.slot_id}，快照: ${item.snapshot_id}）`;
        } else if (item.action === "rollback") {
          desc = `回滚至 ${item.restored_snapshot_id}`;
        } else if (item.action === "capture_slot") {
          desc = `保存 ${item.mode} 槽位「${item.label}」`;
        } else {
          desc = item.note || item.snapshot_id || "";
        }
        return `
          <div class="audit-row">
            <div><span class="badge badge-neutral">${esc(labels[item.action] || item.action)}</span> ${esc(desc)}</div>
            <span class="mono muted-note" style="margin:0">${esc((item.time || "").replace("T", " ").slice(0, 19))}</span>
          </div>
        `;
      })
      .join("");
  }

  /* ==================== TAB 2: CONFIG INSPECTOR ==================== */
  function renderConfigInspector() {
    const ov = state.overview;
    if (!ov) return;
    const { config, catalog } = ov;

    $("#cfgSizeMeta").textContent = `${config.stats.line_count} 行 · ${(config.stats.size_bytes / 1024).toFixed(1)} KB`;

    const r = config.routing;
    const g = config.general;
    const kvPairs = [
      ["model_provider", r.model_provider || "(官方默认 openai)"],
      ["model", r.model || "(界面默认)"],
      ["model_reasoning_effort", r.model_reasoning_effort || "(默认)"],
      ["model_catalog_json", r.model_catalog_json || "(官方内置目录)"],
      ["sandbox_mode", g.sandbox_mode || "—"],
      ["model_verbosity", g.model_verbosity || "—"],
      ["model_reasoning_summary", g.model_reasoning_summary || "—"],
      ["尾部锁起始行", `第 ${config.stats.tail_start_line} 行起受保护`],
    ];
    $("#cfgRoutingGrid").innerHTML = kvPairs
      .map(([k, v]) => `<div class="kv-item"><div class="kv-k mono">${esc(k)}</div><div class="kv-v mono">${esc(v)}</div></div>`)
      .join("");

    // Providers
    const pList = $("#cfgProvidersList");
    if (!config.providers.length) {
      pList.innerHTML = '<div class="empty-hint">未定义自定义 model_providers</div>';
    } else {
      pList.innerHTML = config.providers
        .map(
          (p) => `
          <div class="item-row">
            <div class="item-main">
              <div class="item-title">
                ${esc(p.name)} <code>${esc(p.id)}</code>
                ${p.is_active ? '<span class="badge badge-relay">正在路由</span>' : '<span class="badge badge-neutral">待命保留</span>'}
              </div>
              <div class="item-sub mono">${esc(p.base_url)} · wire_api=${esc(p.wire_api || "default")}</div>
              ${p.has_token ? `<div class="item-sub mono">Token: <span class="secret-val" data-secret-id="prov-${esc(p.id)}">${esc(p.masked_token)}</span></div>` : ""}
            </div>
            ${p.has_token ? `<button class="btn-mini btn-reveal-prov" data-provider="${esc(p.id)}">👁 查看</button>` : ""}
          </div>
        `
        )
        .join("");
      $$(".btn-reveal-prov").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const pid = btn.dataset.provider;
          const span = $(`[data-secret-id="prov-${pid}"]`);
          if (btn.dataset.shown === "1") {
            const p = config.providers.find((x) => x.id === pid);
            span.textContent = p ? p.masked_token : "••••";
            btn.textContent = "👁 查看";
            btn.dataset.shown = "0";
            return;
          }
          try {
            const res = await api("/api/reveal", { method: "POST", body: { target: "provider_token", provider_id: pid } });
            span.textContent = res.value || "(空)";
            btn.textContent = "🙈 隐藏";
            btn.dataset.shown = "1";
          } catch (e) {
            toast(e.message, "err");
          }
        });
      });
    }

    // Model catalog
    $("#cfgCatalogPath").textContent = catalog.configured ? (catalog.exists ? catalog.path : "文件缺失") : "未配置自定义目录";
    const catBox = $("#cfgCatalogList");
    if (!catalog.models || !catalog.models.length) {
      catBox.innerHTML = '<div class="empty-hint">无自定义模型目录条目。</div>';
    } else {
      catBox.innerHTML = `<div class="list-stack">${catalog.models
        .map(
          (m) => `
          <div class="item-row">
            <div class="item-main">
              <div class="item-title mono">${esc(m.slug)}</div>
              <div class="item-sub">${esc(m.display_name || "")} ${m.context_window ? `· 上下文 ${m.context_window}` : ""}</div>
            </div>
            ${r.model === m.slug ? '<span class="badge badge-relay">当前选用</span>' : ""}
          </div>
        `
        )
        .join("")}</div>`;
    }

    // MCP servers
    $("#cfgMcpCount").textContent = String(config.mcp_servers.length);
    $("#cfgMcpList").innerHTML = config.mcp_servers.length
      ? config.mcp_servers
          .map(
            (m) => `
            <div class="item-row">
              <div class="item-main">
                <div class="item-title mono">${esc(m.name)} <span class="badge badge-neutral">${esc(m.transport.toUpperCase())}</span></div>
                <div class="item-sub mono">${esc(m.target)}</div>
              </div>
              <span class="badge badge-safe">受尾部锁保护</span>
            </div>
          `
          )
          .join("")
      : '<div class="empty-hint">未配置 MCP 服务器。</div>';

    // Plugins & Desktop prefs
    $("#cfgPluginCount").textContent = `${config.stats.plugins_enabled}/${config.stats.plugins_total}`;
    $("#cfgPluginsList").innerHTML = config.plugins
      .map((p) => `<span class="chip ${p.enabled ? "on" : ""}">${p.enabled ? "✓ " : ""}${esc(p.name)}</span>`)
      .join("");

    const desktopEntries = Object.entries(config.desktop || {});
    $("#cfgDesktopGrid").innerHTML = desktopEntries
      .map(([k, v]) => `<div class="kv-compact-row"><span class="mono" style="color:var(--ink-muted)">${esc(k)}</span><strong class="mono">${esc(Array.isArray(v) ? v.join(",") : String(v))}</strong></div>`)
      .join("");

    // Projects
    renderProjectsList();
    $("#cfgRawPreview").textContent = config.redacted_preview || "";
  }

  function renderProjectsList() {
    const ov = state.overview;
    if (!ov) return;
    const q = ($("#projSearchInput").value || "").trim().toLowerCase();
    const list = ov.config.projects.filter((p) => !q || p.path.toLowerCase().includes(q));
    $("#cfgProjCount").textContent = `${ov.config.stats.projects_total} (${ov.config.stats.projects_missing} 失效)`;
    $("#cfgProjectsList").innerHTML = list.length
      ? list
          .map(
            (p) => `
            <div class="project-row">
              <span class="project-path mono" title="${esc(p.path)}">${esc(p.path)}</span>
              <span class="badge ${p.exists ? "badge-safe" : "badge-warn"}">${p.exists ? p.trust_level : "路径不存在"}</span>
            </div>
          `
          )
          .join("")
      : '<div class="empty-hint">无匹配目录。</div>';
  }

  /* ==================== TAB 3: AUTH & SLOTS ==================== */
  function renderAuthTab() {
    const ov = state.overview;
    if (!ov) return;
    const auth = ov.live.auth;
    const badge = $("#authKindBadge");
    badge.className = `badge ${auth.kind === "official_oauth" ? "badge-official" : auth.kind === "api_key" ? "badge-relay" : "badge-warn"}`;
    badge.textContent = auth.label;

    const box = $("#liveAuthDetails");
    if (!auth.exists) {
      box.innerHTML = `
        <div class="empty-hint">当前 <code>~/.codex/auth.json</code> 不存在（未登录态）。打开 ChatGPT / Codex 桌面端后会弹出官方账号登录入口。</div>
      `;
    } else if (auth.oauth) {
      const o = auth.oauth;
      box.innerHTML = `
        <div class="kv-grid">
          <div class="kv-item"><div class="kv-k">登录邮箱</div><div class="kv-v">${esc(o.email || "未包含 email 声明")}</div></div>
          <div class="kv-item"><div class="kv-k">订阅等级</div><div class="kv-v">${esc(o.plan_type ? String(o.plan_type).toUpperCase() : "未知")}</div></div>
          <div class="kv-item"><div class="kv-k">Access Token 有效期</div><div class="kv-v">${esc(formatDurationSec(o.remaining_sec))}</div></div>
          <div class="kv-item"><div class="kv-k">Refresh Token</div><div class="kv-v">${o.has_refresh_token ? "✅ 存在（可自动续期）" : "无"}</div></div>
          <div class="kv-item"><div class="kv-k">最近刷新时间</div><div class="kv-v mono">${esc(o.last_refresh || "—")}</div></div>
          <div class="kv-item"><div class="kv-k">文件 SHA-256</div><div class="kv-v mono">${esc((auth.sha256 || "").slice(0, 16))}…</div></div>
        </div>
      `;
    } else {
      box.innerHTML = `
        <div class="kv-grid">
          <div class="kv-item"><div class="kv-k">凭证类型</div><div class="kv-v">${esc(auth.label)}</div></div>
          <div class="kv-item"><div class="kv-k">包含字段</div><div class="kv-v mono">${esc(auth.keys.join(", ") || "无")}</div></div>
          <div class="kv-item"><div class="kv-k">OPENAI_API_KEY</div><div class="kv-v mono" id="liveApiKeyText">${esc(auth.api_key_masked || "—")}</div></div>
          <div class="kv-item"><div class="kv-k">文件 SHA-256</div><div class="kv-v mono">${esc((auth.sha256 || "").slice(0, 16))}…</div></div>
        </div>
        ${auth.api_key_masked ? '<div style="margin-top:10px"><button class="btn-mini" id="btnRevealLiveKey">👁 临时查看完整 API Key</button></div>' : ""}
      `;
      const revBtn = $("#btnRevealLiveKey");
      if (revBtn) {
        revBtn.addEventListener("click", async () => {
          const el = $("#liveApiKeyText");
          if (revBtn.dataset.shown === "1") {
            el.textContent = auth.api_key_masked;
            revBtn.textContent = "👁 临时查看完整 API Key";
            revBtn.dataset.shown = "0";
            return;
          }
          try {
            const res = await api("/api/reveal", { method: "POST", body: { target: "auth_api_key" } });
            el.textContent = res.value || "(空)";
            revBtn.textContent = "🙈 隐藏 API Key";
            revBtn.dataset.shown = "1";
          } catch (e) {
            toast(e.message, "err");
          }
        });
      }
    }

    // Slot lists
    renderSlotList($("#officialSlotsList"), ov.slots.official, "official");
    renderSlotList($("#relaySlotsList"), ov.slots.relay, "relay");
  }

  function renderSlotList(container, items, mode) {
    if (!items.length) {
      container.innerHTML = '<div class="empty-hint">暂无槽位。</div>';
      return;
    }
    container.innerHTML = items
      .map((s) => {
        const isDefault = s.id === "default-relay" || s.id === "default-official";
        const sub =
          mode === "official"
            ? s.has_auth
              ? `${(s.oauth_summary && s.oauth_summary.email) || "已存 OAuth"} · 更新于 ${s.updated_at || ""}`
              : "空槽位（待首次登录官方账号后自动填充）"
            : `provider=${(s.routing && s.routing.model_provider) || "custom"} · model=${(s.routing && s.routing.model) || "—"}`;
        return `
          <div class="item-row">
            <div class="item-main">
              <div class="item-title">${esc(s.label)} <code style="font-size:11px">${esc(s.id)}</code></div>
              <div class="item-sub">${esc(sub)}</div>
              ${s.note ? `<div class="item-sub">${esc(s.note)}</div>` : ""}
            </div>
            <div style="display:flex;gap:6px;flex-shrink:0">
              <button class="btn-mini btn-use-slot" data-mode="${mode}" data-slot="${esc(s.id)}">预演切换</button>
              ${!isDefault ? `<button class="btn-mini danger-soft btn-del-slot" data-mode="${mode}" data-slot="${esc(s.id)}">删除</button>` : ""}
            </div>
          </div>
        `;
      })
      .join("");

    container.querySelectorAll(".btn-use-slot").forEach((btn) => {
      btn.addEventListener("click", () => {
        const m = btn.dataset.mode;
        const sid = btn.dataset.slot;
        if (m === "official") $("#selectOfficialSlot").value = sid;
        else $("#selectRelaySlot").value = sid;
        updateSlotStatusBoxes();
        switchTab("deck");
        runPlan(m, sid, false);
      });
    });

    container.querySelectorAll(".btn-del-slot").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const ok = await confirmDialog("删除自定义槽位", `确定删除槽位「${btn.dataset.slot}」吗？（不会影响当前生效配置与快照）`, "删除");
        if (!ok) return;
        try {
          await api("/api/slots/delete", { method: "POST", body: { mode: btn.dataset.mode, slot_id: btn.dataset.slot } });
          toast("已删除槽位", "ok");
          await refreshAll();
        } catch (e) {
          toast(e.message, "err");
        }
      });
    });
  }

  /* ==================== TAB 4: DIAGNOSTICS ==================== */
  function renderSessionsIntoDiagnostics(sessions) {
    $("#sessionTotalBadge").textContent = sessions.available ? `${sessions.total_threads} 条` : "不可用";
    const bList = $("#sessionBucketList");
    if (!sessions.available) {
      bList.innerHTML = `<div class="empty-hint">${esc(sessions.error || "未检测到 state_5.sqlite")}</div>`;
      $("#recentThreadList").innerHTML = "";
      return;
    }
    bList.innerHTML = sessions.buckets
      .map(
        (b) => `
        <div class="bucket-row">
          <div>
            <span class="badge ${b.is_official ? "badge-official" : "badge-relay"}">${b.is_official ? "官方桶" : "中转站桶"}</span>
            <strong class="mono" style="margin-left:6px">${esc(b.provider)}</strong>
          </div>
          <div class="tabular"><strong>${b.count}</strong> 条会话 · ${(b.tokens_used / 1e6).toFixed(2)}M tokens</div>
        </div>
      `
      )
      .join("");

    $("#recentThreadList").innerHTML = (sessions.recent_threads || [])
      .map(
        (t) => `
        <div class="thread-row">
          <span class="badge ${t.provider === "openai" ? "badge-official" : "badge-relay"}">${esc(t.provider)}</span>
          <span class="thread-title" title="${esc(t.title)}">${esc(t.title)}</span>
          <span class="mono" style="color:var(--ink-muted);font-size:11px">${esc(t.updated_at)}</span>
        </div>
      `
      )
      .join("");
  }

  async function loadDiagnostics(includeNetwork) {
    const btn = $("#btnRunProbe");
    if (includeNetwork) {
      btn.disabled = true;
      btn.textContent = "测速探测中…";
    }
    try {
      const data = await api(`/api/diagnostics?network=${includeNetwork ? "1" : "0"}`);
      state.diagnostics = data;

      // Environment health
      const appx = data.appx || {};
      const st = data.storage || {};
      $("#envHealthGrid").innerHTML = [
        ["Codex 安装版本", appx.version || "未检测到 MSIX 包"],
        ["启动 AUMID", appx.aumid || "—"],
        ["config.toml 文件锁", data.config_locked ? "⚠️ 占用中" : "✅ 可读写"],
        ["auth.json 文件锁", data.auth_locked ? "⚠️ 占用中" : "✅ 可读写"],
        ["~/.codex 总占用", st.exists ? `${st.total_mb} MB` : "—"],
        ["CLI 路径", appx.codex_cli ? "✅ 已内置 codex.exe" : "未找到"],
      ]
        .map(([k, v]) => `<div class="kv-item"><div class="kv-k">${esc(k)}</div><div class="kv-v mono">${esc(v)}</div></div>`)
        .join("");

      // Storage bars
      const items = st.top_items || [];
      const maxMb = Math.max(...items.map((x) => x.size_mb), 1);
      $("#storageBars").innerHTML = items
        .map(
          (x) => `
          <div class="bar-row">
            <div class="bar-meta"><span class="mono">${x.is_dir ? "📁 " : "📄 "}${esc(x.name)}</span><strong class="tabular">${x.size_mb} MB</strong></div>
            <div class="bar-track"><div class="bar-fill" style="width:${Math.max(2, (x.size_mb / maxMb) * 100)}%"></div></div>
          </div>
        `
        )
        .join("");

      if (data.network) {
        const px = data.network.proxy;
        $("#proxySummary").textContent = px.effective_proxy
          ? `当前通过系统/环境代理探测：${px.effective_proxy}（更新于 ${data.network.checked_at}）`
          : `当前为直连模式（未检测到系统代理，更新于 ${data.network.checked_at}）`;
        $("#probeResults").innerHTML = data.network.probes
          .map(
            (p) => `
            <div class="probe-card">
              <div class="probe-top">
                <strong>${esc(p.label)}</strong>
                <span class="badge ${p.reachable ? "badge-safe" : "badge-danger"}">${p.reachable ? "可达" : "不可达"}</span>
              </div>
              <div class="probe-latency">${p.latency_ms} ms</div>
              <div class="item-sub">${esc(p.note)}</div>
              <div class="item-sub mono">${esc(p.url)}</div>
            </div>
          `
          )
          .join("");
      }
    } catch (e) {
      toast(`诊断加载失败: ${e.message}`, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "⚡ 立即测速探测";
    }
  }

  /* ==================== TAB 5: SNAPSHOTS ==================== */
  function renderSnapshotsTab() {
    const ov = state.overview;
    if (!ov) return;
    const list = $("#snapshotList");
    if (!ov.snapshots.length) {
      list.innerHTML = '<div class="empty-hint">暂无快照。</div>';
      return;
    }
    list.innerHTML = ov.snapshots
      .map((s) => {
        const isBaseline = s.id === ov.baseline_snapshot_id || s.tag === "golden-baseline";
        const isSel = s.id === state.selectedSnapId;
        return `
          <button class="snap-item ${isSel ? "selected" : ""}" data-snap-id="${esc(s.id)}">
            <div class="item-title">
              ${s.pinned ? "📌 " : ""}${isBaseline ? '<span class="badge badge-official">黄金基线</span>' : `<span class="badge badge-neutral">${esc(s.tag)}</span>`}
              <span class="badge ${s.mode_at_capture === "relay" ? "badge-relay" : "badge-official"}">${s.mode_at_capture === "relay" ? "中转站" : "官方"}</span>
            </div>
            <div class="item-sub" style="color:var(--ink-primary);margin-top:4px">${esc(s.note || s.id)}</div>
            <div class="item-sub mono">${esc((s.created_at || "").replace("T", " ").slice(0, 19))} · ${esc((s.tail_sha256 || "").slice(0, 10))}</div>
          </button>
        `;
      })
      .join("");

    list.querySelectorAll(".snap-item").forEach((btn) => {
      btn.addEventListener("click", () => inspectSnapshot(btn.dataset.snapId));
    });
  }

  async function inspectSnapshot(snapId) {
    state.selectedSnapId = snapId;
    renderSnapshotsTab();
    try {
      const res = await api(`/api/snapshots/diff?id=${encodeURIComponent(snapId)}`);
      const s = res.snapshot;
      state.selectedSnapPinned = Boolean(s.pinned);
      $("#snapDiffTitle").textContent = `快照 ${s.id} 与当前生效配置对比`;
      $("#snapDiffActions").hidden = false;
      $("#btnTogglePinSnap").textContent = s.pinned ? "取消置顶" : "📌 置顶保护";
      $("#snapAuthCompare").innerHTML = `
        <span class="badge badge-neutral">当前凭证：${esc(res.live_auth.label)}</span>
        <span class="badge badge-relay">快照凭证：${esc(res.snapshot_auth.label)}</span>
        <span class="badge ${res.identical_config ? "badge-safe" : "badge-warn"}">${res.identical_config ? "config.toml 完全一致" : "config.toml 存在差异"}</span>
      `;
      $("#snapDiffCode").innerHTML = renderDiffHtml(res.diff);
    } catch (e) {
      toast(e.message, "err");
    }
  }

  /* ==================== SWITCH PLANNING & EXECUTION ==================== */
  async function runPlan(targetMode, slotId, clearOfficialAuth) {
    try {
      const data = await api("/api/plan", {
        method: "POST",
        body: {
          target_mode: targetMode,
          slot_id: slotId || null,
          clear_official_auth: Boolean(clearOfficialAuth),
        },
      });
      state.selectedPlan = { target_mode: targetMode, slot_id: slotId, clear_official_auth: Boolean(clearOfficialAuth), data };

      const badge = $("#planTargetBadge");
      badge.className = `badge ${targetMode === "official" ? "badge-official" : "badge-relay"}`;
      badge.textContent = targetMode === "official" ? "目标：官方 ChatGPT 账号" : "目标：我的手配中转站";

      $("#planAuthAction").textContent = `凭证动作：${data.auth_action}`;
      $("#planSafetyStrip").hidden = false;
      $("#safetyTail").textContent = data.toml_meta.tail_immutable_verified
        ? `✅ 尾部区块（第 ${data.toml_meta.tail_start_line_before} 行起）字节级 100% 未改动`
        : "❌ 尾部校验失败";
      $("#safetyToml").textContent = data.toml_meta.toml_valid ? "✅ Python tomllib 语法校验通过" : "❌ TOML 语法失败";
      $("#safetyHash").textContent = `尾部 SHA-256: ${data.toml_meta.tail_sha256_after.slice(0, 14)}…`;

      $("#planWarnings").innerHTML = (data.warnings || [])
        .map((w) => `<div class="warning-box">⚠️ ${esc(w)}</div>`)
        .join("");

      $("#planDiffCode").innerHTML = renderDiffHtml(data.toml_meta.diff);

      const execBtn = $("#btnExecuteSwitch");
      execBtn.disabled = false;
      execBtn.className = `btn-execute ${targetMode === "official" ? "ready-official" : "ready-relay"}`;
      execBtn.textContent = targetMode === "official" ? "确认执行：切到官方账号" : "确认执行：切回中转站";
    } catch (e) {
      toast(`预演失败: ${e.message}`, "err");
    }
  }

  async function executeSelectedSwitch() {
    if (!state.selectedPlan || state.busy) return;
    const { target_mode, slot_id, clear_official_auth, data } = state.selectedPlan;
    const restartApp = $("#chkAutoRestart").checked;
    const targetName = target_mode === "official" ? "官方 ChatGPT 账号模式" : "我的手配中转站模式";
    const ok = await confirmDialog(
      `确认切换至「${targetName}」`,
      `系统将按以下安全步骤执行：\n1. 自动关闭运行中的 Codex 桌面端进程并等待文件锁释放\n2. 自动拍摄当前配置快照并保存当前最新凭证入库\n3. 仅修改 config.toml 顶部 4 个路由键（尾部 SHA-256 锁定校验）并切换 auth.json\n4. ${restartApp ? "自动重新启动 ChatGPT / Codex 桌面端" : "不自动重启桌面端（你可稍后手动打开）"}\n\n凭证动作：${data.auth_action}`,
      "立即无损切换"
    );
    if (!ok) return;

    state.busy = true;
    const execBtn = $("#btnExecuteSwitch");
    const oldText = execBtn.textContent;
    execBtn.disabled = true;
    execBtn.textContent = "正在安全切换…";
    try {
      const res = await api("/api/switch", {
        method: "POST",
        body: { target_mode, slot_id, clear_official_auth, restart_app: restartApp },
      });
      toast(`✅ 已无损切换至「${res.live_after.title}」（已备份快照 ${res.snapshot_id}）`, "ok", 5200);
      await refreshAll();
      // Auto-preview opposite direction after switch
      const nextTarget = res.live_after.mode === "relay" ? "official" : "relay";
      const nextSlot = nextTarget === "official" ? $("#selectOfficialSlot").value : $("#selectRelaySlot").value;
      await runPlan(nextTarget, nextSlot, false);
    } catch (e) {
      toast(`切换中止：${e.message}`, "err", 6000);
      execBtn.disabled = false;
      execBtn.textContent = oldText;
    } finally {
      state.busy = false;
    }
  }

  async function refreshAll() {
    try {
      state.overview = await api("/api/overview");
      renderOverview();
      // Auto-populate initial Dry-Run preview toward the opposite mode if none selected yet
      if (!state.selectedPlan && state.overview) {
        const opposite = state.overview.live.mode === "relay" ? "official" : "relay";
        const slot = opposite === "official" ? $("#selectOfficialSlot").value : $("#selectRelaySlot").value;
        await runPlan(opposite, slot, false);
      }
      if (state._autoSelectFirstSnap && state.overview && state.overview.snapshots.length > 0 && !state.selectedSnapId) {
        state._autoSelectFirstSnap = false;
        await inspectSnapshot(state.overview.snapshots[0].id);
      }
    } catch (e) {
      toast(`状态刷新失败: ${e.message}`, "err");
    }
  }

  /* ==================== EVENT BINDINGS ==================== */
  function bindEvents() {
    $$(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    // Keyboard shortcuts (zero animation delay)
    document.addEventListener("keydown", (e) => {
      if (e.target && ["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
      if ($("#confirmModal").classList.contains("open")) return;
      if (e.key === "1") switchTab("deck");
      else if (e.key === "2") switchTab("config");
      else if (e.key === "3") switchTab("auth");
      else if (e.key === "4") switchTab("diagnostics");
      else if (e.key === "5") switchTab("snapshots");
      else if (e.key === "r" || e.key === "R") { refreshAll(); toast("已刷新最新配置与进程状态", "info", 1800); }
    });

    $("#btnRefresh").addEventListener("click", async () => {
      await refreshAll();
      toast("已刷新最新状态", "info", 1800);
    });

    $("#btnQuickSnap").addEventListener("click", async () => {
      try {
        const s = await api("/api/snapshots/create", { method: "POST", body: { note: "顶部快捷安全快照", pinned: false } });
        toast(`📸 已拍安全快照：${s.id}`, "ok");
        await refreshAll();
      } catch (e) {
        toast(e.message, "err");
      }
    });

    $("#selectOfficialSlot").addEventListener("change", () => {
      updateSlotStatusBoxes();
      runPlan("official", $("#selectOfficialSlot").value, $("#chkFreshLogin").checked);
    });
    $("#selectRelaySlot").addEventListener("change", () => {
      updateSlotStatusBoxes();
      runPlan("relay", $("#selectRelaySlot").value, false);
    });
    $("#chkFreshLogin").addEventListener("change", () => {
      runPlan("official", $("#selectOfficialSlot").value, $("#chkFreshLogin").checked);
    });

    $("#btnPreviewOfficial").addEventListener("click", () => {
      runPlan("official", $("#selectOfficialSlot").value, $("#chkFreshLogin").checked);
    });
    $("#btnPreviewRelay").addEventListener("click", () => {
      runPlan("relay", $("#selectRelaySlot").value, false);
    });
    $("#btnExecuteSwitch").addEventListener("click", executeSelectedSwitch);

    $("#btnSaveCurrentSlot").addEventListener("click", () => {
      switchTab("auth");
      $("#slotLabelInput").focus();
    });

    $("#btnCliLogin").addEventListener("click", async () => {
      try {
        const res = await api("/api/process/cli-login", { method: "POST", body: {} });
        if (res.started) toast("已打开终端运行 codex.exe login，请在浏览器完成官方账号授权", "ok", 5000);
        else toast(res.error || "未能启动终端登录", "err");
      } catch (e) {
        toast(e.message, "err");
      }
    });

    // Process controls
    $("#btnProcLaunch").addEventListener("click", async () => {
      try {
        await api("/api/process/launch", { method: "POST", body: {} });
        toast("正在启动 ChatGPT / Codex 桌面端…", "ok");
        setTimeout(refreshAll, 1500);
      } catch (e) { toast(e.message, "err"); }
    });
    $("#btnProcRestart").addEventListener("click", async () => {
      try {
        await api("/api/process/restart", { method: "POST", body: {} });
        toast("已安全重启 ChatGPT / Codex 桌面端", "ok");
        setTimeout(refreshAll, 1500);
      } catch (e) { toast(e.message, "err"); }
    });
    $("#btnProcStop").addEventListener("click", async () => {
      const ok = await confirmDialog("关闭 Codex 桌面端", "确定安全关闭当前运行的 ChatGPT / Codex 桌面端进程吗？", "关闭桌面端");
      if (!ok) return;
      try {
        const res = await api("/api/process/stop", { method: "POST", body: {} });
        toast(`已关闭 ${res.stopped_count} 个 Codex 进程`, "ok");
        await refreshAll();
      } catch (e) { toast(e.message, "err"); }
    });

    // System openers
    const bindOpen = (id, what) => {
      $(id).addEventListener("click", async () => {
        try { await api("/api/system/open", { method: "POST", body: { what } }); }
        catch (e) { toast(e.message, "err"); }
      });
    };
    bindOpen("#btnOpenCodexDir", "codex_dir");
    bindOpen("#btnOpenConfigFile", "config_toml");
    bindOpen("#btnLocateConfigFile", "config_select");
    bindOpen("#btnOpenVaultDir", "vault_dir");

    // Theme toggle + URL param support (?tab=...&theme=light|dark&snap=first)
    const urlParams = new URLSearchParams(window.location.search);
    const paramTheme = urlParams.get("theme");
    const savedTheme = paramTheme || localStorage.getItem("codex-switch-theme") || "light";
    if (savedTheme === "dark") document.documentElement.setAttribute("data-theme", "dark");
    else document.documentElement.removeAttribute("data-theme");

    const paramTab = urlParams.get("tab");
    if (paramTab && TAB_META[paramTab]) {
      switchTab(paramTab);
    }
    const autoSelectFirstSnap = urlParams.get("snap") === "first";
    if (window.history && window.history.replaceState) {
      window.history.replaceState(null, "", window.location.pathname);
    }
    state._autoSelectFirstSnap = autoSelectFirstSnap;

    $("#btnThemeToggle").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
      const next = cur === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem("codex-switch-theme", next);
    });

    // Safe shutdown
    $("#btnShutdown").addEventListener("click", async () => {
      const ok = await confirmDialog("退出控制台", "关闭 Codex Switch Studio 本地控制台服务？（不会影响正在运行的 ChatGPT / Codex 桌面端）", "退出");
      if (!ok) return;
      try { await api("/api/shutdown", { method: "POST", body: {} }); } catch (_) {}
      window.close();
      document.body.innerHTML = '<div style="display:grid;place-items:center;height:100vh;font-family:sans-serif;color:#64748b">Codex Switch Studio 已安全退出，你可以关闭此窗口。</div>';
    });

    // Search projects
    $("#projSearchInput").addEventListener("input", renderProjectsList);

    // Capture slot form
    $("#captureSlotForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const label = $("#slotLabelInput").value.trim();
      const note = $("#slotNoteInput").value.trim();
      if (!label) return;
      try {
        const meta = await api("/api/slots/capture", { method: "POST", body: { label, note } });
        toast(`✅ 已存档槽位「${meta.label}」`, "ok");
        $("#slotLabelInput").value = "";
        $("#slotNoteInput").value = "";
        await refreshAll();
      } catch (err) {
        toast(err.message, "err");
      }
    });

    // Diagnostics probe
    $("#btnRunProbe").addEventListener("click", () => loadDiagnostics(true));

    // Snapshots actions
    $("#btnCreateManualSnap").addEventListener("click", async () => {
      const note = $("#manualSnapNote").value.trim();
      try {
        const s = await api("/api/snapshots/create", { method: "POST", body: { note: note || "手动安全快照", pinned: false } });
        $("#manualSnapNote").value = "";
        toast(`📸 快照已保存：${s.id}`, "ok");
        await refreshAll();
        await inspectSnapshot(s.id);
      } catch (e) {
        toast(e.message, "err");
      }
    });

    $("#btnTogglePinSnap").addEventListener("click", async () => {
      if (!state.selectedSnapId) return;
      try {
        await api("/api/snapshots/pin", {
          method: "POST",
          body: { id: state.selectedSnapId, pinned: !state.selectedSnapPinned },
        });
        toast(!state.selectedSnapPinned ? "📌 已置顶保护该快照" : "已取消置顶", "ok");
        await refreshAll();
        await inspectSnapshot(state.selectedSnapId);
      } catch (e) {
        toast(e.message, "err");
      }
    });

    $("#btnRollbackSnap").addEventListener("click", async () => {
      if (!state.selectedSnapId) return;
      const restartApp = $("#chkAutoRestart").checked;
      const ok = await confirmDialog(
        "时光机一键回滚",
        `确定将 ~/.codex/config.toml 和 auth.json 还原到快照「${state.selectedSnapId}」吗？\n\n安全保障：回滚前系统会自动再拍一份当前状态快照（随时可撤销回滚），并先校验目标快照 TOML 语法无误。`,
        "确认回滚"
      );
      if (!ok) return;
      try {
        const res = await api("/api/snapshots/rollback", {
          method: "POST",
          body: { id: state.selectedSnapId, restart_app: restartApp },
        });
        toast(`↺ 已还原至 ${res.restored_snapshot_id}（回滚前保护快照：${res.pre_rollback_snapshot_id}）`, "ok", 5200);
        await refreshAll();
        await inspectSnapshot(state.selectedSnapId);
      } catch (e) {
        toast(`回滚失败：${e.message}`, "err", 6000);
      }
    });
  }

  /* ==================== HEARTBEAT ==================== */
  function startHeartbeat() {
    const ping = () => api("/api/heartbeat", { method: "POST", body: {} }).catch(() => {});
    ping();
    setInterval(ping, 5000);
  }

  /* ==================== BOOT ==================== */
  bindEvents();
  startHeartbeat();
  refreshAll();
})();
