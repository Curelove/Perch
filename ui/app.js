/* =========================================================
   Perch · 前端逻辑（纯原生 JS，零依赖）
   ========================================================= */
(function () {
  'use strict';

  // ---------- 小工具 ----------
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const enc = encodeURIComponent;
  const ESC_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ESC_MAP[c]);
  const icon = (id, cls = '') => `<svg class="ico ${cls}"><use href="#i-${id}"/></svg>`;
  const nowSec = () => Math.floor(Date.now() / 1000);
  const clamp = (n, a, b) => Math.max(a, Math.min(b, n));

  function imgUrl(u, full) {
    if (!u) return '';
    let s = String(u).trim();
    if (s.startsWith('//')) s = 'https:' + s;
    return `/api/image?url=${enc(s)}${full ? '&full=1' : ''}`;
  }

  function fmtNum(n) {
    n = Number(n) || 0;
    if (n >= 1e8) return (n / 1e8).toFixed(1).replace(/\.0$/, '') + ' 亿';
    if (n >= 1e4) return (n / 1e4).toFixed(1).replace(/\.0$/, '') + ' 万';
    return String(n);
  }

  function pad2(n) { return String(n).padStart(2, '0'); }

  function relTime(ts) {
    ts = Number(ts) || 0;
    if (!ts) return '';
    const d = nowSec() - ts;
    if (d < 0) return untilTime(ts);
    if (d < 60) return '刚刚';
    if (d < 3600) return `${Math.floor(d / 60)} 分钟前`;
    if (d < 86400) return `${Math.floor(d / 3600)} 小时前`;
    const dt = new Date(ts * 1000);
    const today = new Date();
    const y = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
    if (dt >= y && d < 172800) return `昨天 ${pad2(dt.getHours())}:${pad2(dt.getMinutes())}`;
    if (dt.getFullYear() === today.getFullYear()) return `${dt.getMonth() + 1}月${dt.getDate()}日`;
    return `${dt.getFullYear()}年${dt.getMonth() + 1}月${dt.getDate()}日`;
  }

  function untilTime(ts) {
    const d = (Number(ts) || 0) - nowSec();
    if (d <= 60) return '马上';
    if (d < 3600) return `约 ${Math.round(d / 60)} 分钟后`;
    if (d < 86400) return `约 ${Math.round(d / 3600)} 小时后`;
    return `约 ${Math.round(d / 86400)} 天后`;
  }

  function fullDate(ts) {
    ts = Number(ts) || 0;
    if (!ts) return '';
    const d = new Date(ts * 1000);
    return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }

  // ---------- 请求 ----------
  async function api(path, opts = {}) {
    const { method = 'GET', body = method === 'POST' ? {} : undefined, timeout = 25000 } = opts;
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeout);
    let res;
    try {
      res = await fetch(path, {
        method,
        headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
        body: body !== undefined ? JSON.stringify(body) : undefined,
        signal: ctrl.signal,
        cache: 'no-store',
      });
    } catch (e) {
      clearTimeout(timer);
      const timeoutHit = e && e.name === 'AbortError';
      const err = new Error(timeoutHit ? '等了太久还没有回应，请稍后再试' : '连不上 Perch 本地服务，请确认程序还在运行');
      err.offline = !timeoutHit;
      throw err;
    }
    clearTimeout(timer);
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok || !data || data.ok === false) {
      const msg = (data && (data.message || data.error)) || `请求没有成功（${res.status}）`;
      const err = new Error(msg);
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  // ---------- 浮层提示 ----------
  function toast(msg, kind = 'info', ms) {
    const host = $('#toasts');
    const el = document.createElement('div');
    el.className = `toast is-${kind}`;
    const ic = kind === 'ok' ? 'check' : kind === 'err' ? 'alert' : 'bell';
    el.innerHTML = `${icon(ic)}<span>${esc(msg)}</span>`;
    host.appendChild(el);
    while (host.children.length > 3) host.firstElementChild.remove();
    const life = ms || (kind === 'err' ? 5200 : 2600);
    setTimeout(() => {
      el.classList.add('is-leaving');
      setTimeout(() => el.remove(), 220);
    }, life);
  }

  async function copyText(text, okMsg = '已复制') {
    const s = String(text || '');
    if (!s) { toast('没有可复制的内容', 'err'); return false; }
    try {
      await navigator.clipboard.writeText(s);
    } catch (e) {
      const ta = document.createElement('textarea');
      ta.value = s;
      ta.setAttribute('readonly', '');
      ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      try { ta.setSelectionRange(0, s.length); } catch (e3) { /* ignore */ }
      let ok = false;
      try { ok = document.execCommand('copy'); } catch (e2) { ok = false; }
      ta.remove();
      if (!ok) { toast('复制失败，请手动选中文字复制', 'err'); return false; }
    }
    toast(okMsg, 'ok');
    return true;
  }

  async function openUrl(url) {
    if (!url) return;
    let u = String(url).trim();
    if (u.startsWith('//')) u = 'https:' + u;
    if (!/^https?:\/\//i.test(u)) { copyText(u, '这不是网页链接，已帮你复制'); return; }
    try {
      await api('/api/open-external', { method: 'POST', body: { url: u } });
    } catch (e) {
      const w = window.open(u, '_blank', 'noopener');
      if (!w) toast('没能打开浏览器：' + e.message, 'err');
    }
  }

  // ---------- 常量 ----------
  const TYPE = {
    video: { name: '视频', icon: 'video', cls: 'tag-video' },
    dynamic: { name: '动态', icon: 'dynamic', cls: 'tag-dynamic' },
    article: { name: '专栏', icon: 'article', cls: 'tag-article' },
  };
  const STATUS = { watching: '正在蹲', found: '已蹲到', paused: '已暂停' };

  const CATS = [
    { id: 'all', name: '全部' },
    { id: 'up', name: 'UP 回复', ch: ['up_comment', 'up_subreply'], cls: 'c-up' },
    { id: 'pin', name: '置顶与简介', ch: ['pinned_added', 'pinned_changed', 'pinned_removed', 'desc_changed'], cls: 'c-pin' },
    { id: 'pages', name: '分P与合集', ch: ['pages_added', 'season_added'], cls: 'c-pages' },
    { id: 'dyn', name: 'UP 动态', ch: ['up_dynamic'], cls: 'c-dyn' },
    { id: 'clue', name: '评论线索', ch: ['community_clue'], cls: 'c-clue' },
  ];
  const CH = {
    up_comment: { label: 'UP 主发了评论', icon: 'reply', cat: 'c-up' },
    up_subreply: { label: 'UP 主在楼中楼回复', icon: 'reply', cat: 'c-up' },
    pinned_added: { label: '新的置顶评论', icon: 'pin', cat: 'c-pin' },
    pinned_changed: { label: '置顶评论改了', icon: 'pin', cat: 'c-pin' },
    pinned_removed: { label: '置顶评论被撤下', icon: 'pin', cat: 'c-pin' },
    desc_changed: { label: '简介改了', icon: 'article', cat: 'c-pin' },
    pages_added: { label: '新增分P', icon: 'layers', cat: 'c-pages' },
    season_added: { label: '合集更新了', icon: 'layers', cat: 'c-pages' },
    up_dynamic: { label: 'UP 主发了动态', icon: 'dynamic', cat: 'c-dyn' },
    community_clue: { label: '评论里有线索', icon: 'chat', cat: 'c-clue' },
  };

  const DEFAULT_TEMPLATE =
    '请帮我梳理这条 B 站蹲到的更新内容与附带链接：\n\n' +
    '- 标题：《{title}》（UP：{author}）\n' +
    '- 链接：{url}\n' +
    '{note_line}' +
    '{resources_block}' +
    '{quotes_block}';

  const CH_ICON = {
    desktop_toast: 'monitor', smtp_email: 'mail', weixin_ilink: 'chat', wecom: 'chat', feishu: 'chat', dingtalk: 'chat',
    serverchan: 'phone', wxpusher: 'phone', pushplus: 'phone', bark: 'phone', ntfy: 'phone',
    onebot_v11: 'chat', satori: 'chat', milky: 'chat', qq_official: 'chat',
    telegram: 'chat', discord: 'chat', webhook: 'link',
  };
  const CH_ORDER = [
    'smtp_email', 'weixin_ilink', 'wecom', 'feishu', 'dingtalk', 'serverchan', 'wxpusher', 'pushplus', 'bark', 'ntfy',
    'onebot_v11', 'satori', 'milky', 'qq_official', 'telegram', 'discord', 'webhook',
  ];

  const CH_FIELDS = {
    smtp_email: [
      { k: 'preset', label: '邮箱类型', type: 'smtp-preset' },
      { k: 'username', label: '发件邮箱', ph: '例如 123456@qq.com', req: true },
      { k: 'password', label: '授权码', type: 'password', req: true, help: '不是邮箱登录密码。QQ 邮箱网页版：设置 → 账号与安全 → 安全设置，开启 SMTP 服务后会生成一串授权码。' },
      { k: 'to_email', label: '收件邮箱', ph: '留空就发给自己', help: '手机 QQ 或微信里开启「QQ 邮箱提醒」，新邮件会像消息一样弹出来。' },
      { k: 'host', label: '发信服务器', ph: 'smtp.example.com', customOnly: true, req: true },
      { k: 'port', label: '端口', type: 'number', ph: '465', customOnly: true },
      { k: 'ssl', label: '使用 SSL 加密连接', type: 'check', customOnly: true },
    ],
    wecom: [{ k: 'webhook_url', label: '群机器人 Webhook 地址', ph: 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…', req: true, help: '企业微信群 → 右上角 ⋯ → 添加群机器人 → 复制 Webhook 地址。' }],
    feishu: [
      { k: 'webhook_url', label: '机器人 Webhook 地址', ph: 'https://open.feishu.cn/open-apis/bot/v2/hook/…', req: true, help: '飞书群 → 设置 → 群机器人 → 添加「自定义机器人」后复制地址。' },
      { k: 'secret', label: '签名密钥（可选）', type: 'password', ph: '开启「签名校验」时才需要填' },
    ],
    dingtalk: [
      { k: 'webhook_url', label: '机器人 Webhook 地址', ph: 'https://oapi.dingtalk.com/robot/send?access_token=…', req: true, help: '钉钉群 → 群设置 → 机器人 → 添加「自定义」机器人后复制地址。' },
      { k: 'secret', label: '加签密钥（可选）', type: 'password', ph: '安全设置选了「加签」时才需要填' },
    ],
    serverchan: [{ k: 'sendkey', label: 'SendKey', ph: 'SCT…', req: true, help: '在 sct.ftqq.com 用微信扫码登录后即可看到 SendKey。' }],
    wxpusher: [
      { k: 'app_token', label: 'AppToken', ph: 'AT_…', req: true },
      { k: 'uid', label: '你的 UID', ph: 'UID_…', req: true, help: '在 wxpusher.zjiecode.com 创建应用并关注后获取。' },
    ],
    pushplus: [{ k: 'token', label: 'Token', ph: '在 pushplus.plus 微信登录后复制', req: true }],
    bark: [{ k: 'url', label: 'Bark 推送地址', ph: 'https://api.day.app/你的Key', req: true, help: '打开 iPhone 上的 Bark App，首页就能复制这个地址。' }],
    ntfy: [
      { k: 'url', label: '主题地址', ph: 'https://ntfy.sh/起一个不容易被猜到的名字', req: true, help: '手机装好 ntfy App 并订阅同一个主题名即可。' },
      { k: 'token', label: '访问令牌（可选）', type: 'password', ph: '自建服务开了鉴权才需要' },
    ],
    onebot_v11: [
      { k: 'base_url', label: 'OneBot 地址（HTTP 或 WebSocket）', ph: 'ws://127.0.0.1:3001 或 http://127.0.0.1:3000', req: true, help: '兼容 NapCat、Lagrange.OneBot、LLBot、go-cqhttp 等所有 OneBot v11 协议端，同时支持 ws:// 与 http://。' },
      { k: 'token', label: 'Access Token（可选）', type: 'password' },
      { k: 'target_type', label: '发给', type: 'select', options: [['private', '私聊（QQ 号）'], ['group', '群聊（群号）']] },
      { k: 'target_id', label: 'QQ 号或群号', ph: '例如 123456789', req: true },
    ],
    satori: [
      { k: 'base_url', label: 'Satori 服务地址', ph: 'http://127.0.0.1:5140', req: true, help: '适用于 Koishi、Chronocat、LLBot (Satori) 等支持 Satori 协议的机器人端。' },
      { k: 'token', label: '鉴权令牌（Token，可选）', type: 'password' },
      { k: 'platform', label: '平台名（X-Platform）', ph: 'onebot / chronocat / qq', help: '填 Satori 服务端配置的平台标识，常见为 onebot、chronocat 或 qq。' },
      { k: 'self_id', label: '机器人账号 ID（X-Self-ID）', ph: '例如机器人 QQ 号' },
      { k: 'channel_id', label: '目标频道 / 会话 ID（channel_id）', ph: '私聊或群聊的 channel_id', req: true },
    ],
    milky: [
      { k: 'base_url', label: 'Milky 服务地址', ph: 'http://127.0.0.1:3000', req: true, help: '适用于 Lagrange.Milky、LLBot Milky 等支持 Milky HTTP 协议的机器人端。' },
      { k: 'token', label: 'Access Token（可选）', type: 'password' },
      { k: 'target_type', label: '发给', type: 'select', options: [['private', '私聊（QQ 号）'], ['group', '群聊（群号）']] },
      { k: 'target_id', label: 'QQ 号或群号', ph: '例如 123456789', req: true },
    ],
    qq_official: [
      { k: 'app_id', label: '机器人 AppID', ph: '在 QQ 开放平台（q.qq.com）获取', req: true },
      { k: 'client_secret', label: '机器人 ClientSecret', type: 'password', req: true, help: '仅用于本机直连 bots.qq.com 换取临时令牌，不经任何第三方中转。' },
      { k: 'target_type', label: '发送目标', type: 'select', options: [['group', 'QQ 群（group_openid）'], ['user', 'QQ 单聊（user_openid）'], ['channel', 'QQ 频道子频道（channel_id）']] },
      { k: 'target_id', label: '目标 OpenID 或子频道 ID', ph: '群/用户的 OpenID 或频道子频道 ID', req: true, help: '注意：QQ 开放平台对单聊/群聊主动消息有冷却和白名单限制，QQ 频道子频道通常更宽松。' },
      { k: 'sandbox', label: '使用沙箱环境（sandbox.api.sgroup.qq.com）', type: 'check' },
    ],
    telegram: [
      { k: 'bot_token', label: 'Bot Token', type: 'password', ph: '123456:ABC…', req: true },
      { k: 'chat_id', label: 'Chat ID', ph: '例如 123456789', req: true },
    ],
    discord: [{ k: 'webhook_url', label: '频道 Webhook 地址', ph: 'https://discord.com/api/webhooks/…', req: true }],
    webhook: [
      { k: 'url', label: '接收地址', ph: 'https://…', req: true, help: '蹲到更新时会向这里 POST 一份 JSON 摘要。' },
      { k: 'token', label: 'Bearer Token（可选）', type: 'password' },
    ],
  };

  // ---------- 状态 ----------
  const S = {
    loaded: false,
    bootError: '',
    offline: false,
    version: '',
    dataDir: '',
    targets: [],
    pmRules: [],
    pmPresets: [],
    pmUnreadTotal: 0,
    appSources: [],
    weixinStatus: null,
    activeTab: 'video',
    settings: {},
    presets: [],
    favFolders: [],
    channels: [],
    catalog: [],
    smtpPresets: {},
    logs: [],
    auth: null,
    cooldown: null,
    cooldownUntil: 0,
    network: {},
    lastPoll: null,
    scanBusy: false,
    scanAllRunning: false,

    filter: 'watching',
    query: '',
    selectedKey: null,
    detail: null,
    detailLoading: false,
    detailError: '',
    detailToken: 0,
    tlFilter: 'all',
    baseOpen: null,
    expanded: new Set(),

    noteTimer: null,
    notePending: null, // { key, value }

    drawer: null,
    fav: { synced: false, searching: false, users: null, searchErr: '', loading: false, loadErr: '', busy: new Set(), syncing: false, lastQuery: '' },
    nt: { picking: false, showMore: false, editing: null, busy: new Set() },

    lb: null,
    menuActions: [],
  };

  const el = {
    app: $('#app'),
    videoMain: $('#video-main'),
    pmMain: $('#pm-main'),
    appsMain: $('#apps-main'),
    modeTabs: $('#mode-tabs'),
    videoTabBadge: $('#video-tab-badge'),
    pmTabBadge: $('#pm-tab-badge'),
    appsTabBtn: $('#apps-tab-btn'),
    appsTabBadge: $('#apps-tab-badge'),
    pasteForm: $('#paste-form'),
    pasteInput: $('#paste-input'),
    pasteKind: $('#paste-kind'),
    pasteGo: $('#paste-go'),
    authBtn: $('#auth-btn'),
    themeBtn: $('#theme-btn'),
    notifyDot: $('#notify-dot'),
    banners: $('#banners'),
    seg: $('#filter-seg'),
    search: $('#list-search'),
    scanAllBtn: $('#scan-all-btn'),
    listScroll: $('#list-scroll'),
    tlist: $('#tlist'),
    listFoot: $('#list-foot'),
    detailPane: $('#detail-pane'),
    drawer: $('#drawer'),
    scrim: $('#drawer-scrim'),
    modalLayer: $('#modal-layer'),
    modal: $('#modal'),
    lightbox: $('#lightbox'),
    popmenu: $('#popmenu'),
  };

  // =========================================================
  // 初始化数据
  // =========================================================
  async function loadBoot({ silent = false } = {}) {
    try {
      const b = await api('/api/bootstrap', { timeout: 15000 });
      applyBoot(b);
      if (S.offline) { S.offline = false; renderBanners(); }
      return true;
    } catch (e) {
      if (!S.loaded) {
        S.bootError = e.message;
        renderAll();
      } else if (e.offline) {
        S.offline = true;
        renderBanners();
      } else if (!silent) {
        toast(e.message, 'err');
      }
      return false;
    }
  }

  function applyBoot(b) {
    const first = !S.loaded;
    const prevSel = S.selectedKey ? S.targets.find((t) => t.target_key === S.selectedKey) : null;
    S.loaded = true;
    S.bootError = '';
    S.version = b.version || '';
    S.isAndroid = b.service === 'perch-android-v2';
    if (S.isAndroid) el.pasteInput.placeholder = '粘贴 B 站视频链接或 BV 号';
    if (first) setTimeout(() => updateApp('auto'), 0);
    S.dataDir = b.data_dir || '';
    S.targets = Array.isArray(b.targets) ? b.targets : [];
    S.pmRules = Array.isArray(b.pm_rules) ? b.pm_rules : [];
    S.pmPresets = Array.isArray(b.pm_presets) ? b.pm_presets : [];
    S.pmUnreadTotal = Number(b.pm_unread_total) || 0;
    S.appSourcesAvailable = b.app_sources_available !== false;
    S.appSources = Array.isArray(b.app_sources) ? b.app_sources : [];
    S.weixinStatus = b.weixin_status || null;
    S.settings = b.settings || {};
    S.presets = Array.isArray(b.presets) ? b.presets : [];
    S.favFolders = Array.isArray(b.fav_folders) ? b.fav_folders : [];
    S.syncedFolders = b.synced_folders || S.favFolders.filter(f => f.enabled);
    S.channels = Array.isArray(b.notify_channels) ? b.notify_channels : [];
    S.catalog = Array.isArray(b.channel_catalog) ? b.channel_catalog : [];
    S.smtpPresets = b.smtp_presets || {};
    S.logs = Array.isArray(b.notify_logs) ? b.notify_logs : [];
    if (b.auth) S.auth = b.auth;
    S.cooldown = b.cooldown || null;
    S.cooldownUntil = S.cooldown && S.cooldown.active ? Date.now() + (Number(S.cooldown.remaining_sec) || 0) * 1000 : 0;
    S.network = b.network || {};
    S.lastPoll = b.last_poll_run || null;
    S.scanBusy = !!b.scan_busy;

    applyTheme(S.settings.theme === 'dark' ? 'dark' : 'light', false);

    if (first) {
      const watching = S.targets.filter((t) => t.status === 'watching').length;
      if (!watching && S.targets.length) S.filter = 'all';
      if (!b.auth) scheduleAuthProbe();
      renderAll();
      handleFocusParam();
      window.chrome?.webview?.postMessage('perch-ready');
      return;
    }

    renderTopbar();
    renderBanners();
    renderList();
    renderListFoot();
    if (window.PerchPM && window.PerchPM.onBootUpdate) window.PerchPM.onBootUpdate();
    if (window.PerchApps && window.PerchApps.onBootUpdate) window.PerchApps.onBootUpdate();

    // 选中条目有新动静时，悄悄刷新详情
    if (S.selectedKey) {
      const cur = S.targets.find((t) => t.target_key === S.selectedKey);
      if (!cur) {
        // 条目已被移除
        S.selectedKey = null; S.detail = null; renderDetail();
      } else if (prevSel && (cur.unread_count !== prevSel.unread_count || cur.last_signal_at !== prevSel.last_signal_at ||
        cur.last_checked_at !== prevSel.last_checked_at || cur.status !== prevSel.status)) {
        reloadDetailQuietly();
      }
    }
  }

  let authProbeTries = 0;
  function scheduleAuthProbe() {
    if (authProbeTries > 5) return;
    authProbeTries += 1;
    setTimeout(async () => {
      try {
        const r = await api('/api/auth', { timeout: 15000 });
        if (r.auth) { S.auth = r.auth; renderTopbar(); renderBanners(); return; }
      } catch (e) { /* 静默 */ }
      scheduleAuthProbe();
    }, 2500);
  }

  function renderAll() {
    renderTopbar();
    renderBanners();
    renderList();
    renderListFoot();
    if (window.PerchPM && window.PerchPM.onBootUpdate) window.PerchPM.onBootUpdate();
    if (window.PerchApps && window.PerchApps.onBootUpdate) window.PerchApps.onBootUpdate();
    renderDetail();
  }

  // =========================================================
  // 主题
  // =========================================================
  function applyTheme(t, save) {
    document.documentElement.setAttribute('data-theme', t);
    try { localStorage.setItem('perch.theme', t); } catch (e) { /* ignore */ }
    el.themeBtn.innerHTML = icon(t === 'dark' ? 'sun' : 'moon');
    el.themeBtn.title = t === 'dark' ? '切换到浅色' : '切换到深色';
    if (save) {
      S.settings.theme = t;
      api('/api/settings', { method: 'POST', body: { theme: t } }).catch((e) => toast('主题没保存上：' + e.message, 'err'));
    }
  }

  // =========================================================
  // 顶栏
  // =========================================================
  function guessKind(v) {
    v = String(v || '').trim();
    if (!v) return null;
    if (/t\.bilibili\.com|\/opus\/|\/dynamic\//i.test(v)) return { id: 'dynamic', name: '动态' };
    if (/\/read\/(cv|mobile)|(^|[^a-z])cv\d{3,}/i.test(v)) return { id: 'article', name: '专栏' };
    if (/BV[0-9A-Za-z]{10}|(^|[^a-z])av\d{2,}|\/video\//i.test(v)) return { id: 'video', name: '视频' };
    if (/b23\.tv|bili2233\.cn/i.test(v)) return { id: 'short', name: '短链接' };
    if (/bilibili\.com/i.test(v)) return { id: 'bili', name: 'B 站链接' };
    return { id: 'unknown', name: '不像 B 站链接', warn: true };
  }

  function updatePasteKind() {
    const k = guessKind(el.pasteInput.value);
    if (!k) { el.pasteKind.hidden = true; return; }
    el.pasteKind.hidden = false;
    el.pasteKind.textContent = k.name;
    el.pasteKind.classList.toggle('is-warn', !!k.warn);
  }

  let adding = false;
  async function submitPaste(e) {
    if (e) e.preventDefault();
    if (adding) return;
    const v = el.pasteInput.value.trim();
    if (!v) {
      el.pasteForm.classList.remove('is-shake');
      void el.pasteForm.offsetWidth;
      el.pasteForm.classList.add('is-shake');
      el.pasteInput.focus();
      return;
    }
    adding = true;
    el.pasteGo.classList.add('is-busy');
    el.pasteGo.disabled = true;
    el.pasteInput.disabled = true;
    $('.paste-go-text', el.pasteGo).textContent = '正在添加';
    try {
      const r = await api('/api/targets', { method: 'POST', body: { input: v }, timeout: 120000 });
      el.pasteInput.value = '';
      updatePasteKind();
      const title = (r.target && r.target.title) || r.target_key;
      if (r.already_existed) toast(`这条已经在清单里了，已切回「正在蹲」`, 'ok');
      else toast(`开始蹲：${title}`, 'ok');
      await loadBoot({ silent: true });
      if (S.filter !== 'all' && S.filter !== 'watching') S.filter = 'watching';
      renderList();
      if (r.target) {
        S.selectedKey = r.target_key;
        resetDetailView();
        S.detail = r.target;
        S.detailError = '';
        S.detailLoading = false;
        syncListFromDetail(r.target);
        renderList();
        renderDetail();
        setView('detail');
        scrollItemIntoView(r.target_key, true);
      } else {
        selectTarget(r.target_key, { scroll: true, flash: true });
      }
    } catch (err) {
      toast('没能添加：' + err.message, 'err', 6500);
      el.pasteInput.disabled = false;
      el.pasteInput.focus();
      el.pasteInput.select();
    } finally {
      adding = false;
      el.pasteGo.classList.remove('is-busy');
      el.pasteGo.disabled = false;
      el.pasteInput.disabled = false;
      $('.paste-go-text', el.pasteGo).textContent = '开蹲';
    }
  }

  let lastAuthSig = '';
  function renderTopbar() {
    const a = S.auth;
    const logged = Boolean(a && a.logged_in);
    const sig = logged ? `1|${a.uid || ''}|${a.uname || ''}|${a.face || ''}` : '0';
    if (sig !== lastAuthSig) {
      lastAuthSig = sig;
      if (logged) {
        el.authBtn.classList.add('is-in');
        el.authBtn.title = `已登录：${a.uname || 'UID ' + a.uid}（点击管理）`;
        const face = a.face ? `<img class="avatar" src="${imgUrl(a.face)}" alt="" data-fallback="user">` : icon('user');
        el.authBtn.innerHTML = `${face}<span class="tbtn-label">${esc(a.uname || '已登录')}</span>`;
      } else {
        el.authBtn.classList.remove('is-in');
        el.authBtn.title = '登录 B 站（可选）';
        el.authBtn.innerHTML = `${icon('user')}<span class="tbtn-label">登录 B 站（可选）</span>`;
      }
    }
    const bad = S.channels.some((c) => c.enabled && c.last_error);
    el.notifyDot.hidden = !bad;
    $$('.top-actions [data-drawer]').forEach((b) => b.classList.toggle('is-on', b.dataset.drawer === S.drawer));
    const vidUnread = S.targets.reduce((acc, t) => acc + (Number(t.unread_count) || 0), 0);
    if (el.videoTabBadge) {
      el.videoTabBadge.textContent = vidUnread > 0 ? (vidUnread > 99 ? '99+' : String(vidUnread)) : '';
      el.videoTabBadge.classList.toggle('has', vidUnread > 0);
    }
    if (el.pmTabBadge) {
      el.pmTabBadge.textContent = S.pmUnreadTotal > 0 ? (S.pmUnreadTotal > 99 ? '99+' : String(S.pmUnreadTotal)) : '';
      el.pmTabBadge.classList.toggle('has', S.pmUnreadTotal > 0);
    }
    const appSources = Array.isArray(S.appSources) ? S.appSources : [];
    const hasApps = appSources.length > 0;
    if (el.appsTabBtn) el.appsTabBtn.hidden = !hasApps;
    if (el.appsTabBadge) {
      const appUnread = appSources.reduce((acc, s) => {
        if (!s || s.status === 'revoked' || s.state === 'revoked') return acc;
        return acc + (Number(s.unread) || 0);
      }, 0);
      el.appsTabBadge.textContent = appUnread > 0 ? (appUnread > 99 ? '99+' : String(appUnread)) : '';
      el.appsTabBadge.classList.toggle('has', appUnread > 0);
    }
    $$('.mode-tab', el.modeTabs).forEach((b) => {
      const on = b.dataset.tab === S.activeTab;
      b.classList.toggle('is-on', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
    });
  }

  function switchTab(tab) {
    const hasApps = Array.isArray(S.appSources) && S.appSources.length > 0;
    const next = tab === 'pm' ? 'pm' : (tab === 'apps' && hasApps ? 'apps' : 'video');
    S.activeTab = next;
    document.body.classList.toggle('tab-non-video', next !== 'video');
    renderBanners();
    if (el.videoMain) el.videoMain.hidden = next !== 'video';
    if (el.pmMain) el.pmMain.hidden = next !== 'pm';
    if (el.appsMain) el.appsMain.hidden = next !== 'apps';
    if (el.pasteForm) el.pasteForm.style.visibility = next === 'video' ? '' : 'hidden';
    renderTopbar();
    if (next === 'pm' && window.PerchPM && window.PerchPM.render) window.PerchPM.render();
    if (next === 'apps' && window.PerchApps) {
      if (window.PerchApps.onTabEnter) window.PerchApps.onTabEnter();
      else if (window.PerchApps.render) window.PerchApps.render();
    }
  }

  // =========================================================
  // 提示条
  // =========================================================
  function renderBanners() {
    const out = [];
    const u = S.release;
    if (S.activeTab !== 'pm' && u && !u.off && u.newer && !u.ignored) {
      out.push('<div class="banner app-release">'+icon('refresh')+'<span class="banner-text">Perch <b>v'+esc(u.latest)+'</b> 已发布</span><button type="button" class="btn btn-sm" data-action="open-drawer" data-drawer="settings">查看更新</button></div>');
    }
    if (S.offline) {
      out.push(`<div class="banner is-danger">${icon('alert')}<span class="banner-text">暂时连不上 Perch 本地服务，正在自动重试…</span><button class="btn btn-sm" data-action="retry-boot">重试</button></div>`);
    }
    if (S.cooldownUntil && S.cooldownUntil > Date.now()) {
      out.push(`<div class="banner is-warn">${icon('pause')}<span class="banner-text">B 站暂时限制了访问频率，Perch 先歇一会儿，<b id="cd-left">${esc(cooldownLeftText())}</b>自动继续检查。不用做任何操作。</span></div>`);
    }
    if (S.loaded && S.settings.scheduler_paused) {
      out.push(`<div class="banner">${icon('pause')}<span class="banner-text">自动检查已暂停，新动静不会自己提醒你。</span><button class="btn btn-sm" data-action="resume-scheduler">恢复自动检查</button></div>`);
    }
    if (S.auth && S.auth.expired && S.auth.error) {
      out.push(`<div class="banner">${icon('user')}<span class="banner-text">B 站登录已过期，已自动切回免登录模式，照常可用。</span><button class="btn btn-sm" data-action="open-login">重新扫码</button></div>`);
    }
    el.banners.innerHTML = out.join('');
  }

  function cooldownLeftText() {
    const left = Math.max(0, Math.round((S.cooldownUntil - Date.now()) / 1000));
    if (left >= 120) return `约 ${Math.ceil(left / 60)} 分钟后`;
    if (left >= 60) return '约 1 分钟后';
    return `${left} 秒后`;
  }

  setInterval(() => {
    if (!S.cooldownUntil) return;
    if (S.cooldownUntil <= Date.now()) {
      S.cooldownUntil = 0;
      renderBanners();
      return;
    }
    const n = $('#cd-left');
    if (n) n.textContent = cooldownLeftText();
  }, 1000);

  // =========================================================
  // 左侧清单
  // =========================================================
  function filteredTargets() {
    const q = S.query.trim().toLowerCase();
    return S.targets.filter((t) => {
      if (S.filter === 'watching' && t.status !== 'watching') return false;
      if (S.filter === 'found' && t.status !== 'found') return false;
      if (S.filter === 'unread' && !(Number(t.unread_count) > 0)) return false;
      if (q) {
        const hay = `${t.title || ''} ${t.author || ''} ${t.watch_note || ''} ${t.target_key || ''} ${t.source_fav_name || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function renderSegCounts() {
    const c = {
      watching: S.targets.filter((t) => t.status === 'watching').length,
      unread: S.targets.filter((t) => Number(t.unread_count) > 0).length,
      found: S.targets.filter((t) => t.status === 'found').length,
      all: S.targets.length,
    };
    $$('button', el.seg).forEach((b) => {
      const f = b.dataset.filter;
      b.classList.toggle('is-on', f === S.filter);
      b.setAttribute('aria-selected', f === S.filter ? 'true' : 'false');
      const em = $('em', b);
      em.textContent = S.loaded && c[f] ? String(c[f]) : '';
      em.classList.toggle('has', f === 'unread' && c.unread > 0);
    });
  }

  function itemHTML(t) {
    const type = TYPE[t.target_type] || TYPE.video;
    const cover = t.cover_url
      ? `<img src="${imgUrl(t.cover_url)}" alt="" loading="lazy" data-fallback="${type.icon}">`
      : icon(type.icon);
    const unread = Number(t.unread_count) > 0 ? `<span class="badge" title="${t.unread_count} 条新动静">${t.unread_count > 99 ? '99+' : t.unread_count}</span>` : '';
    const statusTag = t.status === 'found' ? '<span class="tag tag-found">已蹲到</span>' : t.status === 'paused' ? '<span class="tag tag-paused">已暂停</span>' : '';
    const time = t.last_signal_at ? `<span class="t-time" title="最近一次动静 ${esc(fullDate(t.last_signal_at))}">${esc(relTime(t.last_signal_at))}</span>` : '';
    const err = t.last_error ? `<span class="t-err" title="上次检查出错：${esc(t.last_error)}">${icon('alert')}</span>` : '';
    const cls = ['titem'];
    if (t.target_key === S.selectedKey) cls.push('is-sel');
    if (Number(t.unread_count) > 0) cls.push('has-unread');
    if (t.status === 'paused') cls.push('is-paused');
    return `<li class="${cls.join(' ')}" data-key="${esc(t.target_key)}" tabindex="0">
      <div class="t-cover">${cover}</div>
      <div class="t-body">
        <div class="t-title">${esc(t.title || t.target_key)}</div>
        <div class="t-meta"><span class="tag ${type.cls}">${type.name}</span>${statusTag}<span class="t-up">${esc(t.author || '')}</span></div>
      </div>
      <div class="t-side">${unread}${time}${err}</div>
    </li>`;
  }

  function renderList() {
    renderSegCounts();
    if (!S.loaded) {
      if (S.bootError) { el.tlist.innerHTML = ''; return; }
      el.tlist.innerHTML = Array.from({ length: 6 }, () =>
        `<li class="sk-item"><div class="sk" style="height:42px"></div><div><div class="sk sk-line" style="width:88%"></div><div class="sk sk-line" style="width:52%"></div></div></li>`).join('');
      return;
    }
    const list = filteredTargets();
    if (!S.targets.length) {
      el.tlist.innerHTML = `<li class="list-empty"><p>清单还是空的</p><p class="muted" style="font-size:.86rem">在上方贴一个链接，或者</p><button class="btn btn-sm" data-action="open-drawer" data-drawer="fav">${icon('star')}从收藏夹导入</button></li>`;
      return;
    }
    if (!list.length) {
      const msg = S.query ? `没有找到包含「${esc(S.query)}」的条目` :
        S.filter === 'unread' ? '暂时没有新动静' :
        S.filter === 'found' ? '还没有标记为「已蹲到」的条目' :
        S.filter === 'watching' ? '没有正在蹲的条目' : '这里还是空的';
      el.tlist.innerHTML = `<li class="list-empty"><p>${msg}</p>${S.filter !== 'all' ? '<button class="btn btn-sm btn-ghost" data-action="set-filter" data-filter="all">看看全部</button>' : ''}</li>`;
      return;
    }
    el.tlist.innerHTML = list.map(itemHTML).join('');
  }

  function renderListFoot() {
    if (!S.loaded) { el.listFoot.innerHTML = ''; return; }
    const st = S.settings;
    let dot = '';
    let text = '';
    if (S.scanAllRunning || S.scanBusy) {
      dot = 'is-busy'; text = '正在检查全部条目…';
    } else if (st.scheduler_paused) {
      dot = 'is-paused'; text = '自动检查已暂停';
    } else {
      const lp = S.lastPoll;
      const last = lp ? (lp.finished_at || lp.started_at) : 0;
      const parts = [];
      if (last) parts.push(`上次检查 ${relTime(last)}`);
      if (S.isAndroid) parts.push('后台检查由安卓系统调度');
      else parts.push(`每 ${st.poll_interval_min || 20} 分钟自动看一次`);
      text = parts.join(' · ');
    }
    el.listFoot.innerHTML = `<i class="dot ${dot}"></i><span title="${esc(text)}">${esc(text)}</span>`;
    el.scanAllBtn.classList.toggle('is-busy', S.scanAllRunning);
    el.scanAllBtn.disabled = S.scanAllRunning;
  }

  function scrollItemIntoView(key, flash) {
    requestAnimationFrame(() => {
      const li = $$('.titem', el.tlist).find((x) => x.dataset.key === key);
      if (!li) return;
      li.scrollIntoView({ block: 'nearest' });
      if (flash) {
        li.classList.remove('is-flash');
        void li.offsetWidth;
        li.classList.add('is-flash');
      }
    });
  }

  function setView(v) { el.app.dataset.view = v; }

  async function scanAll() {
    if (S.scanAllRunning) return;
    S.scanAllRunning = true;
    renderListFoot();
    try {
      const r = await api('/api/scan-all', { method: 'POST', body: { sync_favs: true }, timeout: 600000 });
      if (r.bootstrap) applyBoot(r.bootstrap);
      const n = (r.poll && (r.poll.new_signals || 0)) || 0;
      const skipped = r.poll && r.poll.skipped;
      if (skipped === 'cooldown' || (S.cooldownUntil && S.cooldownUntil > Date.now())) toast('B 站正在限流，稍后会自动继续', 'info');
      else if (r.poll?.failed) toast('有 ' + r.poll.failed + ' 条未查成功，请查看详情后重试', 'err');
      else if (n > 0) toast(`检查完毕，蹲到 ${n} 条新动静`, 'ok');
      else toast('检查完毕，暂时没有新动静', 'ok');
    } catch (e) {
      toast(e.status === 409 ? '已经在检查了，稍等片刻' : '检查没完成：' + e.message, 'err');
    } finally {
      S.scanAllRunning = false;
      renderListFoot();
      if (S.selectedKey) reloadDetailQuietly();
    }
  }

  // =========================================================
  // 右侧详情
  // =========================================================
  function resetDetailView() {
    S.tlFilter = 'all';
    S.baseOpen = null;
    S.expanded = new Set();
  }

  async function selectTarget(key, { scroll = false, flash = false } = {}) {
    if (!key) return;
    flushNote();
    const same = key === S.selectedKey && S.detail && S.detail.target_key === key;
    S.selectedKey = key;
    $$('.titem', el.tlist).forEach((li) => li.classList.toggle('is-sel', li.dataset.key === key));
    setView('detail');
    if (scroll || flash) scrollItemIntoView(key, flash);
    if (same) return;
    resetDetailView();
    S.detail = null;
    S.detailError = '';
    S.detailLoading = true;
    const token = ++S.detailToken;
    const skTimer = setTimeout(() => { if (token === S.detailToken && S.detailLoading) renderDetail(); }, 120);
    try {
      const r = await api(`/api/targets/${enc(key)}`);
      if (token !== S.detailToken) return;
      S.detail = r.target;
      syncListFromDetail(r.target);
    } catch (e) {
      if (token !== S.detailToken) return;
      S.detailError = e.message;
    }
    clearTimeout(skTimer);
    S.detailLoading = false;
    renderDetail();
    el.detailPane.scrollTop = 0;
  }

  async function reloadDetailQuietly() {
    const key = S.selectedKey;
    if (!key) return;
    const ae = document.activeElement;
    if (ae && el.detailPane.contains(ae) && /^(TEXTAREA|INPUT|SELECT)$/.test(ae.tagName)) return;
    try {
      const r = await api(`/api/targets/${enc(key)}`);
      if (key !== S.selectedKey) return;
      setDetail(r.target);
    } catch (e) { /* 静默 */ }
  }

  function syncListFromDetail(d) {
    if (!d) return;
    const t = S.targets.find((x) => x.target_key === d.target_key);
    if (!t) return;
    ['status', 'unread_count', 'new_total_count', 'watch_note', 'title', 'cover_url', 'author', 'last_checked_at', 'last_signal_at',
      'last_error', 'up_only', 'deep_scan', 'monitor_up_dynamics', 'preset_id', 'custom_keywords', 'next_check_at'].forEach((k) => {
      if (d[k] !== undefined) t[k] = d[k];
    });
  }

  function setDetail(d, { keepScroll = true } = {}) {
    if (!d) return;
    if (S.selectedKey && d.target_key !== S.selectedKey) return;
    S.detail = d;
    S.detailError = '';
    syncListFromDetail(d);
    renderList();
    renderDetail({ keepScroll });
  }

  function detailSkeleton() {
    return `<div class="d-skel">
      <div class="d-head"><div class="sk" style="aspect-ratio:16/10;border-radius:10px"></div>
      <div><div class="sk sk-line" style="width:30%"></div><div class="sk" style="height:22px;width:86%;margin:10px 0"></div><div class="sk sk-line" style="width:50%"></div></div></div>
      <div class="sk" style="height:64px;margin-top:28px;border-radius:12px"></div>
      <div class="sk" style="height:120px;margin-top:20px;border-radius:12px"></div>
    </div>`;
  }

  function perchArt() {
    return `<svg class="perch-art" viewBox="80 90 360 320" aria-hidden="true">
      <path class="arc" d="M292 122 A76 76 0 0 1 384 198" fill="none" stroke="var(--accent)" stroke-width="16" stroke-linecap="round"/>
      <path class="arc arc2" d="M298 164 A42 42 0 0 1 344 206" fill="none" stroke="var(--accent)" stroke-width="16" stroke-linecap="round"/>
      <path d="M100 382 Q256 356 420 380" fill="none" stroke="var(--branch)" stroke-width="16" stroke-linecap="round"/>
      <path d="M148 352 C146 254 202 182 282 182 C324 182 354 210 356 248 L392 260 L352 280 C342 330 296 362 232 364 L132 384 Z" fill="var(--surface)" stroke="var(--line-strong)" stroke-width="5"/>
      <path d="M202 292 C230 264 276 266 300 292 C276 322 232 332 194 326 Z" fill="var(--accent)" opacity="0.18"/>
      <circle cx="302" cy="236" r="13" fill="var(--ink)"/>
      <circle cx="306" cy="231" r="4" fill="var(--surface)"/>
    </svg>`;
  }

  function renderDetail(opts = {}) {
    const pane = el.detailPane;
    const keep = opts.keepScroll ? pane.scrollTop : 0;

    if (!S.loaded) {
      if (S.bootError) {
        pane.innerHTML = `<div class="state"><div class="state-inner">
          ${icon('alert', 'state-ico is-err')}
          <h2>Perch 本地服务没有响应</h2>
          <p>${esc(S.bootError)}</p>
          <p class="muted" style="font-size:.86rem">如果刚刚启动，等几秒再点重试；托盘里的 Perch 图标右键可以重启服务。</p>
          <div class="acts"><button class="btn btn-primary" data-action="retry-boot">${icon('refresh')}重试</button></div>
        </div></div>`;
      } else {
        pane.innerHTML = detailSkeleton();
      }
      return;
    }

    if (!S.targets.length && !S.selectedKey) {
      pane.innerHTML = `<div class="state"><div class="state-inner">
        ${perchArt()}
        <h2>把 B 站链接贴到上面，按回车就开始蹲</h2>
        <p>UP 主补发链接、改置顶、改简介、更新分P或发新动态，Perch 都会第一时间弹窗告诉你。</p>
        <ul class="howto">
          <li><span class="n">1</span><span>复制视频、动态或专栏的链接（BV 号、b23.tv 短链都行）</span></li>
          <li><span class="n">2</span><span>点一下顶部输入框，粘贴后按回车</span></li>
          <li><span class="n">3</span><span>剩下的交给 Perch，有动静会在屏幕右下角提醒你</span></li>
        </ul>
        <div class="acts">
          <button class="btn btn-primary" data-action="focus-paste">${icon('link')}去粘贴链接</button>
          <button class="btn" data-action="open-drawer" data-drawer="fav">${icon('star')}搜昵称同步公开收藏夹</button>
        </div>
      </div></div>`;
      return;
    }

    if (!S.selectedKey) {
      const unread = S.targets.filter((t) => Number(t.unread_count) > 0).length;
      pane.innerHTML = `<div class="state"><div class="state-inner">
        ${perchArt()}
        <h2>${unread ? `有 ${unread} 条内容蹲到了新动静` : '一切安静，Perch 正替你看着'}</h2>
        <p>${unread ? '在左边点开带红色数字的条目看看吧。' : '从左边选一条，就能看到它的评论、置顶和链接。'}</p>
        ${unread ? '<div class="acts"><button class="btn" data-action="set-filter" data-filter="unread">只看有更新的</button></div>' : ''}
      </div></div>`;
      return;
    }

    if (S.detailLoading && !S.detail) { pane.innerHTML = detailSkeleton(); return; }

    if (S.detailError && !S.detail) {
      pane.innerHTML = `<div class="state"><div class="state-inner">
        ${icon('alert', 'state-ico is-err')}
        <h2>这条内容没能打开</h2>
        <p>${esc(S.detailError)}</p>
        <div class="acts"><button class="btn btn-primary" data-action="reload-detail">${icon('refresh')}重试</button>
        <button class="btn btn-ghost back-btn" data-action="back">返回清单</button></div>
      </div></div>`;
      return;
    }

    const d = S.detail;
    if (!d) { pane.innerHTML = ''; return; }
    pane.innerHTML = `<div class="detail">${detailHTML(d)}</div>`;
    if (keep) pane.scrollTop = keep;
  }

  function detailHTML(d) {
    const type = TYPE[d.target_type] || TYPE.video;
    const stat = d.stat || {};
    const cover = d.cover_url
      ? `<button class="d-cover" data-action="view-cover" title="看大图"><img src="${imgUrl(d.cover_url)}" alt="" data-fallback="${type.icon}"></button>`
      : `<div class="d-cover no-img">${icon(type.icon)}</div>`;
    const tags = [`<span class="tag ${type.cls}">${type.name}</span>`];
    if (d.source_type === 'fav' && d.source_fav_name) tags.push(`<span class="tag tag-line">${icon('star', 'ico-sm')}来自收藏夹「${esc(d.source_fav_name)}」</span>`);
    if (d.up_only) tags.push('<span class="tag tag-line">只看 UP</span>');
    if (d.deep_scan) tags.push('<span class="tag tag-line">深度扫描</span>');

    const meta = [];
    if (d.author) meta.push(`<span>UP <b>${esc(d.author)}</b></span>`);
    if (d.pubdate) meta.push(`<span title="${esc(fullDate(d.pubdate))}">发布于 ${esc(relTime(d.pubdate))}</span>`);
    if (stat.view) meta.push(`<span>${d.target_type === 'article' ? '阅读' : '播放'} ${fmtNum(stat.view)}</span>`);
    if (stat.reply) meta.push(`<span>评论 ${fmtNum(stat.reply)}</span>`);
    const checkParts = [];
    if (d.last_checked_at) checkParts.push(`上次检查 ${relTime(d.last_checked_at)}`);
    if (d.status === 'watching' && d.next_check_at && !S.settings.scheduler_paused) checkParts.push(`下次${untilTime(d.next_check_at)}`);
    if (checkParts.length) meta.push(`<span>${esc(checkParts.join(' · '))}</span>`);

    const statusSeg = ['watching', 'found', 'paused'].map((s) =>
      `<button type="button" data-action="set-status" data-status="${s}" class="${d.status === s ? 'is-on' : ''}">${STATUS[s]}</button>`).join('');

    const errBox = d.last_error ? `<div class="d-err">${icon('alert')}<span>上次检查没成功：${esc(d.last_error)}</span><button class="btn btn-sm" data-action="scan-one">再试一次</button></div>` : '';

    return `
      <button class="btn btn-ghost btn-sm back-btn" data-action="back">${icon('back')}返回清单</button>
      <div class="d-head">
        ${cover}
        <div class="d-info">
          <div class="d-tags">${tags.join('')}</div>
          <h1 class="d-title"><a href="#" data-action="open-url" data-url="${esc(d.jump_url || '')}" title="在浏览器打开">${esc(d.title || d.target_key)}</a></h1>
          <div class="d-meta">${meta.join('')}</div>
          <div class="d-actions">
            <button class="btn btn-primary" data-action="scan-one">${icon('refresh')}立即检查</button>
            <div class="status-seg" role="group" aria-label="状态">${statusSeg}</div>
            <button class="btn btn-copy" data-action="copy-summary" title="复制摘要：把标题、链接、提取码和 UP 主回复整理成一段文字">${icon('copy')}<span class="opt-label">复制摘要</span></button>
            <button class="icon-btn" data-action="detail-menu" title="更多">${icon('more')}</button>
          </div>
        </div>
      </div>
      ${errBox}
      ${noteHTML(d)}
      ${resourcesHTML(d)}
      ${timelineHTML(d)}
      ${descHTML(d)}
      ${optionsHTML(d)}
    `;
  }

  function noteHTML(d) {
    const val = S.notePending && S.notePending.key === d.target_key ? S.notePending.value : (d.watch_note || '');
    return `<section class="sec">
      <div class="note-wrap">
        <textarea class="note" id="note" rows="1" maxlength="400" placeholder="写点备注，比如「等 UP 发配布链接」「蹲第二期」…（自动保存）">${esc(val)}</textarea>
        <span class="note-state" id="note-state"></span>
      </div>
    </section>`;
  }

  function resourcesHTML(d) {
    const res = Array.isArray(d.resources) ? d.resources : [];
    if (!res.length) return '';
    const LIMIT = 4;
    const showAll = S.expanded.has('__res') || res.length <= LIMIT + 1;
    const rows = res.slice(0, showAll ? res.length : LIMIT).map((r, i) => {
      const k = String(r.kind || 'link');
      const isCode = k === 'code';
      const from = r.is_up ? 'UP 主' : (r.source_author || '');
      const fromText = [from ? `来自 ${from}` : '', r.source_ts ? relTime(r.source_ts) : ''].filter(Boolean).join(' · ');
      const jumpUrl = r.url || r.source_jump_url || '';
      const jumpTitle = r.url ? '在浏览器打开链接' : '去 B 站原评论查看上下文';
      const showExcerpt = r.source_excerpt && (k === 'contact' || k === 'code');
      return `<li class="res">
        <span class="tag res-kind k-${esc(k)}">${esc(r.label || '链接')}</span>
        <div class="res-main">
          <span class="res-val ${isCode ? 'is-code' : 'mono'}" title="${esc(r.value)}">${esc(r.value)}</span>
          ${showExcerpt ? `<span class="res-excerpt" title="${esc(r.source_excerpt)}">原话：「${esc(r.source_excerpt)}」</span>` : ''}
          ${fromText ? `<span class="res-from">${esc(fromText)}</span>` : ''}
        </div>
        <div class="res-ops">
          <button class="icon-btn" data-action="copy-res" data-i="${i}" title="复制">${icon('copy')}</button>
          ${jumpUrl ? `<button class="icon-btn" data-action="open-url" data-url="${esc(jumpUrl)}" title="${esc(jumpTitle)}">${icon('external')}</button>` : ''}
        </div>
      </li>`;
    }).join('');
    return `<section class="sec">
      <div class="sec-head">
        <h3 class="sec-title">已找到的链接与提取码 <small>${res.length} 项</small></h3>
        <span class="spacer"></span>
        <button class="btn btn-sm btn-ghost" data-action="copy-all-res">${icon('copy')}全部复制</button>
      </div>
      <div class="paper"><ul class="res-list">${rows}</ul>
      ${res.length > LIMIT + 1 ? `<button type="button" class="res-more" data-action="expand" data-id="__res">${showAll ? '收起' : `还有 ${res.length - LIMIT} 项，展开全部`}</button>` : ''}</div>
    </section>`;
  }

  function sigCat(s) { const c = CH[s.channel]; return c ? c.cat : 'c-clue'; }

  function timelineHTML(d) {
    const sigs = Array.isArray(d.signals) ? d.signals : [];
    const counts = {};
    CATS.forEach((c) => { counts[c.id] = c.id === 'all' ? sigs.length : sigs.filter((s) => c.ch.includes(s.channel)).length; });
    if (S.tlFilter !== 'all' && !counts[S.tlFilter]) S.tlFilter = 'all';
    const cat = CATS.find((c) => c.id === S.tlFilter) || CATS[0];
    const pass = (s) => cat.id === 'all' || cat.ch.includes(s.channel);
    const fresh = sigs.filter((s) => !s.is_baseline && pass(s));
    const base = sigs.filter((s) => s.is_baseline && pass(s));
    const baseOpen = S.baseOpen == null ? fresh.length === 0 : S.baseOpen;
    const unread = sigs.filter((s) => !s.is_baseline && !s.is_read).length;

    const catBtns = CATS.map((c) => {
      const dot = c.cls ? `<i class="cdot ${c.cls}" style="background:var(--node)"></i>` : '';
      const dis = c.id !== 'all' && !counts[c.id];
      return `<button type="button" class="cat ${c.id === cat.id ? 'is-on' : ''}" data-action="tl-filter" data-cat="${c.id}" ${dis ? 'disabled' : ''}>${dot}${c.name}<em>${counts[c.id] || ''}</em></button>`;
    }).join('');

    let body = '';
    if (!sigs.length) {
      body = `<div class="tl-empty">${d.last_checked_at ? '还没蹲到任何动静。Perch 会按时帮你看着，有了第一时间提醒你。' : '正在做第一次检查，稍等一下…'}</div>`;
    } else {
      if (fresh.length) body += `<div class="timeline">${fresh.map(sigHTML).join('')}</div>`;
      else body += `<div class="tl-empty">${cat.id === 'all' ? '开蹲之后还没有新动静，有了会第一时间提醒你。' : '这一类暂时没有新动静。'}</div>`;
      if (base.length) {
        body += `<button type="button" class="base-toggle ${baseOpen ? 'is-open' : ''}" data-action="toggle-base">${icon('chevron')}开蹲时就已经有的内容（${base.length}）</button>`;
        if (baseOpen) body += `<div class="timeline">${base.map(sigHTML).join('')}</div>`;
      }
    }

    return `<section class="sec">
      <div class="sec-head">
        <h3 class="sec-title">动静 ${unread ? `<small>${unread} 条未读</small>` : ''}</h3>
        <span class="spacer"></span>
        ${unread ? `<button class="btn btn-sm btn-ghost" data-action="read-all">${icon('check')}全部标为已读</button>` : ''}
      </div>
      <div class="cats" role="tablist">${catBtns}</div>
      ${body}
    </section>`;
  }

  function linkify(text) {
    const s = String(text || '');
    const re = /https?:\/\/[^\s<>"'，。；！？、）】」』《》]+/g;
    let out = '';
    let last = 0;
    let m;
    while ((m = re.exec(s))) {
      let u = m[0].replace(/[.,;:!?)]+$/, '');
      out += esc(s.slice(last, m.index));
      out += `<a href="#" data-action="open-url" data-url="${esc(u)}">${esc(u)}</a>`;
      last = m.index + u.length;
      re.lastIndex = last;
    }
    out += esc(s.slice(last));
    return out;
  }

  function sigImages(s) {
    const arr = Array.isArray(s.images) ? s.images : [];
    return arr.map((x) => (typeof x === 'string' ? x : (x && (x.url || x.src || x.img_src)) || '')).filter(Boolean);
  }

  function clueChips(s) {
    const c = s.clues || {};
    const chips = [];
    (c.extract_codes || []).forEach((v) => chips.push(`<button type="button" class="chip" data-action="copy" data-text="${esc(v)}" title="点一下复制">提取码 <b>${esc(v)}</b>${icon('copy')}</button>`));
    const linkKinds = [['github_urls', 'GitHub'], ['netdisk_urls', '网盘'], ['gitee_urls', 'Gitee'], ['hf_urls', 'HuggingFace'], ['other_urls', '外链']];
    linkKinds.forEach(([k, label]) => (c[k] || []).forEach((u) => {
      if (chips.length < 8) chips.push(`<button type="button" class="chip" data-action="open-url" data-url="${esc(u)}" title="${esc(u)}">${label} <span>${esc(u.replace(/^https?:\/\//, ''))}</span>${icon('external')}</button>`);
    }));
    (c.shorthand_repos || []).forEach((r) => chips.push(`<button type="button" class="chip" data-action="open-url" data-url="https://github.com/${esc(r)}">仓库 <span>${esc(r)}</span>${icon('external')}</button>`));
    (c.contacts || []).forEach((v) => chips.push(`<button type="button" class="chip" data-action="copy" data-text="${esc(v)}">留号 <span>${esc(v)}</span>${icon('copy')}</button>`));
    (c.cvids || []).forEach((v) => chips.push(`<button type="button" class="chip" data-action="open-url" data-url="https://www.bilibili.com/read/${esc(v)}">专栏 <span>${esc(v)}</span>${icon('external')}</button>`));
    const kws = (c.matched_keywords || []).slice(0, 6);
    let out = chips.length ? `<div class="clue-chips">${chips.slice(0, 10).join('')}</div>` : '';
    if (kws.length) out += `<div class="kw">提到了：${kws.map(esc).join('、')}</div>`;
    return out;
  }

  function sigHTML(s) {
    const ch = CH[s.channel] || { label: '新动静', icon: 'bell', cat: 'c-clue' };
    const unread = !s.is_baseline && !s.is_read;
    const cls = ['sig', ch.cat];
    if (unread) cls.push('is-unread');
    if (s.is_baseline) cls.push('is-baseline');

    const author = s.author_name ? `<span class="sig-author">${esc(s.author_name)}${s.is_up ? '<i class="up-mark">UP</i>' : ''}</span>` : '';
    const time = s.source_ts ? `<span class="sig-time" title="${esc(fullDate(s.source_ts))}">${esc(relTime(s.source_ts))}</span>` : '';
    const newMark = unread ? '<span class="new-mark">新</span>' : '';

    const parent = s.parent_content ? `<div class="sig-parent">回复 <b>${esc(s.parent_author || '')}</b>：${esc(s.parent_content)}</div>` : '';
    // 后台标题多为通用描述（如「UP 主发了新评论」），只有带具体信息时才显示
    const showTitle = s.title && /[《：:]/.test(s.title) && !(s.content && s.content.startsWith(s.title));
    const title = showTitle ? `<p class="sig-title">${esc(s.title)}</p>` : '';

    let diff = '';
    const hasDiff = (s.diff_before || s.diff_after) && ['pinned_changed', 'desc_changed', 'pinned_removed'].includes(s.channel);
    if (hasDiff) {
      diff = `<div class="diff">
        <div class="diff-col diff-before"><h5>修改前</h5>${s.diff_before ? linkify(s.diff_before) : '<span class="diff-empty">（空）</span>'}</div>
        <div class="diff-col diff-after"><h5>修改后</h5>${s.diff_after ? linkify(s.diff_after) : '<span class="diff-empty">（已清空）</span>'}</div>
      </div>`;
    }

    let content = '';
    if (s.content && !hasDiff) {
      const long = s.content.length > 360 || (s.content.match(/\n/g) || []).length > 7;
      const open = S.expanded.has(s.id);
      content = `<div class="sig-content ${long && !open ? 'is-clamped' : ''}">${linkify(s.content)}</div>`;
      if (long) content += `<button type="button" class="linkish expand-btn" data-action="expand" data-id="${s.id}">${open ? '收起' : '展开全文'}</button>`;
    }

    const imgs = sigImages(s);
    const thumbs = imgs.length ? `<div class="thumbs">${imgs.map((u, i) =>
      `<button type="button" class="thumb" data-action="view-img" data-sig="${s.id}" data-i="${i}" title="看大图"><img src="${imgUrl(u)}" alt="评论配图" loading="lazy" data-fallback="image"></button>`).join('')}</div>` : '';

    const foot = [];
    if (unread) foot.push(`<button class="btn btn-sm btn-ghost" data-action="read-sig" data-id="${s.id}">${icon('check')}标为已读</button>`);
    if (s.jump_url) foot.push(`<button class="btn btn-sm" data-action="open-url" data-url="${esc(s.jump_url)}">去 B 站看${icon('external')}</button>`);

    return `<article class="${cls.join(' ')}" data-sig="${s.id}">
      <span class="sig-node"></span>
      <div class="sig-head"><span class="sig-kind">${icon(ch.icon)}${ch.label}</span>${author}${newMark}${time}</div>
      ${title}${parent}${diff}${content}${thumbs}${clueChips(s)}
      ${foot.length ? `<div class="sig-foot">${foot.join('')}</div>` : ''}
    </article>`;
  }

  function descHTML(d) {
    const txt = String(d.description || '').trim();
    if (txt.length <= 2 || d.target_type === 'article') return '';
    const label = d.target_type === 'dynamic' ? '动态正文' : '简介';
    const long = txt.length > 140 || (txt.match(/\n/g) || []).length > 2;
    const open = S.expanded.has('__desc');
    return `<section class="sec">
      <div class="sec-head"><h3 class="sec-title">${label}</h3></div>
      <div class="paper"><div class="desc ${long && !open ? 'is-clamped' : ''}">${linkify(txt)}</div>
      ${long ? `<div style="padding:0 14px 10px"><button type="button" class="linkish expand-btn" data-action="expand" data-id="__desc">${open ? '收起' : '展开全部'}</button></div>` : ''}</div>
    </section>`;
  }

  function presetOptions(selected, withDefault) {
    const def = S.presets.find((p) => p.id === S.settings.default_preset);
    let out = withDefault ? `<option value="" ${!selected ? 'selected' : ''}>跟随全局设置${def ? `（${esc(def.name)}）` : ''}</option>` : '';
    out += S.presets.map((p) => `<option value="${esc(p.id)}" ${p.id === selected ? 'selected' : ''}>${esc(p.name)}</option>`).join('');
    return out;
  }

  function optionsHTML(d) {
    const sw = (field, on) => `<button type="button" class="switch" role="switch" aria-checked="${on ? 'true' : 'false'}" data-action="toggle-target" data-field="${field}"></button>`;
    const preset = S.presets.find((p) => p.id === d.preset_id);
    const presetDesc = preset ? preset.desc : '按全局设置里的关键词判断评论里有没有你要的东西';
    return `<section class="sec">
      <details class="fold paper" ${S.optsOpen ? 'open' : ''} id="opts-fold">
        <summary style="padding:12px 16px">${icon('chevron', 'chev')}<span class="sec-title" style="font-size:.95rem">这条的蹲法</span><span class="sec-note">只看 UP、深度扫描、关键词场景</span></summary>
        <div class="opts" style="border-top:1px solid var(--line)">
          <div class="opt"><div class="opt-text"><div class="opt-title">只盯 UP 主，屏蔽路人评论</div><div class="opt-desc">默认除了 UP 主，也会顺手抓热心网友在评论区补发的网盘或开源链接；打开后就彻底屏蔽所有路人评论，只看 UP 主本人</div></div>${sw('up_only', d.up_only)}</div>
          <div class="opt"><div class="opt-text"><div class="opt-title">深度扫描</div><div class="opt-desc">连楼中楼也逐条翻看，适合评论很多的视频，检查会慢一点</div></div>${sw('deep_scan', d.deep_scan)}</div>
          <div class="opt"><div class="opt-text"><div class="opt-title">同时关注 UP 主动态</div><div class="opt-desc">UP 主发新动态时也提醒你；关掉就暂停监听这位 UP 的动态</div></div>${sw('monitor_up_dynamics', d.monitor_up_dynamics)}</div>
          <div class="opt"><div class="opt-text"><div class="opt-title">关键词场景</div><div class="opt-desc">${esc(presetDesc)}</div></div>
            <select class="select" data-action="target-preset">${presetOptions(d.preset_id, true)}</select></div>
          <div class="opt opt-col"><div class="opt-text"><div class="opt-title">只认这些关键词（可选）</div><div class="opt-desc">填了就只按这些词判断，多个词用逗号隔开；留空则按上面的场景</div></div>
            <input class="input" id="target-kw" maxlength="500" placeholder="例如：配布, 网盘, 提取码" value="${esc(d.custom_keywords || '')}"></div>
        </div>
      </details>
    </section>`;
  }

  // ---- 备注自动保存 ----
  function setNoteState(text, kind) {
    const n = $('#note-state');
    if (!n) return;
    n.textContent = text;
    n.className = 'note-state' + (kind ? ` is-${kind}` : '');
  }

  function onNoteInput(e) {
    if (!S.detail) return;
    S.notePending = { key: S.detail.target_key, value: e.target.value };
    setNoteState('正在输入…');
    clearTimeout(S.noteTimer);
    S.noteTimer = setTimeout(flushNote, 800);
  }

  async function flushNote() {
    clearTimeout(S.noteTimer);
    const p = S.notePending;
    if (!p) return;
    S.notePending = null;
    if (S.detail && S.detail.target_key === p.key) setNoteState('保存中…');
    try {
      await api(`/api/targets/${enc(p.key)}`, { method: 'PATCH', body: { watch_note: p.value } });
      const t = S.targets.find((x) => x.target_key === p.key);
      if (t) t.watch_note = p.value;
      if (S.detail && S.detail.target_key === p.key) { S.detail.watch_note = p.value; setNoteState('已保存', 'ok'); }
    } catch (err) {
      if (!S.notePending) S.notePending = p;
      if (S.detail && S.detail.target_key === p.key) setNoteState('没保存上', 'err');
      toast('备注没保存上：' + err.message, 'err');
    }
  }

  // ---- 单条操作 ----
  async function patchTarget(body, okMsg) {
    const key = S.selectedKey;
    if (!key) return null;
    try {
      const r = await api(`/api/targets/${enc(key)}`, { method: 'PATCH', body });
      setDetail(r.target);
      if (okMsg) toast(okMsg, 'ok');
      return r.target;
    } catch (e) {
      toast('没改成：' + e.message, 'err');
      renderDetail({ keepScroll: true });
      return null;
    }
  }

  let scanningOne = false;
  async function scanOne(btn) {
    const key = S.selectedKey;
    if (!key || scanningOne) return;
    scanningOne = true;
    $$('[data-action="scan-one"]', el.detailPane).forEach((b) => { b.classList.add('is-busy'); b.disabled = true; });
    try {
      const r = await api(`/api/targets/${enc(key)}/scan`, { method: 'POST', timeout: 180000 });
      if (r.target) setDetail(r.target);
      const n = (r.scan && r.scan.new_signals) || 0;
      toast(n > 0 ? `蹲到 ${n} 条新动静` : '检查完了，暂时没有新动静', 'ok');
    } catch (e) {
      if (e.data && e.data.target) setDetail(e.data.target);
      const msg = (e.data && e.data.scan && e.data.scan.error) || e.message;
      toast('这次没检查成功：' + msg, 'err');
    } finally {
      scanningOne = false;
      $$('[data-action="scan-one"]', el.detailPane).forEach((b) => { b.classList.remove('is-busy'); b.disabled = false; });
      loadBoot({ silent: true });
    }
  }

  async function readAll() {
    const key = S.selectedKey;
    if (!key) return;
    try {
      const r = await api(`/api/targets/${enc(key)}/read-all`, { method: 'POST' });
      setDetail(r.target);
      toast('已全部标为已读', 'ok');
    } catch (e) { toast('没标记成功：' + e.message, 'err'); }
  }

  async function readSig(id) {
    try {
      await api(`/api/signals/${enc(id)}/read`, { method: 'POST', body: { is_read: true } });
      const d = S.detail;
      if (!d) return;
      const s = (d.signals || []).find((x) => String(x.id) === String(id));
      if (s) s.is_read = true;
      d.unread_count = (d.signals || []).filter((x) => !x.is_baseline && !x.is_read).length;
      syncListFromDetail(d);
      renderList();
      renderDetail({ keepScroll: true });
    } catch (e) { toast('没标记成功：' + e.message, 'err'); }
  }

  async function removeTarget() {
    const d = S.detail;
    if (!d) return;
    const ok = await confirmDialog({
      title: '移出清单？',
      body: `「${d.title || d.target_key}」将不再被蹲守，已蹲到的记录也会一起删除。`,
      okText: '移出', danger: true,
    });
    if (!ok) return;
    try {
      await api(`/api/targets/${enc(d.target_key)}`, { method: 'DELETE' });
      S.targets = S.targets.filter((t) => t.target_key !== d.target_key);
      S.selectedKey = null;
      S.detail = null;
      setView('list');
      renderList();
      renderDetail();
      toast('已移出清单', 'ok');
      loadBoot({ silent: true });
    } catch (e) { toast('没移出成功：' + e.message, 'err'); }
  }

  function openDetailMenu(anchor) {
    const d = S.detail;
    if (!d) return;
    openMenu(anchor, [
      { icon: 'external', label: '在 B 站打开', run: () => openUrl(d.jump_url) },
      { icon: 'link', label: '复制链接', run: () => copyText(d.jump_url, '链接已复制') },
      { icon: 'check', label: '全部标为已读', run: readAll },
      { sep: true },
      { icon: 'trash', label: '移出清单', danger: true, run: removeTarget },
    ]);
  }

  // =========================================================
  // 看大图
  // =========================================================
  function openLightbox(urls, i) {
    if (!urls || !urls.length) return;
    S.lb = { urls, i: clamp(i || 0, 0, urls.length - 1) };
    el.lightbox.hidden = false;
    renderLightbox();
  }

  function renderLightbox() {
    const lb = S.lb;
    if (!lb) return;
    const u = lb.urls[lb.i];
    const multi = lb.urls.length > 1;
    el.lightbox.innerHTML = `
      <div class="lb-top">
        <span class="lb-count">${multi ? `${lb.i + 1} / ${lb.urls.length}` : ''}</span>
        <button class="icon-btn" data-action="lb-open" title="用浏览器打开原图">${icon('external')}</button>
        <button class="icon-btn" data-action="lb-close" title="关闭（Esc）">${icon('close')}</button>
      </div>
      <div class="lb-stage" data-action="lb-close-bg">
        <div class="lb-msg" id="lb-msg"><span class="spinner"></span>正在加载原图…</div>
        <img id="lb-img" alt="" hidden>
        ${multi ? `<button class="lb-nav prev" data-action="lb-prev" title="上一张（←）">${icon('back')}</button><button class="lb-nav next" data-action="lb-next" title="下一张（→）">${icon('chevron')}</button>` : ''}
      </div><div></div>`;
    const img = $('#lb-img', el.lightbox);
    img.onload = () => { img.hidden = false; const m = $('#lb-msg', el.lightbox); if (m) m.remove(); };
    img.onerror = () => {
      const m = $('#lb-msg', el.lightbox);
      if (m) m.innerHTML = '原图没能加载出来。<br><button class="btn btn-sm" style="margin-top:10px" data-action="lb-open">用浏览器打开</button>';
    };
    img.src = imgUrl(u, true);
  }

  function closeLightbox() { S.lb = null; el.lightbox.hidden = true; el.lightbox.innerHTML = ''; resumeCardFocus(); }
  function lbStep(n) { if (!S.lb) return; S.lb.i = (S.lb.i + n + S.lb.urls.length) % S.lb.urls.length; renderLightbox(); }

  // =========================================================
  // 小菜单
  // =========================================================
  function openMenu(anchor, items) {
    S.menuActions = items;
    el.popmenu.innerHTML = items.map((it, i) => it.sep ? '<hr>' :
      `<button type="button" data-menu="${i}" class="${it.danger ? 'is-danger' : ''}">${icon(it.icon)}${esc(it.label)}</button>`).join('');
    el.popmenu.hidden = false;
    const r = anchor.getBoundingClientRect();
    const mw = el.popmenu.offsetWidth;
    const mh = el.popmenu.offsetHeight;
    let left = r.right - mw;
    let top = r.bottom + 6;
    if (left < 8) left = 8;
    if (top + mh > window.innerHeight - 8) top = Math.max(8, r.top - mh - 6);
    el.popmenu.style.left = left + 'px';
    el.popmenu.style.top = top + 'px';
  }
  function closeMenu() { el.popmenu.hidden = true; S.menuActions = []; }

  // =========================================================
  // 弹窗：二次确认
  // =========================================================
  let modalKind = null;
  let confirmResolve = null;

  function showModal(kind, html) {
    modalKind = kind;
    el.modal.classList.remove('is-wide');
    el.modal.innerHTML = html;
    el.modalLayer.hidden = false;
  }

  function closeModal() {
    const prevKind = modalKind;
    if (prevKind === 'login') stopQr();
    if (confirmResolve) { const r = confirmResolve; confirmResolve = null; r(false); }
    modalKind = null;
    el.modalLayer.hidden = true;
    el.modal.innerHTML = '';
    if (window.PerchApps && window.PerchApps.onModalClose) window.PerchApps.onModalClose(prevKind);
    resumeCardFocus();
  }

  function confirmDialog({ title, body, okText = '确定', danger = false }) {
    return new Promise((resolve) => {
      if (confirmResolve) confirmResolve(false);
      confirmResolve = resolve;
      showModal('confirm', `
        <div class="modal-head"><h2>${esc(title)}</h2></div>
        <div class="modal-body"><p>${esc(body)}</p>
          <div class="modal-acts">
            <button class="btn" data-action="confirm-no">取消</button>
            <button class="btn ${danger ? 'btn-danger' : 'btn-primary'}" data-action="confirm-yes">${esc(okText)}</button>
          </div>
        </div>`);
      setTimeout(() => { const b = $('[data-action="confirm-yes"]', el.modal); if (b) b.focus(); }, 30);
    });
  }

  function answerConfirm(yes) {
    const r = confirmResolve;
    confirmResolve = null;
    modalKind = null;
    el.modalLayer.hidden = true;
    el.modal.classList.remove('is-wide');
    el.modal.innerHTML = '';
    if (r) r(yes);
    resumeCardFocus();
  }

  // =========================================================
  // 弹窗：扫码登录 B 站（可选）
  // =========================================================
  const QR = { key: '', timer: null, fails: 0, status: '', img: '', msg: '', expireAt: 0, logoutArm: false };

  function stopQr() { clearTimeout(QR.timer); QR.timer = null; QR.key = ''; }

  function openLogin() {
    QR.logoutArm = false;
    if (S.auth && S.auth.logged_in) { renderAccount(); return; }
    startQr();
  }

  function loginShell(inner) {
    return `<div class="modal-head"><h2>登录 B 站（可选）</h2><button class="icon-btn" data-action="close-modal" title="关闭">${icon('close')}</button></div>
      <div class="modal-body">${inner}</div>`;
  }

  function qrNotes() {
    return `<ul class="qr-notes">
      <li>${icon('check')}<span>不登录也能正常蹲；登录后可以同步私密收藏夹，评论也看得更全</span></li>
      <li>${icon('check')}<span>登录信息只在这台${S.isAndroid ? '设备' : '电脑'}上加密保存，不会上传到任何地方</span></li>
      <li>${icon('check')}<span>全程只读：不点赞、不评论、不改动你账号里的任何东西</span></li>
      <li>${icon('check')}<span>如果介意，推荐用 B 站小号扫码</span></li>
    </ul>`;
  }

  function renderQr() {
    let over = '';
    if (QR.status === 'loading') over = `<div class="qr-over"><span class="spinner"></span>正在获取二维码…</div>`;
    else if (QR.status === 'expired') over = `<div class="qr-over">${icon('refresh')}二维码已过期<button class="btn btn-sm btn-primary" data-action="qr-refresh">刷新二维码</button></div>`;
    else if (QR.status === 'error') over = `<div class="qr-over">${icon('alert')}<span>${esc(QR.msg || '获取二维码失败')}</span><button class="btn btn-sm btn-primary" data-action="qr-refresh">重试</button></div>`;
    else if (QR.status === 'done') over = `<div class="qr-over is-ok">${icon('check')}登录成功</div>`;
    else if (QR.status === 'scanned') over = `<div class="qr-over is-ok">${icon('phone')}已扫码<br>请在手机上点「确认登录」</div>`;
    const statusText = {
      loading: '', waiting: '用手机哔哩哔哩 App 扫一扫', scanned: '已扫码，等你在手机上确认',
      expired: '二维码过期了，点刷新再扫一次', done: '登录成功，马上就好', error: QR.msg || '登录遇到问题，请查看上方原因后重试',
    }[QR.status] || '';
    const html = loginShell(`
      <div class="qr-box">${QR.img ? `<img src="${esc(QR.img)}" alt="B 站登录二维码">` : ''}${over}</div>
      <div class="qr-status ${QR.status === 'scanned' ? 'is-scanned' : ''}" id="qr-status">${esc(statusText)}</div>
      ${qrNotes()}`);
    if (modalKind === 'login') el.modal.innerHTML = html;
    else showModal('login', html);
  }

  async function startQr() {
    stopQr();
    QR.status = 'loading'; QR.img = ''; QR.msg = ''; QR.fails = 0;
    renderQr();
    try {
      const r = await api('/api/auth/qr/start', { method: 'POST', timeout: 20000 });
      if (modalKind !== 'login') return;
      QR.key = r.qrcode_key;
      QR.img = r.qr_image;
      QR.expireAt = Date.now() + (Number(r.expires_in) || 180) * 1000;
      QR.status = 'waiting';
      renderQr();
      QR.timer = setTimeout(pollQr, 2000);
    } catch (e) {
      if (modalKind !== 'login') return;
      QR.status = 'error';
      QR.msg = e.message;
      renderQr();
    }
  }

  async function pollQr() {
    if (modalKind !== 'login' || !QR.key) return;
    const key = QR.key;
    if (QR.expireAt && Date.now() > QR.expireAt + 3000) { QR.status = 'expired'; renderQr(); return; }
    try {
      const resp = await fetch(`/api/auth/qr/poll?key=${enc(key)}`, { cache: 'no-store' });
      const r = await resp.json().catch(() => ({ ok: false, status: 'error', message: `服务端返回异常 (HTTP ${resp.status})` }));
      if (modalKind !== 'login' || key !== QR.key) return;
      const st = r.status;
      if (st === 'waiting' || st === 'scanned') {
        QR.fails = 0;
        if (st !== QR.status) { QR.status = st; renderQr(); }
        QR.timer = setTimeout(pollQr, 2000);
      } else if (st === 'expired') {
        QR.status = 'expired'; QR.msg = r.message || ''; renderQr();
      } else if (st === 'done') {
        QR.status = 'done'; renderQr();
        let a = r.auth;
        if (!a || !a.logged_in) {
          try { a = (await api('/api/auth?force=1', { timeout: 15000 })).auth; } catch (e) { /* ignore */ }
        }
        if (a) S.auth = a;
        renderTopbar(); renderBanners();
        if (window.PerchPM && window.PerchPM.onBootUpdate) window.PerchPM.onBootUpdate();
        toast(`登录成功${a && a.uname ? '：' + a.uname : ''}`, 'ok');
        setTimeout(() => { if (modalKind === 'login') closeModal(); if (S.drawer === 'fav') renderDrawer(); }, 1200);
      } else if (st === 'network_error') {
        QR.fails += 1;
        if (QR.fails >= 3) {
          QR.status = 'error';
          QR.msg = r.message || '连不上 B 站登录接口，请检查网络后重试';
          renderQr();
        } else {
          QR.timer = setTimeout(pollQr, 2500);
        }
      } else {
        // 明确的服务端错误（非过期）：立刻停止轮询并如实展示原因，避免重轮询已消耗的二维码被误报成过期
        QR.status = 'error';
        QR.msg = r.message || r.error || '登录失败（非二维码过期），请刷新重试';
        renderQr();
      }
    } catch (e) {
      if (modalKind !== 'login' || key !== QR.key) return;
      QR.fails += 1;
      if (QR.fails >= 3) { QR.status = 'error'; QR.msg = '连不上本地服务：' + e.message; renderQr(); }
      else QR.timer = setTimeout(pollQr, 2500);
    }
  }

  function renderAccount() {
    const a = S.auth || {};
    const face = a.face ? `<img class="avatar" src="${imgUrl(a.face)}" alt="" data-fallback="user">` : `<span class="row-ico">${icon('user')}</span>`;
    const html = loginShell(`
      <div class="acct">${face}<div class="row-main"><div class="row-title">${esc(a.uname || '已登录')}</div><div class="row-sub">UID ${esc(a.uid || '')} · ${esc(a.storage || '本机加密保存')}</div></div></div>
      <p class="muted" style="margin:14px 0 0;font-size:.9rem">已登录状态下可以同步私密收藏夹，评论也看得更全。退出后会清除本机保存的登录信息，自动切回免登录模式，蹲守清单不受影响。</p>
      <div class="modal-acts">
        <button class="btn" data-action="close-modal">好的</button>
        <button class="btn btn-danger" data-action="logout">${QR.logoutArm ? '确认退出？' : '退出登录'}</button>
      </div>`);
    if (modalKind === 'login') el.modal.innerHTML = html;
    else showModal('login', html);
  }

  async function logout(btn) {
    if (!QR.logoutArm) { QR.logoutArm = true; renderAccount(); return; }
    btn.classList.add('is-busy');
    try {
      const r = await api('/api/auth/logout', { method: 'POST', timeout: 20000 });
      S.auth = r.auth || { logged_in: false, mode: 'zero_login' };
      renderTopbar(); renderBanners();
      closeModal();
      toast('已退出登录，切回免登录模式', 'ok');
      if (S.drawer === 'fav') renderDrawer();
    } catch (e) {
      btn.classList.remove('is-busy');
      toast('退出没成功：' + e.message, 'err');
    }
  }

  // =========================================================
  // 抽屉
  // =========================================================
  function openDrawer(name) {
    closeMenu();
    if (S.drawer === name) { closeDrawer(); return; }
    S.drawer = name;
    el.drawer.classList.remove('is-leaving');
    el.drawer.hidden = false;
    el.scrim.hidden = false;
    if (name === 'notify') { S.nt.picking = false; S.nt.editing = null; S.nt.showMore = false; }
    renderDrawer();
    renderTopbar();
    setTimeout(() => {
      const f = name === 'fav' ? $('#fav-q', el.drawer) : $('.dr-head .icon-btn', el.drawer);
      if (f) f.focus();
    }, 60);
  }

  function closeDrawer() {
    if (!S.drawer) return;
    if (S.drawer === 'settings') flushSettingText();
    S.drawer = null;
    resumeCardFocus();
    el.drawer.classList.add('is-leaving');
    el.scrim.hidden = true;
    renderTopbar();
    setTimeout(() => { if (!S.drawer) { el.drawer.hidden = true; el.drawer.innerHTML = ''; el.drawer.classList.remove('is-leaving'); } }, 180);
  }

  function drawerShell(title, body, extraHead = '') {
    return `<div class="dr-head"><h2>${title}</h2>${extraHead}<button class="icon-btn" data-action="close-drawer" title="关闭（Esc）">${icon('close')}</button></div>
      <div class="dr-body" id="dr-body">${body}</div>`;
  }

  function renderDrawer() {
    if (!S.drawer) return;
    const body = $('#dr-body', el.drawer);
    const keep = body ? body.scrollTop : 0;
    if (S.drawer === 'fav') el.drawer.innerHTML = favDrawerHTML();
    else if (S.drawer === 'notify') { syncChannelForm(); el.drawer.innerHTML = notifyDrawerHTML(); }
    else if (S.drawer === 'settings') el.drawer.innerHTML = settingsDrawerHTML();
    const nb = $('#dr-body', el.drawer);
    if (nb && keep) nb.scrollTop = keep;
    el.drawer.setAttribute('aria-label', { fav: '同步收藏夹', notify: '提醒设置', settings: '设置' }[S.drawer]);
  }

  // ---------- 同步收藏夹 ----------
  function favDrawerHTML() {
    const F = S.fav;
    const st = S.settings;
    let results = '';
    if (F.searching) results = `<div class="inline-msg"><span class="spinner"></span>正在查找…</div>`;
    else if (F.searchErr) results = `<div class="inline-msg is-err">${esc(F.searchErr)}<br><button class="btn btn-sm" data-action="fav-search-retry">重试</button></div>`;
    else if (Array.isArray(F.users)) {
      if (!F.users.length) results = `<div class="inline-msg">没找到这个昵称。可以换个写法，或者直接贴空间链接 / 填 UID。</div>`;
      else results = `<ul class="rows" style="margin-top:10px">${F.users.map((u) => `
        <li class="row user-row" data-action="fav-pick-user" data-uid="${esc(u.uid)}" data-uname="${esc(u.uname)}" style="padding:8px 10px">
          ${u.face ? `<img class="avatar" src="${imgUrl(u.face)}" alt="" data-fallback="user" loading="lazy">` : `<span class="row-ico">${icon('user')}</span>`}
          <div class="row-main"><div class="row-title">${esc(u.uname)}</div><div class="row-sub">UID ${esc(u.uid)} · 粉丝 ${fmtNum(u.fans)}${u.sign ? ' · ' + esc(u.sign) : ''}</div></div>
          <span class="btn btn-sm">就是这个</span>
        </li>`).join('')}</ul>`;
    }

    const synced = S.syncedFolders || [];
    const hasOwner = !!st.fav_lookup_fid || !!String(st.fav_lookup_uid || '').trim();
    const pending = F.loading || F.searching;
    const searching = F.searching || F.searchErr || Array.isArray(F.users);
    const displayed = F.synced ? synced : (searching || F.loadErr || F.loading ? [] : S.favFolders);
    const who = hasOwner && !F.synced && !searching && !F.loadErr && !F.loading ? `<div class="who">${icon('user')}
      <div class="who-main"><b>${esc(st.fav_lookup_name || (st.fav_lookup_uid ? 'UID ' + st.fav_lookup_uid : '收藏夹链接'))}</b>${st.fav_lookup_name && st.fav_lookup_uid ? `（UID ${esc(st.fav_lookup_uid)}）` : ''} · ${st.fav_lookup_fid ? '指定收藏夹' : `${displayed.length} 个收藏夹`}</div>
      <button class="btn btn-sm btn-ghost" data-action="fav-refresh" ${F.loading ? 'disabled' : ''}>${icon('refresh')}刷新</button></div>` : '';

    let folders = '';
    if (F.synced && !displayed.length) folders = '<div class="inline-msg">暂时没有同步中的收藏夹。切回「查找」并打开收藏夹右侧的开关即可。</div>';
    else if (!F.synced && F.loading) folders = `<div class="inline-msg"><span class="spinner"></span>正在读取收藏夹…</div>`;
    else if (!F.synced && F.loadErr) folders = `<div class="inline-msg is-err">${esc(F.loadErr)}<br><button class="btn btn-sm" data-action="fav-load-retry">重试</button></div>`;
    if (displayed.length) {
      folders = `<ul class="rows paper">${displayed.map((f) => {
        const busy = F.busy.has(String(f.media_id));
        const sub = [];
        sub.push(`${f.media_count} 个视频`);
        sub.push(f.is_public ? '公开' : '私密');
        if (F.synced) sub.unshift([f.owner_name, f.owner_uid ? 'UID ' + f.owner_uid : '收藏夹 ' + f.media_id].filter(Boolean).join(' · '));
        if (busy) sub.push('正在同步…');
        else if (f.enabled && f.last_synced_at) sub.push(`${relTime(f.last_synced_at)}同步过`);
        return `<li><div class="row">
          <span class="row-ico ${f.enabled ? 'is-accent' : ''}">${icon(f.is_public ? 'folder' : 'lock')}</span>
          <div class="row-main"><div class="row-title">${esc(f.title)}</div>
            <div class="row-sub">${esc(sub.join(' · '))}</div>
            ${f.last_error ? `<div class="row-sub is-err">同步出错：${esc(f.last_error)}</div>` : ''}</div>
          <button type="button" class="switch ${busy ? 'is-busy' : ''}" role="switch" aria-checked="${f.enabled ? 'true' : 'false'}" aria-label="同步${esc(f.title)}" data-action="fav-toggle" data-id="${esc(f.media_id)}" title="${f.enabled ? '点击停止同步' : '点击开始同步'}"></button>
        </div></li>`;
      }).join('')}</ul>`;
    } else if (!F.synced && !searching && !F.loadErr && !F.loading && hasOwner) {
      folders = `<div class="inline-msg" style="text-align:left">暂时没有查到公开收藏夹（可能是 B 站空间隐私里关闭了「公开我的收藏」）。<br>有 3 种办法：① 电脑浏览器打开那个公开收藏夹，把地址栏链接（含 <code>fid=…</code>）直接粘到上面搜索框；② 在 B 站「设置 → 隐私权限设置 → 空间隐私」打开「公开我的收藏」后点刷新；③ 点下方扫码登录（可选）。</div>`;
    }

    const enabledCount = synced.length;
    const loggedIn = S.auth && S.auth.logged_in;
    const foot = loggedIn
      ? `<div class="dr-foot-hint">${icon('check')}<span>已登录 B 站（${esc(S.auth.uname || '')}），查找自己的账号时会一并列出私密收藏夹。</span></div>`
      : `<div class="dr-foot-hint">${icon('lock')}<span>如需同步私密收藏夹，可<button class="linkish" data-action="open-login">点此扫码登录（可选）</button>。</span></div>`;

    const body = `
      <div class="fav-tabs" role="group" aria-label="收藏夹范围">
        <button data-action="fav-scope" data-scope="find" aria-pressed="${!F.synced}">查找</button>
        <button data-action="fav-scope" data-scope="synced" aria-pressed="${F.synced}">已同步 <span>${enabledCount}</span></button>
      </div>
      ${F.synced ? '<p class="dr-lead">这里列出所有账号已开启同步的收藏夹。关闭后，已加入的视频会保留。</p>' : `
      <p class="dr-lead">公开收藏夹无需登录。开启后，每次同步会检查最近收藏的 ${S.isAndroid ? 20 : 30} 条视频。</p>
      <form class="inline-form" id="fav-form" autocomplete="off">
        <input class="input" id="fav-q" placeholder="输 B 站昵称、UID、空间链接或含 fid 的收藏夹链接" value="${esc(F.lastQuery)}">
        <button class="btn btn-primary" type="submit" ${pending ? 'disabled' : ''}>${icon('search')}查找</button>
      </form>
      ${results}`}
      ${who}
      ${folders ? `<div class="dr-sec" style="margin-top:12px">${folders}</div>` : ''}
      ${displayed.length || (F.synced && enabledCount) ? `<div class="dr-sec">
        ${S.isAndroid ? '' : `<div class="paper set-list">
          <div class="set-row"><div class="opt-text"><div class="opt-title">收藏夹里取消收藏的视频，自动暂停蹲守</div><div class="opt-desc">仅在能核对完整列表时生效。超过 30 条或列表不全时继续蹲守。</div></div>
            <button type="button" class="switch" role="switch" aria-checked="${st.fav_auto_pause_removed ? 'true' : 'false'}" data-action="set-toggle" data-key="fav_auto_pause_removed"></button></div>
        </div>`}
        <div style="margin-top:12px;display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <button class="btn ${F.syncing ? 'is-busy' : ''}" data-action="fav-sync" ${enabledCount ? '' : 'disabled'}>${F.syncing ? '' : icon('refresh')}${F.syncing ? '正在同步…' : '同步所有账号已开启的收藏夹'}</button>
          <span class="muted" style="font-size:.84rem">${enabledCount ? `已开启 ${enabledCount} 个` : '打开右侧开关即可开始同步'}</span>
        </div></div>` : ''}
      ${foot}`;
    return drawerShell('同步收藏夹', body);
  }

  async function favSearch(q) {
    const F = S.fav;
    q = String(q || '').trim();
    if (!q) { const i = $('#fav-q', el.drawer); if (i) i.focus(); return; }
    if (F.loading || F.searching) return;
    F.synced = false; F.loadErr = '';
    F.lastQuery = q;
    F.searching = true; F.searchErr = ''; F.users = null;
    renderDrawer();
    try {
      const r = await api(`/api/users/search?q=${enc(q)}`, { timeout: 20000 });
      F.searching = false;
      if (r.media_id && Array.isArray(r.fav_folders)) {
        S.favFolders = r.fav_folders;
        const owner = r.fav_folders[0] || {};
        Object.assign(S.settings, { fav_lookup_uid: owner.owner_uid || '', fav_lookup_name: owner.owner_name || '', fav_lookup_fid: r.media_id });
        F.users = null;
        toast('已找到该收藏夹，打开右侧开关即可同步');
        renderDrawer();
        return;
      }
      if (r.uid) { F.users = null; await favLoadFolders(r.uid, ''); return; }
      F.users = Array.isArray(r.users) ? r.users : [];
      if (F.users.length === 1) { const u = F.users[0]; F.users = null; await favLoadFolders(u.uid, u.uname); return; }
    } catch (e) {
      F.searching = false;
      F.searchErr = '查找没成功：' + e.message;
    }
    renderDrawer();
  }

  let favLastLoad = null;
  async function favLoadFolders(uid, uname) {
    const F = S.fav;
    if (F.loading || F.searching) return;
    F.searchErr = '';
    favLastLoad = { uid, uname };
    F.loading = true; F.loadErr = ''; F.users = null;
    renderDrawer();
    try {
      const qs = uid === 'refresh' ? 'refresh=1' : `uid=${enc(uid)}&uname=${enc(uname || '')}`;
      const r = await api(`/api/fav-folders?${qs}`, { timeout: 30000 });
      S.favFolders = Array.isArray(r.fav_folders) ? r.fav_folders : [];
      if (uid !== 'refresh') { S.settings.fav_lookup_fid = ''; S.settings.fav_lookup_uid = String(uid); S.settings.fav_lookup_name = uname || ''; }
    } catch (e) {
      F.loadErr = '读取收藏夹没成功：' + e.message;
    }
    F.loading = false;
    renderDrawer();
  }

  async function favToggle(id, btn) {
    const F = S.fav;
    const f = (F.synced ? S.syncedFolders : S.favFolders).find((x) => String(x.media_id) === String(id));
    if (!f || F.busy.has(String(id))) return;
    const next = !f.enabled;
    F.busy.add(String(id));
    f.enabled = next;
    renderDrawer();
    try {
      const r = await api(`/api/fav-folders/${enc(id)}/toggle`, { method: 'POST', body: { enabled: next, sync_now: true }, timeout: 600000 });
      if (next) {
        const added = (r.sync && Array.isArray(r.sync.added_keys)) ? r.sync.added_keys.length : 0;
        const errs = (r.sync && r.sync.errors) || [];
        if (errs.length) toast('同步时遇到问题：' + errs[0], 'err');
        else toast(added ? `已开启「${f.title}」，新加入 ${added} 条视频` : `已开启「${f.title}」的同步`, 'ok');
      } else {
        toast(`已停止同步「${f.title}」，已加入的视频会继续蹲`, 'ok');
      }
    } catch (e) {
      f.enabled = !next;
      toast('没切换成功：' + e.message, 'err');
    }
    F.busy.delete(String(id));
    await loadBoot({ silent: true });
    if (S.drawer === 'fav') renderDrawer();
  }

  async function favSyncAll() {
    const F = S.fav;
    if (F.syncing) return;
    F.syncing = true;
    renderDrawer();
    try {
      const r = await api('/api/fav-folders/sync', { method: 'POST', timeout: 600000 });
      if (r.bootstrap) applyBoot(r.bootstrap);
      const added = (r.sync && r.sync.added_keys || []).length;
      toast(added ? `同步完成，新加入 ${added} 条视频` : '同步完成，没有新视频', 'ok');
    } catch (e) {
      const errs = e.data && e.data.sync && e.data.sync.errors;
      if (e.data && e.data.bootstrap) applyBoot(e.data.bootstrap);
      toast('同步没完全成功：' + ((errs && errs[0]) || e.message), 'err');
    }
    F.syncing = false;
    if (S.drawer === 'fav') renderDrawer();
  }

  // ---------- 提醒设置 ----------
  function catalogFor(kind) { return S.catalog.find((c) => c.kind === kind) || { kind, name: kind, desc: '', group: 'advanced' }; }
  function shortName(kind) {
    const n = catalogFor(kind).name || kind;
    return n.replace(/（推荐.*?）/, '');
  }

  function channelHint(c) {
    const cfg = c.config || {};
    if (c.kind === 'smtp_email') return cfg.to_email || cfg.username || '';
    if (c.kind === 'onebot_v11' || c.kind === 'milky') return cfg.target_id ? `${cfg.target_type === 'group' ? '群' : 'QQ'} ${cfg.target_id}` : '';
    if (c.kind === 'satori') return cfg.channel_id ? `${cfg.platform || 'satori'} · ${cfg.channel_id}` : '';
    if (c.kind === 'qq_official') return cfg.target_id ? `${cfg.target_type === 'channel' ? '频道' : cfg.target_type === 'user' ? '单聊' : '群'} ${cfg.target_id.slice(0, 10)}…` : '';
    return '';
  }

  function channelStatus(c) {
    if (c.last_error) return `<div class="row-sub is-err">上次发送失败：${esc(c.last_error)}</div>`;
    if (c.last_ok_at) return `<div class="row-sub">上次发送成功 · ${esc(relTime(c.last_ok_at))}</div>`;
    return `<div class="row-sub">还没有发送过，建议点「测试」试一下</div>`;
  }

  function notifyDrawerHTML() {
    const N = S.nt;
    const desk = S.channels.find((c) => c.kind === 'desktop_toast') || { id: 'desktop_toast', kind: 'desktop_toast', name: '电脑桌面弹窗', enabled: true, config: {} };
    const mobiles = S.channels.filter((c) => c.kind !== 'desktop_toast');
    const editing = N.editing;

    const st = S.settings || {};
    const dur = Number(st.desktop_card_duration_sec) || 8;
    const deskCard = `<div class="paper ch-hero"><div class="row">
      <span class="row-ico is-accent">${icon(S.isAndroid ? 'phone' : 'monitor')}</span>
      <div class="row-main"><div class="row-title">${S.isAndroid ? '本机通知栏提醒' : '电脑桌面悬浮卡片'}</div><div class="row-sub" style="white-space:normal">${S.isAndroid ? '蹲到更新时直接发到系统通知栏，点一下打开 Perch 查看' : '带头像和正文预览，不打断输入。鼠标移上去可暂停倒计时。'}</div>
        ${desk.last_error ? `<div class="row-sub is-err">上次失败：${esc(desk.last_error)}</div>` : ''}</div>
      <div class="row-ops">
        <button class="btn btn-sm ${N.busy.has('test:' + desk.id) ? 'is-busy' : ''}" data-action="ch-test" data-id="${esc(desk.id)}">${S.isAndroid ? '测试通知' : '测试卡片'}</button>
        <button type="button" class="switch ${N.busy.has('tog:' + desk.id) ? 'is-busy' : ''}" role="switch" aria-checked="${desk.enabled ? 'true' : 'false'}" data-action="ch-toggle" data-id="${esc(desk.id)}" title="开关"></button>
      </div></div>
      ${S.isAndroid ? '' : `<div class="desk-subopts">
        <div class="desk-subrow"><div class="opt-text"><div class="opt-title">柔和提示音</div><div class="opt-desc">卡片弹出时伴随一声轻柔短提示音</div></div>
          <button type="button" class="switch" role="switch" aria-checked="${st.desktop_sound !== false ? 'true' : 'false'}" data-action="set-toggle" data-key="desktop_sound"></button></div>
        <div class="desk-subrow"><div class="opt-text"><div class="opt-title">桌面弹窗免打扰</div><div class="opt-desc">开启后静默记录更新，不弹悬浮卡片（右键托盘图标也能一键切换）</div></div>
          <button type="button" class="switch" role="switch" aria-checked="${st.desktop_dnd ? 'true' : 'false'}" data-action="set-toggle" data-key="desktop_dnd"></button></div>
        <div class="desk-subrow"><div class="opt-text"><div class="opt-title">把新私信发到其他提醒渠道</div><div class="opt-desc">默认仅在本机提醒。开启后，发件人和私信内容会发到所有已启用的外部渠道，包括以后新增的渠道。</div></div>
          <button type="button" class="switch" role="switch" aria-label="允许向外部渠道发送私信内容" aria-checked="${st.pm_external_notifications === true}" data-action="set-toggle" data-key="pm_external_notifications"></button></div>
        <div class="desk-subrow"><div class="opt-text"><div class="opt-title">卡片停留时长</div><div class="opt-desc">鼠标移到卡片上会自动暂停倒计时</div></div>
          <select class="select" data-action="set-select" data-key="desktop_card_duration_sec" data-num="1">
            ${[5, 8, 12, 15].map((sec) => `<option value="${sec}" ${sec === dur ? 'selected' : ''}>${sec} 秒</option>`).join('')}
          </select></div>
      </div>`}</div>`;

    const cards = mobiles.map((c) => {
      const hint = channelHint(c);
      const isEdit = editing && !editing.isNew && editing.id === c.id;
      if (c.kind === 'weixin_ilink') {
        const wx = S.weixinStatus || {};
        const wxPill = !wx.bound
          ? '<span class="wx-pill is-warn">未扫码绑定</span>'
          : wx.context_likely_active
            ? '<span class="wx-pill is-live">上下文活跃 · 可直推</span>'
            : wx.has_context
              ? '<span class="wx-pill is-warn">可能已静默超时 · 微信发一句即恢复</span>'
              : '<span class="wx-pill is-warn">请在微信给机器人发一句「在」激活</span>';
        return `<div class="paper ch-card" data-ch="${esc(c.id)}"><div class="row">
          <span class="row-ico is-accent">${icon('chat')}</span>
          <div class="row-main"><div class="row-title">${esc(c.name || '微信扫码提醒')}</div>
            <div style="margin:4px 0 2px">${wxPill}</div>
            ${channelStatus(c)}</div>
          <div class="row-ops">
            <button class="btn btn-sm ${N.busy.has('test:' + c.id) ? 'is-busy' : ''}" data-action="ch-test" data-id="${esc(c.id)}">测试</button>
            <button class="btn btn-sm btn-ghost" data-action="wx-open">管理</button>
            <button type="button" class="switch ${N.busy.has('tog:' + c.id) ? 'is-busy' : ''}" role="switch" aria-checked="${c.enabled ? 'true' : 'false'}" data-action="ch-toggle" data-id="${esc(c.id)}" title="开关"></button>
          </div></div></div>`;
      }
      return `<div class="paper ch-card" data-ch="${esc(c.id)}"><div class="row">
        <span class="row-ico">${icon(CH_ICON[c.kind] || 'bell')}</span>
        <div class="row-main"><div class="row-title">${esc(c.name || shortName(c.kind))}${hint ? `<span class="muted" style="font-weight:400;font-size:.84rem"> · ${esc(hint)}</span>` : ''}</div>${channelStatus(c)}</div>
        <div class="row-ops">
          ${isEdit ? '' : `<button class="btn btn-sm ${N.busy.has('test:' + c.id) ? 'is-busy' : ''}" data-action="ch-test" data-id="${esc(c.id)}">测试</button>
          <button class="btn btn-sm btn-ghost" data-action="ch-edit" data-id="${esc(c.id)}">修改</button>`}
          <button type="button" class="switch ${N.busy.has('tog:' + c.id) ? 'is-busy' : ''}" role="switch" aria-checked="${c.enabled ? 'true' : 'false'}" data-action="ch-toggle" data-id="${esc(c.id)}" title="开关"></button>
        </div></div>
        ${isEdit ? channelFormHTML(editing) : ''}
      </div>`;
    }).join('');

    let adder = '';
    if (editing && editing.isNew) {
      adder = `<div class="paper ch-card" style="margin-top:${mobiles.length ? '10px' : '0'}"><div class="row">
        <span class="row-ico is-accent">${icon(CH_ICON[editing.kind] || 'bell')}</span>
        <div class="row-main"><div class="row-title">添加：${esc(shortName(editing.kind))}</div><div class="row-sub" style="white-space:normal">${esc(catalogFor(editing.kind).desc || '')}</div></div></div>
        ${channelFormHTML(editing)}</div>`;
    } else if (N.picking) {
      const kinds = CH_ORDER.filter((k) => S.catalog.some((c) => c.kind === k) || CH_FIELDS[k]);
      const extra = S.catalog.map((c) => c.kind).filter((k) => k !== 'desktop_toast' && !kinds.includes(k) && (CH_FIELDS[k] || k === 'weixin_ilink'));
      const all = kinds.concat(extra);
      const rec = all.filter((k) => catalogFor(k).group !== 'advanced');
      const adv = all.filter((k) => catalogFor(k).group === 'advanced');
      const pick = (k) => `<button type="button" class="pick" data-action="ch-pick" data-kind="${k}">
        <span class="row-ico">${icon(CH_ICON[k] || 'bell')}</span>
        <span class="row-main"><span class="pick-name">${esc(catalogFor(k).name)}</span><br><span class="pick-desc">${esc(catalogFor(k).desc || '')}</span></span>
        ${icon('chevron')}</button>`;
      adder = `<div style="margin-top:${mobiles.length ? '14px' : '0'}">
        <div class="pick-group">选一个你常用的</div>
        <div class="picker">${rec.map(pick).join('')}</div>
        ${adv.length ? (N.showMore
          ? `<div class="pick-group">更多方式（适合动手能力强的朋友）</div><div class="picker">${adv.map(pick).join('')}</div>`
          : `<button class="linkish" style="margin-top:10px;font-size:.9rem" data-action="ch-more">更多方式：自建 QQ 机器人、Telegram、Discord、Webhook</button>`) : ''}
        <div style="margin-top:12px"><button class="btn btn-sm btn-ghost" data-action="ch-cancel-pick">取消</button></div>
      </div>`;
    } else if (!editing) {
      adder = `<button class="btn" style="margin-top:${mobiles.length ? '12px' : '0'}" data-action="ch-add">${icon('plus')}添加手机提醒</button>`;
    }

    const logs = S.logs.length ? `<ul class="logs">${S.logs.map((l) => `<li>
        <span class="${l.ok ? 'ok' : 'bad'}">${l.ok ? '✓' : '✕'}</span>
        <span class="txt" title="${esc(l.summary || '')}">${esc(l.channel_name || '')}${l.summary ? ' · ' + esc(l.summary) : ''}${!l.ok && l.error ? `<span class="err">${esc(l.error)}</span>` : ''}</span>
        <time title="${esc(fullDate(l.created_at))}">${esc(relTime(l.created_at))}</time></li>`).join('')}</ul>`
      : '<div class="muted" style="font-size:.88rem;padding:4px 0">还没有发送记录。</div>';

    if (S.isAndroid) return drawerShell('提醒设置', '<div class="dr-sec">' + deskCard + '</div>');
    const body = `
      <div class="dr-sec">${deskCard}</div>
      <div class="dr-sec">
        <h3>发到手机</h3>
        <p class="sub">出门在外也想第一时间知道？挑一个你常用的方式就够了。</p>
        ${cards}
        ${adder}
      </div>
      <details class="paper fold fold-card">
        <summary>${icon('chevron', 'chev')}最近发送记录${S.logs.length ? `<span class="muted" style="font-weight:400;font-size:.84rem">（${S.logs.length}）</span>` : ''}</summary>
        <div class="fold-body">${logs}</div>
      </details>`;
    return drawerShell('提醒设置', body);
  }

  function channelFormHTML(ed) {
    const fields = CH_FIELDS[ed.kind] || [];
    const cfg = ed.config || {};
    const isCustomSmtp = ed.kind === 'smtp_email' && (cfg.preset || 'qq') === 'custom';
    const rows = fields.filter((f) => !f.customOnly || isCustomSmtp).map((f) => {
      const v = cfg[f.k];
      const id = `chf-${f.k}`;
      const help = f.help ? `<div class="field-help">${esc(f.help)}</div>` : '';
      if (f.type === 'smtp-preset') {
        const keys = Object.keys(S.smtpPresets).length ? Object.keys(S.smtpPresets) : ['qq', '163', 'gmail', 'custom'];
        const cur = v || 'qq';
        return `<div class="field"><label for="${id}">${f.label}</label><select class="select" id="${id}" data-k="${f.k}" data-action="ch-preset">
          ${keys.map((k) => `<option value="${esc(k)}" ${k === cur ? 'selected' : ''}>${esc((S.smtpPresets[k] && S.smtpPresets[k].label) || k)}</option>`).join('')}</select></div>`;
      }
      if (f.type === 'select') {
        const cur = v || f.options[0][0];
        return `<div class="field"><label for="${id}">${f.label}</label><select class="select" id="${id}" data-k="${f.k}">
          ${f.options.map(([val, lab]) => `<option value="${esc(val)}" ${val === cur ? 'selected' : ''}>${esc(lab)}</option>`).join('')}</select>${help}</div>`;
      }
      if (f.type === 'check') {
        const on = v === undefined ? true : !!v;
        return `<label class="radio ${on ? 'is-on' : ''}" style="align-items:center"><input type="checkbox" data-k="${f.k}" ${on ? 'checked' : ''}><b>${f.label}</b></label>`;
      }
      const type = f.type === 'password' ? 'password' : f.type === 'number' ? 'number' : 'text';
      return `<div class="field"><label for="${id}">${f.label}${f.req ? '' : ''}</label>
        <input class="input" id="${id}" type="${type}" data-k="${f.k}" value="${esc(v == null ? '' : v)}" placeholder="${esc(f.ph || '')}" autocomplete="off" spellcheck="false">${help}</div>`;
    }).join('');
    const saving = S.nt.busy.has('save');
    return `<form class="ch-form" id="ch-form" autocomplete="off" novalidate>
      ${rows}
      <div class="ch-form-acts">
        <button class="btn btn-primary ${saving ? 'is-busy' : ''}" type="submit">${ed.isNew ? '保存并发送测试' : '保存修改'}</button>
        <button class="btn btn-ghost" type="button" data-action="ch-cancel">取消</button>
        <span class="spacer"></span>
        ${ed.isNew ? '' : `<button class="btn btn-sm btn-danger" type="button" data-action="ch-delete" data-id="${esc(ed.id)}">${icon('trash')}删除</button>`}
      </div>
    </form>`;
  }

  function syncChannelForm() {
    const ed = S.nt.editing;
    const form = $('#ch-form', el.drawer);
    if (!ed || !form) return;
    $$('[data-k]', form).forEach((inp) => {
      const k = inp.dataset.k;
      if (inp.type === 'checkbox') ed.config[k] = inp.checked;
      else ed.config[k] = inp.value;
    });
  }

  async function saveChannel() {
    const N = S.nt;
    const ed = N.editing;
    if (!ed) return;
    syncChannelForm();
    const fields = CH_FIELDS[ed.kind] || [];
    const cfg = Object.assign({}, ed.config);
    const isCustom = ed.kind === 'smtp_email' && (cfg.preset || 'qq') === 'custom';
    for (const f of fields) {
      if (f.customOnly && !isCustom) { delete cfg[f.k]; continue; }
      if (typeof cfg[f.k] === 'string') cfg[f.k] = cfg[f.k].trim();
      if (f.req && !cfg[f.k]) {
        toast(`请填写「${f.label}」`, 'err');
        const inp = $(`[data-k="${f.k}"]`, el.drawer);
        if (inp) inp.focus();
        return;
      }
    }
    if (ed.kind === 'smtp_email') {
      cfg.preset = cfg.preset || 'qq';
      if (!cfg.to_email) cfg.to_email = cfg.username;
      if (isCustom) { cfg.port = Number(cfg.port) || 465; cfg.ssl = cfg.ssl !== false; }
    }
    if (ed.kind === 'onebot_v11' || ed.kind === 'milky') cfg.target_type = cfg.target_type || 'private';
    if (ed.kind === 'qq_official') cfg.target_type = cfg.target_type || 'group';
    if (ed.kind === 'satori' && !cfg.platform) cfg.platform = 'onebot';
    N.busy.add('save');
    renderDrawer();
    try {
      const body = { kind: ed.kind, name: ed.name || shortName(ed.kind), enabled: ed.isNew ? true : ed.enabled, config: cfg };
      if (!ed.isNew) body.id = ed.id;
      const r = await api('/api/notifiers', { method: 'POST', body });
      S.channels = r.channels || S.channels;
      const saved = r.channel;
      N.editing = null;
      N.picking = false;
      N.busy.delete('save');
      renderDrawer();
      renderTopbar();
      if (ed.isNew && saved) { toast('已保存，正在发送一条测试提醒…', 'ok'); testChannel(saved.id); }
      else toast('已保存', 'ok');
    } catch (e) {
      N.busy.delete('save');
      renderDrawer();
      toast('没保存上：' + e.message, 'err');
    }
  }

  async function testChannel(id) {
    const N = S.nt;
    const key = 'test:' + id;
    if (N.busy.has(key)) return;
    N.busy.add(key);
    if (S.drawer === 'notify') renderDrawer();
    try {
      await api(`/api/notifiers/${enc(id)}/test`, { method: 'POST', timeout: 45000 });
      toast(S.isAndroid ? '测试提醒已发出，请查看系统通知栏' : id === 'desktop_toast' ? '测试弹窗已发出，看看屏幕右下角' : '测试提醒已发出，去手机上看看收到没有', 'ok', 4000);
    } catch (e) {
      toast('测试没成功：' + e.message, 'err', 7000);
    }
    N.busy.delete(key);
    await loadBoot({ silent: true });
    if (S.drawer === 'notify') renderDrawer();
  }

  async function toggleChannel(id) {
    const N = S.nt;
    const c = S.channels.find((x) => x.id === id);
    if (!c || N.busy.has('tog:' + id)) return;
    N.busy.add('tog:' + id);
    const next = !c.enabled;
    c.enabled = next;
    renderDrawer();
    try {
      const r = await api('/api/notifiers', { method: 'POST', body: { id: c.id, kind: c.kind, name: c.name, enabled: next, config: c.config || {} } });
      S.channels = r.channels || S.channels;
      toast(next ? `已开启「${c.name}」` : `已关闭「${c.name}」`, 'ok');
    } catch (e) {
      c.enabled = !next;
      toast('没切换成功：' + e.message, 'err');
    }
    N.busy.delete('tog:' + id);
    renderDrawer();
    renderTopbar();
  }

  async function deleteChannel(id) {
    const c = S.channels.find((x) => x.id === id);
    if (!c) return;
    const ok = await confirmDialog({ title: '删除这个提醒方式？', body: `删除「${c.name}」后不会再往这里发提醒，填过的信息也会清掉。`, okText: '删除', danger: true });
    if (!ok) return;
    try {
      const r = await api(`/api/notifiers/${enc(id)}`, { method: 'DELETE' });
      S.channels = r.channels || S.channels.filter((x) => x.id !== id);
      S.nt.editing = null;
      renderDrawer();
      renderTopbar();
      toast('已删除', 'ok');
    } catch (e) { toast('没删除成功：' + e.message, 'err'); }
  }

  // ---------- 设置 ----------
  let releaseBusy = '', releaseMessage = '';
  function releasePanel() {
    const u = S.release || {};
    const button = (act, name, main = false) => '<button type="button" class="btn btn-sm ' +
      (main ? 'btn-primary' : '') + '" data-release="' + act + '" ' + (releaseBusy ? 'disabled' : '') + '>' + name + '</button>';
    const version = esc(u.current || S.version || '');
    let desc = u.off ? '已关闭。不会再检查或显示新版本。' :
      u.newer ? (u.ignored ? '已忽略 v' : '可更新到 v') + esc(u.latest) :
      (u.latest && !u.error ? '已是最新正式版' : '静默检查正式版，仅在首页显示提醒。');
    let actions = '';
    if (u.off) actions = button('on','重新开启软件更新',true);
    else {
      if (u.newer) {
        desc += S.isAndroid ? ' · 下载后请在系统页面确认安装。' : ' · 安装后自动重启，保留本机数据。';
        if (!u.manual) actions += button('install',S.isAndroid ? '下载并安装' : '更新并重启',true);
        if (!u.ignored) actions += button('ignore','忽略本次');
      }
      actions += button('check','检查更新');
      actions += button('off','忽略所有更新');
      if (u.newer || u.error || releaseMessage) actions += button('page','GitHub 发布页');
    }
    const info = releaseBusy === 'install' ? '正在从 GitHub 下载并校验，请保持应用开启…' :
        releaseBusy ? '正在检查…' : releaseMessage || (!u.off && u.error) || '';
    return '<div class="opt-title">软件更新 <small>当前 v' + version +
        '</small></div><div class="opt-desc">'+desc+'</div>' +
        (info ? '<div class="release-note">'+esc(info)+'</div>' : '') +
        '<div class="release-actions">'+actions+'</div>';
  }

  function paintRelease() {
    renderBanners();
    const panel = document.getElementById('app-release');
    if (panel) panel.innerHTML = releasePanel();
  }

  async function updateApp(action) {
    if (releaseBusy || !S.loaded) return;
    if (action === 'page') return openUrl('https://github.com/Curelove/Perch/releases/latest');
    releaseBusy = action;
    releaseMessage = '';
    paintRelease();
    try {
      const u = await api('/api/app-update', {method:'POST', body:{action,version:S.release?.latest || ''},
                        timeout:action === 'install' ? 600000 : 50000});
      S.release = u;
      releaseMessage = u.note || '';
      if (u.ready && action === 'install') {
        if (!window.chrome?.webview) throw new Error('请在 Windows 客户端内更新。');
        window.chrome.webview.postMessage('perch-update:' + u.ready);
        releaseMessage = '已验证安装包，即将重启。';
      }
    } catch (e) { releaseMessage = e.message; }
    finally { releaseBusy = ''; paintRelease(); }
  }

  document.addEventListener('click', e => {
    const b = e.target.closest('#app-release [data-release]');
    if (b) updateApp(b.dataset.release);
  });
  setInterval(() => { if (!document.hidden && !S.release?.off) updateApp('auto'); }, 900000);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !S.release?.off) updateApp('auto');
  });

  function settingsDrawerHTML() {
    const st = S.settings;
    const sw = (key) => `<button type="button" class="switch" role="switch" aria-checked="${st[key] ? 'true' : 'false'}" data-action="set-toggle" data-key="${key}"></button>`;
    const intervals = [10, 15, 20, 30, 45, 60, 90, 120, 180];
    const cur = Number(st.poll_interval_min) || 20;
    if (!intervals.includes(cur)) intervals.push(cur);
    intervals.sort((a, b) => a - b);
    const intervalLabel = (m) => m < 60 ? `每 ${m} 分钟` : m % 60 === 0 ? `每 ${m / 60} 小时` : `每 ${m} 分钟`;
    const hours = (sel) => Array.from({ length: 24 }, (_, h) => `<option value="${h}" ${h === Number(sel) ? 'selected' : ''}>${pad2(h)}:00</option>`).join('');
    const defPreset = S.presets.find((p) => p.id === st.default_preset);
    const nm = st.network_mode || 'system';
    const radio = (val, title, desc) => `<label class="radio ${nm === val ? 'is-on' : ''}"><input type="radio" name="netmode" value="${val}" ${nm === val ? 'checked' : ''} data-action="set-net"><span><b>${title}</b><small>${desc}</small></span></label>`;
    const rss = `${location.origin}/rss.xml`;
    const theme = st.theme === 'dark' ? 'dark' : 'light';

    const body = `
      <div class="dr-sec">
        <div class="paper set-list">
          <div id="app-release" class="set-row set-col" aria-live="polite">${releasePanel()}</div>
${S.isAndroid ? '<div class="set-row"><div class="opt-text"><div class="opt-title">后台检查</div><div class="opt-desc">由安卓系统调度，省电模式可能延迟提醒。</div></div></div>' : `          <div class="set-row"><div class="opt-text"><div class="opt-title">视频检查频率</div><div class="opt-desc">越频繁越及时，但太频繁可能被 B 站暂时限流</div></div>
            <select class="select" data-action="set-select" data-key="poll_interval_min" data-num="1">${intervals.map((m) => `<option value="${m}" ${m === cur ? 'selected' : ''}>${intervalLabel(m)}</option>`).join('')}</select></div>
          <div class="set-row"><div class="opt-text"><div class="opt-title">私信检查频率</div><div class="opt-desc">仅在已登录且有启用中的私信规则时运行，全程只读不标已读</div></div>
            <select class="select" data-action="set-select" data-key="pm_poll_interval_min" data-num="1">${[1, 2, 5, 10, 15, 30].map((m) => `<option value="${m}" ${m === (Number(st.pm_poll_interval_min) || 2) ? 'selected' : ''}>每 ${m} 分钟</option>`).join('')}</select></div>`}
          ${S.isAndroid ? '' : `<div class="set-row"><div class="opt-text"><div class="opt-title">关闭窗口时最小化到托盘</div><div class="opt-desc">点右上角 × 后，Perch 会在屏幕右下角托盘里继续帮你蹲</div></div>${sw('close_to_tray')}</div>`}
${S.isAndroid ? '' : `          <div class="set-row"><div class="opt-text"><div class="opt-title">提醒 UP 主的新动态</div><div class="opt-desc">UP 主发了新动态（比如补链接、预告下期）也提醒你</div></div>${sw('notify_up_dynamics')}</div>
          <div class="set-row"><div class="opt-text"><div class="opt-title">提醒路人留下的链接</div><div class="opt-desc">评论区有人补发网盘、仓库链接或提取码时也提醒你</div></div>${sw('notify_community_links')}</div>`}
          <div class="set-row"><div class="opt-text"><div class="opt-title">关键词预设</div><div class="opt-desc">${esc(defPreset ? defPreset.desc : '按你蹲的内容类型挑一个')}</div></div>
            <select class="select" data-action="set-preset">${presetOptions(st.default_preset, false)}</select></div>
          <div class="set-row"><div class="opt-text"><div class="opt-title">暂停自动检查</div><div class="opt-desc">暂停后不会定时检查；手动点「全部检查一遍」仍然可用</div></div>${sw('scheduler_paused')}</div>
          <div class="set-row"><div class="opt-text"><div class="opt-title">外观</div></div>
            <div class="status-seg"><button type="button" data-action="set-theme" data-theme-val="light" class="${theme === 'light' ? 'is-on' : ''}">浅色</button><button type="button" data-action="set-theme" data-theme-val="dark" class="${theme === 'dark' ? 'is-on' : ''}">深色</button></div></div>
        </div>
      </div>

      ${(!S.isAndroid && window.PerchApps && window.PerchApps.settingsCardHTML) ? window.PerchApps.settingsCardHTML() : ''}

      <details class="paper fold fold-card" id="adv-fold" ${S.advOpen ? 'open' : ''}>
        <summary>${icon('chevron', 'chev')}高级选项<span class="muted" style="font-weight:400;font-size:.84rem">一般不用动</span></summary>
        <div class="fold-body">
${S.isAndroid ? '' : `          <div class="set-row set-col" style="border-top:1px solid var(--line)"><div class="opt-text"><div class="opt-title">活跃时段</div><div class="opt-desc">只在这段时间里自动检查，夜里不打扰，也更不容易被限流</div></div>
            <div class="hours"><select class="select" data-action="set-select" data-key="active_hour_start" data-num="1">${hours(st.active_hour_start)}</select><span class="muted">到</span><select class="select" data-action="set-select" data-key="active_hour_end" data-num="1">${hours(st.active_hour_end)}</select></div></div>
          <div class="set-row"><div class="opt-text"><div class="opt-title">智能降频</div><div class="opt-desc">很久没动静的条目会自动放慢检查节奏，清单很长时更稳</div></div>${sw('smart_backoff')}</div>`}
          ${S.isAndroid ? '' : `<div class="set-row set-col"><div class="opt-text"><div class="opt-title">网络连接方式</div><div class="opt-desc">开着加速器或代理软件导致连不上 B 站时，再来这里调整</div></div>
            <div class="radio-list">
              ${radio('system', '跟随系统（默认）', '和浏览器一样，走系统的网络设置')}
              ${S.network.direct_cn_supported === false ? '' : radio('direct_cn', '直连 B 站', 'B 站请求不经过代理，适合开着加速器的情况')}
              ${radio('custom_proxy', '使用指定代理', '手动填写一个代理地址')}
            </div>
            ${nm === 'custom_proxy' ? `<input class="input" id="set-proxy" data-text-key="custom_proxy" placeholder="例如 http://127.0.0.1:7890" value="${esc(st.custom_proxy || '')}">` : ''}</div>`}
          <div class="set-row set-col"><div class="opt-text"><div class="opt-title">自定义关键词</div><div class="opt-desc">评论里出现这些词，就算作你要找的线索。多个词用逗号隔开；切换上面的「关键词预设」会替换成该预设的词</div></div>
            <textarea class="textarea" data-text-key="custom_keywords" rows="3">${esc(st.custom_keywords || '')}</textarea></div>
          <div class="set-row set-col"><div class="opt-text"><div class="opt-title">「复制摘要」的模板</div><div class="opt-desc">可以按自己的习惯改，大括号里的内容会被自动替换</div></div>
            <div class="tpl-vars"><code>{title}</code><code>{author}</code><code>{url}</code><code>{note_line}</code><code>{resources_block}</code><code>{quotes_block}</code></div>
            <textarea class="textarea mono" data-text-key="prompt_template" rows="6">${esc(st.prompt_template || '')}</textarea>
            <div><button class="btn btn-sm btn-ghost" data-action="tpl-reset">恢复默认模板</button></div></div>
          ${S.isAndroid ? '' : `<div class="set-row set-col"><div class="opt-text"><div class="opt-title">导入旧版数据</div><div class="opt-desc">从旧版「B站蹲更雷达」搬家：填入它的 radar.db 完整路径。原文件只读不改，重复导入也不会重复添加</div></div>
            <div class="copy-field"><input class="input" id="legacy-path" placeholder="例如 D:\\B站蹲更雷达\\data\\radar.db" spellcheck="false"><button class="btn" data-action="import-legacy">导入</button></div></div>`}
          ${S.isAndroid ? '' : `<div class="set-row set-col"><div class="opt-text"><div class="opt-title">本地 RSS 地址</div><div class="opt-desc">加到 RSS 阅读器里也能看到蹲到的更新（仅这台电脑能访问）</div></div>
            <div class="copy-field"><input class="input" readonly value="${esc(rss)}"><button class="btn" data-action="copy" data-text="${esc(rss)}">${icon('copy')}复制</button></div></div>`}
          ${S.dataDir ? `<div class="set-row set-col"><div class="opt-text"><div class="opt-title">数据保存位置</div><div class="opt-desc">清单、记录和设置都只存在本机</div></div>
            <div class="copy-field"><input class="input" readonly value="${esc(S.dataDir)}"><button class="btn" data-action="copy" data-text="${esc(S.dataDir)}">${icon('copy')}复制</button></div></div>` : ''}
          ${S.isAndroid ? '' : `<div class="set-row"><div class="opt-text"><div class="opt-title">开机自动启动</div><div class="opt-desc">在屏幕右下角托盘的 Perch 图标上点右键即可开关</div></div></div>`}
        </div>
      </details>
      <div class="about">Perch ${esc(S.version)} · 开源免费 · 数据保存在本机</div>`;
    return drawerShell('设置', body, '<span class="note-state" id="set-state" style="position:static"></span>');
  }

  let setStateTimer = null;
  function flashSetState(text, kind) {
    const n = $('#set-state', el.drawer);
    if (!n) return;
    n.textContent = text;
    n.className = 'note-state' + (kind ? ` is-${kind}` : '');
    clearTimeout(setStateTimer);
    if (kind === 'ok') setStateTimer = setTimeout(() => { if (n.isConnected) n.textContent = ''; }, 1800);
  }

  async function saveSettings(patch, { rerender = false } = {}) {
    flashSetState('保存中…');
    try {
      const r = await api('/api/settings', { method: 'POST', body: patch });
      S.settings = r.settings || Object.assign(S.settings, patch);
      if (r.network) S.network = r.network;
      flashSetState('已保存', 'ok');
      renderBanners();
      renderListFoot();
      if (rerender && S.drawer) renderDrawer();
      return true;
    } catch (e) {
      flashSetState('没保存上', 'err');
      toast('设置没保存上：' + e.message, 'err');
      if (S.drawer) renderDrawer();
      return false;
    }
  }

  const settingTextTimers = {};
  function onSettingText(inp) {
    const k = inp.dataset.textKey;
    clearTimeout(settingTextTimers[k]);
    flashSetState('正在输入…');
    settingTextTimers[k] = setTimeout(() => commitSettingText(inp), 900);
  }
  function commitSettingText(inp) {
    const k = inp.dataset.textKey;
    clearTimeout(settingTextTimers[k]);
    delete settingTextTimers[k];
    const v = inp.value;
    if (String(S.settings[k] == null ? '' : S.settings[k]) === v) { flashSetState(''); return; }
    S.settings[k] = v;
    saveSettings({ [k]: v });
  }
  function flushSettingText() {
    $$('[data-text-key]', el.drawer).forEach((inp) => { if (settingTextTimers[inp.dataset.textKey]) commitSettingText(inp); });
  }

  async function importLegacy(btn) {
    const inp = $('#legacy-path', el.drawer);
    const p = inp ? inp.value.trim().replace(/^"(.*)"$/, '$1') : '';
    if (!p) { toast('请先填入旧版 radar.db 的完整路径', 'err'); if (inp) inp.focus(); return; }
    btn.classList.add('is-busy');
    btn.disabled = true;
    try {
      const r = await api('/api/import-legacy', { method: 'POST', body: { path: p }, timeout: 120000 });
      if (r.bootstrap) applyBoot(r.bootstrap);
      toast(`导入完成：${r.imported_targets || 0} 条内容、${r.imported_signals || 0} 条记录、${r.imported_favs || 0} 个收藏夹`, 'ok', 5000);
      if (inp) inp.value = '';
    } catch (e) {
      toast('导入没成功：' + e.message, 'err', 7000);
    }
    btn.classList.remove('is-busy');
    btn.disabled = false;
  }

  // =========================================================
  // 聚焦参数 ?focus=<target_key>
  // =========================================================
  // Only the most recent click matters. Never replace an editor to deliver a card.
  let pendingCard = null;
  let focusingCard = false;

  function focusBlocked(card) {
    return modalKind || S.lb || (S.drawer && !(card.fromAdd && S.drawer === 'settings'))
      || ((S.activeTab === 'apps' || card.tab === 'apps') && window.PerchApps?.isEditing())
      || ((S.activeTab === 'pm' || card.tab === 'pm') && window.PerchPM?.isEditing());
  }

  function resumeCardFocus() {
    if (!pendingCard || focusingCard || focusBlocked(pendingCard)) return;
    focusingCard = true;
    // A card may come from an item created since the last 30-second refresh.
    loadBoot({ silent: true }).then((ok) => {
      const card = pendingCard;
      if (focusBlocked(card)) return;
      pendingCard = null;
      if (!ok) { toast('无法刷新提醒，请稍后再试', 'err'); return; }
      closeMenu();
      if (card.fromAdd && S.drawer === 'settings') closeDrawer();
      handleFocusParam(card.query);
    }).finally(() => { focusingCard = false; });
  }

  window.chrome?.webview?.addEventListener('message', ({ data }) => {
    if (data?.type !== 'perch-focus' || typeof data.path !== 'string' || !data.path.startsWith('/?')) return;
    const query = data.path.slice(2);
    pendingCard = { query, tab: new URLSearchParams(query).get('tab'), fromAdd: modalKind === 'app-source' };
    if (focusBlocked(pendingCard)) toast('已保留当前内容，结束编辑或关闭窗口内的面板后将打开提醒');
    resumeCardFocus();
  });

  function handleFocusParam(query = null) {
    let key = '';
    let tab = '';
    let pmRule = '';
    let appSource = '';
    try {
      const qs = new URLSearchParams(query ?? location.search);
      key = qs.get('focus') || '';
      tab = qs.get('tab') || '';
      pmRule = qs.get('pm_rule') || '';
      appSource = qs.get('source') || '';
      if (query === null && !key && location.hash.startsWith('#focus=')) key = decodeURIComponent(location.hash.slice(7));
    } catch (e) { key = ''; }
    if (query !== null && appSource && !S.appSources.some((s) => s.id === appSource)) {
      toast('这个应用提醒已不存在', 'info');
      return;
    }
    if (tab === 'apps' || appSource) {
      try { history.replaceState(null, '', location.pathname); } catch (e) { /* ignore */ }
      const list = Array.isArray(S.appSources) ? S.appSources : [];
      if (list.length) {
        if (appSource) {
          const hit = list.find((s) => s && s.id === appSource);
          if (hit) {
            if (window.PerchApps && window.PerchApps.selectSource) window.PerchApps.selectSource(appSource);
          } else {
            toast('这个应用提醒已不存在', 'info');
          }
        }
        switchTab('apps');
      } else {
        if (appSource) toast('这个应用提醒已不存在', 'info');
        switchTab('video');
      }
      return;
    }
    if (tab === 'pm' || pmRule) {
      try { history.replaceState(null, '', location.pathname); } catch (e) { /* ignore */ }
      switchTab('pm');
      if (pmRule && window.PerchPM && window.PerchPM.selectRule) window.PerchPM.selectRule(pmRule);
      return;
    }
    if (!key) return;
    try { history.replaceState(null, '', location.pathname); } catch (e) { /* ignore */ }
    switchTab('video');
    const t = S.targets.find((x) => x.target_key === key);
    if (!t) { toast('要打开的条目不在清单里了', 'info'); return; }
    if (!filteredTargets().some((x) => x.target_key === key)) {
      S.query = '';
      el.search.value = '';
      S.filter = 'all';
      renderList();
    }
    selectTarget(key, { scroll: true, flash: true });
  }

  // =========================================================
  // 事件
  // =========================================================
  el.pasteForm.addEventListener('submit', submitPaste);
  el.pasteInput.addEventListener('input', updatePasteKind);

  el.search.addEventListener('input', () => { S.query = el.search.value; renderList(); });

  el.seg.addEventListener('click', (e) => {
    const b = e.target.closest('button[data-filter]');
    if (!b) return;
    S.filter = b.dataset.filter;
    renderList();
  });

  el.tlist.addEventListener('click', (e) => {
    const li = e.target.closest('.titem');
    if (li) selectTarget(li.dataset.key);
  });
  el.tlist.addEventListener('keydown', (e) => {
    const li = e.target.closest('.titem');
    if (!li) return;
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); selectTarget(li.dataset.key); }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const sib = e.key === 'ArrowDown' ? li.nextElementSibling : li.previousElementSibling;
      if (sib && sib.classList.contains('titem')) { sib.focus(); selectTarget(sib.dataset.key); }
    }
  });

  // 详情区输入
  el.detailPane.addEventListener('input', (e) => {
    if (e.target.id === 'note') onNoteInput(e);
  });
  el.detailPane.addEventListener('focusout', (e) => {
    if (e.target.id === 'note') flushNote();
  });
  el.detailPane.addEventListener('change', (e) => {
    const t = e.target;
    if (t.matches('[data-action="target-preset"]')) patchTarget({ preset_id: t.value }, '关键词场景已更新');
    if (t.id === 'target-kw') {
      const v = t.value.trim();
      if (S.detail && v !== (S.detail.custom_keywords || '')) patchTarget({ custom_keywords: v }, v ? '已按这些关键词判断' : '已改回按场景判断');
    }
  });
  el.detailPane.addEventListener('toggle', (e) => {
    if (e.target.id === 'opts-fold') S.optsOpen = e.target.open;
  }, true);

  // 抽屉输入
  el.drawer.addEventListener('submit', (e) => {
    e.preventDefault();
    if (e.target.id === 'fav-form') favSearch($('#fav-q', el.drawer).value);
    if (e.target.id === 'ch-form') saveChannel();
  });
  el.drawer.addEventListener('change', (e) => {
    const t = e.target;
    if (t.matches('[data-action="set-select"]')) {
      const k = t.dataset.key;
      const v = t.dataset.num ? Number(t.value) : t.value;
      S.settings[k] = v;
      saveSettings({ [k]: v });
    } else if (t.matches('[data-action="set-preset"]')) {
      const p = S.presets.find((x) => x.id === t.value);
      const patch = { default_preset: t.value };
      if (p && Array.isArray(p.keywords)) patch.custom_keywords = p.keywords.join(', ');
      saveSettings(patch, { rerender: true });
    } else if (t.matches('[data-action="set-net"]')) {
      saveSettings({ network_mode: t.value }, { rerender: true });
    } else if (t.matches('[data-action="ch-preset"]')) {
      syncChannelForm();
      renderDrawer();
    } else if (t.type === 'checkbox' && t.closest('.radio')) {
      t.closest('.radio').classList.toggle('is-on', t.checked);
    }
  });
  el.drawer.addEventListener('input', (e) => {
    if (e.target.dataset && e.target.dataset.textKey) onSettingText(e.target);
  });
  el.drawer.addEventListener('focusout', (e) => {
    const t = e.target;
    if (t.dataset && t.dataset.textKey && settingTextTimers[t.dataset.textKey]) commitSettingText(t);
  });
  el.drawer.addEventListener('toggle', (e) => {
    if (e.target.id === 'adv-fold') S.advOpen = e.target.open;
  }, true);

  // 全局点击分发
  document.addEventListener('click', (e) => {
    // 小菜单项
    const mi = e.target.closest('[data-menu]');
    if (mi) {
      const it = S.menuActions[Number(mi.dataset.menu)];
      closeMenu();
      if (it && it.run) it.run();
      return;
    }
    if (!el.popmenu.hidden && !e.target.closest('#popmenu')) closeMenu();

    const a = e.target.closest('[data-action]');
    if (!a) return;
    const act = a.dataset.action;

    switch (act) {
      case 'switch-tab': switchTab(a.dataset.tab); break;
      case 'wx-open': if (window.PerchPM && window.PerchPM.openWeixinModal) window.PerchPM.openWeixinModal(); break;
      case 'open-drawer': openDrawer(a.dataset.drawer); break;
      case 'close-drawer': closeDrawer(); break;
      case 'open-login': e.preventDefault(); openLogin(); break;
      case 'close-modal': closeModal(); break;
      case 'toggle-theme': applyTheme(document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark', true); if (S.drawer === 'settings') renderDrawer(); break;
      case 'retry-boot': loadBoot(); break;
      case 'resume-scheduler': S.settings.scheduler_paused = false; saveSettings({ scheduler_paused: false }).then(() => { if (S.drawer === 'settings') renderDrawer(); toast('已恢复自动检查', 'ok'); }); break;
      case 'scan-all': scanAll(); break;
      case 'set-filter': S.filter = a.dataset.filter; S.query = ''; el.search.value = ''; renderList(); if (!S.selectedKey) renderDetail(); break;
      case 'focus-paste': el.pasteInput.focus(); break;

      // 详情
      case 'back': flushNote(); setView('list'); break;
      case 'reload-detail': { const k = S.selectedKey; S.selectedKey = null; selectTarget(k); break; }
      case 'scan-one': scanOne(a); break;
      case 'set-status': {
        const st = a.dataset.status;
        if (S.detail && S.detail.status !== st) patchTarget({ status: st }, `已改为「${STATUS[st]}」`);
        break;
      }
      case 'copy-summary': if (S.detail) copyText(S.detail.copy_summary, '摘要已复制，可以直接粘贴给朋友或 AI'); break;
      case 'detail-menu': e.stopPropagation(); openDetailMenu(a); break;
      case 'copy-res': {
        const r = S.detail && S.detail.resources && S.detail.resources[Number(a.dataset.i)];
        if (r) copyText(r.value, r.kind === 'code' ? `提取码 ${r.value} 已复制` : '已复制');
        break;
      }
      case 'copy-all-res': {
        const rs = (S.detail && S.detail.resources) || [];
        copyText(rs.map((r) => `[${r.label}] ${r.value}`).join('\n'), `已复制 ${rs.length} 项`);
        break;
      }
      case 'copy': copyText(a.dataset.text); break;
      case 'open-url': e.preventDefault(); openUrl(a.dataset.url); break;
      case 'tl-filter': S.tlFilter = a.dataset.cat; renderDetail({ keepScroll: true }); break;
      case 'toggle-base': {
        const sigs = (S.detail && S.detail.signals) || [];
        const freshCount = sigs.filter((s) => !s.is_baseline).length;
        const cur = S.baseOpen == null ? freshCount === 0 : S.baseOpen;
        S.baseOpen = !cur;
        renderDetail({ keepScroll: true });
        break;
      }
      case 'expand': {
        const id = a.dataset.id;
        const key = id.startsWith('__') ? id : Number(id);
        if (S.expanded.has(key)) S.expanded.delete(key); else S.expanded.add(key);
        renderDetail({ keepScroll: true });
        break;
      }
      case 'read-all': readAll(); break;
      case 'read-sig': readSig(a.dataset.id); break;
      case 'toggle-target': {
        const f = a.dataset.field;
        const next = a.getAttribute('aria-checked') !== 'true';
        a.setAttribute('aria-checked', next ? 'true' : 'false');
        a.classList.add('is-busy');
        const msgs = {
          up_only: next ? '已改为只看 UP 主' : '已恢复：路人留的链接也会提醒',
          deep_scan: next ? '已开启深度扫描' : '已关闭深度扫描',
          monitor_up_dynamics: next ? '已开始关注 UP 主动态' : '已暂停监听 UP 主动态',
        };
        patchTarget({ [f]: next }, msgs[f]);
        break;
      }
      case 'view-cover': if (S.detail && S.detail.cover_url) openLightbox([S.detail.cover_url], 0); break;
      case 'view-img': {
        const s = S.detail && (S.detail.signals || []).find((x) => String(x.id) === a.dataset.sig);
        if (s) openLightbox(sigImages(s), Number(a.dataset.i));
        break;
      }

      // 看大图
      case 'lb-close': closeLightbox(); break;
      case 'lb-close-bg': if (e.target === a) closeLightbox(); break;
      case 'lb-prev': e.stopPropagation(); lbStep(-1); break;
      case 'lb-next': e.stopPropagation(); lbStep(1); break;
      case 'lb-open': if (S.lb) openUrl(String(S.lb.urls[S.lb.i]).replace(/^\/\//, 'https://')); break;

      // 确认 / 登录
      case 'confirm-yes': answerConfirm(true); break;
      case 'confirm-no': answerConfirm(false); break;
      case 'qr-refresh': startQr(); break;
      case 'logout': logout(a); break;

      // 收藏夹
      case 'fav-scope': {
        const input = $('#fav-q', el.drawer);
        if (input) S.fav.lastQuery = input.value;
        S.fav.synced = a.dataset.scope === 'synced';
        renderDrawer();
        $('#dr-body', el.drawer).scrollTop = 0;
        break;
      }
      case 'fav-search-retry': favSearch($('#fav-q', el.drawer).value); break;
      case 'fav-pick-user': favLoadFolders(a.dataset.uid, a.dataset.uname); break;
      case 'fav-refresh': favLoadFolders('refresh', ''); break;
      case 'fav-load-retry': if (favLastLoad) favLoadFolders(favLastLoad.uid, favLastLoad.uname); break;
      case 'fav-toggle': favToggle(a.dataset.id, a); break;
      case 'fav-sync': favSyncAll(); break;

      // 提醒
      case 'ch-add': S.nt.picking = true; S.nt.editing = null; renderDrawer(); break;
      case 'ch-more': S.nt.showMore = true; renderDrawer(); break;
      case 'ch-cancel-pick': S.nt.picking = false; S.nt.showMore = false; renderDrawer(); break;
      case 'ch-pick': {
        const kind = a.dataset.kind;
        if (kind === 'weixin_ilink') {
          S.nt.picking = false;
          renderDrawer();
          if (window.PerchPM && window.PerchPM.openWeixinModal) window.PerchPM.openWeixinModal();
          break;
        }
        const cfg = kind === 'smtp_email'
          ? { preset: 'qq', ssl: true, port: 465 }
          : (kind === 'onebot_v11' || kind === 'milky')
            ? { target_type: 'private' }
            : kind === 'qq_official'
              ? { target_type: 'group', sandbox: false }
              : kind === 'satori'
                ? { platform: 'onebot' }
                : {};
        S.nt.editing = { isNew: true, kind, config: cfg, name: shortName(kind), enabled: true };
        S.nt.picking = false;
        renderDrawer();
        setTimeout(() => { const f = $('#ch-form input:not([type=checkbox])', el.drawer); if (f) f.focus(); }, 30);
        break;
      }
      case 'ch-edit': {
        const c = S.channels.find((x) => x.id === a.dataset.id);
        if (c) { S.nt.editing = { isNew: false, id: c.id, kind: c.kind, name: c.name, enabled: c.enabled, config: Object.assign({}, c.config || {}) }; S.nt.picking = false; renderDrawer(); }
        break;
      }
      case 'ch-cancel': S.nt.editing = null; renderDrawer(); break;
      case 'ch-test': testChannel(a.dataset.id); break;
      case 'ch-toggle': toggleChannel(a.dataset.id); break;
      case 'ch-delete': deleteChannel(a.dataset.id); break;

      // 设置
      case 'set-toggle': {
        const k = a.dataset.key;
        const next = a.getAttribute('aria-checked') !== 'true';
        a.setAttribute('aria-checked', next ? 'true' : 'false');
        a.disabled = true;
        saveSettings({ [k]: next }).finally(() => { a.disabled = false; });
        break;
      }
      case 'set-theme': applyTheme(a.dataset.themeVal, true); renderDrawer(); break;
      case 'tpl-reset': {
        const ta = $('[data-text-key="prompt_template"]', el.drawer);
        if (ta) ta.value = DEFAULT_TEMPLATE;
        S.settings.prompt_template = DEFAULT_TEMPLATE;
        saveSettings({ prompt_template: DEFAULT_TEMPLATE });
        break;
      }
      case 'import-legacy': importLegacy(a); break;
      default: break;
    }
  });

  // 点击弹窗外侧关闭（确认框除外）
  el.modalLayer.addEventListener('mousedown', (e) => {
    if (e.target === el.modalLayer) {
      if (modalKind === 'confirm') answerConfirm(false);
      else closeModal();
    }
  });

  // 图片加载失败：换成占位图标
  document.addEventListener('error', (e) => {
    const t = e.target;
    if (!(t instanceof HTMLImageElement) || !t.dataset.fallback) return;
    const wrap = t.parentElement;
    if (!wrap) return;
    const ic = t.dataset.fallback;
    if (wrap.classList.contains('thumb')) { wrap.classList.add('is-broken'); wrap.insertAdjacentHTML('beforeend', icon('image')); t.remove(); return; }
    t.replaceWith(document.createRange().createContextualFragment(icon(ic)));
  }, true);

  // 键盘
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      if (S.lb) { closeLightbox(); return; }
      if (!el.popmenu.hidden) { closeMenu(); return; }
      if (modalKind) { if (modalKind === 'confirm') answerConfirm(false); else closeModal(); return; }
      if (S.drawer) { closeDrawer(); return; }
    }
    if (S.lb) {
      if (e.key === 'ArrowLeft') lbStep(-1);
      if (e.key === 'ArrowRight') lbStep(1);
      return;
    }
    if (S.activeTab === 'video' && (e.ctrlKey || e.metaKey) && (e.key === 'l' || e.key === 'L')) { e.preventDefault(); el.pasteInput.focus(); el.pasteInput.select(); }
  });

  // 在空白处 Ctrl+V：直接把 B 站链接放进顶部输入框
  document.addEventListener('paste', (e) => {
    if (S.activeTab !== 'video') return;
    const t = e.target;
    if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
    if (modalKind || S.drawer || S.lb) return;
    const text = (e.clipboardData && e.clipboardData.getData('text')) || '';
    const k = guessKind(text);
    if (!k || k.id === 'unknown') return;
    e.preventDefault();
    el.pasteInput.value = text.trim();
    updatePasteKind();
    el.pasteInput.focus();
    toast('已放进输入框，按回车开始蹲', 'info');
  });

  window.addEventListener('beforeunload', () => { flushNote(); });

  // 定时刷新清单（窗口在前台时）
  setInterval(() => {
    if (document.hidden || !S.loaded || S.scanAllRunning || adding) return;
    loadBoot({ silent: true });
  }, 30000);
  // 断线时更快重试
  setInterval(() => { if (S.offline) loadBoot({ silent: true }); }, 6000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden && S.loaded) loadBoot({ silent: true }); });

  // 暴露内部桥接供 pm.js / apps.js 复用同一套主题、弹窗与请求工具
  window.__perch = {
    S, el, $, $$, enc, esc, icon, imgUrl, fmtNum, relTime, fullDate,
    api, toast, copyText, openUrl, openLogin, showModal, closeModal, confirmDialog,
    closeDrawer, openMenu, loadBoot, renderTopbar, renderDrawer, flushSettingText, switchTab,
    getModalKind: () => modalKind, resumeCardFocus,
  };

  // ---------- 启动 ----------
  applyTheme(document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light', false);
  renderAll();
  loadBoot();
})();
