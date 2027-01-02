# 本机应用提醒接入说明

本功能让本机上的其他软件或本地 Agent 通过 HTTP 向 Perch 发送一条「某事发生了」的结构化信号。Perch 负责去重、落库、按规则决定是否弹出桌面卡片，全部文案由 Perch 本地模板控制，不接收任意文字、链接、路径或命令。

## 使用前先确认权限

- **桌面版**由用户在 Perch 窗口添加和管理来源。除浏览器同源检查外，宿主还会为当前窗口附加仅本次启动有效的管理凭证。单独打开它的本机地址、伪造同源头或持有来源密钥，都不足以管理应用。初始化摘要、卡片和应用未读统计也受保护。
- **独立 Web 版**保留同源检查，防止跨站网页调用和普通脚本误操作。本机程序可以伪造请求头，请只在可信的本机环境使用。Web 页面能接收和查看记录，桌面卡片需要 Windows 宿主。
- **发件方**只使用自己的来源密钥，调用下方事件接收地址。该接口接受未带 `Sec-Fetch-Site` 或值为 `none` 的请求，拒绝浏览器页面直接发件。请使用回环地址直连，禁止代理和重定向。接入说明只在添加或轮换时显示密钥，关闭后复制的说明不含密钥。
- **可信范围**见 [安全说明](../SECURITY.md)。同一系统账户下能直接读写数据库、调试进程或操控窗口的程序仍在信任边界内。来源消息只用于提醒，不能代替真实支付核验。

## 1. 最简事件约定

```text
POST http://127.0.0.1:<端口>/api/apps/<source_id>/events
Authorization: Bearer <来源密钥>
Content-Type: application/json
```

以下仅展示数据格式。实际发送时请用事件发生时的 Unix 秒数替换示例时间。

```json
{
  "events": [
    {"id": "e7Kq2x9LmP4sVb1T", "type": "sponsor", "ts": 1767331200, "value": 30}
  ]
}
```

### 允许的字段（只允许这 5 个）

出现任何其他字段（例如 `title`、`url`、`text`、`cmd`、`path`）都会被单条拒收，原因码为 `unknown_field`。

| 字段 | 必填 | 约束 |
|---|---|---|
| `id` | 是 | `^[A-Za-z0-9_-]{8,64}$`。产生事件时随机生成，重试时原样复用；不要放订单号、用户号等可识别信息。去重键为 `(source_id, id)`。 |
| `type` | 是 | 必须属于该来源所选模板允许的事件类型，或保留类型 `test`。 |
| `ts` | 是 | 事件发生的 Unix 秒整数，允许范围 `[现在 - 30 天, 现在 + 5 分钟]`。 |
| `value` | 否 | 有限非负数字，不超过 `1e9`。收款类（`sponsor`、`unmatched_payment`）与 `task_done` 拒绝负数；收款类统一按 2 位小数（`round(val, 2)`）存储、比较下限与显示（如 `¥30.00`）；`task_failed` 与 `test` 不使用数值（传入时忽略并存为 `null`）。 |
| `sender_notified` | 否 | 布尔值。仅当 Perch 长时间离线、发件方已自行弹过回退提醒，事后补发时传 `true`。 |

### 内置应用类型模板

| 模板 id | 界面名 | 允许的 `type` | 显示文案 | `value` 含义 |
|---|---|---|---|---|
| `payments` | 收款与赞助 | `sponsor` | 收到方案赞助 | 金额（元） |
| `payments` | 收款与赞助 | `unmatched_payment` | 有一笔付款没对上方案 | 金额（元），角标「需要核对」 |
| `tasks` | 任务与进度 | `task_done` | 任务完成 | 用时（秒，可省略） |
| `tasks` | 任务与进度 | `task_failed` | 任务没完成 | 无 |
| 所有模板 | 保留类型 | `test` | 试发成功 | 无，绕过免打扰且不计入未读，桌面满位时仍可能不展示 |

### 请求限制与状态码

- 请求体上限：`32 KB`
- 单次批次上限：`50` 条
- `401 bad_key`：来源密钥不对
- `403 source_revoked`：来源已撤销（发件方必须立刻停止发送）
- `404 unknown_source`：来源不存在
- `400 bad_request`：请求体格式错误、字段集合错误、超过 32 KB 或超过 50 条
- `200`（数据库写入提交后才返回）：

```json
{
  "ok": true,
  "accepted": ["e7Kq2x9LmP4sVb1T"],
  "duplicate": [],
  "rejected": [{"id": "bad_item_1", "reason": "unknown_type"}]
}
```

### 拒收原因码与白话说明

| 原因码 | 界面白话提示 |
|---|---|
| `bad_key` | 密钥不对 |
| `unknown_type` | 事件类型不在允许范围 |
| `unknown_field` | 带了不允许的内容 |
| `bad_ts` | 时间不对 |
| `bad_id` | 编号格式不对 |
| `bad_value` | 数值不对 |
| `bad_request` | 请求格式不对或体积过大 |

### 提醒处理顺序

1. `type = test` → 试发，绕过免打扰，不计未读。
2. 该类型设为忽略 → 保留去重行，新行不存数值。不弹出、不显示、不计未读和补收提示。暂停或回退补发也遵循忽略规则。
3. `sender_notified = true` → 只记录（应用已自己提醒）。
4. 来源已暂停提醒 → 只记录（暂停期间收到）。
5. 该类型设为只记录，或收款金额低于下限 → 只记录。
6. 全局桌面免打扰开启 → 只记录（免打扰期间收到）。
7. 其余情况 → 弹出桌面卡片（`category = "app"`、`jump_url = ""`，不进 RSS 与任何外部推送渠道）。

### 连通状态

本机试发只检验本地处理流程。外部应用成功发来第一条新事件后显示已连接。之后某条数据被拒收时仍保持已连接，单独显示原因。部分成功的批次会同时反映收件与拒收，下一批无拒收的新收件会清除警告。重复事件、空批次和本机试发不改变连通状态。

换密钥需要重新验证连通，原有记录和去重信息保留。请用新密钥和新的随机事件 ID 试发。暂停时仍可收件和验证新密钥，恢复提醒后显示连通状态。

### 补收与合并卡片

- `received_at - ts > 300` 秒的普通事件标记为「补收」。
- 同一次请求里多条 `test` 事件最多弹出 1 张试发卡片。
- 同一次请求里需要弹出的普通事件达到 3 条及以上时，合并成 1 张卡片：
  - 全为补收：`补收 N 条离线期间的记录`
  - 补收与实时混合：`收到 N 条新记录（含 M 条补收）`
  - 全为实时：`收到 N 条新记录`
  - 若包含 `unmatched_payment`，均在末尾附加 `（其中 K 条需要核对）`。

- 收件确认以数据库提交为准。应用卡片在内存中单独保留最新 3 张，桌面满位时仅替换已有的应用卡片。若 3 张都来自原有渠道，新应用卡片不弹出、不响铃。请勿因没有看到卡片就重复发送。
- 点击卡片只在当前窗口定位。若正在查看一次性密钥或编辑规则，先保留当前内容，等用户完成操作再打开最后点击的提醒。

## 2. 单渠道约定

1. Perch 返回 HTTP 200 并把事件放入 `accepted` 或 `duplicate` 后，发件方必须把对应 `id` 从待发队列移除，不要再为同一条事件自己弹提醒（仅保留发件方自身应用内的未读状态即可）。
2. 出现 `rejected` 的条目不要重试，记在本地日志即可。
3. 网络失败或收到 5xx 时，保留在本地队列并按指数退避重试。
4. 只有 Perch 长时间连不上（建议不少于 10 分钟）时，发件方才自行弹一次回退提醒；等 Perch 恢复后补发时带上 `sender_notified: true`。
5. 收到 HTTP 401（密钥不对）停止发送，请用户在 Perch 里重新生成密钥后再配置。
6. 收到 HTTP 403（来源已撤销）必须立即停止发送，不要再重试。

## 3. Perch 生成的可复制接入说明样例

以下仅展示模拟值。接入时请从 Perch 复制自己的说明，勿将其中的密钥发往外部服务。示例命令含密钥，请注意系统剪贴板和命令行历史。

```text
来源由用户在 Perch 中添加。Agent 请只向下方接收地址发送事件，不要注册来源或调用管理接口。请仅在本机保存密钥，不要把它写进日志、仓库或外部服务。权限边界见 SECURITY.md。
请把以下信息配置到「模拟收款应用」或交给本地 Agent，用来向 Perch 发送桌面提醒事件：

- 接收地址：POST http://127.0.0.1:18991/api/apps/app_demo123456/events
- 来源编号：app_demo123456
- 来源密钥：pk_EXAMPLE_KEY_ONLY_SHOWN_ONCE
- 请求头：Authorization: Bearer pk_EXAMPLE_KEY_ONLY_SHOWN_ONCE
- 请求格式：Content-Type: application/json

【允许的事件类型】
  - sponsor（收到方案赞助，value：金额（元，最多 2 位小数））
  - unmatched_payment（有一笔付款没对上方案，value：金额（元））
  - test（试发，用于验证连接）

【请求体与字段规则】
请求体必须是 JSON 对象 {"events": [...]}，单次最多 50 条，整体不超过 32 KB。
每条事件只允许以下 5 个字段（不要发送任何文字内容、标题、链接、路径、命令或代码，多发任意字段都会被拒收）：
- id（必填）：8–64 位随机字母/数字/下划线/短横线，事件产生时生成，重试时原样复用；不要放订单号或用户号。
- type（必填）：上面列出的允许类型之一，或 test。
- ts（必填）：事件发生的 Unix 秒整数（允许范围：30 天前到 5 分钟后）。
- value（选填）：有限非负数字，不超过 1e9（收款金额按 2 位小数存储与比较；task_failed 和 test 不使用数值）。
- sender_notified（选填）：布尔值；仅当 Perch 长时间离线、应用已自行弹过回退提醒，事后补发时传 true。

【重试与单渠道约定】
1. 收到 HTTP 200 后，只把响应里 accepted 和 duplicate 中的 id 从本地待发队列删除。
2. rejected 中的条目不要重试，记在本地日志即可；网络连不上或 5xx 保留在本地队列并指数退避重试。
3. 收到 HTTP 401（密钥不对）停止发送，请用户在 Perch 里重新生成密钥后再配置。
4. 收到 HTTP 403（来源已撤销）必须立即停止发送，不要再重试。
5. Perch 确认收下后，发件方不要再为同一条事件自己弹提醒；只有 Perch 长时间连不上（建议不少于 10 分钟）时才由发件方弹一次回退提醒，补发时带 sender_notified: true。

【试发示例（Python 标准库）】
python -c "import json,secrets,time,http.client; conn=http.client.HTTPConnection('127.0.0.1:18991',timeout=5); conn.request('POST','/api/apps/app_demo123456/events', body=json.dumps({'events':[{'id':'t_'+secrets.token_hex(6),'type':'test','ts':int(time.time())}]}).encode(), headers={'Authorization':'Bearer pk_EXAMPLE_KEY_ONLY_SHOWN_ONCE','Content-Type':'application/json'}); print(conn.getresponse().read().decode())"

【试发示例（PowerShell）】
如果系统代理没有绕过本机地址，请使用上面的 Python 直连示例。
Invoke-RestMethod -MaximumRedirection 0 -Method Post -Uri "http://127.0.0.1:18991/api/apps/app_demo123456/events" -Headers @{Authorization="Bearer pk_EXAMPLE_KEY_ONLY_SHOWN_ONCE"} -ContentType "application/json" -Body (@{events=@(@{id=("t_"+[guid]::NewGuid().ToString("N").Substring(0,12));type="test";ts=[DateTimeOffset]::UtcNow.ToUnixTimeSeconds()})} | ConvertTo-Json -Depth 4 -Compress)
```

## 4. 本地模拟工具（仅用于隔离测试）

### 模拟发件方 `scripts/mock_app_sender.py`

脚本只向本机回环地址下的事件接收接口直连，禁用代理与重定向。每个来源单独维护队列。可通过进程环境变量 `PERCH_APP_KEY` 提供密钥，避免出现在参数中。以下示例使用模拟数据。

```powershell
# 1) 往本地待发队列写入 1 条赞助事件
python -X utf8 scripts/mock_app_sender.py --queue data/sim_pay.json --template payments --emit sponsor --value 30

# 2) 尝试发送队列（遇到断网自动指数退避，遇到 401/403 立即停止；换新 --key 或传 --resume 可解除 401 停发）
python -X utf8 scripts/mock_app_sender.py --queue data/sim_pay.json --url "http://127.0.0.1:18991/api/apps/<source_id>/events" --key "<api_key>" --flush
```

### 隔离演示数据 `scripts/dev_seed_app_sources.py`

```powershell
python -X utf8 scripts/dev_seed_app_sources.py --data-dir data/demo-active --state active
```

支持状态：`empty`、`active`、`backlog`、`error`、`revoked`。脚本内置安全检查，禁止向本机正在使用的正式 Perch 数据目录及便携模式正式目录（含 `portable.flag`）写入。
