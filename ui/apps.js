/* =========================================================
   Perch · 本机应用提醒独立分区、设置卡片与添加弹窗（纯原生 JS）
   ========================================================= */
(function () {
  'use strict';

  const P = window.__perch;
  if (!P) return;
  const {
    S, el, $, $$, enc, esc, icon, relTime, fullDate,
    api, toast, copyText, showModal, closeModal, confirmDialog,
    loadBoot, renderTopbar, renderDrawer, flushSettingText, closeDrawer, openMenu, switchTab,
  } = P;

  const FALLBACK_TEMPLATES = [
    {
      id: 'payments',
      name: '收款与赞助',
      badge: '收款提醒',
      events: [
        { type: 'sponsor', label: '收到方案赞助', value_desc: '金额（元，最多 2 位小数）', has_min_value: true, default_action: 'toast', default_min_value: 0 },
        { type: 'unmatched_payment', label: '有一笔付款没对上方案', value_desc: '金额（元）', has_min_value: true, default_action: 'toast', default_min_value: 0 },
      ],
    },
    {
      id: 'tasks',
      name: '任务与进度',
      badge: '任务提醒',
      events: [
        { type: 'task_done', label: '任务完成', value_desc: '用时（秒，可省略）', has_min_value: false, default_action: 'toast' },
        { type: 'task_failed', label: '任务没完成', value_desc: '无', has_min_value: false, default_action: 'toast' },
      ],
    },
  ];

  const ACTION_OPTIONS = [
    ['toast', '弹出提醒'],
    ['record', '只记录'],
    ['ignore', '忽略'],
  ];

  const APPS = {
    templates: FALLBACK_TEMPLATES.slice(),
    selectedId: null,
    records: [],
    recordsLoading: false,
    recordsErr: '',
    recordsToken: 0,
    recordsLoadedForId: null,
    recordsPendingId: null,
    lastSourcesSig: '',
    lastSelectedWatchSig: '',
    rulesOpen: false,
    rulesDraft: null,
    rulesSaving: false,
    testing: false,
    busy: new Set(),
    dismissedBacklog: new Map(), // sourceId -> backlog_latest_at
    modalSeq: 0,

    // Add / Rotate modal state
    modal: {
      sessionId: 0,
      screen: 1, // 1 = form, 2 = agent guide
      dirty: false,
      revoked: false,
      name: '',
      template: 'payments',
      rules: null,
      submitting: false,
      sourceId: '',
      sourceName: '',
      agentText: '',
      status: 'waiting', // waiting | connected | error
      errText: '',
      pollTimer: null,
      testingLocal: false,
    },
  };

  function busyKey(act, id) {
    return `${act}:${id}`;
  }

  function isBusy(act, id) {
    return APPS.busy.has(busyKey(act, id));
  }

  function refreshSettingsDrawer() {
    if (S.drawer === 'settings') {
      if (flushSettingText) flushSettingText();
      renderDrawer();
    }
  }

  function getTemplates() {
    return APPS.templates && APPS.templates.length ? APPS.templates : FALLBACK_TEMPLATES;
  }

  function findTemplate(id) {
    return getTemplates().find((t) => t.id === id) || getTemplates()[0];
  }

  function makeDefaultRules(tplId) {
    const tpl = findTemplate(tplId);
    const out = {};
    (tpl.events || []).forEach((ev) => {
      out[ev.type] = ev.has_min_value ? { action: ev.default_action || 'toast', min_value: 0 } : { action: ev.default_action || 'toast' };
    });
    return out;
  }

  function parseMinVal(raw) {
    const n = Number(raw);
    if (!Number.isFinite(n) || n < 0) return 0;
    return Math.min(1e9, Math.round(n * 100) / 100);
  }

  function cloneRules(tplId, src) {
    const base = makeDefaultRules(tplId);
    if (!src || typeof src !== 'object') return base;
    const topMin = src.min_value && typeof src.min_value === 'object' ? src.min_value : null;
    Object.keys(base).forEach((et) => {
      const r = src[et];
      if (r && typeof r === 'object') {
        if (['toast', 'record', 'ignore'].includes(r.action)) base[et].action = r.action;
        if ('min_value' in base[et] && r.min_value != null) base[et].min_value = parseMinVal(r.min_value);
      }
      if ('min_value' in base[et] && topMin && topMin[et] != null && (!r || r.min_value == null)) {
        base[et].min_value = parseMinVal(topMin[et]);
      }
    });
    return base;
  }

  function validateRulesInputs(tplId, rules, scope, rootEl) {
    const tpl = findTemplate(tplId);
    const out = {};
    for (const ev of (tpl.events || [])) {
      const r = (rules && rules[ev.type]) || { action: ev.default_action || 'toast', min_value: 0 };
      const act = ['toast', 'record', 'ignore'].includes(r.action) ? r.action : (ev.default_action || 'toast');
      if (!ev.has_min_value) {
        out[ev.type] = { action: act };
        continue;
      }
      if (act !== 'toast') {
        out[ev.type] = { action: act, min_value: parseMinVal(r.min_value) };
        continue;
      }
      const inp = rootEl
        ? $$(`[data-app-rule-min="${scope}"]`, rootEl).find((n) => n.dataset.event === ev.type)
        : null;
      if (inp && inp.validity && inp.validity.badInput) {
        return { ok: false, msg: `「${ev.label}」的金额下限请填有效的数字`, el: inp };
      }
      const rawStr = inp
        ? String(inp.value).trim()
        : String(r.min_value == null ? '' : r.min_value).trim();
      if (rawStr === '') {
        out[ev.type] = { action: act, min_value: 0 };
        continue;
      }
      if (/^[+-]?0[xbo]/i.test(rawStr)) {
        return { ok: false, msg: `「${ev.label}」的金额下限请填有效的数字`, el: inp };
      }
      const num = Number(rawStr);
      if (!Number.isFinite(num)) {
        return { ok: false, msg: `「${ev.label}」的金额下限请填有效的数字`, el: inp };
      }
      if (num < 0) {
        return { ok: false, msg: `「${ev.label}」的金额下限不能填负数`, el: inp };
      }
      if (num > 1e9) {
        return { ok: false, msg: `「${ev.label}」的金额下限太大了，不能超过 10 亿`, el: inp };
      }
      out[ev.type] = { action: act, min_value: Math.round(num * 100) / 100 };
    }
    return { ok: true, rules: out };
  }

  function getSources() {
    return Array.isArray(S.appSources) ? S.appSources : [];
  }

  function findSource(id) {
    return getSources().find((s) => s.id === id) || null;
  }

  function isRevoked(s) {
    return Boolean(s && (s.status === 'revoked' || s.state === 'revoked'));
  }

  function effectiveState(s) {
    if (!s) return 'waiting';
    if (s.status === 'revoked' || s.state === 'revoked') return 'revoked';
    if (['waiting', 'connected', 'paused', 'error', 'revoked'].includes(s.state)) return s.state;
    if (s.status === 'paused') return 'paused';
    const evAt = Number(s.last_event_at) || 0;
    if (evAt > 0) return 'connected';
    if (s.last_error) return 'error';
    return 'waiting';
  }

  function statusSummary(s) {
    const st = effectiveState(s);
    if (st === 'revoked') return { state: st, cls: 'is-revoked', label: '已撤销', detail: '已撤销' };
    if (st === 'error') return { state: st, cls: 'is-err', label: '试发失败', detail: '最近一次试发没有成功' };
    if (st === 'paused') return { state: st, cls: 'is-paused', label: '暂停提醒', detail: '暂停提醒 · 新记录仍会保存' };
    if (st === 'connected') {
      const at = Number(s.last_event_at) || 0;
      return { state: st, cls: 'is-ok', label: '已连接', detail: at > 0 ? `已连接 · ${relTime(at)}收到` : '已连接' };
    }
    return { state: st, cls: 'is-wait', label: '等待第一次试发', detail: '等待第一次试发' };
  }

  function getBacklogNotice(s) {
    if (!s) return null;
    if (Object.prototype.hasOwnProperty.call(s, 'backlog_notice')) {
      const bn = s.backlog_notice;
      if (!bn || typeof bn !== 'object') return null;
      const count = Number(bn.count) || 0;
      if (count <= 0) return null;
      return { count, at: Number(bn.at) || 0, hasField: true };
    }
    const count = Number(s.backlog_count) || 0;
    if (count <= 0) return null;
    return { count, at: Number(s.backlog_latest_at) || 0, hasField: false };
  }

  function sourceSig(s) {
    if (!s) return '';
    const bn = getBacklogNotice(s);
    const le = s.last_error || null;
    return JSON.stringify([
      s.id || '',
      s.name || '',
      s.template || '',
      s.template_name || '',
      s.status || '',
      effectiveState(s),
      Number(s.unread) || 0,
      Number(s.last_event_at) || 0,
      Number(s.total_count) || 0,
      le ? [le.code || '', Number(le.at) || 0, le.text || ''] : null,
      bn ? [bn.count, bn.at] : null,
      s.rules || null,
    ]);
  }

  function sourcesListSig(sources) {
    return (sources || []).map(sourceSig).join('\n');
  }

  function selectedRecordWatchSig(s) {
    if (!s) return '';
    return `${s.id}|${Number(s.last_event_at) || 0}|${Number(s.unread) || 0}|${effectiveState(s)}|${Number(s.total_count) || 0}`;
  }

  function buildFallbackGuide(s) {
    const tpl = findTemplate(s.template);
    const local = ['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname);
    const endpoint = (local ? location.origin : 'http://127.0.0.1:<本机端口>') + '/api/apps/' + s.id + '/events';
    const types = (tpl.events || [])
      .map((ev) => `  - ${ev.type}（${ev.label}，value：${ev.value_desc}）`)
      .concat('  - test（试发，用于验证连接）')
      .join('\n');
    return [
      '来源由用户在 Perch 中添加。Agent 请只向下方接收地址发送事件，不要注册来源或调用管理接口。',
      `请把以下信息配置到「${s.name}」或交给本地 Agent，用来向 Perch 发送桌面提醒事件：`,
      '',
      `- 接收地址：POST ${endpoint}`,
      `- 来源编号：${s.id}`,
      '- 来源密钥：<请填入创建时复制的密钥；如已遗失请点「重新生成密钥」>',
      '- 请求头：Authorization: Bearer <来源密钥>',
      '- 请求格式：Content-Type: application/json',
      '',
      '【允许的事件类型】',
      types,
      '',
      '【请求体与字段规则】',
      '请求体为 {"events": [...]}，单次最多 50 条，整体不超过 32 KB。',
      '每条事件只允许 id / type / ts / value / sender_notified 五个字段，不要发送任何文字内容、标题、链接、路径或命令。',
      '',
      '【重试与单渠道约定】',
      '1. 收到 HTTP 200 后只把 accepted 和 duplicate 中的 id 从本地待发队列删除；rejected 中的条目不要重试。',
      '2. 收到 HTTP 401（密钥不对）停止发送，请用户在 Perch 里重新生成密钥后再配置。',
      '3. 收到 HTTP 403（来源已撤销）立即停止发送，不要再重试。',
      '4. Perch 收下后发件方不要再自己弹提醒；只有 Perch 长时间连不上而自行提醒过时，补发需带 sender_notified: true。',
      '',
      '【Windows 试发提示】',
      `请用 Python 标准库（http.client）直连本机，禁止代理和重定向。向 ${endpoint} 发送 type 为 "test" 的事件来验证连接。`,
    ].join('\n');
  }

  // =========================================================
  // 6.1 设置抽屉卡片
  // =========================================================
  function settingsCardHTML() {
    if (S.appSourcesAvailable === false) return '';
    const sources = getSources();
    let inner = '';
    if (!sources.length) {
      inner = `<div class="app-set-empty">
        <p class="opt-desc" style="margin:0">还没有添加其他应用。添加后会生成一段说明，贴给对应软件或本地 Agent 就能接入。</p>
        <div style="margin-top:10px"><button type="button" class="btn" data-app-action="open-add">${icon('plus')}添加应用</button></div>
      </div>`;
    } else {
      const items = sources.map((s) => {
        const st = statusSummary(s);
        const unreadText = st.state !== 'revoked' && Number(s.unread) > 0 ? ` · ${s.unread} 条未读` : '';
        return `<li class="app-set-item">
          <i class="app-dot ${st.cls}" aria-hidden="true"></i>
          <div class="app-set-info">
            <div class="app-set-name">${esc(s.name)}</div>
            <div class="app-set-sub ${st.cls}">${esc(st.label)}${unreadText}</div>
          </div>
          <button type="button" class="btn btn-sm btn-ghost" data-app-action="manage-source" data-id="${esc(s.id)}">管理</button>
        </li>`;
      }).join('');
      inner = `<ul class="app-set-list">${items}</ul>
        <div class="app-set-foot"><button type="button" class="btn btn-sm" data-app-action="open-add">${icon('plus')}添加应用</button></div>`;
    }

    return `<div class="dr-sec">
      <div class="paper app-set-card">
        <div class="app-set-head">
          <div class="opt-title">其他应用的提醒</div>
          <div class="opt-desc">让电脑上的其他软件也能借 Perch 提醒你。只收你添加过的应用，内容由 Perch 显示</div>
        </div>
        ${inner}
      </div>
    </div>`;
  }

  // =========================================================
  // 规则行组件（添加弹窗第 3 步 & 右栏「处理方式」共用）
  // =========================================================
  function rulesEditorHTML(tplId, rules, scope) {
    const tpl = findTemplate(tplId);
    return `<div class="app-rules-list">${(tpl.events || []).map((ev) => {
      const r = (rules && rules[ev.type]) || { action: ev.default_action || 'toast', min_value: 0 };
      const act = r.action || 'toast';
      const minVal = r.min_value != null ? r.min_value : 0;
      const segs = ACTION_OPTIONS.map(([val, lab]) =>
        `<button type="button" class="${act === val ? 'is-on' : ''}" data-app-rule-act="${esc(scope)}" data-event="${esc(ev.type)}" data-val="${val}">${lab}</button>`
      ).join('');
      const minRow = ev.has_min_value
        ? `<label class="app-min-row ${act !== 'toast' ? 'is-dim' : ''}">
            <span>金额不低于</span>
            <input class="input app-min-inp" type="text" inputmode="decimal" autocomplete="off" spellcheck="false"
              data-app-rule-min="${esc(scope)}" data-event="${esc(ev.type)}"
              value="${esc(minVal)}" ${act !== 'toast' ? 'disabled' : ''}>
            <span>元才弹出，低于只记录</span>
          </label>`
        : '';
      return `<div class="app-rule-row">
        <div class="app-rule-top">
          <span class="app-rule-name">${esc(ev.label)}</span>
          <div class="status-seg app-act-seg" role="group" aria-label="${esc(ev.label)}处理方式">${segs}</div>
        </div>
        ${minRow}
      </div>`;
    }).join('')}</div>`;
  }

  // =========================================================
  // 6.2 添加弹窗（两屏）
  // =========================================================
  function stopModalPoll() {
    clearTimeout(APPS.modal.pollTimer);
    APPS.modal.pollTimer = null;
  }

  async function ensureTemplatesLoaded(sid) {
    try {
      const r = await api('/api/apps', { timeout: 10000 });
      const prevIds = (APPS.templates || []).map((t) => t.id).join(',');
      if (Array.isArray(r.templates) && r.templates.length) APPS.templates = r.templates;
      if (Array.isArray(r.sources)) {
        S.appSources = r.sources;
        renderTopbar();
      }
      const nextIds = (APPS.templates || []).map((t) => t.id).join(',');
      if (
        nextIds !== prevIds
        && APPS.modal
        && APPS.modal.sessionId === sid
        && P.getModalKind() === 'app-source'
        && APPS.modal.screen === 1
      ) {
        if (!APPS.templates.some((t) => t.id === APPS.modal.template)) {
          APPS.modal.template = APPS.templates[0].id;
          APPS.modal.rules = makeDefaultRules(APPS.modal.template);
        }
        renderModal();
      }
    } catch (e) { /* keep fallback templates */ }
  }

  function openAddModal() {
    stopModalPoll();
    const sid = ++APPS.modalSeq;
    APPS.modal = {
      sessionId: sid,
      screen: 1,
      dirty: false,
      revoked: false,
      name: '',
      template: getTemplates()[0].id,
      rules: makeDefaultRules(getTemplates()[0].id),
      submitting: false,
      sourceId: '',
      sourceName: '',
      agentText: '',
      status: 'waiting',
      errText: '',
      pollTimer: null,
      testingLocal: false,
    };
    renderModal();
    ensureTemplatesLoaded(sid);
    setTimeout(() => {
      if (!APPS.modal || APPS.modal.sessionId !== sid) return;
      const inp = $('#app-add-name', el.modal);
      if (inp) inp.focus();
    }, 40);
  }

  function openGuideModal(source, agentText) {
    stopModalPoll();
    const sid = ++APPS.modalSeq;
    APPS.modal = {
      sessionId: sid,
      screen: 2,
      dirty: true,
      revoked: false,
      name: source.name,
      template: source.template,
      rules: cloneRules(source.template, source.rules),
      submitting: false,
      sourceId: source.id,
      sourceName: source.name,
      agentText,
      status: 'waiting',
      errText: '',
      pollTimer: null,
      testingLocal: false,
    };
    renderModal();
    scheduleModalPoll();
  }

  function trialLabel(busy) {
    if (busy) return '正在试发…';
    return window.chrome?.webview ? '先在这台电脑弹一条看看' : '在本机试记一条';
  }

  function trialFeedback() {
    toast(window.chrome?.webview
      ? '试发已提交，请查看桌面卡片。连通状态以外部应用发来的事件为准。'
      : '试发已记录。纯 Web 模式不显示桌面卡片。', 'ok', 4200);
  }

  function connBarContent(M) {
    if (M.status === 'connected') {
      return { cls: 'is-ok', html: `${icon('check')}<span>已连通，可以关掉了</span>` };
    }
    if (M.status === 'error') {
      return { cls: 'is-err', html: `${icon('alert')}<span>试发没有成功：${esc(M.errText || '请核对密钥和格式')}</span>` };
    }
    return { cls: 'is-wait', html: '<span class="spinner"></span><span>等待第一次试发…（外部应用发来一条后即变已连通）</span>' };
  }

  function updateGuideModalUI() {
    if (P.getModalKind() !== 'app-source' || !APPS.modal || APPS.modal.screen !== 2) return;
    const M = APPS.modal;
    const bar = $('#app-modal-conn', el.modal);
    if (bar) {
      const info = connBarContent(M);
      bar.className = `app-conn-bar ${info.cls}`;
      bar.innerHTML = info.html;
    }
    const testBtn = $('#app-modal-local-test', el.modal);
    if (testBtn) {
      testBtn.classList.toggle('is-busy', Boolean(M.testingLocal));
      testBtn.disabled = Boolean(M.testingLocal || M.revoked);
      testBtn.textContent = trialLabel(M.testingLocal);
    }
    const closeBtn = $('#app-modal-close-btn', el.modal);
    if (closeBtn) {
      closeBtn.textContent = M.status === 'connected' ? '完成' : '先关掉';
    }
  }

  function renderModal() {
    const M = APPS.modal;
    if (M.screen === 1) {
      const tpls = getTemplates();
      const cards = tpls.map((t) => {
        const on = t.id === M.template;
        const evList = (t.events || []).map((e) => `<li>${esc(e.label)}</li>`).join('');
        return `<button type="button" class="app-tpl-card ${on ? 'is-on' : ''}" data-app-modal="pick-tpl" data-tpl="${esc(t.id)}">
          <div class="app-tpl-title">${esc(t.name)}</div>
          <ul class="app-tpl-events">${evList}</ul>
        </button>`;
      }).join('');

      showModal('app-source', `
        <div class="modal-head">
          <h2>添加应用</h2>
          <button class="icon-btn" type="button" data-action="close-modal" title="关闭">${icon('close')}</button>
        </div>
        <form class="modal-body app-modal-body" id="app-add-form" autocomplete="off" novalidate>
          <div class="field">
            <label for="app-add-name">这个应用叫什么</label>
            <input class="input" id="app-add-name" maxlength="20" required
              placeholder="比如：收款助手" value="${esc(M.name)}">
          </div>
          <div class="field">
            <span class="field-label">它属于哪一类</span>
            <div class="app-tpl-grid">${cards}</div>
          </div>
          <div class="field">
            <span class="field-label">收到提醒时怎么处理</span>
            ${rulesEditorHTML(M.template, M.rules, 'modal')}
          </div>
          <p class="app-modal-note">只接收约定的事件字段。免打扰时普通提醒不弹出，试发除外。</p>
          <div class="modal-acts">
            <button type="button" class="btn" data-action="close-modal">取消</button>
            <button type="submit" class="btn btn-primary ${M.submitting ? 'is-busy' : ''}" ${M.submitting ? 'disabled' : ''}>添加</button>
          </div>
        </form>
      `);
      el.modal.classList.add('is-wide');
      return;
    }

    // Screen 2: agent guide + live connectivity status
    const conn = connBarContent(M);
    showModal('app-source', `
      <div class="modal-head">
        <h2>把这段话交给那个应用或本地 Agent</h2>
        <button class="icon-btn" type="button" data-action="close-modal" title="关闭">${icon('close')}</button>
      </div>
      <div class="modal-body app-modal-body">
        <textarea class="textarea mono app-agent-box" id="app-agent-text" readonly rows="11">${esc(M.agentText)}</textarea>
        <div class="app-guide-acts">
          <button type="button" class="btn btn-primary" data-app-modal="copy-guide">${icon('copy')}复制接入说明</button>
          <button type="button" class="btn ${M.testingLocal ? 'is-busy' : ''}" id="app-modal-local-test" data-app-modal="local-test" ${M.testingLocal || M.revoked ? 'disabled' : ''}>${trialLabel(M.testingLocal)}</button>
        </div>
        <div class="app-conn-bar ${conn.cls}" id="app-modal-conn">${conn.html}</div>
        <p class="app-modal-note">密钥只显示这一次，关掉后可在管理里重新生成。<br>外部应用成功发来一条新事件后才会显示已连通。请仅把密钥交给可信的本机应用。</p>
        <div class="modal-acts">
          <button type="button" class="btn" id="app-modal-close-btn" data-action="close-modal">${M.status === 'connected' ? '完成' : '先关掉'}</button>
        </div>
      </div>
    `);
    el.modal.classList.add('is-wide');
  }

  function scheduleModalPoll() {
    stopModalPoll();
    if (P.getModalKind() !== 'app-source' || !APPS.modal || APPS.modal.screen !== 2 || !APPS.modal.sourceId) return;
    APPS.modal.pollTimer = setTimeout(pollModalStatus, 2000);
  }

  async function pollModalStatus() {
    if (P.getModalKind() !== 'app-source' || !APPS.modal || APPS.modal.screen !== 2 || !APPS.modal.sourceId) return;
    const sid = APPS.modal.sessionId;
    const sourceId = APPS.modal.sourceId;
    try {
      const r = await api('/api/apps', { timeout: 8000 });
      if (
        P.getModalKind() !== 'app-source'
        || !APPS.modal
        || APPS.modal.sessionId !== sid
        || APPS.modal.sourceId !== sourceId
      ) return;
      if (Array.isArray(r.sources)) {
        S.appSources = r.sources;
        renderTopbar();
        const cur = r.sources.find((x) => x.id === sourceId);
        if (!cur) {
          APPS.modal.status = 'error';
          APPS.modal.errText = '这个应用已被删除';
          APPS.modal.revoked = true;
          APPS.modal.dirty = true;
          updateGuideModalUI();
          stopModalPoll();
          return;
        }
        const st = effectiveState(cur);
        const evAt = Number(cur.last_event_at) || 0;
        // The server resets these fields on rotation. No client-clock comparison.
        const isFreshError = !evAt && cur.last_error;

        if (st === 'revoked') {
          APPS.modal.status = 'error';
          APPS.modal.errText = '这个应用已被撤销';
          APPS.modal.revoked = true;
          APPS.modal.dirty = true;
          updateGuideModalUI();
          stopModalPoll();
          return;
        }
        if (isFreshError) {
          const nextErr = (cur.last_error && cur.last_error.text) || '请检查接入配置';
          if (APPS.modal.status !== 'error' || APPS.modal.errText !== nextErr) {
            APPS.modal.status = 'error';
            APPS.modal.errText = nextErr;
            APPS.modal.dirty = true;
            updateGuideModalUI();
          }
        } else if (evAt > 0) {
          APPS.modal.status = 'connected';
          APPS.modal.errText = '';
          APPS.modal.dirty = true;
          updateGuideModalUI();
          stopModalPoll();
          if (S.activeTab === 'apps') {
            render();
            if (APPS.selectedId === sourceId) loadRecords(sourceId, { silent: true });
          }
          return;
        } else if (APPS.modal.status !== 'waiting') {
          APPS.modal.status = 'waiting';
          APPS.modal.errText = '';
          updateGuideModalUI();
        }
      }
    } catch (e) { /* keep polling quietly */ }
    if (APPS.modal && APPS.modal.sessionId === sid) scheduleModalPoll();
  }

  async function sendLocalTest() {
    const M = APPS.modal;
    if (!M || M.screen !== 2 || !M.sourceId || M.testingLocal || M.revoked) return;
    const sid = M.sessionId;
    const sourceId = M.sourceId;
    M.testingLocal = true;
    updateGuideModalUI();
    try {
      const r = await api(`/api/apps/${enc(sourceId)}/test`, { method: 'POST' });
      if (r && r.source) {
        S.appSources = getSources().map((x) => (x.id === sourceId ? r.source : x));
        renderTopbar();
      }
      if (!APPS.modal || APPS.modal.sessionId !== sid) return;
      APPS.modal.dirty = true;
      trialFeedback();
    } catch (err) {
      if (!APPS.modal || APPS.modal.sessionId !== sid) return;
      toast('试发没成功：' + err.message, 'err');
    }
    if (!APPS.modal || APPS.modal.sessionId !== sid) return;
    APPS.modal.testingLocal = false;
    updateGuideModalUI();
  }

  async function submitAddForm() {
    const M = APPS.modal;
    if (!M || M.screen !== 1 || M.submitting) return;
    const sid = M.sessionId;
    const inp = $('#app-add-name', el.modal);
    const name = (inp ? inp.value : M.name).trim();
    M.name = name;
    if (!name) {
      toast('请填写应用名称', 'err');
      if (inp) inp.focus();
      return;
    }
    if (name.length > 20) {
      toast('应用名称不能超过 20 个字', 'err');
      if (inp) inp.focus();
      return;
    }
    const check = validateRulesInputs(M.template, M.rules, 'modal', el.modal);
    if (!check.ok) {
      toast(check.msg, 'err');
      if (check.el) {
        check.el.focus();
        if (check.el.select) check.el.select();
      }
      return;
    }
    M.submitting = true;
    renderModal();
    try {
      const r = await api('/api/apps', {
        method: 'POST',
        body: { name, template: M.template, rules: check.rules },
      });
      if (r.source) {
        const list = getSources().filter((x) => x.id !== r.source.id);
        list.unshift(r.source);
        S.appSources = list;
        APPS.selectedId = r.source.id;
        APPS.records = [];
        APPS.recordsLoadedForId = null;
        renderTopbar();
        refreshSettingsDrawer();
        if (S.activeTab === 'apps') render();
        if (APPS.modal && APPS.modal.sessionId === sid && P.getModalKind() === 'app-source') {
          openGuideModal(r.source, r.agent_text || '');
        }
      }
    } catch (e) {
      if (APPS.modal && APPS.modal.sessionId === sid) {
        M.submitting = false;
        if (P.getModalKind() === 'app-source') renderModal();
      }
      toast('没能添加：' + e.message, 'err');
    }
  }

  // =========================================================
  // 6.3 应用提醒主分区
  // =========================================================
  async function loadRecords(sourceId, { silent = false } = {}) {
    if (!sourceId) {
      APPS.records = [];
      APPS.recordsLoading = false;
      APPS.recordsErr = '';
      APPS.recordsLoadedForId = null;
      APPS.recordsPendingId = null;
      render();
      return;
    }
    const token = ++APPS.recordsToken;
    APPS.recordsPendingId = sourceId;
    APPS.lastSelectedWatchSig = selectedRecordWatchSig(findSource(sourceId));
    if (!silent) {
      APPS.recordsLoading = true;
      APPS.recordsErr = '';
      render();
    }
    let shouldRender = !silent;
    try {
      const r = await api(`/api/apps/${enc(sourceId)}/records?limit=100`, { timeout: 15000 });
      if (token !== APPS.recordsToken || APPS.selectedId !== sourceId) return;
      APPS.records = Array.isArray(r.records) ? r.records : [];
      APPS.recordsErr = '';
      APPS.recordsLoadedForId = sourceId;
      if (r.source) {
        S.appSources = getSources().map((x) => (x.id === sourceId ? r.source : x));
        APPS.lastSelectedWatchSig = selectedRecordWatchSig(r.source);
        renderTopbar();
      }
      shouldRender = true;
    } catch (e) {
      if (token !== APPS.recordsToken || APPS.selectedId !== sourceId) return;
      if (silent && APPS.recordsLoadedForId === sourceId) {
        shouldRender = false;
      } else {
        APPS.recordsErr = e.message || '没能读出记录';
        shouldRender = true;
      }
    } finally {
      if (token === APPS.recordsToken) {
        APPS.recordsPendingId = null;
        APPS.recordsLoading = false;
      }
    }
    if (shouldRender) render();
  }

  function selectSource(id) {
    const sources = getSources();
    const target = sources.find((s) => s.id === id) || sources[0] || null;
    if (!target) {
      APPS.selectedId = null;
      APPS.records = [];
      APPS.recordsLoadedForId = null;
      APPS.rulesOpen = false;
      APPS.rulesDraft = null;
      if (S.activeTab === 'apps') render();
      return;
    }
    const changed = APPS.selectedId !== target.id;
    APPS.selectedId = target.id;
    if (changed) {
      APPS.rulesOpen = false;
      APPS.rulesDraft = null;
      APPS.records = [];
      APPS.recordsLoadedForId = null;
    }
    const silent = !changed && APPS.recordsLoadedForId === target.id;
    loadRecords(target.id, { silent });
  }

  function onTabEnter() {
    const sources = getSources();
    if (!sources.length) {
      APPS.selectedId = null;
      APPS.records = [];
      APPS.recordsLoadedForId = null;
      APPS.rulesOpen = false;
      APPS.rulesDraft = null;
      switchTab('video');
      return;
    }
    if (!APPS.selectedId || !findSource(APPS.selectedId)) {
      APPS.selectedId = sources[0].id;
      APPS.records = [];
      APPS.recordsLoadedForId = null;
      APPS.rulesOpen = false;
      APPS.rulesDraft = null;
    }
    if (APPS.recordsPendingId === APPS.selectedId) {
      render();
      return;
    }
    if (APPS.recordsLoadedForId !== APPS.selectedId) {
      loadRecords(APPS.selectedId);
    } else {
      render();
      loadRecords(APPS.selectedId, { silent: true });
    }
  }

  function render() {
    if (!APPS.rulesOpen) P.resumeCardFocus();
    if (!el.appsMain || S.activeTab !== 'apps') return;
    const sources = getSources();
    if (!sources.length) {
      switchTab('video');
      return;
    }
    if (!APPS.selectedId || !findSource(APPS.selectedId)) {
      APPS.selectedId = sources[0].id;
      APPS.records = [];
      APPS.recordsLoadedForId = null;
      APPS.rulesOpen = false;
      APPS.rulesDraft = null;
      loadRecords(APPS.selectedId);
      return;
    }

    const ae = document.activeElement;
    const focusOnListItem = Boolean(ae && el.appsMain.contains(ae) && ae.closest('.app-src-item'));
    const prevListScroll = ($('.list-scroll', el.appsMain) || {}).scrollTop || 0;
    const prevDetailScroll = ($('#apps-detail-pane', el.appsMain) || {}).scrollTop || 0;

    const listHtml = sources.map((s) => {
      const st = statusSummary(s);
      const sel = s.id === APPS.selectedId;
      const unread = st.state !== 'revoked' && Number(s.unread) > 0 ? `<span class="badge">${s.unread > 99 ? '99+' : s.unread}</span>` : '';
      return `<li class="app-src-item ${sel ? 'is-sel' : ''} ${st.state === 'revoked' ? 'is-revoked' : ''}" data-app-action="select-source" data-id="${esc(s.id)}" tabindex="0">
        <i class="app-dot ${st.cls}" aria-hidden="true"></i>
        <div class="app-src-main">
          <div class="app-src-name">${esc(s.name)}</div>
          <div class="app-src-meta">${esc(s.template_name || findTemplate(s.template).name)} · <span class="${st.cls}">${esc(st.label)}</span></div>
        </div>
        <div class="app-src-side">${unread}</div>
      </li>`;
    }).join('');

    const cur = findSource(APPS.selectedId);
    APPS.lastSourcesSig = sourcesListSig(sources);

    el.appsMain.innerHTML = `
      <section class="list-pane" aria-label="已添加的应用">
        <div class="list-head">
          <div class="app-list-head-row">
            <span class="app-list-title">应用提醒</span>
            <button type="button" class="btn btn-primary btn-sm" data-app-action="open-add">${icon('plus')}添加应用</button>
          </div>
        </div>
        <div class="list-scroll"><ul class="tlist">${listHtml}</ul></div>
        <footer class="list-foot"><i class="dot"></i><span>共 ${sources.length} 个应用 · 仅本机接收，不发往外部渠道</span></footer>
      </section>
      <section class="detail-pane" id="apps-detail-pane" aria-label="应用提醒详情">${cur ? renderDetailHTML(cur) : ''}</section>
    `;
    const newList = $('.list-scroll', el.appsMain);
    const newDetail = $('#apps-detail-pane', el.appsMain);
    if (newList && prevListScroll) newList.scrollTop = prevListScroll;
    if (newDetail && prevDetailScroll) newDetail.scrollTop = prevDetailScroll;

    if (focusOnListItem && APPS.selectedId) {
      const nextFocus = $$('[data-app-action="select-source"]', el.appsMain)
        .find((node) => node.dataset.id === APPS.selectedId);
      if (nextFocus) {
        nextFocus.focus({ preventScroll: true });
        nextFocus.scrollIntoView({ block: 'nearest' });
      }
    }
  }

  function recordTagsHTML(rec) {
    const tags = [];
    if (rec.need_check) tags.push('<span class="app-pill is-check">需要核对</span>');
    if (rec.is_backlog) tags.push('<span class="app-pill is-backlog app-badge-backlog">补收</span>');
    if (rec.delivery === 'muted') tags.push('<span class="app-pill">免打扰期间收到</span>');
    else if (rec.delivery === 'paused') tags.push('<span class="app-pill">暂停期间收到</span>');
    else if (rec.delivery === 'sender') tags.push('<span class="app-pill">应用已自己提醒</span>');
    else if (rec.delivery === 'record') tags.push('<span class="app-pill">只记录</span>');
    else if (rec.delivery === 'test') tags.push('<span class="app-pill is-test">试发</span>');
    return tags.join('');
  }

  function renderDetailHTML(s) {
    const st = statusSummary(s);
    const revoked = st.state === 'revoked';
    const paused = st.state === 'paused' || s.status === 'paused';
    const testBusy = isBusy('test', s.id);
    const pauseBusy = isBusy('pause', s.id);
    const rotateBusy = isBusy('rotate', s.id);
    const deleteBusy = isBusy('delete', s.id);
    const readAllBusy = isBusy('read-all', s.id);
    const saveRulesBusy = isBusy('save-rules', s.id) || APPS.rulesSaving;

    const testPrimary = st.state === 'waiting' || st.state === 'error';
    const headActs = revoked
      ? `<div class="app-head-acts">
          <button type="button" class="btn btn-sm btn-danger ${deleteBusy ? 'is-busy' : ''}" data-app-action="delete-source" data-id="${esc(s.id)}" ${deleteBusy ? 'disabled' : ''}>${icon('trash')}删除记录</button>
        </div>`
      : `<div class="app-head-acts">
          <button type="button" class="btn ${testPrimary ? 'btn-primary ' : ''}btn-sm ${testBusy ? 'is-busy' : ''}" data-app-action="test-source" data-id="${esc(s.id)}" ${testBusy ? 'disabled' : ''}>试发一条</button>
          <button type="button" class="btn btn-sm ${pauseBusy ? 'is-busy' : ''}" data-app-action="toggle-pause" data-id="${esc(s.id)}" ${pauseBusy ? 'disabled' : ''}>${icon(paused ? 'play' : 'pause')}${paused ? '恢复提醒' : '暂停提醒'}</button>
          <button type="button" class="btn btn-sm ${APPS.rulesOpen ? 'is-on-btn' : ''}" data-app-action="toggle-rules" data-id="${esc(s.id)}">处理方式</button>
          <span class="spacer"></span>
          <button type="button" class="icon-btn" data-app-action="source-menu" data-id="${esc(s.id)}" title="更多">${icon('more')}</button>
        </div>`;

    const rulesPanel = (!revoked && APPS.rulesOpen)
      ? `<div class="app-rules-panel">
          <div class="app-rules-panel-title">收到事件时怎么处理</div>
          ${rulesEditorHTML(s.template, APPS.rulesDraft || cloneRules(s.template, s.rules), 'detail')}
          <div class="app-rules-panel-acts">
            <button type="button" class="btn btn-primary btn-sm ${saveRulesBusy ? 'is-busy' : ''}" data-app-action="save-rules" data-id="${esc(s.id)}" ${saveRulesBusy ? 'disabled' : ''}>保存设置</button>
            <button type="button" class="btn btn-sm btn-ghost" data-app-action="toggle-rules" data-id="${esc(s.id)}">取消</button>
          </div>
        </div>`
      : '';

    const revokedNotice = revoked
      ? `<div class="app-banner is-muted">${icon('lock')}<span>已撤销，之后发来的内容都会被拒收。历史记录仍保留在下方，需要时可点「删除记录」彻底清除。</span></div>`
      : '';

    const rejectNotice = !revoked && s.last_error && st.state !== 'error'
      ? '<div class="app-banner is-warn">' + icon('alert') +
        '<span>最近有事件被拒收，' + esc(s.last_error.text || '请检查发送格式') +
        (s.last_error.at ? '（' + esc(relTime(s.last_error.at)) + '）' : '') + '</span></div>'
      : '';

    const failNotice = (!revoked && st.state === 'error')
      ? `<div class="app-banner is-err">
          ${icon('alert')}
          <div class="app-banner-main">
            <b>最近一次试发没有成功</b>
            <span>原因：${esc((s.last_error && s.last_error.text) || '请求未通过校验')}${s.last_error && s.last_error.at ? `（${esc(relTime(s.last_error.at))}）` : ''}</span>
          </div>
          <div class="app-banner-acts">
            <button type="button" class="btn btn-sm ${rotateBusy ? 'is-busy' : ''}" data-app-action="rotate-key" data-id="${esc(s.id)}" ${rotateBusy ? 'disabled' : ''}>重新生成密钥</button>
            <button type="button" class="btn btn-sm" data-app-action="copy-guide" data-id="${esc(s.id)}">复制说明（不含密钥）</button>
          </div>
        </div>`
      : '';

    const bn = getBacklogNotice(s);
    const backlogDismissed = bn && APPS.dismissedBacklog.get(s.id) === (bn.at || -1);
    const backlogNotice = (!revoked && bn && !backlogDismissed)
      ? `<div class="app-banner is-warn">
          ${icon('bell')}
          <div class="app-banner-main">
            <span>Perch 没开的时候，这个应用攒了 <b>${bn.count}</b> 条，已经全部补收</span>
          </div>
          <button type="button" class="btn btn-sm btn-ghost" data-app-action="dismiss-backlog" data-id="${esc(s.id)}" data-ts="${bn.at}">知道了</button>
        </div>`
      : '';

    let timelineBody = '';
    if (APPS.recordsLoading && !APPS.records.length) {
      timelineBody = '<div class="app-state-line"><span class="spinner"></span>正在读取记录…</div>';
    } else if (APPS.recordsErr) {
      timelineBody = `<div class="app-state-line is-err">${esc(APPS.recordsErr)} <button type="button" class="btn btn-sm" data-app-action="reload-records" data-id="${esc(s.id)}">重试</button></div>`;
    } else if (!APPS.records.length) {
      timelineBody = `<div class="app-state-line">${revoked ? '这个应用没有留下历史记录。' : '还没有收到这个应用的记录。可以先点上方「试发一条」。外部应用发来新事件后会显示「已连接」。'}</div>`;
    } else {
      timelineBody = `<ul class="app-timeline">${APPS.records.map((rec) => {
        const unread = !revoked && !rec.is_read && rec.delivery !== 'test';
        return `<li class="app-rec ${unread ? 'is-unread' : ''} ${rec.need_check ? 'is-check' : ''}">
          <div class="app-rec-main">
            <div class="app-rec-line">
              <span class="app-rec-label">${esc(rec.label)}</span>
              ${rec.value_text ? `<span class="app-rec-val num">${esc(rec.value_text)}</span>` : ''}
            </div>
            <div class="app-rec-tags">${recordTagsHTML(rec)}</div>
          </div>
          <time class="app-rec-time" title="${esc(fullDate(rec.event_ts))}">${esc(relTime(rec.event_ts))}</time>
        </li>`;
      }).join('')}</ul>`;
    }

    const showUnread = !revoked && Number(s.unread) > 0;
    return `<div class="app-detail-wrap ${revoked ? 'is-revoked' : ''}">
      <div class="paper app-head-card">
        <div class="app-head-top">
          <div class="app-head-title-row">
            <h2 class="app-head-title">${esc(s.name)}</h2>
            <span class="tag tag-line">${esc(s.template_name || findTemplate(s.template).name)}</span>
          </div>
          <div class="app-head-status ${st.cls}">
            <i class="app-dot ${st.cls}" aria-hidden="true"></i>
            <span>${esc(st.detail)}</span>
          </div>
        </div>
        ${headActs}
        ${rulesPanel}
      </div>

      ${revokedNotice}
      ${failNotice}
      ${rejectNotice}
      ${backlogNotice}

      <div class="app-tl-head">
        <h3>记录时间线 ${showUnread ? `<small>${s.unread} 条未读</small>` : ''}</h3>
        ${showUnread ? `<button type="button" class="btn btn-sm btn-ghost ${readAllBusy ? 'is-busy' : ''}" data-app-action="read-all" data-id="${esc(s.id)}" ${readAllBusy ? 'disabled' : ''}>${icon('check')}全部标为已读</button>` : ''}
      </div>
      <div class="paper app-tl-card">${timelineBody}</div>
    </div>`;
  }

  // =========================================================
  // 管理操作
  // =========================================================
  async function runLocalTest(id) {
    if (!id || isBusy('test', id)) return;
    APPS.busy.add(busyKey('test', id));
    APPS.testing = true;
    render();
    try {
      const r = await api(`/api/apps/${enc(id)}/test`, { method: 'POST' });
      if (r && r.source) {
        S.appSources = getSources().map((x) => (x.id === id ? r.source : x));
        renderTopbar();
      }
      trialFeedback();
      if (APPS.selectedId === id) {
        await loadRecords(id, { silent: true });
      }
    } catch (e) {
      toast('试发没成功：' + e.message, 'err');
    } finally {
      APPS.busy.delete(busyKey('test', id));
      APPS.testing = false;
      render();
    }
  }

  async function togglePause(id) {
    const cur = findSource(id);
    if (!cur || isRevoked(cur) || isBusy('pause', id)) return;
    const next = cur.status === 'paused' ? 'active' : 'paused';
    APPS.busy.add(busyKey('pause', id));
    render();
    try {
      const r = await api(`/api/apps/${enc(id)}`, { method: 'PATCH', body: { status: next } });
      if (r.source) {
        S.appSources = getSources().map((x) => (x.id === id ? r.source : x));
      }
      renderTopbar();
      refreshSettingsDrawer();
      toast(next === 'paused' ? '已暂停桌面提醒（新事件仍会记录）' : '已恢复桌面提醒', 'ok');
    } catch (e) {
      toast('操作失败：' + e.message, 'err');
    } finally {
      APPS.busy.delete(busyKey('pause', id));
      render();
    }
  }

  async function saveRules(id) {
    const cur = findSource(id);
    if (!cur || isRevoked(cur) || isBusy('save-rules', id) || APPS.rulesSaving || !APPS.rulesDraft) return;
    const check = validateRulesInputs(cur.template, APPS.rulesDraft, 'detail', el.appsMain);
    if (!check.ok) {
      toast(check.msg, 'err');
      if (check.el) {
        check.el.focus();
        if (check.el.select) check.el.select();
      }
      return;
    }
    APPS.rulesSaving = true;
    APPS.busy.add(busyKey('save-rules', id));
    render();
    try {
      const r = await api(`/api/apps/${enc(id)}`, { method: 'PATCH', body: { rules: check.rules } });
      if (r.source) {
        S.appSources = getSources().map((x) => (x.id === id ? r.source : x));
      }
      if (APPS.selectedId === id) {
        APPS.rulesOpen = false;
        APPS.rulesDraft = null;
      }
      toast('处理方式已保存', 'ok');
    } catch (e) {
      toast('保存失败：' + e.message, 'err');
    } finally {
      APPS.busy.delete(busyKey('save-rules', id));
      APPS.rulesSaving = false;
      render();
    }
  }

  async function rotateKey(id) {
    const cur = findSource(id);
    if (!cur || isRevoked(cur) || isBusy('rotate', id)) return;
    APPS.busy.add(busyKey('rotate', id));
    try {
      const ok = await confirmDialog({
        title: '重新生成密钥？',
        body: `生成新密钥后，「${cur.name}」之前的旧密钥会立刻失效，需要把新的接入说明重新交给对应应用或 Agent。`,
        okText: '重新生成',
      });
      if (!ok) return;
      render();
      const r = await api(`/api/apps/${enc(id)}/rotate-key`, { method: 'POST' });
      if (r.source) {
        S.appSources = getSources().map((x) => (x.id === id ? r.source : x));
        renderTopbar();
        refreshSettingsDrawer();
        render();
        openGuideModal(r.source, r.agent_text || '');
        toast('已生成新密钥，请复制新的接入说明', 'ok');
      }
    } catch (e) {
      toast('重新生成失败：' + e.message, 'err');
    } finally {
      APPS.busy.delete(busyKey('rotate', id));
      render();
    }
  }

  async function revokeSource(id) {
    const cur = findSource(id);
    if (!cur || isRevoked(cur) || isBusy('revoke', id)) return;
    APPS.busy.add(busyKey('revoke', id));
    try {
      const ok = await confirmDialog({
        title: '撤销这个应用？',
        body: `撤销「${cur.name}」后，它会立刻失效，之后发来的任何内容都会被拒收。历史记录会保留为只读，你也可以之后再彻底删除。`,
        okText: '撤销',
        danger: true,
      });
      if (!ok) return;
      render();
      const r = await api(`/api/apps/${enc(id)}/revoke`, { method: 'POST' });
      if (r.source) {
        S.appSources = getSources().map((x) => (x.id === id ? r.source : x));
      }
      if (APPS.selectedId === id) {
        APPS.rulesOpen = false;
        APPS.rulesDraft = null;
      }
      renderTopbar();
      refreshSettingsDrawer();
      toast('已撤销，这个应用之后发来的内容都会被拒收', 'ok');
    } catch (e) {
      toast('撤销失败：' + e.message, 'err');
    } finally {
      APPS.busy.delete(busyKey('revoke', id));
      render();
    }
  }

  async function deleteSource(id) {
    const cur = findSource(id);
    if (!cur || isBusy('delete', id)) return;
    if (!isRevoked(cur)) {
      toast('请先撤销这个应用，再删除记录', 'info');
      return;
    }
    APPS.busy.add(busyKey('delete', id));
    try {
      const ok = await confirmDialog({
        title: '删除这个应用和记录？',
        body: `「${cur.name}」和它的全部历史记录会被彻底删除，无法恢复。`,
        okText: '彻底删除',
        danger: true,
      });
      if (!ok) return;
      render();
      await api(`/api/apps/${enc(id)}`, { method: 'DELETE' });
      APPS.dismissedBacklog.delete(id);
      S.appSources = getSources().filter((x) => x.id !== id);
      if (APPS.selectedId === id || !findSource(APPS.selectedId)) {
        APPS.selectedId = S.appSources.length ? S.appSources[0].id : null;
        APPS.records = [];
        APPS.recordsLoadedForId = null;
        APPS.rulesOpen = false;
        APPS.rulesDraft = null;
      }
      renderTopbar();
      refreshSettingsDrawer();
      if (!S.appSources.length) {
        APPS.selectedId = null;
        APPS.records = [];
        APPS.recordsLoadedForId = null;
        APPS.rulesOpen = false;
        APPS.rulesDraft = null;
        switchTab('video');
      } else if (S.activeTab === 'apps') {
        if (APPS.recordsLoadedForId !== APPS.selectedId) {
          loadRecords(APPS.selectedId);
        } else {
          render();
        }
      }
      toast('已删除这个应用和全部记录', 'ok');
    } catch (e) {
      toast('删除失败：' + e.message, 'err');
    } finally {
      APPS.busy.delete(busyKey('delete', id));
      if (S.activeTab === 'apps' && getSources().length) render();
    }
  }

  async function dismissBacklog(id, ts) {
    const cur = findSource(id);
    if (!cur || isBusy('dismiss-backlog', id)) return;
    APPS.busy.add(busyKey('dismiss-backlog', id));
    const key = ts || -1;
    APPS.dismissedBacklog.set(id, key);
    render();
    try {
      const r = await api(`/api/apps/${enc(id)}`, { method: 'PATCH', body: { backlog_ack: true } });
      if (r && r.source) {
        S.appSources = getSources().map((x) => (x.id === id ? r.source : x));
        APPS.dismissedBacklog.delete(id);
      }
    } catch (e) {
      APPS.dismissedBacklog.delete(id);
      toast('没能收起提示条：' + e.message, 'err');
    } finally {
      APPS.busy.delete(busyKey('dismiss-backlog', id));
      render();
    }
  }

  async function markAllRead(id) {
    const cur = findSource(id);
    if (!cur || isRevoked(cur) || isBusy('read-all', id)) return;
    APPS.busy.add(busyKey('read-all', id));
    render();
    try {
      const r = await api(`/api/apps/${enc(id)}/read-all`, { method: 'POST' });
      if (r.source) {
        S.appSources = getSources().map((x) => (x.id === id ? r.source : x));
      }
      if (APPS.selectedId === id) {
        APPS.records.forEach((rec) => { rec.is_read = true; });
      }
      renderTopbar();
      refreshSettingsDrawer();
      toast('已全部标为已读', 'ok');
    } catch (e) {
      toast('操作失败：' + e.message, 'err');
    } finally {
      APPS.busy.delete(busyKey('read-all', id));
      render();
    }
  }

  function openSourceMenu(anchor, id) {
    const cur = findSource(id);
    if (!cur) return;
    openMenu(anchor, [
      { icon: 'copy', label: '重新生成密钥', run: () => rotateKey(id) },
      { icon: 'lock', label: '撤销这个应用', danger: true, run: () => revokeSource(id) },
      { sep: true },
      { icon: 'trash', label: isRevoked(cur) ? '删除记录' : '删除记录（需先撤销）', danger: true, run: () => deleteSource(id) },
    ]);
  }

  // =========================================================
  // 全局事件代理（抽屉、分区、弹窗）
  // =========================================================
  document.addEventListener('click', async (e) => {
    // 规则三段按钮
    const ruleBtn = e.target.closest('[data-app-rule-act]');
    if (ruleBtn) {
      const scope = ruleBtn.dataset.appRuleAct;
      const evType = ruleBtn.dataset.event;
      const val = ruleBtn.dataset.val;
      if (scope === 'modal' && APPS.modal.rules && APPS.modal.rules[evType]) {
        const nameInp = $('#app-add-name', el.modal);
        if (nameInp) APPS.modal.name = nameInp.value;
        APPS.modal.rules[evType].action = val;
        renderModal();
      } else if (scope === 'detail' && APPS.rulesDraft && APPS.rulesDraft[evType]) {
        APPS.rulesDraft[evType].action = val;
        render();
      }
      return;
    }

    // 弹窗内部动作
    const ma = e.target.closest('[data-app-modal]');
    if (ma) {
      const act = ma.dataset.appModal;
      if (act === 'pick-tpl') {
        const nameInp = $('#app-add-name', el.modal);
        if (nameInp) APPS.modal.name = nameInp.value;
        const nextTpl = ma.dataset.tpl;
        if (nextTpl && nextTpl !== APPS.modal.template) {
          APPS.modal.template = nextTpl;
          APPS.modal.rules = makeDefaultRules(nextTpl);
          renderModal();
        }
        return;
      }
      if (act === 'copy-guide') {
        copyText(APPS.modal.agentText, '接入说明已复制');
        return;
      }
      if (act === 'local-test') {
        sendLocalTest();
        return;
      }
    }

    // 抽屉与主分区动作
    const a = e.target.closest('[data-app-action]');
    if (!a) return;
    const act = a.dataset.appAction;
    const id = a.dataset.id || '';

    if (act === 'open-add') {
      openAddModal();
      return;
    }
    if (act === 'manage-source') {
      closeDrawer();
      selectSource(id);
      switchTab('apps');
      return;
    }
    if (act === 'select-source') {
      selectSource(id);
      return;
    }
    if (act === 'reload-records') {
      loadRecords(id);
      return;
    }
    if (act === 'test-source') {
      runLocalTest(id);
      return;
    }
    if (act === 'toggle-pause') {
      togglePause(id);
      return;
    }
    if (act === 'toggle-rules') {
      const cur = findSource(id);
      if (!cur || isRevoked(cur)) return;
      APPS.rulesOpen = !APPS.rulesOpen;
      APPS.rulesDraft = APPS.rulesOpen ? cloneRules(cur.template, cur.rules) : null;
      render();
      return;
    }
    if (act === 'save-rules') {
      saveRules(id);
      return;
    }
    if (act === 'source-menu') {
      e.stopPropagation();
      openSourceMenu(a, id);
      return;
    }
    if (act === 'rotate-key') {
      rotateKey(id);
      return;
    }
    if (act === 'copy-guide') {
      const cur = findSource(id);
      if (!cur) return;
      copyText(buildFallbackGuide(cur), '已复制不含密钥的接入说明。如已遗失密钥，请重新生成。');
      return;
    }
    if (act === 'dismiss-backlog') {
      dismissBacklog(id, Number(a.dataset.ts) || 0);
      return;
    }
    if (act === 'delete-source') {
      deleteSource(id);
      return;
    }
    if (act === 'read-all') {
      markAllRead(id);
    }
  });

  document.addEventListener('input', (e) => {
    const t = e.target;
    if (!t) return;
    if (t.id === 'app-add-name') {
      APPS.modal.name = t.value;
      return;
    }
    if (t.dataset && t.dataset.appRuleMin) {
      const scope = t.dataset.appRuleMin;
      const evType = t.dataset.event;
      const raw = t.value;
      if (scope === 'modal' && APPS.modal.rules && APPS.modal.rules[evType]) {
        APPS.modal.rules[evType].min_value = raw;
      } else if (scope === 'detail' && APPS.rulesDraft && APPS.rulesDraft[evType]) {
        APPS.rulesDraft[evType].min_value = raw;
      }
    }
  });

  if (el.appsMain) {
    el.appsMain.addEventListener('keydown', (e) => {
      const li = e.target.closest('.app-src-item');
      if (!li) return;
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        selectSource(li.dataset.id);
      } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        const sib = e.key === 'ArrowDown' ? li.nextElementSibling : li.previousElementSibling;
        if (sib && sib.classList.contains('app-src-item')) {
          sib.focus();
          selectSource(sib.dataset.id);
        }
      }
    });
  }

  document.addEventListener('submit', (e) => {
    if (e.target && e.target.id === 'app-add-form') {
      e.preventDefault();
      submitAddForm();
    }
  });

  window.PerchApps = {
    render,
    onTabEnter,
    isEditing: () => APPS.rulesOpen || APPS.rulesSaving,
    selectSource,
    settingsCardHTML,
    openAddModal,
    onModalClose(kind) {
      if (kind === 'app-source') {
        const wasDirty = Boolean(APPS.modal && APPS.modal.dirty);
        stopModalPoll();
        APPS.modalSeq += 1;
        if (APPS.modal) {
          APPS.modal.sessionId = APPS.modalSeq;
          APPS.modal.dirty = false;
          APPS.modal.agentText = '';
        }
        el.modal.classList.remove('is-wide');
        if (wasDirty) {
          loadBoot({ silent: true }).then(() => {
            refreshSettingsDrawer();
          });
        }
      }
    },
    onBootUpdate() {
      const sources = getSources();
      if (S.activeTab !== 'apps') {
        if (!sources.length) {
          APPS.selectedId = null;
          APPS.records = [];
          APPS.recordsLoadedForId = null;
          APPS.rulesOpen = false;
          APPS.rulesDraft = null;
        } else if (APPS.selectedId && !findSource(APPS.selectedId)) {
          APPS.selectedId = null;
          APPS.records = [];
          APPS.recordsLoadedForId = null;
          APPS.rulesOpen = false;
          APPS.rulesDraft = null;
        }
        return;
      }

      if (!sources.length) {
        APPS.selectedId = null;
        APPS.records = [];
        APPS.recordsLoadedForId = null;
        APPS.rulesOpen = false;
        APPS.rulesDraft = null;
        APPS.lastSourcesSig = '';
        APPS.lastSelectedWatchSig = '';
        switchTab('video');
        return;
      }

      let selectedChanged = false;
      if (!APPS.selectedId || !findSource(APPS.selectedId)) {
        APPS.selectedId = sources[0].id;
        APPS.records = [];
        APPS.recordsLoadedForId = null;
        if (APPS.rulesOpen) {
          APPS.rulesOpen = false;
          APPS.rulesDraft = null;
        }
        selectedChanged = true;
      }

      const cur = findSource(APPS.selectedId);
      if (APPS.rulesOpen && cur && isRevoked(cur)) {
        APPS.rulesOpen = false;
        APPS.rulesDraft = null;
      }

      const nextListSig = sourcesListSig(sources);
      const nextWatchSig = selectedRecordWatchSig(cur);
      const hasRendered = Boolean(el.appsMain && el.appsMain.firstElementChild);

      if (selectedChanged) {
        APPS.lastSourcesSig = nextListSig;
        APPS.lastSelectedWatchSig = nextWatchSig;
        loadRecords(APPS.selectedId);
        return;
      }

      if (APPS.rulesOpen) {
        return;
      }

      const listChanged = !hasRendered || nextListSig !== APPS.lastSourcesSig;
      const watchChanged = nextWatchSig !== APPS.lastSelectedWatchSig;

      if (!listChanged && !watchChanged) {
        return;
      }

      APPS.lastSourcesSig = nextListSig;
      APPS.lastSelectedWatchSig = nextWatchSig;

      if (listChanged) {
        render();
      }
      if (APPS.recordsLoadedForId !== APPS.selectedId) {
        if (APPS.recordsPendingId !== APPS.selectedId) {
          loadRecords(APPS.selectedId);
        }
      } else if (watchChanged) {
        if (APPS.recordsPendingId !== APPS.selectedId) {
          loadRecords(APPS.selectedId, { silent: true });
        }
      }
    },
  };
})();
