/* 市图书馆年报重编工作台 —— 原生 JS，无构建依赖 */
(function () {
  "use strict";

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  let state = null;
  let dismissedNote = false;
  const newGroupSelected = new Set();
  const newGroupExtra = [];

  /* ------------------------------------------------------------ 工具 */
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function toast(message, type, ttlMs) {
    const stack = $("#toast-stack");
    const el = document.createElement("div");
    el.className = "toast " + (type || "");
    el.textContent = message;
    stack.appendChild(el);
    const ttl = ttlMs || (type === "err" ? 11000 : 4200);
    setTimeout(() => { el.style.opacity = "0"; el.style.transition = "opacity .3s"; setTimeout(() => el.remove(), 320); }, ttl);
  }

  async function api(path, options) {
    const opts = Object.assign({ headers: {} }, options);
    if (opts.body && !(opts.body instanceof FormData) && typeof opts.body !== "string") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(path, opts);
    let payload = null;
    try { payload = await resp.json(); } catch (e) { payload = null; }
    if (!resp.ok || !payload || payload.ok === false) {
      const msg = (payload && payload.error) || ("请求失败（HTTP " + resp.status + "）");
      const err = new Error(msg);
      err.status = resp.status;
      err.payload = payload;
      throw err;
    }
    return payload;
  }

  function applyState(payload) {
    if (payload && payload.state) {
      state = payload.state;
      dismissedNote = false;
      render();
    }
  }

  async function refresh() {
    try {
      const payload = await api("/api/state");
      state = payload.state;
      setHealth(true);
      render();
    } catch (e) {
      setHealth(false);
      toast("无法连接服务：" + e.message, "err");
    }
  }

  function setHealth(ok) {
    const dot = $("#health-dot");
    dot.className = "dot " + (ok ? "dot-ok" : "dot-bad");
    dot.title = ok ? "服务在线" : "服务不可达";
  }

  /* ------------------------------------------------------------ 渲染 */
  function render() {
    if (!state) return;
    renderHeader();
    renderBanner();
    renderRecords();
    renderRegions();
    renderGroups();
    renderNewGroupPicker();
    renderCheckable();
    renderPlan();
    renderResults();
    renderEntries();
  }

  function badBranchSet() {
    const set = new Set();
    ((state && state.regions) || []).forEach((r) => {
      if (r.status === "bad") (r.branches || []).forEach((b) => set.add(b));
    });
    return set;
  }

  function renderHeader() {
    $("#branch-badge").textContent = `分馆 ${state.branch_count} / ${state.max_branches}`;
    const steps = $$(".flowbar li");
    const done = [
      state.old_records.length > 0,
      state.groups.length > 0,
      state.checkable.length > 0,
      state.analysis.total_group_count > 0,
      state.entries.length > 0,
    ];
    steps.forEach((li, i) => {
      li.classList.toggle("done", !!done[i]);
      li.classList.toggle("active", i === done.findIndex((d) => !d) && done.some(Boolean));
    });
  }

  function renderBanner() {
    const area = $("#banner-area");
    const html = [];
    (state.issues || []).forEach((iss) => {
      html.push(`<div class="banner banner-${iss.level === "error" ? "error" : "warn"}">
        <span>⚠️</span><div><b>数据一致性问题：</b>${esc(iss.message)}</div></div>`);
    });
    if (state.import_note && !dismissedNote) {
      html.push(`<div class="banner banner-info"><span>ℹ️</span><div>${esc(state.import_note)}</div>
        <button class="banner-x" data-action="dismiss-note" type="button" aria-label="关闭">×</button></div>`);
    }
    area.innerHTML = html.join("");
  }

  function renderRecords() {
    const area = $("#records-area");
    if (!state.old_records.length) {
      area.innerHTML = `<div class="empty-note">尚未导入旧档。可点击右上角「载入补查样例」快速体验，或上传 CSV。</div>`;
      return;
    }
    const rows = state.old_records.map((r) => `
      <tr>
        <td style="white-space:nowrap"><b>${esc(r.label)}</b><br><span style="color:var(--ink-faint);font-size:12px">${esc(r.id)}</span></td>
        <td class="volume-cell">${r.volume.toLocaleString("zh-CN")}</td>
        <td><div class="group-roster" style="margin:0">${r.branches.map((b) => `<span class="chip chip-old">${esc(b)}</span>`).join("")}</div></td>
      </tr>`).join("");
    area.innerHTML = `<div class="records-table-wrap"><table class="data">
      <thead><tr><th>旧档编号</th><th style="text-align:right">旧小计册次</th><th>所含分馆（${state.old_records.length ? "" : ""}）</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
      <p class="hint" style="margin:8px 2px 0">共 ${state.old_records.length} 条旧小计，涉及 ${state.branch_count} 个分馆（上限 ${state.max_branches}）。</p>`;
  }

  function branchChips(names, cls) {
    return names.map((b) => `<span class="chip ${cls || "chip-group"}">${esc(b)}</span>`).join("");
  }

  function renderRegions() {
    const area = $("#regions-area");
    const regs = (state && state.regions) || [];
    if (!regs.length) {
      area.innerHTML = `<div class="empty-note">导入旧档后，这里按“旧小计共用分馆”自动划分片区并逐片核对能否配成非负整数册次。可点上方「载入北南片坏账样例」查看坏账隔离、回填退回与换档重划。</div>`;
      return;
    }
    area.innerHTML = `<div class="region-grid">` + regs.map((r) => {
      const bad = r.status === "bad";
      const recItems = (r.records || []).map((rec) => `
        <li>
          <b>${esc(rec.label)}</b>
          <span class="region-rec-vol">${Number(rec.volume).toLocaleString("zh-CN")}</span>
          <span class="region-rec-members">${esc((rec.branches || []).join("、"))}</span>
        </li>`).join("");
      const pendingChips = (r.pending_branches || []).map((b) =>
        `<span class="chip chip-pending">${esc(b)}</span>`).join("");
      const branchChipsAll = (r.branches || []).map((b) =>
        `<span class="chip ${bad ? "chip-pending" : "chip-ok"}">${esc(b)}</span>`).join("");
      const affected = (r.affected_group_names || []);
      return `
      <article class="region-card ${bad ? "region-bad" : "region-ok"}" data-region="${esc(r.id)}">
        <div class="region-head">
          <div class="region-title">
            <span class="region-name">${esc(r.name)}</span>
            <span class="region-id">${esc(r.id)} · 片区${r.index}</span>
          </div>
          <span class="status-tag ${bad ? "status-bad" : "status-ok"}">${bad ? "坏账待核" : "底账配平"}</span>
        </div>
        <div class="region-meta">${r.record_count} 条旧小计 · ${r.branch_count} 个牵连分馆${affected.length ? ` · 涉及 ${affected.length} 个新年报组` : ""}</div>
        <div class="region-branches">${branchChipsAll}</div>
        <details class="region-records">
          <summary>查看本片 ${r.record_count} 条旧小计</summary>
          <ul class="region-rec-list">${recItems}</ul>
        </details>
        ${bad ? `
          <div class="region-bad-box">
            <div class="region-bad-reason">⚠️ ${esc(r.issue || "本片旧小计无法配成一套非负整数册次")}</div>
            <div class="region-pending-label">待核分馆（${(r.pending_branches || []).length}）：</div>
            <div class="plan-chips">${pendingChips}</div>
            <div class="region-affect">涉及本组的年报组已暂停出数：<b>${esc(affected.join("、") || "无")}</b></div>
          </div>` : `
          <div class="region-ok-note">✓ 本片旧小计可配成同一套非负整数分馆册次，涉及的新组按原口径正常出数。</div>`}
      </article>`;
    }).join("") + `</div>`;
  }

  function pickerHtml(selectedSet, extraNames) {
    const all = state.branches;
    const selected = selectedSet;
    let html = all.map((b) => `
      <label class="pick ${selected.has(b) ? "on" : ""}">
        <input type="checkbox" ${selected.has(b) ? "checked" : ""} data-pick-branch="${esc(b)}">
        <span>${esc(b)}</span>
      </label>`).join("");
    (extraNames || []).forEach((b) => {
      html += `<label class="pick on"><input type="checkbox" checked data-pick-extra="${esc(b)}"><span>${esc(b)}</span></label>`;
    });
    if (!all.length && !(extraNames || []).length) {
      html = `<span class="hint" style="margin:0">尚无分馆：请先导入 CSV，或在下方输入新馆名。</span>`;
    }
    return html;
  }

  function renderGroups() {
    $("#group-count-hint").textContent = state.groups.length
      ? `已建 ${state.groups.length} 个新年报组；全表涉及 ${state.branch_count}/${state.max_branches} 馆`
      : `尚未填写分组；全表涉及 ${state.branch_count}/${state.max_branches} 馆`;
    const area = $("#groups-area");
    if (!state.groups.length) {
      area.innerHTML = `<div class="empty-note">还没有新年报组。在下方填写组名并勾选分馆后创建。</div>`;
      return;
    }
    area.innerHTML = state.groups.map((g) => {
      const picks = state.branches.map((b) => {
        const on = g.branches.includes(b);
        return `<label class="pick ${on ? "on" : ""}">
          <input type="checkbox" ${on ? "checked" : ""} data-action="toggle-group-branch"
            data-gid="${esc(g.id)}" data-branch="${esc(b)}">
          <span>${esc(b)}</span></label>`;
      }).join("");
      return `
      <div class="group-card" data-gid="${esc(g.id)}">
        <div class="group-card-head">
          <input class="input group-name-input" value="${esc(g.name)}" data-gname="${esc(g.id)}" maxlength="40" aria-label="组名">
          <span class="hint" style="margin:0">${g.branches.length} 馆</span>
          <button class="btn btn-danger btn-sm" data-action="delete-group" data-gid="${esc(g.id)}" type="button">删除组</button>
        </div>
        <div class="chip-picker">${picks}</div>
        <div class="add-branch-row">
          <input class="input input-sm" placeholder="补充名单外的新馆名（最多 14 馆）" data-new-branch-for="${esc(g.id)}" maxlength="30">
          <button class="btn btn-ghost btn-sm" data-action="add-group-branch" data-gid="${esc(g.id)}" type="button">＋ 添加馆名到本组</button>
        </div>
      </div>`;
    }).join("");
  }

  function renderNewGroupPicker() {
    $("#new-group-picker").innerHTML = pickerHtml(newGroupSelected, newGroupExtra);
  }

  function renderCheckable() {
    const area = $("#checkable-area");
    if (!state.branches.length) {
      area.innerHTML = `<div class="empty-note">导入旧档或建立分组后，这里会列出全部分馆供勾选。</div>`;
      return;
    }
    const ticked = new Set(state.checkable);
    const bad = badBranchSet();
    area.innerHTML = state.branches.map((b) => {
      const on = ticked.has(b);
      const entered = state.entries.some((e) => e.branch === b);
      let sub = entered ? "已录册次" : (on ? "可查账" : "暂无原账");
      if (bad.has(b)) sub = entered ? "坏账片·已录" : "坏账片待核";
      return `<label class="check-tile ${on ? "on" : ""} ${bad.has(b) ? "tile-bad" : ""}">
        <input type="checkbox" ${on ? "checked" : ""} data-checkable="${esc(b)}">
        <span>${esc(b)}</span>
        <span class="tile-sub ${bad.has(b) ? "tile-sub-bad" : ""}">${sub}</span>
      </label>`;
    }).join("");
  }

  function scopeNote(a) {
    const parts = [`补查名单只覆盖 ${a.active_group_count || 0} 个未受坏账片影响的在算组`];
    if (a.suspended_group_count) parts.push(`${a.suspended_group_count} 个涉及坏账片的组已暂停出数`);
    return parts.join("，") + "；划片与隔离均按旧小计共用分馆自动划定。";
  }

  function renderPlan() {
    const area = $("#plan-area");
    const a = state.analysis;
    if (!state.groups.length) {
      area.innerHTML = `<div class="empty-note">填写新年报各组名单后，系统在此给出“需要补查的最少分馆名单”。</div>`;
      return;
    }
    const pa = a.plan_available;
    const pi = a.plan_ideal;
    let html = "";

    if ((a.active_group_count || 0) === 0) {
      const bad = (a.bad_regions || []);
      html += `<div class="plan-box plan-suspend">
        <p class="plan-title">⛔ 全部新组都涉及坏账片区，暂不安排补查出数</p>
        <p class="plan-desc">${esc(scopeNote(a))}。请先核对下列待核分馆的旧底账，或用“换档 · 载入修正新底账”重导；片区恢复配平后影响范围与补查名单会自动重划。</p>
        ${bad.map((r) => `<div class="plan-bad-line"><b>「${esc(r.name)}」待核分馆：</b>
          <span class="plan-chips">${(r.pending_branches || []).map((b) => `<span class="chip chip-pending">${esc(b)}</span>`).join("")}</span></div>`).join("")}
      </div>`;
    } else if (pa.feasible && pa.size === 0) {
      html += `<div class="plan-box plan-done">
        <p class="plan-title">✅ 无需补查：${a.active_group_count} 个在算组现在就能算出小计</p>
        <p class="plan-desc">现有旧小计与已收下的查回册次，已通过有理加减/倍数覆盖所有在算组。${a.suspended_group_count ? `另有 ${a.suspended_group_count} 个涉及坏账片的组暂停出数，见上方片区卡片。` : ""}</p>
      </div>`;
    } else if (pa.feasible) {
      html += `<div class="plan-box plan-go">
        <p class="plan-title">🎯 需要补查的最少分馆名单（${pa.size} 个，均来自你勾选的“能查账”馆）</p>
        <p class="plan-desc">${esc(scopeNote(a))}。按子集基数从 0 到候选数枚举并做有理秩判定，这是使 ${a.active_group_count} 个在算组都可计算的最小集合；查回这些馆的册次并录入后，各组小计即可算出。</p>
        <div class="plan-chips">${pa.branches.map((b) => `<span class="chip chip-plan">${esc(b)}</span>`).join("")}</div>
        <p class="plan-meta">尚缺依据的在算组：${a.unsupported_groups.map((g) => esc(g.name)).join("、") || "无"}</p>
        ${a.suspended_group_count ? `<p class="plan-meta plan-suspend-meta">已暂停、不在本次补查覆盖内：${(a.suspended_groups || []).map((g) => esc(g.name)).join("、")}</p>` : ""}
      </div>`;
    } else {
      html += `<div class="plan-box plan-block">
        <p class="plan-title">⛔ 按当前勾选，无法凑齐覆盖在算组的最少补查方案</p>
        <p class="plan-desc">即使把已勾选的 ${state.checkable.length} 个馆全部查回，仍有在算组不能由旧小计+馆册次算出。请补充勾选下列理想方案中尚未标记可查账的馆（坏账片待核馆不参与在算组覆盖）。</p>
        <div class="plan-chips">${(pi ? pi.branches : []).map((b) => `<span class="chip chip-missing">${esc(b)}</span>`).join("")}</div>
        ${a.missing_checkable.length ? `<p class="plan-meta">其中未勾选、需要开放查账的馆：<b>${a.missing_checkable.map(esc).join("、")}</b></p>` : ""}
      </div>`;
    }

    if (pi && (!pa.feasible || (pa.size || 0) !== (pi.size || 0)
        || JSON.stringify(pi.branches) !== JSON.stringify(pa.branches))) {
      html += `<div class="plan-ideal">对照 · 不限勾选范围的理论最少方案（${pi.size} 馆，仅覆盖在算组）：
        ${pi.branches.map((b) => `<span class="chip">${esc(b)}</span>`).join("")}</div>`;
    }
    area.innerHTML = html;
  }

  function renderResults() {
    const summary = $("#result-summary");
    const a = state.analysis;
    const activeTotal = a.active_group_count || a.total_group_count || 0;
    const pct = activeTotal ? Math.round((a.computable_count / activeTotal) * 100) : 0;
    const suspendBadge = a.suspended_group_count
      ? `<span class="summary-suspend">⏸ ${a.suspended_group_count} 组因坏账片暂停出数</span>`
      : "";
    summary.innerHTML = `
      <div><span class="big-num">${a.computable_count}</span><span class="sum-label"> / ${activeTotal} 个在算组已出小计${a.suspended_group_count ? `（另有 ${a.suspended_group_count} 组暂停）` : ""}</span></div>
      <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
      <div class="sum-label">${pct}%</div>${suspendBadge}`;

    const area = $("#group-results");
    if (!state.groups.length) {
      area.innerHTML = `<div class="empty-note" style="grid-column:1/-1">分组名单填写后，这里逐组显示小计与加减/有理倍数推导式；算不齐的组会明确标出“缺依据”，涉及坏账片区的组显示“暂停出数”。</div>`;
      return;
    }
    area.innerHTML = state.groups.map((g) => {
      const roster = `<div class="result-roster">${g.branches.map((b) => `<span class="chip chip-group">${esc(b)}</span>`).join("")}</div>`;
      if (g.status === "suspended") {
        const reasonHtml = (g.suspend_reasons || []).map((r) => `
          <div class="suspend-reason-line">
            <b>「${esc(r.region_name)}」片区底账配不平：</b>${esc(r.issue || "无法配成非负整数册次")}
            <div class="suspend-pending">待核分馆：${(r.pending_branches || []).map((b) => `<span class="chip chip-pending">${esc(b)}</span>`).join("")}</div>
          </div>`).join("");
        return `<article class="result-card suspended">
          <div class="result-top">
            <div class="result-name">${esc(g.name)}</div>
            <span class="status-tag status-suspended">暂停出数</span>
          </div>
          ${roster}
          <div class="suspend-box">${reasonHtml}</div>
          <p class="lack-reason">该组名单牵涉无法配平的旧小片区，按片区隔离规则暂不计算小计；待该片底账核实修正或换档重导后自动恢复。</p>
        </article>`;
      }
      if (g.computable && g.value !== null) {
        return `<article class="result-card ready">
          <div class="result-top">
            <div class="result-name">${esc(g.name)}</div>
            <span class="status-tag status-ok">可算出</span>
          </div>
          ${roster}
          <div class="result-value">${g.value.toLocaleString("zh-CN")}<span class="unit">册次</span></div>
          <div class="formula">${esc(g.formula_text)}</div>
        </article>`;
      }
      if (g.computable && g.value === null) {
        return `<article class="result-card ready">
          <div class="result-top"><div class="result-name">${esc(g.name)}</div>
          <span class="status-tag status-ok">可算出（分数）</span></div>${roster}
          <div class="result-value" style="font-size:20px">${esc(g.value_fraction)}<span class="unit">册次（有理数）</span></div>
          <div class="formula">${esc(g.formula_text)}</div></article>`;
      }
      return `<article class="result-card lack">
        <div class="result-top">
          <div class="result-name">${esc(g.name)}</div>
          <span class="status-tag status-lack">缺依据</span>
        </div>
        ${roster}
        <p class="lack-reason">该组分馆名单的线性向量不在现有旧小计与已录册次的有理组合空间内，暂不能唯一算出小计。请按上方最少补查名单查回对应馆册次。</p>
      </article>`;
    }).join("");
  }

  function renderEntries() {
    const area = $("#entries-area");
    const ticked = state.checkable;
    if (!ticked.length) {
      area.innerHTML = `<div class="empty-note">请先在第 3 步勾选“能查账”的分馆，勾选后这里会出现录入框。</div>`;
      return;
    }
    const entryMap = {};
    state.entries.forEach((e) => { entryMap[e.branch] = e.value; });
    const bad = badBranchSet();
    const rows = ticked.map((b) => {
      const has = Object.prototype.hasOwnProperty.call(entryMap, b);
      const isBad = bad.has(b);
      let stateCell;
      if (has) {
        stateCell = `<td class="entry-state accepted">✓ 已收下：${entryMap[b].toLocaleString("zh-CN")} 册次</td>`;
      } else if (isBad) {
        stateCell = `<td class="entry-state entry-bad-hint">⚠ 坏账片待核馆：本片旧账未配平，录入将被退回（不影响其他片已录数据）</td>`;
      } else {
        stateCell = `<td class="entry-state not-tick">待查回</td>`;
      }
      return `<tr class="${has ? "accepted-row" : ""} ${isBad ? "bad-region-row" : ""}">
        <td style="white-space:nowrap"><b>${esc(b)}</b>${isBad ? ` <span class="chip chip-pending" style="font-size:11px;padding:1px 8px">坏账片</span>` : ""}</td>
        <td><input class="entry-input" type="number" min="0" step="1" inputmode="numeric"
          data-entry-input="${esc(b)}" value="${has ? entryMap[b] : ""}" placeholder="非负整数"></td>
        <td>
          <button class="btn btn-primary btn-sm" data-action="submit-entry" data-branch="${esc(b)}" type="button">
            ${has ? "校验并更新" : "录入并校验"}</button>
          ${has ? `<button class="btn btn-danger btn-sm" data-action="remove-entry" data-branch="${esc(b)}" type="button">撤销</button>` : ""}
        </td>
        ${stateCell}
      </tr>`;
    }).join("");
    area.innerHTML = `<div class="entries-table-wrap"><table class="entries">
      <thead><tr><th>分馆</th><th>查回册次</th><th>操作</th><th>状态</th></tr></thead>
      <tbody>${rows}</tbody></table></div>`;
  }

  /* ------------------------------------------------------------ 动作 */
  async function postAction(url, body, okMsg) {
    try {
      const payload = await api(url, { method: "POST", body: body || {} });
      applyState(payload);
      if (okMsg) toast(okMsg, "ok");
      return payload;
    } catch (e) {
      toast(e.message, "err");
      refresh();
      throw e;
    }
  }

  async function uploadCsv(file) {
    if (!file) return;
    const fd = new FormData();
    fd.append("csv", file);
    try {
      const payload = await api("/api/import", { method: "POST", body: fd });
      applyState(payload);
      toast(payload.message || "CSV 导入成功", "ok");
      $("#csv-file").value = "";
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function submitEntry(branch) {
    const input = $(`[data-entry-input="${CSS.escape(branch)}"]`);
    const raw = input ? input.value.trim() : "";
    if (!/^\d+$/.test(raw)) {
      toast("请输入非负整数册次（不要小数或负号）", "err");
      return;
    }
    try {
      const payload = await api("/api/entries", { method: "POST", body: { branch, value: Number(raw) } });
      applyState(payload);
      toast(`「${branch}」${Number(raw).toLocaleString("zh-CN")} 册次已通过一致性校验并收下`, "ok");
    } catch (e) {
      // 409：服务端已退回，状态未变；刷新恢复输入框的已收值
      toast(e.message, "err");
      refresh();
    }
  }

  function saveGroupToggle(gid, branch) {
    const g = state.groups.find((x) => x.id === gid);
    if (!g) return;
    const branches = g.branches.includes(branch)
      ? g.branches.filter((b) => b !== branch)
      : g.branches.concat([branch]);
    if (!branches.length) { toast("每个组至少保留一个分馆；如需清空请删除该组", "err"); render(); return; }
    api(`/api/groups/${encodeURIComponent(gid)}`, { method: "PUT", body: { name: g.name, branches } })
      .then(applyState).catch((e) => { toast(e.message, "err"); refresh(); });
  }

  /* ------------------------------------------------------------ 事件绑定 */
  document.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-action]");
    if (!btn) return;
    const action = btn.dataset.action;
    if (action === "dismiss-note") { dismissedNote = true; renderBanner(); return; }
    if (action === "submit-entry") { submitEntry(btn.dataset.branch); return; }
    if (action === "remove-entry") {
      const b = btn.dataset.branch;
      if (!confirm(`确认撤销「${b}」已收下的册次？`)) return;
      api(`/api/entries/${encodeURIComponent(b)}`, { method: "DELETE" })
        .then(applyState).then(() => toast(`已撤销「${b}」的录入`, "ok"))
        .catch((e) => toast(e.message, "err"));
      return;
    }
    if (action === "delete-group") {
      const gid = btn.dataset.gid;
      const g = state.groups.find((x) => x.id === gid);
      if (!confirm(`确认删除年报组「${g ? g.name : gid}」？`)) return;
      api(`/api/groups/${encodeURIComponent(gid)}`, { method: "DELETE" })
        .then(applyState).then(() => toast("年报组已删除", "ok"))
        .catch((e) => toast(e.message, "err"));
      return;
    }
    if (action === "toggle-group-branch") {
      saveGroupToggle(btn.dataset.gid, btn.dataset.branch);
      return;
    }
    if (action === "add-group-branch") {
      const gid = btn.dataset.gid;
      const row = btn.closest(".add-branch-row");
      const input = row.querySelector("input");
      const name = (input.value || "").trim();
      if (!name) { toast("请输入分馆名称", "err"); return; }
      const g = state.groups.find((x) => x.id === gid);
      if (!g) return;
      if (g.branches.includes(name)) { toast("该组已包含此分馆", "err"); return; }
      const branches = g.branches.concat([name]);
      api(`/api/groups/${encodeURIComponent(gid)}`, { method: "PUT", body: { name: g.name, branches } })
        .then(applyState).then(() => { input.value = ""; toast(`已把「${name}」加入组「${g.name}」`, "ok"); })
        .catch((e) => { toast(e.message, "err"); refresh(); });
      return;
    }
  });

  document.addEventListener("change", (ev) => {
    const t = ev.target;
    if (t.matches("[data-gname]")) {
      const gid = t.dataset.gname;
      const g = state.groups.find((x) => x.id === gid);
      const name = t.value.trim();
      if (!name) { toast("组名不能为空", "err"); t.value = g ? g.name : ""; return; }
      if (g && name === g.name) return;
      api(`/api/groups/${encodeURIComponent(gid)}`, { method: "PUT", body: { name, branches: g.branches } })
        .then(applyState).then(() => toast("组名已保存", "ok"))
        .catch((e) => { toast(e.message, "err"); refresh(); });
      return;
    }
    if (t.matches("[data-checkable]")) {
      const names = $$("[data-checkable]:checked").map((c) => c.dataset.checkable);
      api("/api/checkable", { method: "POST", body: { branches: names } })
        .then(applyState)
        .catch((e) => { toast(e.message, "err"); refresh(); });
      return;
    }
    if (t.matches("#csv-file")) {
      uploadCsv(t.files[0]);
      return;
    }
  });

  // 新组选择器（不触发服务端，仅本地草稿）
  $("#new-group-picker").addEventListener("change", (ev) => {
    const cb = ev.target;
    if (cb.matches("[data-pick-branch]")) {
      const b = cb.dataset.pickBranch;
      if (cb.checked) newGroupSelected.add(b); else newGroupSelected.delete(b);
      renderNewGroupPicker();
    }
  });

  $("#btn-add-branch-to-new").addEventListener("click", () => {
    const input = $("#new-branch-name");
    const name = input.value.trim();
    if (!name) { toast("请输入新分馆名称", "err"); return; }
    if (state.branches.includes(name)) {
      newGroupSelected.add(name);
    } else if (!newGroupExtra.includes(name)) {
      newGroupExtra.push(name);
    }
    input.value = "";
    renderNewGroupPicker();
  });

  $("#btn-add-group").addEventListener("click", async () => {
    const name = $("#new-group-name").value.trim();
    const branches = Array.from(newGroupSelected).concat(newGroupExtra);
    if (!name) { toast("请填写新组名称", "err"); return; }
    if (!branches.length) { toast("请至少勾选一个分馆，或添加一个新馆名", "err"); return; }
    try {
      const payload = await api("/api/groups", { method: "POST", body: { name, branches } });
      applyState(payload);
      newGroupSelected.clear();
      newGroupExtra.length = 0;
      $("#new-group-name").value = "";
      renderNewGroupPicker();
      toast(`年报组「${name}」已创建`, "ok");
    } catch (e) { toast(e.message, "err"); }
  });

  $("#btn-sample").addEventListener("click", async () => {
    try {
      const payload = await api("/api/sample", { method: "POST", body: {} });
      applyState(payload);
      newGroupSelected.clear(); newGroupExtra.length = 0;
      toast("补查样例已载入：可先试录冲突数 开发区馆=999（会被退回），再按名单录入 320/180/240", "ok");
    } catch (e) { toast(e.message, "err"); }
  });

  async function loadRegionScenario(kind, okMsg) {
    try {
      const payload = await api("/api/sample", { method: "POST", body: { kind } });
      applyState(payload);
      newGroupSelected.clear(); newGroupExtra.length = 0;
      toast(okMsg, "ok", 6000);
    } catch (e) { toast(e.message, "err"); }
  }

  $("#btn-region-bad").addEventListener("click", () => {
    loadRegionScenario("north_south_bad",
      "北南片坏账样例已载入：北片坏账隔离、南片照常出数；可试录北片馆观察 409 退回且南片录入保留");
  });
  $("#btn-region-shift").addEventListener("click", () => {
    loadRegionScenario("north_south_fixed",
      "已换档载入修正新底账：北片配平，影响范围已重划，11 组全部纳入覆盖");
  });

  $("#btn-import-paste").addEventListener("click", async () => {
    const text = $("#csv-paste").value;
    if (!text.trim()) { toast("请先粘贴 CSV 文本", "err"); return; }
    try {
      const payload = await api("/api/import", { method: "POST", body: { csv_text: text, filename: "粘贴CSV" } });
      applyState(payload);
      $("#csv-paste").value = "";
      toast(payload.message || "CSV 导入成功", "ok");
    } catch (e) { toast(e.message, "err"); }
  });

  $("#btn-check-all").addEventListener("click", () => {
    const names = state.branches.map((b) => b);
    api("/api/checkable", { method: "POST", body: { branches: names } })
      .then(applyState).catch((e) => toast(e.message, "err"));
  });
  $("#btn-check-none").addEventListener("click", () => {
    api("/api/checkable", { method: "POST", body: { branches: [] } })
      .then(applyState).catch((e) => toast(e.message, "err"));
  });

  $("#btn-refresh").addEventListener("click", refresh);
  $("#btn-reset-top").addEventListener("click", async () => {
    if (!confirm("确认清空全部旧档、分组、勾选与录入？此操作不可撤销。")) return;
    try {
      const payload = await api("/api/reset", { method: "POST" });
      applyState(payload);
      newGroupSelected.clear(); newGroupExtra.length = 0;
      toast("已清空重置", "ok");
    } catch (e) { toast(e.message, "err"); }
  });

  // 拖拽上传
  const dz = $("#dropzone");
  ["dragenter", "dragover"].forEach((evt) => dz.addEventListener(evt, (e) => {
    e.preventDefault(); dz.classList.add("dragover");
  }));
  ["dragleave", "drop"].forEach((evt) => dz.addEventListener(evt, (e) => {
    e.preventDefault(); dz.classList.remove("dragover");
  }));
  dz.addEventListener("drop", (e) => {
    const file = e.dataTransfer.files && e.dataTransfer.files[0];
    uploadCsv(file);
  });

  // 录入框回车提交
  document.addEventListener("keydown", (ev) => {
    if (ev.target.matches("[data-entry-input]") && ev.key === "Enter") {
      submitEntry(ev.target.dataset.entryInput);
    }
  });

  refresh();
})();
