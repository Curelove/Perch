# 安全与隐私说明（Security & Privacy）

Perch 在设计之初就把「**不需要你信任作者**」作为第一原则。你可以用下面 5 条硬机制直接核验本仓库的每一行代码：

## 1. 默认零登录即可使用
- 打开 Perch 粘贴 B 站视频 / 动态 / 专栏链接，或输入 B 站昵称 / UID 同步你的**公开收藏夹**，全程**不需要登录 B 站、不需要提供 Cookie**。
- 只有需要同步「私密收藏夹」、开启「蹲私信」分区或大批量高强度监控防限流时，才需要可选启用扫码登录。

## 2. 纯本地运行，无作者中转服务器，无遥测
- Perch 没有作者托管的后端服务，也没有任何统计上报。
- 所有 B 站数据请求直接由你的本机发往 B 站官方域名（详见 `perch/network.py` 中的 `ALLOWED_BILI_HOSTS` 白名单）；所有手机通知（含可选的腾讯官方微信 iLink 机器人 `ilinkai.weixin.qq.com`）均直接由你的本机发出，无任何作者中转。

## 3. 严格只读（仅 GET）
- `perch/bili_api.py` 与 `perch/network.py` 对 B 站接口只实现了 HTTP `GET` 请求，全仓**不存在**任何评论、点赞、投币、转发、修改收藏夹、发送私信或标记私信已读（`update_ack`）的写入代码。

## 4. 官方二维码登录 + 本机系统加密存储
- 可选 B 站扫码登录仅调用官方接口 `passport.bilibili.com/x/passport-login/web/qrcode/*`，并严格校验二维码目标域名（`passport.bilibili.com` / `account.bilibili.com` / `passport.biligame.com`），绝不索取账号密码。
- 登录凭据与可选微信 iLink 机器人令牌在 Windows 上均通过系统 **DPAPI（`CryptProtectData`，当前 Windows 账户独占密钥）** 加密存入 `%LOCALAPPDATA%\Perch\secrets\`（`bili_auth.dpapi` / `weixin_ilink.dpapi`），不放进软件便携目录，防止打包或网盘同步时意外泄密。
- 如仅用于蹲视频，仍建议优先免登录或使用小号扫码；「蹲私信」仅按需在登录本人对应账号后生效。

## 5. 桌面隐私边界

- Windows 版从 v2.0.0 正式版起，默认只在本机提醒私信。开启外部私信提醒后，新匹配内容、发件人和消息链接可能被渠道服务商及收件人看见。关闭开关无法撤回已经提交或正在发送的消息。已发布的第一个 Beta 没有这个开关。
- 登录凭据受系统保护，消息、历史记录、部分渠道设置和本地数据库不享有同样的加密保护。分享时请勿附带数据目录。新版本不再把私信正文写入通知日志，更新不会清除旧日志。
- 本地服务没有账号访问控制。请勿将端口直接暴露到局域网或公网。同一台电脑上的程序可能读取服务数据。Docker 发布端口请绑定到 127.0.0.1。

## 6. 透明构建
- GitHub Releases 提供的 Windows 便携包全部由本仓库公开的 `.github/workflows/release.yml` 自动编译产出，并附带 `SHA256SUMS.txt` 校验文件，任何人均可自行从源码复现构建。

如发现任何安全隐患，请通过 GitHub Security Advisories 或 Issue 反馈。

## 软件更新

客户端默认通过 HTTPS 查询 Curelove/Perch 的 GitHub 正式发行版，遇到 API 不可用时可从同仓库 Latest 的 SHA256SUMS.txt 读取版本与校验值。代理和网络服务可能看到访问 GitHub 的网络信息。选择「忽略所有更新」可关闭查询。

SHA-256 用于核对下载文件，与发布包共用 GitHub 信任来源，不能替代独立代码签名。Android 还会检查包名、版本号与现有签名，再交由系统安装器。Windows 不需要管理员权限。旧版本的程序文件备份在应用目录 .perch-update- 开头的子目录内，数据备份仍由使用者自行管理。
