/* =========================================================
   Perch · 蹲私信独立分区 & 微信官方 iLink 扫码绑定（纯原生 JS）
   ========================================================= */
(function () {
  'use strict';

  const P = window.__perch;
  if (!P) return;
  const { S, el, $, $$, enc, esc, icon, imgUrl, fmtNum, relTime, fullDate, api, toast, openUrl, openLogin, showModal, closeModal, confirmDialog, loadBoot, renderTopbar, renderDrawer } = P;

  const REL_OPTIONS = [
    ['all', '全部私信（含未关注人与拦截箱）'],
    ['mutual', '仅互关好友'],
    ['follower', '仅我的粉丝（关注了我的人）'],
    ['following', '仅我关注的人'],
    ['stranger', '仅未关注人（陌生人私信）'],
    ['specific', '仅指定的一批用户'],
  ];

  const REL_SHORT = {
    all: '全部私信',
    mutual: '互关好友',
    follower: '我的粉丝',
    following: '我关注的',
    stranger: '未关注人',
    specific: '指定对象',
  };

  const PM = {
    filter: 'all', // all | unread | person | rule
    selectedId: null,
    detail: null,
    detailLoading: false,
    detailErr: '',
    baseOpen: false,
    scanning: false,
    editing: null, // null | draft rule object
    contacts: null,
    contactsLoading: false,
    contactsErr: '',
    userSearchBusy: false,
    userSearchResults: null,
  };

  // =========================================================
  // 蹲私信主渲染
  // =========================================================
  function isLoggedIn() {
    return Boolean(S.auth && S.auth.logged_in);
  }

  function filteredRules() {
    return (S.pmRules || []).filter((r) => {
      if (PM.filter === 'unread') return Number(r.unread_count) > 0;
      if (PM.filter === 'person') return r.mode === 'person';
      if (PM.filter === 'rule') return r.mode !== 'person';
      return true;
    });
  }

  function summarizeRule(r) {
    const parts = [];
    if (r.mode === 'person' || r.relation_scope === 'specific') {
      const uids = r.target_uids || [];
      parts.push(uids.length > 1 ? `指定 ${uids.length} 人` : '指定对象');
    } else {
      parts.push(REL_SHORT[r.relation_scope] || '全部私信');
    }
    if (Number(r.min_followers) > 0 || Number(r.max_followers) > 0) {
      const lo = Number(r.min_followers) > 0 ? fmtNum(r.min_followers) : '0';
      const hi = Number(r.max_followers) > 0 ? fmtNum(r.max_followers) : '不限';
      parts.push(`粉丝 ${lo}–${hi}`);
    }
    if (Number(r.min_level) > 0 || Number(r.max_level || 6) < 6) {
      parts.push(`Lv${r.min_level || 0}–Lv${r.max_level || 6}`);
    }
    if (r.official_only) parts.push('仅认证账号');
    if (r.only_after_my_msg) parts.push('仅回复我的');
    if (r.require_links) parts.push('含链接/提取码');
    if (r.keywords) parts.push(`词：${String(r.keywords).slice(0, 18)}`);
    if (r.time_window_start && r.time_window_end) parts.push(`${r.time_window_start}–${r.time_window_end}`);
    return parts.join(' · ');
  }

  function ruleConditionsChips(r) {
    const chips = [];
    if (r.mode === 'person' || r.relation_scope === 'specific') {
      const uids = r.target_uids || [];
      const meta = r.target_meta || {};
      const names = uids.map((u) => (meta[String(u)] && meta[String(u)].name) || `UID ${u}`);
      chips.push(`<span class="pm-chip is-accent">指定对象：${esc(names.slice(0, 3).join('、'))}${names.length > 3 ? ` 等 ${names.length} 人` : ''}</span>`);
    } else {
      chips.push(`<span class="pm-chip is-accent">范围：${esc(REL_SHORT[r.relation_scope] || '全部私信')}</span>`);
    }
    if (Number(r.min_followers) > 0 || Number(r.max_followers) > 0) {
      const lo = Number(r.min_followers) > 0 ? fmtNum(r.min_followers) : '0';
      const hi = Number(r.max_followers) > 0 ? fmtNum(r.max_followers) : '不限';
      chips.push(`<span class="pm-chip">粉丝区间：${esc(lo)} ～ ${esc(hi)}</span>`);
    }
    if (Number(r.min_level) > 0 || Number(r.max_level || 6) < 6) {
      chips.push(`<span class="pm-chip">账号等级：Lv${r.min_level || 0} ～ Lv${r.max_level || 6}</span>`);
    }
    if (r.official_only) chips.push('<span class="pm-chip">仅官方认证账号</span>');
    if (r.only_after_my_msg) chips.push('<span class="pm-chip">只看我发消息后对方的新回复</span>');
    if (r.require_links) chips.push('<span class="pm-chip">含网盘/链接或提取码</span>');
    if (r.keywords) chips.push(`<span class="pm-chip">关键词：${esc(r.keywords)}</span>`);
    if (r.exclude_keywords) chips.push(`<span class="pm-chip">排除词：${esc(r.exclude_keywords)}</span>`);
    if (r.time_window_start && r.time_window_end) {
      chips.push(`<span class="pm-chip">时段：${esc(r.time_window_start)} – ${esc(r.time_window_end)}</span>`);
    }
    if (r.muted) chips.push('<span class="pm-chip">静音中（仅记录不弹窗）</span>');
    if (!r.enabled) chips.push('<span class="pm-chip">已暂停</span>');
    return chips.join('');
  }

  function render() {
    if (!PM.editing) P.resumeCardFocus();
    if (!el.pmMain || S.activeTab !== 'pm') return;
    if (!isLoggedIn()) {
      el.pmMain.innerHTML = `<div class="pm-gate-wrap"><div class="pm-gate">
        <div class="pm-gate-ico">${icon('chat')}</div>
        <h2>登录后即可开启「蹲私信」</h2>
        <p>B 站私信属于个人消息，无法免登录读取。扫码登录后，你可以在 Perch 里指定等某人回信，或为海量私信定制精准筛选规则。</p>
        <ul class="pm-gate-pts">
          <li>${icon('check')}<span><b>全程只读，绝不改动账号：</b>不点已读、不发消息、不会消掉你 B 站原本的红点</span></li>
          <li>${icon('check')}<span><b>普通用户问事等回复：</b>选定 UP 主或好友，有新回复时在电脑上提醒</span></li>
          <li>${icon('check')}<span><b>筛选重要私信：</b>按互关/粉丝/未关注、粉丝数与等级区间、认证身份与商单/约稿词自动捞出</span></li>
        </ul>
        <button class="btn btn-primary" data-action="open-login">${icon('qr')}扫码登录 B 站</button>
      </div></div>`;
      return;
    }

    const rules = filteredRules();
    const counts = {
      all: (S.pmRules || []).length,
      unread: (S.pmRules || []).filter((r) => Number(r.unread_count) > 0).length,
      person: (S.pmRules || []).filter((r) => r.mode === 'person').length,
      rule: (S.pmRules || []).filter((r) => r.mode !== 'person').length,
    };

    const listItems = rules.length ? rules.map((r) => {
      const sel = !PM.editing && r.id === PM.selectedId;
      const isPerson = r.mode === 'person';
      const firstUid = (r.target_uids || [])[0];
      const meta = (r.target_meta || {})[String(firstUid)] || {};
      const ico = isPerson && meta.face
        ? `<img src="${imgUrl(meta.face)}" alt="" data-fallback="user">`
        : icon(isPerson ? 'user' : 'filter');
      const unread = Number(r.unread_count) > 0 ? `<span class="badge">${r.unread_count > 99 ? '99+' : r.unread_count}</span>` : '';
      const muteTag = r.muted ? `<span class="pm-mute-tag" title="静音规则：仅记录不弹窗">${icon('mute')}静音</span>` : '';
      const offTag = !r.enabled ? '<span class="tag tag-paused">已暂停</span>' : '';
      const tm = r.last_match_at ? `<span class="t-time">${esc(relTime(r.last_match_at))}</span>` : '';
      return `<li class="pm-rule-item ${sel ? 'is-sel' : ''} ${!r.enabled ? 'is-off' : ''}" data-pm-action="select-rule" data-id="${esc(r.id)}" tabindex="0">
        <div class="pm-rule-ico ${isPerson ? 'is-person' : ''}">${ico}</div>
        <div style="min-width:0">
          <div class="pm-rule-title">${esc(r.name)}</div>
          <div class="pm-rule-sub">${offTag}${esc(summarizeRule(r))}</div>
        </div>
        <div class="pm-rule-side">${unread}${muteTag}${tm}</div>
      </li>`;
    }).join('') : `<li class="list-empty"><p>${(S.pmRules || []).length ? '当前筛选下没有规则' : '还没有私信蹲守规则'}</p><p class="muted" style="font-size:.84rem">点上方「等某人回复」或「新建筛选规则」开始</p></li>`;

    const pmInterval = Number((S.settings || {}).pm_poll_interval_min) || 2;
    el.pmMain.innerHTML = `
      <section class="list-pane" aria-label="私信蹲守列表">
        <div class="list-head">
          <div class="pm-quick-bar">
            <button class="btn btn-primary" type="button" data-pm-action="new-person">${icon('plus')}等某人回复</button>
            <button class="btn" type="button" data-pm-action="new-rule">${icon('filter')}新建筛选规则</button>
          </div>
          <div class="list-tools" style="margin-top:2px">
            <div class="seg" style="flex:1 1 auto">
              ${[['all', '全部'], ['unread', '有新消息'], ['person', '等回复'], ['rule', '筛私信']].map(([k, lab]) =>
                `<button type="button" class="${PM.filter === k ? 'is-on' : ''}" data-pm-action="set-filter" data-filter="${k}">${lab}<em class="${k === 'unread' && counts.unread > 0 ? 'has' : ''}">${counts[k] || ''}</em></button>`
              ).join('')}
            </div>
            <button class="icon-btn ${PM.scanning ? 'is-busy' : ''}" type="button" data-pm-action="scan-all" title="立即检查一次私信">${icon('refresh')}</button>
          </div>
        </div>
        <div class="list-scroll"><ul class="tlist">${listItems}</ul></div>
        <footer class="list-foot"><i class="dot ${PM.scanning ? 'is-busy' : ''}"></i><span>每 ${pmInterval} 分钟只读检查 · 不改变 B 站已读状态</span></footer>
      </section>
      <section class="detail-pane" id="pm-detail-pane" aria-label="私信详情">${renderRightPaneHTML()}</section>`;
  }

  function renderRightPaneHTML() {
    if (PM.editing) return renderEditorHTML(PM.editing);
    if (PM.detailLoading) return `<div class="pm-detail-wrap"><div class="sk" style="height:120px;border-radius:14px"></div></div>`;
    if (PM.detailErr) return `<div class="pm-detail-wrap"><div class="paper" style="padding:20px"><p>${esc(PM.detailErr)}</p></div></div>`;
    if (PM.detail) return renderRuleDetailHTML(PM.detail);

    // Welcome / empty guidance with 2 clear scenarios + 5 1-click presets
    const presets = (S.pmPresets || []).map((p) =>
      `<button type="button" class="pm-preset-btn" data-pm-action="quick-preset" data-preset="${esc(p.id)}" title="${esc(p.desc)}">+ ${esc(p.name)}</button>`
    ).join('');
    return `<div class="pm-detail-wrap">
      <div class="pm-head-card">
        <h2 style="margin:0 0 6px;font-size:1.25rem">按你的需要蹲私信</h2>
        <p class="muted" style="margin:0;font-size:.92rem">比 B 站自带的「已关注 / 未关注」更细：无论你是等一位 UP 主回信，还是每天要从成百上千条私信里捞合作、约稿和高粉消息，都能一键搞定。</p>
        <div class="pm-empty-cards">
          <div class="pm-scen-card">
            <h3>1. 给某人发了私信，想第一时间等回复</h3>
            <p>可以从最近私信联系人里点一下直接选中，或粘贴对方主页链接/昵称。收到新回复时，默认只在本机提醒。</p>
            <div><button class="btn btn-primary" data-pm-action="new-person">${icon('user')}选择要等的人</button></div>
          </div>
          <div class="pm-scen-card">
            <h3>2. 私信太多，想按条件捞出重要消息</h3>
            <p>支持组合筛选：互关/粉丝/未关注人、粉丝数区间、账号等级、官方认证、商单/约稿词、链接线索与时间段。</p>
            <div><button class="btn" data-pm-action="new-rule">${icon('filter')}自定义筛选规则</button></div>
          </div>
        </div>
        ${presets ? `<div style="margin-top:18px;padding-top:14px;border-top:1px solid var(--line)">
          <div class="muted" style="font-size:.86rem;font-weight:600;margin-bottom:8px">常用现成模板（点一下直接添加，之后随时可微调）：</div>
          <div class="pm-preset-grid">${presets}</div>
        </div>` : ''}
      </div>
    </div>`;
  }

  function renderRuleDetailHTML(r) {
    const msgs = r.messages || [];
    const fresh = msgs.filter((m) => !m.is_baseline);
    const base = msgs.filter((m) => m.is_baseline);
    const unreadCnt = fresh.filter((m) => !m.is_read).length;

    const renderMsg = (m) => {
      const av = m.sender_face
        ? `<img class="avatar" src="${imgUrl(m.sender_face)}" alt="" data-fallback="user">`
        : `<span class="row-ico" style="width:34px;height:34px;border-radius:50%">${icon('user')}</span>`;
      const metas = [];
      if (m.relation_label) metas.push(esc(m.relation_label));
      if (Number(m.sender_followers) >= 0) metas.push(`${fmtNum(m.sender_followers)} 粉丝`);
      if (Number(m.sender_level) > 0) metas.push(`Lv${m.sender_level}`);
      if (m.sender_official) metas.push(esc(m.sender_official));
      const reasons = (m.matched_reasons || []).map((x) => `<span class="pm-chip is-accent">${esc(x)}</span>`).join('');
      const imgs = (m.images || []).length
        ? `<div class="thumbs" style="margin-top:8px">${m.images.map((u) => `<a href="${esc(u)}" data-action="open-url" data-url="${esc(u)}" class="thumb"><img src="${imgUrl(u)}" alt=""></a>`).join('')}</div>`
        : '';
      return `<article class="pm-msg-card ${!m.is_baseline && !m.is_read ? 'is-unread' : ''}">
        <div class="pm-msg-top">
          ${av}
          <div class="pm-msg-who">
            <div class="pm-msg-name">${esc(m.sender_name || `UID ${m.sender_uid}`)}${!m.is_baseline && !m.is_read ? '<span class="tag tag-video">新</span>' : ''}</div>
            <div class="pm-msg-meta">${metas.map((x) => `<span>${x}</span>`).join('')}</div>
          </div>
          <time class="t-time" title="${esc(fullDate(m.source_ts))}">${esc(relTime(m.source_ts))}</time>
        </div>
        <div class="pm-msg-body">${esc(m.content || '')}</div>
        ${imgs}
        ${reasons ? `<div class="pm-msg-reasons">${reasons}</div>` : ''}
        <div class="pm-msg-foot">
          ${!m.is_baseline && !m.is_read ? `<button class="btn btn-sm btn-ghost" data-pm-action="read-msg" data-id="${m.id}">${icon('check')}标为已读</button>` : ''}
          <button class="btn btn-sm" data-action="open-url" data-url="${esc(m.jump_url || `https://message.bilibili.com/#/whisper/mid${m.talker_id}`)}">去 B 站回复 ${icon('external')}</button>
        </div>
      </article>`;
    };

    const showBase = PM.baseOpen || (fresh.length === 0 && base.length > 0);
    return `<div class="pm-detail-wrap">
      <div class="pm-head-card">
        <div class="pm-head-top">
          <div class="pm-head-info">
            <h2 class="pm-head-title">${esc(r.name)}<span class="tag ${r.mode === 'person' ? 'tag-video' : 'tag-dynamic'}">${r.mode === 'person' ? '等回复' : '筛选规则'}</span></h2>
            <div class="muted" style="font-size:.84rem">${r.last_checked_at ? `上次检查 ${esc(relTime(r.last_checked_at))}` : '尚未检查'}${r.last_error ? ` · <span style="color:var(--danger)">出错：${esc(r.last_error)}</span>` : ''}</div>
            <div class="pm-cond-chips">${ruleConditionsChips(r)}</div>
          </div>
        </div>
        <div class="pm-head-acts">
          <button class="btn btn-primary btn-sm ${PM.scanning ? 'is-busy' : ''}" data-pm-action="scan-one" data-id="${esc(r.id)}">${icon('refresh')}立即检查</button>
          <button class="btn btn-sm" data-pm-action="edit-rule" data-id="${esc(r.id)}">编辑条件</button>
          <button class="btn btn-sm" data-pm-action="toggle-mute" data-id="${esc(r.id)}">${icon(r.muted ? 'bell' : 'mute')}${r.muted ? '取消静音' : '静音此规则'}</button>
          <button class="btn btn-sm" data-pm-action="toggle-enable" data-id="${esc(r.id)}">${icon(r.enabled ? 'pause' : 'play')}${r.enabled ? '暂停' : '启用'}</button>
          <span style="flex:1 1 auto"></span>
          <button class="btn btn-sm btn-danger" data-pm-action="delete-rule" data-id="${esc(r.id)}">${icon('trash')}删除</button>
        </div>
      </div>

      <div style="display:flex;align-items:center;justify-content:space-between;margin-top:22px">
        <div style="font-weight:700;font-size:1rem">蹲到的私信 <span class="muted" style="font-weight:400;font-size:.88rem">${unreadCnt ? `${unreadCnt} 条未读` : (fresh.length ? `共 ${fresh.length} 条新消息` : '暂时没有新消息')}</span></div>
        ${unreadCnt ? `<button class="btn btn-sm btn-ghost" data-pm-action="read-all" data-id="${esc(r.id)}">${icon('check')}全部标为已读</button>` : ''}
      </div>

      ${fresh.length ? `<div class="pm-msg-list">${fresh.map(renderMsg).join('')}</div>`
        : `<div class="paper" style="padding:20px;margin-top:12px;text-align:center;color:var(--ink-3)">开蹲后暂时还没有命中这条规则的新私信，有动静会立刻提醒你。</div>`}

      ${base.length ? `<div style="margin-top:18px">
        <button class="btn btn-sm btn-ghost" data-pm-action="toggle-base" style="width:100%;justify-content:center;color:var(--ink-3)">${showBase ? '收起' : '展开'}开蹲时已有的历史匹配（${base.length} 条）</button>
        ${showBase ? `<div class="pm-msg-list">${base.map(renderMsg).join('')}</div>` : ''}
      </div>` : ''}
    </div>`;
  }

  function renderEditorHTML(ed) {
    const isPerson = ed.mode === 'person';
    const pickedUids = ed.target_uids || [];
    const meta = ed.target_meta || {};

    const pickedHTML = pickedUids.length ? `<div class="pm-picked-tags">${pickedUids.map((u) => {
      const nm = (meta[String(u)] && meta[String(u)].name) || `UID ${u}`;
      return `<span class="pm-picked-tag">${esc(nm)} <button type="button" data-pm-action="unpick-uid" data-uid="${u}" title="移除">×</button></span>`;
    }).join('')}</div>` : '';

    const contactsHTML = PM.contactsLoading
      ? '<div class="muted" style="padding:12px;font-size:.86rem">正在读取最近私信联系人…</div>'
      : PM.contactsErr
        ? `<div style="padding:10px;font-size:.85rem;color:var(--danger)">${esc(PM.contactsErr)} <button type="button" class="linkish" data-pm-action="load-contacts">重试</button></div>`
        : Array.isArray(PM.contacts) && PM.contacts.length
          ? `<div class="pm-contacts-list">${PM.contacts.map((c) => {
              const on = pickedUids.includes(Number(c.uid));
              const av = c.face ? `<img class="avatar" src="${imgUrl(c.face)}" alt="" data-fallback="user">` : `<span class="row-ico" style="width:32px;height:32px;border-radius:50%">${icon('user')}</span>`;
              return `<button type="button" class="pm-contact-row ${on ? 'is-picked' : ''}" data-pm-action="toggle-contact" data-uid="${c.uid}" data-name="${esc(c.name)}" data-face="${esc(c.face || '')}">
                ${av}
                <div class="pm-contact-info">
                  <div class="pm-contact-name">${esc(c.name)}${c.last_msg_from_me ? ' <span class="tag tag-dynamic">我发过消息</span>' : ''}</div>
                  <div class="pm-contact-msg">${esc(c.last_msg_text || '暂无消息摘要')}</div>
                </div>
                <span class="muted" style="font-size:.8rem">${on ? '✓ 已选' : '选择'}</span>
              </button>`;
            }).join('')}</div>`
          : '<div class="muted" style="padding:8px 0;font-size:.85rem">没读到最近私信，可以直接在上面输入对方昵称、UID 或主页链接。</div>';

    const searchResultsHTML = Array.isArray(PM.userSearchResults) && PM.userSearchResults.length
      ? `<div class="pm-contacts-list">${PM.userSearchResults.map((u) => {
          const on = pickedUids.includes(Number(u.uid));
          const av = u.face ? `<img class="avatar" src="${imgUrl(u.face)}" alt="" data-fallback="user">` : `<span class="row-ico" style="width:32px;height:32px;border-radius:50%">${icon('user')}</span>`;
          return `<button type="button" class="pm-contact-row ${on ? 'is-picked' : ''}" data-pm-action="toggle-contact" data-uid="${u.uid}" data-name="${esc(u.uname)}" data-face="${esc(u.face || '')}">
            ${av}
            <div class="pm-contact-info"><div class="pm-contact-name">${esc(u.uname)} <span class="muted" style="font-weight:400;font-size:.8rem">UID ${u.uid} · ${fmtNum(u.fans)} 粉</span></div>
            <div class="pm-contact-msg">${esc(u.sign || '')}</div></div>
            <span class="muted" style="font-size:.8rem">${on ? '✓ 已选' : '添加'}</span>
          </button>`;
        }).join('')}</div>` : '';

    const presetBar = !isPerson && (S.pmPresets || []).length ? `<div class="pm-editor-sec">
      <h3>快速套用模板（可选）</h3>
      <div class="pm-preset-grid">${S.pmPresets.map((p) =>
        `<button type="button" class="pm-preset-btn ${ed.preset_id === p.id ? 'is-on' : ''}" data-pm-action="apply-preset" data-preset="${esc(p.id)}">${esc(p.name)}</button>`
      ).join('')}</div>
    </div>` : '';

    const showUserPicker = isPerson || ed.relation_scope === 'specific';

    return `<div class="pm-detail-wrap"><form class="pm-editor" id="pm-editor-form" autocomplete="off">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:10px">
        <h2 style="margin:0;font-size:1.2rem">${ed.isNew ? (isPerson ? '新建：等某人回复' : '新建：私信筛选规则') : `编辑：${esc(ed.name)}`}</h2>
        <button type="button" class="btn btn-sm btn-ghost" data-pm-action="cancel-edit">取消</button>
      </div>

      ${presetBar}

      <div class="pm-editor-sec">
        <div class="field"><label for="pm-f-name">规则名称</label>
          <input class="input" id="pm-f-name" data-pmk="name" value="${esc(ed.name || '')}" placeholder="${isPerson ? '留空会自动用对方昵称命名' : '例如：商单合作、约稿咨询、高粉私信'}"></div>

        ${!isPerson ? `<div class="field"><label for="pm-f-scope">发信人范围</label>
          <select class="select" id="pm-f-scope" data-pmk="relation_scope">
            ${REL_OPTIONS.map(([v, l]) => `<option value="${v}" ${(ed.relation_scope || 'all') === v ? 'selected' : ''}>${l}</option>`).join('')}
          </select></div>` : ''}

        ${showUserPicker ? `<div class="field">
          <label>选择要蹲的人（支持多选）</label>
          ${pickedHTML}
          <div style="display:flex;gap:8px">
            <input class="input" id="pm-user-q" placeholder="输入对方 B 站昵称、UID 或个人空间链接" value="">
            <button type="button" class="btn ${PM.userSearchBusy ? 'is-busy' : ''}" data-pm-action="search-user">查找</button>
          </div>
          ${searchResultsHTML}
          <div class="field-help" style="margin-top:4px">或直接从最近私信过的人里点选：</div>
          ${contactsHTML}
        </div>` : ''}
      </div>

      ${!isPerson ? `<div class="pm-editor-sec">
        <h3>账号门槛区间（选填，留空或 0 表示不限）</h3>
        <div class="field"><label>粉丝数区间</label>
          <div class="pm-range-row">
            <input class="input" type="number" min="0" data-pmk="min_followers" value="${ed.min_followers || ''}" placeholder="最低粉丝数（如 1000）">
            <span class="muted">到</span>
            <input class="input" type="number" min="0" data-pmk="max_followers" value="${ed.max_followers || ''}" placeholder="最高粉丝数（留空不限）">
          </div></div>
        <div class="field"><label>B 站账号等级区间</label>
          <div class="pm-range-row">
            <select class="select" data-pmk="min_level">
              ${[0, 1, 2, 3, 4, 5, 6].map((lv) => `<option value="${lv}" ${Number(ed.min_level || 0) === lv ? 'selected' : ''}>${lv === 0 ? '最低不限' : `Lv${lv} 及以上`}</option>`).join('')}
            </select>
            <span class="muted">到</span>
            <select class="select" data-pmk="max_level">
              ${[1, 2, 3, 4, 5, 6].map((lv) => `<option value="${lv}" ${Number(ed.max_level != null ? ed.max_level : 6) === lv ? 'selected' : ''}>${lv === 6 ? 'Lv6（不限上限）' : `最高 Lv${lv}`}</option>`).join('')}
            </select>
          </div></div>
        <label class="radio ${ed.official_only ? 'is-on' : ''}" style="align-items:center">
          <input type="checkbox" data-pmk="official_only" ${ed.official_only ? 'checked' : ''}>
          <span><b>只看官方认证账号</b><small>仅筛选带黄/蓝闪电认证的 UP 主或机构号</small></span>
        </label>
      </div>` : ''}

      <div class="pm-editor-sec">
        <h3>消息内容与回复条件（选填）</h3>
        <div class="field"><label for="pm-f-kw">包含关键词（多个词用逗号隔开，留空表示不限内容）</label>
          <input class="input" id="pm-f-kw" data-pmk="keywords" value="${esc(ed.keywords || '')}" placeholder="例如：商单, 合作, 报价, 网盘, 提取码"></div>
        <div class="field"><label for="pm-f-ex">排除干扰词（含这些词的私信直接忽略）</label>
          <input class="input" id="pm-f-ex" data-pmk="exclude_keywords" value="${esc(ed.exclude_keywords || '')}" placeholder="例如：兼职, 刷单, 自动回复"></div>
        <label class="radio ${ed.require_links ? 'is-on' : ''}" style="align-items:center">
          <input type="checkbox" data-pmk="require_links" ${ed.require_links ? 'checked' : ''}>
          <span><b>包含网盘、项目链接或提取码时命中</b><small>自动识别百度/夸克/GitHub 等链接与提取码</small></span>
        </label>
        <label class="radio ${ed.only_after_my_msg ? 'is-on' : ''}" style="align-items:center">
          <input type="checkbox" data-pmk="only_after_my_msg" ${ed.only_after_my_msg ? 'checked' : ''}>
          <span><b>只看我发过消息后对方的新回复</b><small>适合问事等回信，避免陌生人主动搭话触发</small></span>
        </label>
      </div>

      <div class="pm-editor-sec">
        <h3>时间区间与提醒方式</h3>
        <div class="field"><label>每天匹配时段（留空表示全天 24 小时）</label>
          <div class="pm-range-row">
            <input class="input" type="time" data-pmk="time_window_start" value="${esc(ed.time_window_start || '')}">
            <span class="muted">到</span>
            <input class="input" type="time" data-pmk="time_window_end" value="${esc(ed.time_window_end || '')}">
          </div></div>
        <label class="radio ${ed.muted ? 'is-on' : ''}" style="align-items:center">
          <input type="checkbox" data-pmk="muted" ${ed.muted ? 'checked' : ''}>
          <span><b>静音此规则（仅收进列表，不弹桌面和手机提醒）</b><small>适合先静默归类大批量私信，有空再来统一翻看</small></span>
        </label>
      </div>

      <div style="display:flex;gap:10px;justify-content:flex-end">
        <button type="button" class="btn btn-ghost" data-pm-action="cancel-edit">取消</button>
        <button type="submit" class="btn btn-primary" id="pm-save-btn">保存并开始蹲</button>
      </div>
    </form></div>`;
  }

  // =========================================================
  // 私信动作与接口交互
  // =========================================================
  async function loadContacts() {
    PM.contactsLoading = true;
    PM.contactsErr = '';
    render();
    try {
      const r = await api('/api/pm/contacts?limit=30', { timeout: 20000 });
      PM.contacts = Array.isArray(r.contacts) ? r.contacts : [];
    } catch (e) {
      PM.contactsErr = e.message;
    }
    PM.contactsLoading = false;
    render();
  }

  function startNewPerson() {
    PM.editing = {
      isNew: true, mode: 'person', name: '', enabled: true, muted: false,
      target_uids: [], target_meta: {}, relation_scope: 'specific',
      min_followers: 0, max_followers: 0, min_level: 0, max_level: 6,
      official_only: false, keywords: '', exclude_keywords: '',
      require_links: false, only_after_my_msg: false,
      time_window_start: '', time_window_end: '', preset_id: '',
    };
    PM.userSearchResults = null;
    render();
    if (!PM.contacts) loadContacts();
  }

  function startNewRule(presetId) {
    const p = presetId ? (S.pmPresets || []).find((x) => x.id === presetId) : null;
    PM.editing = {
      isNew: true, mode: 'rule',
      name: p ? p.name : '',
      enabled: true, muted: false,
      target_uids: [], target_meta: {},
      relation_scope: p ? (p.relation_scope || 'all') : 'all',
      min_followers: p ? Number(p.min_followers || 0) : 0,
      max_followers: p ? Number(p.max_followers || 0) : 0,
      min_level: p ? Number(p.min_level || 0) : 0,
      max_level: p && p.max_level != null ? Number(p.max_level) : 6,
      official_only: p ? !!p.official_only : false,
      keywords: p ? (p.keywords || '') : '',
      exclude_keywords: p ? (p.exclude_keywords || '') : '',
      require_links: p ? !!p.require_links : false,
      only_after_my_msg: p ? !!p.only_after_my_msg : false,
      time_window_start: '', time_window_end: '',
      preset_id: p ? p.id : '',
    };
    PM.userSearchResults = null;
    render();
  }

  function syncEditorFromForm() {
    const ed = PM.editing;
    const form = $('#pm-editor-form', el.pmMain);
    if (!ed || !form) return;
    $$('[data-pmk]', form).forEach((inp) => {
      const k = inp.dataset.pmk;
      if (inp.type === 'checkbox') ed[k] = inp.checked;
      else if (inp.type === 'number' || k === 'min_level' || k === 'max_level') ed[k] = Number(inp.value) || 0;
      else ed[k] = inp.value;
    });
  }

  async function saveEditor() {
    const ed = PM.editing;
    if (!ed) return;
    syncEditorFromForm();
    const rawUserInp = $('#pm-user-q', el.pmMain);
    const userInput = rawUserInp ? rawUserInp.value.trim() : '';
    if ((ed.mode === 'person' || ed.relation_scope === 'specific') && !(ed.target_uids || []).length && !userInput) {
      toast('请先选择至少一位要蹲的用户，或输入对方昵称/UID', 'err');
      return;
    }
    const btn = $('#pm-save-btn', el.pmMain);
    if (btn) { btn.classList.add('is-busy'); btn.disabled = true; }
    try {
      const payload = Object.assign({}, ed, { user_input: userInput, scan_now: true });
      if (ed.isNew) delete payload.id;
      const r = await api('/api/pm/rules', { method: 'POST', body: payload, timeout: 60000 });
      S.pmRules = Array.isArray(r.rules) ? r.rules : S.pmRules;
      PM.editing = null;
      if (r.rule) {
        PM.selectedId = r.rule.id;
        PM.detail = r.rule;
      }
      toast('私信规则已保存并完成首次同步', 'ok');
      await loadBoot({ silent: true });
      render();
    } catch (e) {
      toast('保存失败：' + e.message, 'err', 6000);
      if (btn) { btn.classList.remove('is-busy'); btn.disabled = false; }
    }
  }

  async function selectRule(id) {
    if (!id) return;
    PM.editing = null;
    PM.selectedId = id;
    PM.detailLoading = true;
    PM.detailErr = '';
    PM.baseOpen = false;
    render();
    try {
      const r = await api(`/api/pm/rules/${enc(id)}`, { timeout: 15000 });
      if (PM.selectedId !== id) return;
      PM.detail = r.rule;
    } catch (e) {
      if (PM.selectedId !== id) return;
      PM.detailErr = e.message;
    }
    PM.detailLoading = false;
    render();
  }

  async function scanPm(ruleId) {
    if (PM.scanning) return;
    PM.scanning = true;
    render();
    try {
      const r = await api('/api/pm/scan', { method: 'POST', body: ruleId ? { rule_id: ruleId } : {}, timeout: 60000 });
      S.pmRules = Array.isArray(r.rules) ? r.rules : S.pmRules;
      S.pmUnreadTotal = Number(r.unread_total) || 0;
      const n = (r.scan && r.scan.new_matches) || 0;
      toast(n > 0 ? `检查完毕，蹲到 ${n} 条新私信` : '检查完毕，暂时没有符合条件的新私信', 'ok');
      if (PM.selectedId) {
        const d = await api(`/api/pm/rules/${enc(PM.selectedId)}`, { timeout: 15000 });
        PM.detail = d.rule;
      }
      renderTopbar();
    } catch (e) {
      toast('私信检查没成功：' + e.message, 'err', 6000);
    }
    PM.scanning = false;
    render();
  }

  async function searchUserForPicker() {
    const inp = $('#pm-user-q', el.pmMain);
    const q = inp ? inp.value.trim() : '';
    if (!q) { toast('请先输入对方昵称、UID 或主页链接', 'info'); return; }
    PM.userSearchBusy = true;
    render();
    try {
      const r = await api(`/api/users/search?q=${enc(q)}`, { timeout: 15000 });
      if (r.uid) {
        const uid = Number(r.uid);
        if (PM.editing && !PM.editing.target_uids.includes(uid)) {
          PM.editing.target_uids.push(uid);
          PM.editing.target_meta[String(uid)] = { name: `UID ${uid}`, face: '' };
        }
        PM.userSearchResults = null;
        toast(`已添加 UID ${uid}`, 'ok');
      } else {
        PM.userSearchResults = Array.isArray(r.users) ? r.users : [];
        if (!PM.userSearchResults.length) toast(`没找到昵称含「${q}」的用户`, 'info');
      }
    } catch (e) {
      toast('查找用户失败：' + e.message, 'err');
    }
    PM.userSearchBusy = false;
    render();
  }

  // 事件委托（仅作用于 #pm-main）
  if (el.pmMain) {
    el.pmMain.addEventListener('submit', (e) => {
      if (e.target && e.target.id === 'pm-editor-form') {
        e.preventDefault();
        saveEditor();
      }
    });
    el.pmMain.addEventListener('change', (e) => {
      const t = e.target;
      if (!t || !PM.editing) return;
      if (t.dataset && t.dataset.pmk) {
        syncEditorFromForm();
        if (t.dataset.pmk === 'relation_scope' || t.type === 'checkbox') {
          render();
          if (t.dataset.pmk === 'relation_scope' && t.value === 'specific' && !PM.contacts) loadContacts();
        }
      }
    });
    el.pmMain.addEventListener('click', async (e) => {
      const a = e.target.closest('[data-pm-action]');
      if (!a) return;
      const act = a.dataset.pmAction;
      if (act === 'new-person') { startNewPerson(); return; }
      if (act === 'new-rule') { startNewRule(''); return; }
      if (act === 'quick-preset') {
        const p = (S.pmPresets || []).find((x) => x.id === a.dataset.preset);
        if (!p) return;
        try {
          const r = await api('/api/pm/rules', { method: 'POST', body: Object.assign({ mode: 'rule', preset_id: p.id, scan_now: true }, p), timeout: 60000 });
          S.pmRules = Array.isArray(r.rules) ? r.rules : S.pmRules;
          if (r.rule) { PM.selectedId = r.rule.id; PM.detail = r.rule; }
          toast(`已添加「${p.name}」并完成首次同步`, 'ok');
          await loadBoot({ silent: true });
          render();
        } catch (err) { toast('添加失败：' + err.message, 'err'); }
        return;
      }
      if (act === 'apply-preset' && PM.editing) {
        syncEditorFromForm();
        const p = (S.pmPresets || []).find((x) => x.id === a.dataset.preset);
        if (p) {
          Object.assign(PM.editing, {
            preset_id: p.id,
            name: p.name,
            relation_scope: p.relation_scope || 'all',
            min_followers: Number(p.min_followers || 0),
            max_followers: Number(p.max_followers || 0),
            min_level: Number(p.min_level || 0),
            max_level: p.max_level != null ? Number(p.max_level) : 6,
            official_only: !!p.official_only,
            keywords: p.keywords || '',
            exclude_keywords: p.exclude_keywords || '',
            require_links: !!p.require_links,
            only_after_my_msg: !!p.only_after_my_msg,
          });
          render();
        }
        return;
      }
      if (act === 'set-filter') { PM.filter = a.dataset.filter; render(); return; }
      if (act === 'select-rule') { selectRule(a.dataset.id); return; }
      if (act === 'scan-all') { scanPm(''); return; }
      if (act === 'scan-one') { scanPm(a.dataset.id); return; }
      if (act === 'cancel-edit') { PM.editing = null; render(); return; }
      if (act === 'load-contacts') { loadContacts(); return; }
      if (act === 'search-user') { searchUserForPicker(); return; }
      if (act === 'toggle-base') { PM.baseOpen = !PM.baseOpen; render(); return; }
      if (act === 'toggle-contact' && PM.editing) {
        syncEditorFromForm();
        const uid = Number(a.dataset.uid);
        const idx = PM.editing.target_uids.indexOf(uid);
        if (idx >= 0) PM.editing.target_uids.splice(idx, 1);
        else {
          PM.editing.target_uids.push(uid);
          PM.editing.target_meta[String(uid)] = { name: a.dataset.name || `UID ${uid}`, face: a.dataset.face || '' };
        }
        render();
        return;
      }
      if (act === 'unpick-uid' && PM.editing) {
        syncEditorFromForm();
        const uid = Number(a.dataset.uid);
        PM.editing.target_uids = PM.editing.target_uids.filter((x) => x !== uid);
        render();
        return;
      }
      if (act === 'edit-rule') {
        const cur = PM.detail && PM.detail.id === a.dataset.id ? PM.detail : (S.pmRules || []).find((x) => x.id === a.dataset.id);
        if (cur) {
          PM.editing = Object.assign({ isNew: false }, cur, {
            target_uids: (cur.target_uids || []).slice(),
            target_meta: Object.assign({}, cur.target_meta || {}),
          });
          delete PM.editing.messages;
          render();
          if ((PM.editing.mode === 'person' || PM.editing.relation_scope === 'specific') && !PM.contacts) loadContacts();
        }
        return;
      }
      if (act === 'toggle-mute' || act === 'toggle-enable') {
        const cur = PM.detail && PM.detail.id === a.dataset.id ? PM.detail : (S.pmRules || []).find((x) => x.id === a.dataset.id);
        if (!cur) return;
        const field = act === 'toggle-mute' ? 'muted' : 'enabled';
        const next = !cur[field];
        try {
          const r = await api(`/api/pm/rules/${enc(cur.id)}`, { method: 'PATCH', body: { [field]: next } });
          S.pmRules = Array.isArray(r.rules) ? r.rules : S.pmRules;
          if (r.rule) PM.detail = r.rule;
          toast(field === 'muted' ? (next ? '已静音：仍会记录，不弹通知' : '已取消静音') : (next ? '已恢复监听' : '已暂停此规则'), 'ok');
          render();
        } catch (err) { toast('操作失败：' + err.message, 'err'); }
        return;
      }
      if (act === 'delete-rule') {
        const cur = PM.detail && PM.detail.id === a.dataset.id ? PM.detail : (S.pmRules || []).find((x) => x.id === a.dataset.id);
        if (!cur) return;
        const ok = await confirmDialog({ title: '删除这条私信规则？', body: `删除「${cur.name}」后不会再按此条件监听私信，已收进来的记录也会一并清除（不影响 B 站原私信）。`, okText: '删除', danger: true });
        if (!ok) return;
        try {
          const r = await api(`/api/pm/rules/${enc(cur.id)}`, { method: 'DELETE' });
          S.pmRules = Array.isArray(r.rules) ? r.rules : [];
          if (PM.selectedId === cur.id) { PM.selectedId = null; PM.detail = null; }
          toast('已删除规则', 'ok');
          await loadBoot({ silent: true });
          render();
        } catch (err) { toast('删除失败：' + err.message, 'err'); }
        return;
      }
      if (act === 'read-all') {
        try {
          const r = await api(`/api/pm/rules/${enc(a.dataset.id)}/read-all`, { method: 'POST' });
          S.pmRules = Array.isArray(r.rules) ? r.rules : S.pmRules;
          if (r.rule) PM.detail = r.rule;
          S.pmUnreadTotal = (S.pmRules || []).reduce((acc, x) => acc + (Number(x.unread_count) || 0), 0);
          renderTopbar();
          render();
          toast('已全部标为已读', 'ok');
        } catch (err) { toast('操作失败：' + err.message, 'err'); }
        return;
      }
      if (act === 'read-msg') {
        try {
          await api(`/api/pm/messages/${enc(a.dataset.id)}/read`, { method: 'POST', body: { is_read: true } });
          if (PM.detail && PM.detail.messages) {
            const m = PM.detail.messages.find((x) => String(x.id) === String(a.dataset.id));
            if (m) m.is_read = true;
          }
          await loadBoot({ silent: true });
          render();
        } catch (err) { toast('操作失败：' + err.message, 'err'); }
      }
    });
  }

  // =========================================================
  // 微信官方 iLink 扫码绑定弹窗
  // =========================================================
  const WX = { qrcode: '', timer: null, status: '', img: '', msg: '', fails: 0 };

  function stopWxPoll() { clearTimeout(WX.timer); WX.timer = null; WX.qrcode = ''; }

  function wxHonestNotes() {
    return `<ul class="qr-notes">
      <li>${icon('check')}<span>腾讯官方 iLink 微信机器人协议，直接推送到你的个人微信，无需第三方中转站</span></li>
      <li>${icon('alert')}<span><b>重要时效说明：</b>受微信官方规则限制，每当你在微信里给这个机器人发一句消息，Perch 可在随后约 20–30 分钟内主动推送；静默超时后，在微信里随便再发一句即可自动恢复</span></li>
      <li>${icon('check')}<span>随时在微信给机器人发「状态」可立即查询最新未读汇总；跨天无人值守建议同时开启 QQ 邮箱或 QQ 机器人兜底</span></li>
    </ul>`;
  }

  function renderWxModal() {
    const wx = S.weixinStatus || {};
    if (wx.bound && !WX.status) {
      const ctxText = wx.context_likely_active
        ? `当前上下文活跃（约 ${Math.max(1, Math.round((wx.context_age_sec || 0) / 60))} 分钟前互动过），可直接收到主动推送。`
        : wx.has_context
          ? '距离上次在微信互动可能已超过 25 分钟；若推送失败，打开微信给机器人随便发一句即可自动恢复。'
          : '已扫码绑定成功！请打开手机微信，找到刚绑定的机器人随便发一句「在」完成激活。';
      showModal('weixin', `
        <div class="modal-head"><h2>微信扫码提醒（官方 iLink）</h2><button class="icon-btn" data-action="close-modal" title="关闭">${icon('close')}</button></div>
        <div class="modal-body">
          <div class="acct"><span class="row-ico is-accent" style="width:44px;height:44px;border-radius:12px">${icon('chat')}</span>
            <div class="row-main"><div class="row-title">已绑定微信机器人</div>
              <div class="row-sub">${esc(wx.bot_id || 'iLink Bot')}</div></div></div>
          <p style="margin:14px 0 0;font-size:.9rem;color:var(--ink-2)">${esc(ctxText)}</p>
          ${wxHonestNotes()}
          <div class="modal-acts">
            <button class="btn btn-sm btn-danger" data-wx-action="unbind">解绑微信</button>
            <span style="flex:1 1 auto"></span>
            <button class="btn" data-wx-action="rebind">重新扫码</button>
            <button class="btn btn-primary" data-action="close-modal">好的</button>
          </div>
        </div>`);
      return;
    }

    let over = '';
    if (WX.status === 'loading') over = '<div class="qr-over"><span class="spinner"></span>正在向微信获取绑定二维码…</div>';
    else if (WX.status === 'expired') over = `<div class="qr-over">${icon('refresh')}二维码已过期<button class="btn btn-sm btn-primary" data-wx-action="refresh">刷新二维码</button></div>`;
    else if (WX.status === 'error') over = `<div class="qr-over">${icon('alert')}<span>${esc(WX.msg || '获取失败')}</span><button class="btn btn-sm btn-primary" data-wx-action="refresh">重试</button></div>`;
    else if (WX.status === 'done') over = `<div class="qr-over is-ok">${icon('check')}绑定成功</div>`;
    else if (WX.status === 'scanned') over = `<div class="qr-over is-ok">${icon('phone')}已扫码<br>请在微信里点确认</div>`;

    const stText = {
      loading: '', waiting: '用手机微信扫一扫绑定机器人', scanned: '已扫码，请在微信里点确认绑定',
      expired: '二维码过期了，点刷新再扫一次', done: '绑定成功！请去微信给机器人发一句「在」激活',
      error: WX.msg || '绑定遇到问题，请查看上方提示后重试',
    }[WX.status] || '';

    showModal('weixin', `
      <div class="modal-head"><h2>微信扫码提醒（官方 iLink）</h2><button class="icon-btn" data-action="close-modal" title="关闭">${icon('close')}</button></div>
      <div class="modal-body">
        <div class="qr-box">${WX.img ? `<img src="${esc(WX.img)}" alt="微信绑定二维码">` : ''}${over}</div>
        <div class="qr-status ${WX.status === 'scanned' ? 'is-scanned' : ''}">${esc(stText)}</div>
        ${wxHonestNotes()}
      </div>`);
  }

  async function startWxQr() {
    stopWxPoll();
    WX.status = 'loading'; WX.img = ''; WX.msg = ''; WX.fails = 0;
    renderWxModal();
    try {
      const r = await api('/api/weixin/qr/start', { method: 'POST', timeout: 20000 });
      if (P.getModalKind() !== 'weixin') return;
      WX.qrcode = r.qrcode;
      WX.img = r.qr_image;
      WX.status = 'waiting';
      renderWxModal();
      WX.timer = setTimeout(pollWxQr, 2200);
    } catch (e) {
      if (P.getModalKind() !== 'weixin') return;
      WX.status = 'error'; WX.msg = e.message;
      renderWxModal();
    }
  }

  async function pollWxQr() {
    if (P.getModalKind() !== 'weixin' || !WX.qrcode) return;
    const code = WX.qrcode;
    try {
      const resp = await fetch(`/api/weixin/qr/poll?qrcode=${enc(code)}`, { cache: 'no-store' });
      const r = await resp.json().catch(() => ({ ok: false, status: 'error', message: `服务端返回异常 (HTTP ${resp.status})` }));
      if (P.getModalKind() !== 'weixin' || code !== WX.qrcode) return;
      if (r.status === 'waiting' || r.status === 'scanned') {
        WX.fails = 0;
        if (r.status !== WX.status) { WX.status = r.status; renderWxModal(); }
        WX.timer = setTimeout(pollWxQr, 2200);
      } else if (r.status === 'expired') {
        WX.status = 'expired'; WX.msg = r.message || ''; renderWxModal();
      } else if (r.status === 'done') {
        WX.status = 'done';
        if (r.weixin) S.weixinStatus = r.weixin;
        renderWxModal();
        toast('微信机器人绑定成功！请去微信发一句「在」激活推送', 'ok', 6000);
        await loadBoot({ silent: true });
        if (S.drawer === 'notify') renderDrawer();
      } else if (r.status === 'network_error') {
        WX.fails += 1;
        if (WX.fails >= 3) { WX.status = 'error'; WX.msg = r.message || '网络异常'; renderWxModal(); }
        else WX.timer = setTimeout(pollWxQr, 2500);
      } else {
        WX.status = 'error'; WX.msg = r.message || '绑定失败，请重试'; renderWxModal();
      }
    } catch (e) {
      WX.fails += 1;
      if (WX.fails >= 3) { WX.status = 'error'; WX.msg = e.message; renderWxModal(); }
      else WX.timer = setTimeout(pollWxQr, 2500);
    }
  }

  function openWeixinModal() {
    stopWxPoll();
    WX.status = '';
    if (S.weixinStatus && S.weixinStatus.bound) renderWxModal();
    else startWxQr();
  }

  document.addEventListener('click', async (e) => {
    const wa = e.target.closest('[data-wx-action]');
    if (!wa) return;
    const act = wa.dataset.wxAction;
    if (act === 'refresh' || act === 'rebind') { startWxQr(); return; }
    if (act === 'unbind') {
      try {
        const r = await api('/api/weixin/unbind', { method: 'POST' });
        S.weixinStatus = r.weixin || { bound: false };
        if (Array.isArray(r.channels)) S.channels = r.channels;
        closeModal();
        if (S.drawer === 'notify') renderDrawer();
        toast('已解绑微信提醒', 'ok');
      } catch (err) { toast('解绑失败：' + err.message, 'err'); }
    }
  });

  window.PerchPM = {
    render,
    selectRule,
    isEditing: () => Boolean(PM.editing),
    openWeixinModal,
    onBootUpdate() {
      if (S.activeTab === 'pm' && !PM.editing) {
        if (PM.selectedId && !(S.pmRules || []).some((r) => r.id === PM.selectedId)) {
          PM.selectedId = null;
          PM.detail = null;
        }
        render();
      }
    },
  };
})();
