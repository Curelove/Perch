# Perch 前端接口与设计契约（供前端开发对接）

## 一、产品定位与体验原则（最高优先级）

**Perch** 是一个面向普通 B 站用户的开源 Windows 托盘桌面工具：帮你盯着某个 B 站视频、动态或专栏的后续更新（UP 主置顶评论、简介修改、楼中楼补发链接、新增分 P/合集、空间动态），蹲到了立刻桌面弹窗并可选发到手机。

### 界面必须守住的三条底线
1. **零生造词、说人话**：禁止出现「单稿情报案卷」「履约信号」「高信噪比基线」「四通道增量」「分级退火」「BYOC 总线」「蹲守标的」等硬造词。使用日常自然中文：
   - 状态：`正在蹲` / `已蹲到` / `已暂停`
   - 分类：`全部` / `UP 回复` / `置顶与简介` / `分P与合集` / `UP 动态` / `评论线索`
   - 入口：`同步收藏夹` / `提醒设置` / `更多设置` / `登录 B 站（可选）`
2. **新用户打开即用，绝不用配置和入口为难人**：
   - 默认零登录、默认已开启电脑桌面弹窗——打开后只需要做一件事：**把 B 站链接贴进顶部输入框按回车**，就开始蹲了。
   - 收藏夹同步支持「搜 B 站昵称 / 贴空间链接 / 填 UID」三合一（不需要登录就能拉出公开收藏夹勾选）；仅在需要私密收藏夹时才温和引导「扫码登录（可选）」。
   - 「提醒设置」默认把电脑桌面弹窗摆在最上面，下方「发到手机」只用简洁的卡片/折叠列表让用户按需点开自己要用的那 1 个通道（推荐 QQ 邮箱、企业微信/飞书/钉钉群机器人、Server酱/WxPusher/PushPlus、Bark/ntfy、OneBot QQ、Telegram/Discord/Webhook），不要一次把 14 个表单摊满屏幕！
   - 巡检高级项（智能降频、活跃时段、网络直连模式、自定义关键词、自定义复制模板、旧版数据导入、本地 RSS 地址）收纳在干净的折叠「高级选项」中。
3. **四态完备**：加载态（骨架/轻量提示）、空态（温润引导，含「搜昵称同步公开收藏夹」快捷按钮）、错误态（含清晰原因与「重试」按钮，以及 B 站限流冷却时的温和提示条）、正常态（含评论配图缩略图点击放大、置顶/简介修改前后对比、外链与提取码一键复制）。

---

## 二、后端 HTTP API 全量契约（服务基址 `http://127.0.0.1:<port>`）

前端为纯静态资源，放在 `ui/` 目录下（入口 `ui/index.html`，样式与脚本使用相对路径或根路径 `/styles.css`、`/app.js`；禁止依赖外网 CDN 字体或外网脚本，保证完全离线流畅运行）。

### 本机应用提醒扩展

应用管理、事件约定与卡片行为以 [本机应用提醒规格](APP_SOURCES_SPEC.md) 为准。初始化和操作后内嵌的初始化响应共用 `app_sources`、`app_sources_available`。无来源时隐藏应用标签，无管理权限时也隐藏设置入口。独立 Web 版使用浏览器同源检查，桌面管理凭证由 WebView2 宿主按请求附加，前端无需保存凭据。

页面第一次完成初始化后向宿主发送 `perch-ready`。宿主用 `perch-focus` 消息发送已有的相对定位路径，页面只解析查询参数，在当前文档定位。一次性说明和规则编辑期间推迟定位，连续点击只保留最新目标。

### 1. 初始化与全局状态
- `GET /api/bootstrap`
  返回：
  ```json
  {
    "ok": true,
    "app": "Perch",
    "version": "2.0.0-beta.1",
    "targets": [ /* 列表项，按状态与未读排序 */ ],
    "unread_total": 0,
    "settings": {
      "poll_interval_min": 20,
      "active_hour_start": 8,
      "active_hour_end": 23,
      "scheduler_paused": false,
      "smart_backoff": true,
      "notify_up_dynamics": true,
      "notify_community_links": true,
      "fav_auto_pause_removed": false,
      "default_preset": "resources",
      "custom_keywords": "...",
      "network_mode": "system",
      "custom_proxy": "",
      "theme": "light",
      "close_to_tray": true,
      "auto_start": false,
      "prompt_template": "...",
      "fav_lookup_uid": "",
      "fav_lookup_name": ""
    },
    "presets": [
      { "id": "resources", "name": "工具与开源资源", "desc": "...", "keywords": [...] }
    ],
    "fav_folders": [
      { "media_id": "...", "owner_uid": 0, "owner_name": "", "title": "...", "media_count": 5, "is_public": true, "enabled": false, "last_synced_at": 0, "last_error": "" }
    ],
    "notify_channels": [
      { "id": "desktop_toast", "kind": "desktop_toast", "name": "电脑桌面弹窗", "enabled": true, "config": {}, "last_ok_at": 0, "last_error": "" }
    ],
    "channel_catalog": [ { "kind": "...", "name": "...", "group": "desktop|mobile|advanced", "desc": "..." } ],
    "smtp_presets": { "qq": { "host": "smtp.qq.com", "port": 465, "ssl": true, "label": "QQ 邮箱" }, ... },
    "notify_logs": [ { "id": 1, "created_at": 0, "channel_name": "", "ok": 1, "signal_count": 1, "summary": "", "error": "" } ],
    "last_poll_run": null,
    "auth": { "mode": "zero_login|logged_in", "logged_in": false, "expired": false, "uid": 0, "uname": "", "face": "", "storage": "Windows DPAPI 加密", "error": "" },
    "cooldown": { "active": false, "until_ts": 0, "remaining_sec": 0, "reason": "" },
    "network": { "mode": "system", "direct_cn_supported": true },
    "scan_busy": false
  }
  ```

### 2. 蹲守条目（视频 / 动态 / 专栏）
- `POST /api/targets`
  请求：`{ "input": "BV号 / b23.tv / 视频/动态/专栏链接", "watch_note": "可选备注", "preset_id": "可选预设ID" }`
  返回：`{ "ok": true, "target_key": "...", "target_type": "video|dynamic|article", "already_existed": false, "scan": {...}, "target": { /* 含 signals, resources, copy_summary */ } }`
- `GET /api/targets/<encoded_target_key>`
  返回：`{ "ok": true, "target": { ...detail, "signals": [...], "resources": [...], "copy_summary": "..." } }`
  > 注意：`target_key` 可能含冒号（如 `dyn:123456`），前端 URL 拼接请统一 `encodeURIComponent(target_key)`。
  > 每条 `signal` 包含：`id`, `channel` (`pinned_added|pinned_changed|pinned_removed|desc_changed|pages_added|season_added|up_comment|up_subreply|up_dynamic|community_clue`), `priority`, `is_baseline`, `is_read`, `is_up`, `author_name`, `title`, `content`, `parent_author`, `parent_content`, `diff_before`, `diff_after`, `clues`, `images` (数组，每张图通过 `/api/image?url=...` 代理展示，`&full=1` 看原图), `jump_url`, `source_ts`。
- `POST /api/targets/<encoded_target_key>/scan` — 立即检查单条
- `POST /api/targets/<encoded_target_key>/read-all` — 全部标为已读
- `PATCH /api/targets/<encoded_target_key>` — 更新 `{ watch_note?, status?: "watching"|"found"|"paused", monitor_up_dynamics?, up_only?, deep_scan?, preset_id?, custom_keywords? }`
- `DELETE /api/targets/<encoded_target_key>` — 移出清单
- `POST /api/signals/<id>/read` — `{ "is_read": true }`
- `POST /api/scan-all` — 立即检查全部（`{ "sync_favs": true }`），返回最新 `bootstrap`

### 3. 收藏夹免登录查找与同步
- `GET /api/users/search?q=<昵称或UID或空间链接>`
  返回：`{ "ok": true, "uid": 12345 /* 若直接识别到UID */, "users": [ { "uid": 0, "uname": "", "face": "", "sign": "", "fans": 0 } ] }`
- `GET /api/fav-folders?uid=<UID>&uname=<可选昵称>` — 拉取该账号的公开收藏夹（若已登录且同账号，同时包含私密收藏夹）
- `GET /api/fav-folders?refresh=1` — 刷新已绑账号收藏夹
- `POST /api/fav-folders/<media_id>/toggle` — `{ "enabled": true, "sync_now": true }`
- `POST /api/fav-folders/sync` — 立即同步全部已开启收藏夹

### 4. 可选 B 站扫码登录（Tier 1）
- `GET /api/auth?force=1` — 重新检测登录态
- `POST /api/auth/qr/start` — 返回 `{ "ok": true, "qrcode_key": "...", "qr_image": "data:image/svg+xml;base64,...", "expires_in": 180 }`
- `GET /api/auth/qr/poll?key=<qrcode_key>` — 返回 `{ "ok": true, "status": "waiting|scanned|expired|done|error", "message": "...", "auth": {...} }`
- `POST /api/auth/logout` — 清除本地加密凭证并自动切回免登录模式

### 5. 多通道提醒（BYOC）
- `GET /api/notifiers` — 获取当前已配置通道与目录
- `POST /api/notifiers` — 新增或更新通道：`{ "id": "可省略或传已有id", "kind": "smtp_email|wecom|feishu|dingtalk|bark|ntfy|serverchan|wxpusher|pushplus|onebot_v11|telegram|discord|webhook|desktop_toast", "name": "显示名称", "enabled": true, "config": { ... } }`
  各 `kind` 的 `config` 字段：
  - `desktop_toast`: `{}`
  - `smtp_email`: `{ preset: "qq|163|gmail|custom", host?, port?, ssl?, username, password, to_email }`
  - `wecom`: `{ webhook_url }`
  - `feishu`: `{ webhook_url, secret? }`
  - `dingtalk`: `{ webhook_url, secret? }`
  - `serverchan`: `{ sendkey }`
  - `wxpusher`: `{ app_token, uid }`
  - `pushplus`: `{ token }`
  - `bark`: `{ url }`
  - `ntfy`: `{ url, token? }`
  - `onebot_v11`: `{ base_url, token?, target_type: "private|group", target_id }`
  - `telegram`: `{ bot_token, chat_id }`
  - `discord`: `{ webhook_url }`
  - `webhook`: `{ url, token? }`
- `DELETE /api/notifiers/<id>` — 删除渠道（`desktop_toast` 不可删，仅可关闭）
- `POST /api/notifiers/<id>/test` — 发送一条测试提醒验证连通性
- 本地 RSS 地址：`GET /rss.xml`（前端可展示可一键复制的地址 `${location.origin}/rss.xml`）

### 6. 设置、外链、图片代理与旧版迁移
- `POST /api/settings` — 局部更新设置项（含 `theme`, `poll_interval_min`, `active_hour_start`, `active_hour_end`, `scheduler_paused`, `smart_backoff`, `network_mode`, `custom_proxy`, `close_to_tray`, `auto_start`, `default_preset`, `custom_keywords`, `prompt_template`, `notify_up_dynamics`, `notify_community_links`, `fav_auto_pause_removed`）
- `POST /api/import-legacy` — `{ "path": "旧版 radar.db 完整路径" }`
- `POST /api/open-external` — `{ "url": "https://..." }`（在系统默认浏览器打开外链）
- `GET /api/image?url=<encoded_bili_img_url>`（可选 `&full=1` 取原图，用于视频封面、头像与评论区配图）
- 支持 URL hash / query 聚焦指定条目：当 Windows 托盘通知点击唤起页面时，宿主会导航至 `/?focus=<encoded_target_key>`，前端加载后应自动选中该条目！
