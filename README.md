# Perch

[![Release](https://img.shields.io/badge/release-v2.1.0-D96B43?style=flat-square)](https://github.com/Curelove/Perch/releases/latest)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Android%20%7C%20Docker-3B6A7E?style=flat-square)](https://github.com/Curelove/Perch/releases)
[![Privacy](https://img.shields.io/badge/privacy-Pure%20Local%20%26%20Read--Only-4E7A61?style=flat-square)](SECURITY.md)
[![License](https://img.shields.io/badge/license-MIT-555555?style=flat-square)](LICENSE)

**安静常驻的开源 B 站蹲更与只读私信筛选工具**——当 UP 主说「整理好放评论区」「代码链接晚点贴置顶」「改简介补网盘」时，Perch 在本地安静替你盯着，发现变化后按设置提醒你；扫码登录后还可解锁「**蹲私信**」独立分区，等特定好友回复或从海量私信里捞出商单、约稿与高价值消息。

---

## 直接下载（正式版）

- **Windows 桌面便携版（推荐 · 零 Python / 零运行库安装）**：[Perch-win-x64-standalone.zip](https://github.com/Curelove/Perch/releases/latest/download/Perch-win-x64-standalone.zip)（解压后双击 `Perch.exe` 直接运行，常驻系统托盘）
- **Android 原生轻量版（无需连接电脑）**：[Perch-android-v2.1.0.apk](https://github.com/Curelove/Perch/releases/latest/download/Perch-android-v2.1.0.apk)（支持 B 站客户端一键「**分享 → 用 Perch 蹲更**」与系统原生通知栏提醒）
- **安装包校验文件**：[SHA256SUMS.txt](https://github.com/Curelove/Perch/releases/latest/download/SHA256SUMS.txt) · [查看全部 Releases](https://github.com/Curelove/Perch/releases)

> 当前为 `v2.1.0` 正式版，欢迎在 [Issues](https://github.com/Curelove/Perch/issues) 反馈任何问题或想要的功能。

---

## 实机演示

![Perch 实机演示](assets/demo.gif)

### 蹲视频与线索提取

![Perch 蹲视频界面](assets/preview-video.png)

### Windows 正式版更新

- 「同步收藏夹」中的「查找」只列出当前用户的收藏夹。粘贴单个收藏夹链接时，只列出该收藏夹。「已同步」可管理不同账号已开启的同步。
- 每次查看最近收藏的 30 条视频。如果两次检查之间新增更多视频，可能漏掉较早的新增项。仅在取得完整列表并核对总数后，才会按设置暂停取消收藏的视频。
- 「提醒设置」中的「把新私信发到其他提醒渠道」默认关闭。打开后，新匹配的私信内容和发件人将发送至所有启用的外部渠道。

### 蹲私信与多条件筛选

![Perch 蹲私信界面](assets/preview-pm.png)

---

## 它解决什么痛点？

B 站自带的「特别关注」只提醒 UP 主发了新稿件，但**不会**提醒你：

- 某个旧视频的 **置顶评论** 新增或换了下载链接
- 视频 **简介** 被 UP 主悄悄补充了代码仓库或网盘地址
- UP 主在评论区 **楼中楼** 回复某位网友补发了提取码、修复说明或配图
- 教程或连载稿件在原视频里 **新增了分 P** 或 **合集更新了下一集**
- 你给某位 UP 主或朋友发了私信想第一时间等回复，或者作为大粉创作者每天面对成百上千条私信，官方自带的「已关注 / 未关注」根本筛不出真正的合作、约稿与高价值私信

Perch 把这些「**以单条视频/动态/私信条件为中心**」的精准变动全部收进本地，自动提取里面的 GitHub / Gitee / HuggingFace / 夸克·百度·阿里·123·蓝奏网盘链接（含常见防吞链谐音或空格拆分写法）与提取码，让你一键复制或直达原帖。

---

## 核心亮点

- **零登录就能用，完全不需要信任作者**：粘贴任意 B 站视频（`BV` / `b23.tv`）、动态或专栏链接直接开蹲；输入昵称或 UID 即可免登录同步你的**公开收藏夹**——手机刷 B 站遇到「画饼视频」，顺手放进公开收藏夹就自动入队。
- **纯本地、严格只读、零中转服务器**：全仓对 B 站只发起只读 `GET` 请求，绝不点赞、不评论、不发消息，**蹲私信不请求标记已读**。Windows 端凭据通过系统 DPAPI 加密隔离存放（详见 [SECURITY.md](SECURITY.md)）。
- **登录后解锁「蹲私信」独立分区**：
  - **等某人回复**：从最近私信联系人里直接点选，或输入昵称 / UID / 主页链接，支持「只看我发过消息后对方的新回复」，问事等回信不错过。
  - **高价值私信智能筛选**：支持自由组合「互关好友 / 我的粉丝 / 我关注的人 / 未关注人与拦截箱」+「粉丝数区间」+「账号等级区间」+「仅官方认证账号」+「关键词与排除词」+「每天提醒时段」，内置 5 套常用模板，支持按规则独立静音归档。
- **不抢焦点的桌面悬浮卡片**：关闭窗口默认最小化到右下角托盘继续蹲守，支持开机静默自启；蹲到更新或目标私信时弹出独立悬浮通知卡片（不打断打字与游戏，悬停暂停倒计时，支持可选柔和提示音与托盘一键免打扰）。
- **自带通道推到手机（不经作者中转）**：内置本地 `/rss.xml`，按需直连 **QQ 邮箱 / SMTP 邮件**（长期挂机最稳）、**微信官方 iLink 扫码直连**、**企业微信 / 飞书 / 钉钉群机器人**、**Bark（iOS）/ ntfy**、**Server酱 / WxPusher / PushPlus**、**主流自建 QQ 机器人协议（OneBot v11 HTTP/WS · Satori · Milky · QQ 官方机器人 OpenAPI v2，兼容 NapCat / Lagrange / LLBot / Koishi / Chronocat）**、**Telegram / Discord / 自定义 Webhook**。
- **独立轻量 Android 原生版**：纯 Java 原生编译仅约 170 KB，无需挂电脑即可独立蹲视频、同步公开收藏夹、接收 B 站系统分享菜单投喂与只读蹲私信，通过 Android 原生通知栏直达提醒。
- **智能退火防风控**：按目标静默时长自动拉长巡检间隔并加入随机抖动，遇 B 站临时限流自动退避冷却。

---

## 3 步极速上手

### Windows 桌面端（最推荐）

1. 从上方链接或 [Releases](https://github.com/Curelove/Perch/releases) 下载 `Perch-win-x64-standalone.zip` 并解压到有写入权限的文件夹。
2. 双击 **`Perch.exe`** 启动（无需安装 Python 或 .NET；仅依赖 Windows 10/11 自带的 WebView2）。
3. 把想蹲的 B 站视频链接粘进顶部输入框回车，或在「同步收藏夹」里填上你的昵称/UID 勾选公开收藏夹即可。

### 软件更新

有新版时，点首页「查看更新」。Windows 选择「更新并重启」，Android 选择「下载并安装」并在系统安装页确认。检查更新不会弹窗或自动安装。只从 GitHub 获取公开版本信息和对应安装包，应用不会把清单、登录信息或私信提交给 GitHub。

「忽略本次」只隐藏当前版本。选择「忽略所有更新」后，首页不再展示更新，也会停止自动检查。要恢复，打开齿轮「设置 → 软件更新 → 重新开启软件更新」。

Windows 便携包需解压在可写目录。更新会先核对 SHA-256 和内置运行环境，再备份旧程序文件并尝试重启。替换失败会尝试回滚。清单、个人设置和 portable.flag 保留。源码、Docker 部署请通过原部署方式升级。

### Android 手机 / 平板端（独立运行）

1. 在手机或平板下载上方 `Perch-android-v2.1.0.apk` 并安装（首次安装允许此来源安装未知应用）。
2. 打开 Perch，授权通知权限（建议在系统电池设置里将 Perch 设为「不受限制 / 允许后台运行」，后台执行时间由系统决定）。
3. 以后在 B 站 App 刷到想蹲的视频，点「**分享 → 更多 → 用 Perch 蹲更**」即可一键入队；也可直接打开 App 粘贴视频链接或扫码开启只读蹲私信。

安卓轻量版主要跟踪视频，提醒发到本机通知栏。动态、专栏和外部发送渠道请用 Windows 版。收藏夹每次只检查最近的一部分视频，Android 最多 20 条，Windows 最多 30 条。

### iPhone / iOS 用户怎么用？

由于 iOS 系统会冻结第三方应用后台定时轮询（切后台约 30 秒挂起），独立安装 App 反而无法做到稳定蹲更。对 iPhone 用户最省心也最省电的组合是：

1. 在 Windows 电脑、NAS 或小主机上运行 Perch（支持桌面托盘或 Docker）。
2. 在 Perch 的「提醒设置」中启用 **Bark（免费开源 iOS 推送）**、**QQ 邮箱** 或 **微信扫码提醒**。
3. 平时在 iPhone 刷到想蹲的视频，顺手收藏进你的 B 站公开收藏夹，电脑/服务器上的 Perch 定期检查更新并通过你选择的渠道发送提醒。

### 从源码运行或 Docker 自托管

```bash
# 源码运行（Python 3.10+，零第三方 pip 依赖）
git clone https://github.com/Curelove/Perch.git
cd Perch
python -X utf8 perch/cli.py serve
# 浏览器打开 http://127.0.0.1:18968/
```

```bash
# Docker 部署（适合 NAS / 树莓派 / 云服务器 24 小时挂机）
docker build -t perch .
docker run -d --name perch -p 127.0.0.1:18968:18968 -v perch_data:/data perch
```

---

## 常见问题（FAQ）

- **必须登录 B 站账号才能用吗？**
  - 不需要。蹲公开视频、动态、专栏和同步公开收藏夹默认全程免登录；只有开启「蹲私信」或同步私密收藏夹时，才需要可选扫码登录。
- **蹲私信会不会把 B 站里的未读红点消掉？**
  - Perch 只读取私信列表和消息记录，不向 B 站发送标记已读或回复的请求。在 Perch 内标为已读只影响本机显示。B 站的未读状态以官方客户端为准。
- **如何接入我自己的 QQ 机器人？**
  - 在「提醒设置 → 添加手机提醒通道」中直接选择 **OneBot v11（HTTP / WebSocket）**、**Satori**、**Milky** 或 **QQ 官方机器人 OpenAPI v2**，填入你本地或服务器的地址与令牌即可，不绑定某一家框架。
- **下载包安全吗？怎么校验？**
  - 每次发版都会同步提供 `SHA256SUMS.txt`。在 Windows PowerShell 中运行 `Get-FileHash .\Perch-win-x64-standalone.zip -Algorithm SHA256` 即可比对哈希；也可以直接阅读源码自行编译：

```bash
# 运行全部核心单元测试
python -X utf8 tests/test_perch_core.py

# 附带真实 B 站免登录接口在线冒烟测试
python -X utf8 tests/test_perch_core.py --live

# 从源码打包 Windows 零依赖便携包
python -X utf8 packaging/build_portable.py --self-contained

# 从源码编译 Android APK（需本机 JDK 17+ 与 Android SDK 35）
python -X utf8 android/build_apk.py
```

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。如果觉得帮到了你，欢迎点一个 Star 或提交 Issue / PR 一起打磨。
