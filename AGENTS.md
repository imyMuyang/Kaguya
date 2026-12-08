# Kaguya · Agent 开发指南（AGENTS.md）

> 本文件是 Kaguya 后续所有实现的**唯一事实来源**。任何 Agent 在开始编码前必须先通读本文件，
> 尤其是「关键机制与约束」与「给后续 Agent 的提示」两节。本文件与代码不一致时，以本文件为准，
> 并同步修正代码或提交计划变更。

## 1. 项目简介

Kaguya 是一个**常驻 Windows 托盘**的 **Sunshine + Moonlight 宿主侧 Companion（伴侣工具）**。
它运行在被远控的这台机器（宿主 / host）上，配合 Sunshine 服务与 Moonlight 客户端使用，
在远控期间提供两项能力：

1. **隐私屏（Privacy Screen）**：远控期间在本机物理屏幕上显示纯黑覆盖层，且该覆盖层**不被
   Moonlight 抓屏捕获**，从而实现「本机看到的是黑屏，远端看到的是正常画面」。
2. **DPI 控制**：远控期间把「跟随隐私屏」的显示器切换到目标缩放比例，远控结束后**精确还原**
   原始缩放。通过调用外部 `SetDpi.exe` 实现，不使用逆向的 DisplayConfig 私有 API。

定位与边界：

- Kaguya **不是**远控服务端，也**不是**抓屏/编码工具。抓屏、编码、传输全部由 Sunshine 负责。
- Kaguya **不修改**分辨率与刷新率（首版明确不做）。
- Kaguya 只做「本机侧」的窗口与显示配置操作，通过 loopback HTTP 与 Sunshine 的 prep-cmd 集成。
- 形态为**无窗口、仅托盘**；所有配置修改通过本地 Web 页面完成，不弹出对话框（严重错误除外，见 4.1）。

## 2. 运行环境与前置条件

| 项 | 要求 |
| --- | --- |
| 操作系统 | Windows 10 2004（build 19041）及以上。`WDA_EXCLUDEFROMCAPTURE` 依赖该版本。 |
| 运行时 | Python 3.11+（标准库 `tomllib` 读 TOML）；当前构建环境为 Python 3.14。 |
| 权限 | 普通用户权限即可，无需管理员。 |
| Sunshine | 以 **Windows 服务**方式运行（session 0）。 |
| 打包 | PyInstaller **onedir**（`--onedir --noconsole`），非单文件。 |
| 第三方依赖 | Python 包：`pystray` + `Pillow`（托盘）；Web 用标准库 `http.server`；热键/窗口用 `ctypes`。外部 exe：`vendor/SetDpi.exe`。 |

## 3. 架构总览

### 组件图

```
                 ┌────────────────────────────────────────────────┐
                 │                Kaguya 主进程                    │
                 │  (python -m kaguya / Kaguya.exe)                │
                 │                                                │
  托盘图标 ──────▶│  tray/app.py (pystray)                         │
                 │        │  set_exit_callback / toggle_overlay_only_async
                 │        ▼                                       │
                 │  core/state.py (IDLE/PENDING/STREAMING)         │
                 │        │              │                        │
                 │        ▼              ▼                        │
                 │  winapi/overlay.py  winapi/dpi_fallback.py     │
                 │  (隐私屏覆盖层)      (调用 SetDpi.exe)          │
                 │        ▲              ▲                        │
                 │        └──── core/supervisor.py ────┘           │
                 │              (PENDING 激活 + 看门狗 1s/2s)      │
                 │                     ▲                          │
                 │  core/sunshine.py ───┘ (解析 sunshine.log 会话) │
                 │                                                │
                 │  core/ipc.py ◀── loopback HTTP ──┐              │
                 │  web/server.py (127.0.0.1:<port>)│              │
                 │  winapi/hotkey.py (Ctrl+Alt+B)    │              │
                 │  winapi/launch.py (拉起托盘)      │              │
                 │  log.py (文件日志 + 托盘气泡/告警)│              │
                 └────────┼──────────────────────────┼─────────────┘
                          │                          │
        Sunshine prep-cmd │                          │ 本地浏览器
   (session 0, 子进程)    │                          │ (127.0.0.1)
   Kaguya.exe --stream-start / --stream-end          │
                          └──── HTTP POST ───────────┘
```

### 一次远控的时序

1. Moonlight 发起连接 → Sunshine 准备会话。
2. Sunshine 执行 prep-cmd 的 `do`：`Kaguya.exe --stream-start`。
   - 该子进程运行在 session 0，**禁止创建任何窗口**。
   - 子进程读取端口发现文件拿到主进程 Web 端口，向
     `http://127.0.0.1:<port>/api/stream-start` 发 HTTP POST，**毫秒级返回后退出**。
   - 若托盘未运行，`signal_with_autostart()` 先在交互桌面拉起托盘（DETACHED 脱离 prep-cmd），
     等待端口/API 就绪后重试，保证 prep-cmd 返回 0。
3. Kaguya 主进程收到信号 → 状态机进入 `PENDING`（**先不黑屏**，因为应用先启动、客户端稍后才连）。
4. supervisor 确认真实连接（`CLIENT CONNECTED`）→ 状态机 `PENDING→STREAMING`：
   - 创建/显示隐私屏覆盖层（叠加 `WDA_EXCLUDEFROMCAPTURE`）。
   - 调用 `SetDpi.exe value` 读取并记录原始缩放，再 `SetDpi.exe <目标>` 切换。
5. 远控结束 → Sunshine 执行 `undo`：`Kaguya.exe --stream-end`（同样走 loopback HTTP）。
6. Kaguya 收到 `stream-end` → `STREAMING/PENDING→IDLE`：
   - 按记录的原始值调用 `SetDpi.exe <原值>` 精确还原 DPI。
   - 销毁覆盖层。
   - **复原完成后自动退出 Kaguya 主进程**（托盘图标 stop，`main()` 收尾返回）。
7. Sunshine 的 `undo` 在**会话终止时**执行（不是客户端断开时），因此还原时机与之对齐；
   若 Sunshine 崩溃未执行 `undo`，由看门狗在 `grace_seconds` 后自动还原并退出。
8. **启动时残留会话恢复**：Kaguya 被杀而远控未结束时，不会收到新的 prep-cmd。
   主进程启动 1.5s 后读取日志里最后一次 `CLIENT CONNECTED` / 会话开始的时间；
   超过 10s 且会话仍 active 时弹 Yes/No 模态框询问是否恢复。只有用户同意才进入
   `STREAMING`（升起遮罩 + 切 DPI）；拒绝、会话已结束或已经处于 PENDING/STREAMING
   则保持原状，避免打断正常启动流程。

## 4. 关键机制与约束（最重要）

> 本节解释「为什么」，实现时不得随意更改常量与判定规则。

### 4.1 隐私屏（Overlay）

- 创建一个**分层、置顶、点击穿透、不激活、不进任务栏**的覆盖窗口，扩展样式：
  `WS_EX_TOPMOST | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE`。
- 使用 `SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)` 设置整体 alpha。
- 使用 `SetWindowDisplayAffinity(hwnd, 0x11)`（即 `WDA_EXCLUDEFROMCAPTURE`）把窗口从
  Moonlight 的抓屏中排除。**不要修改该常量值**。
- 置顶定时器每 **100ms** tick 一次：先 `SetWindowPos(HWND_TOPMOST, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)`
  重新置顶，再用 `EnumWindows` 把任务栏、开始菜单、输入法候选窗等系统 UI 降到非置顶，
  避免物理屏看到系统弹窗。该压制只在真实远控会话中生效（由会话信号驱动）。
- 拦截 `Alt+F4` / `WM_CLOSE`，防止用户误关覆盖层。
- **禁止回退关屏（关键）**：覆盖层启动失败时**绝不** fallback 到
  `SC_MONITORPOWER` 关屏——意外黑屏比没有隐私屏更糟。改为弹**模态告警窗**
  （`log.alert()` → `MessageBoxW`）提示用户查看日志，本次远控不开隐私屏。
  只有用户**主动**在配置里写 `privacy.method = "monitoroff"` 才使用关屏方案。
- 覆盖层默认**纯黑**；配置 `privacy.image` 后用 `UpdateLayeredWindow` 绘制本地图片，
  三种模式 `cover`（铺满裁剪）/ `center`（居中原尺寸）/ `stretch`（拉伸填满）。
  图片由 Pillow 处理成 32bpp BGRA（顶层 DIB），**强制不透明**——半透明像素会漏出桌面。
  图片不存在/损坏时回退纯黑并弹气泡通知，但**遮罩本身照常升起**，绝不因图片失败漏出桌面。
  `UpdateLayeredWindow` 与 `SetLayeredWindowAttributes` **互斥**，同一窗口不能混用，
  所以图片成功时跳过后者，窗口初始不 `WS_VISIBLE`、内容就绪后再 `SWP_SHOWWINDOW` 避免闪黑。
  纯图片处理逻辑在 `winapi/overlay_image.py`（可单测），窗口绘制在 `overlay.py`。
  Web 上传走 `POST /api/image`（base64 JSON，存到运行时目录 `images/`，3.13+ 无 `cgi` 模块）。
- 注意：参考实现中控制面板故意不被抓屏排除（仅 `WS_EX_NOACTIVATE`），以便远端可见可点；
  在 Kaguya 中该角色由**本地 Web 页面**承担，因此覆盖层本身必须被排除。

### 4.2 DPI 控制（外部 SetDpi.exe）

- 远控期间的 DPI 切换与还原**直接调用 `vendor/SetDpi.exe`**，不依赖逆向的 DisplayConfig
  私有 API。原方案曾因 `QueryDisplayConfig failed: 87` 等结构体/参数问题失败，已整体弃用；
  `winapi/dpi.py` 仅为历史参考，运行时不要调用。
- 用法（`dpi_fallback.py` 封装）：
  - `SetDpi.exe value` → 输出当前百分比（如 `175`），进入 STREAMING 前记录原值。
  - `SetDpi.exe <百分比>` → 切换到目标档位；结束时用记录的原值写回。
  - 子进程用 `CREATE_NO_WINDOW` 启动，10s 超时；非零退出码视为失败。
- 档位表 `DPI_VALUES = [100,125,150,175,200,225,250,300,350,400,450,500]`（见 `core/config.py`），
  Web 配置页面据此校验 `dpi.target_percent`。
- 该方案**无需注销/重新登录**（区别于注册表 `LogPixels` 路线）。
- **失败处理**：`SetDpi.exe` 缺失或执行失败时记录日志 + 托盘气泡（不弹窗、不崩溃），
  保持当前缩放；隐私屏与 DPI 相互独立，DPI 失败不影响黑屏，反之亦然。
- **二进制位置（重要）**：
  - 源码运行：`<repo>/vendor/SetDpi.exe`（`dpi_fallback.exe_path()` 定位）。
  - 打包：`tools/build.ps1` 用 `--add-binary "$root\vendor\SetDpi.exe;."` 打入 `_internal/`。
  - 便携部署：`D:\Kaguya\SetDpi.exe`，与 `Kaguya.exe` **同目录**。
  - 运行时**优先**用同目录的副本，`_internal/` 副本仅作后备——onefile 时代临时目录
    (`_MEI...`) 不稳定曾导致 DPI 失败弹窗，onedir 下同目录副本是稳定来源。
  - 更新/部署时请确保同目录副本与 `vendor/` 中版本一致。

### 4.3 检测（Detection）

- **优先**使用 prep-cmd 参数（`--stream-start` / `--stream-end`）作为权威信号。
- **会话判定以 Sunshine 日志为准**（`core/sunshine.py`）：解析 `sunshine.log` 的
  `New streaming session started` / `CLIENT CONNECTED` 为在线，
  `CLIENT DISCONNECTED` / `Executing Undo Cmd` 为离线，并要求 `sunshine.exe` 进程存在。
  日志路径未配置时自动发现并按 mtime 取最新文件（`C:\Program Files` 下可能有旧日志）。
- **仅在日志不可用时**回退 TCP 端口探测（`core/detect.py`）：判断端口 `47989 / 47998 / 48010`
  是否存在 `ESTABLISHED`。注意 Moonlight 视频走 UDP，TCP 48010 的 ESTABLISHED 只在 RTSP
  握手瞬间存在，纯 TCP 探测会在流进行中误判「断连」（曾 6 秒误关 overlay）。
  端口族（base 47989）：TCP `47984/47989/47990/48010`，UDP `47998/47999/48000/48002/48010`。
- **看门狗（watchdog）**：进入 STREAMING 后，后台线程每 2s 会话探测确认连接仍在；
  在**首次**检测到连接后武装，若连续 `grace_seconds` 秒无连接（如 Sunshine 崩溃、
  未执行 `undo`），自动 `stop()` 还原隐私屏与 DPI 并退出。端口配置错误时不会误还原（未武装）。
- **PENDING 等待**：`--stream-start` 只把状态置为 `PENDING`（不黑屏、不切 DPI）；supervisor
  每 1s 探测，直到出现真实连接才 `PENDING→STREAMING` 生效。`--stream-end` 在 PENDING 或
  STREAMING 下都直接回 IDLE。这样「先开应用、后连客户端」时不会过早黑屏。
- **手动切换隐私屏（三条入口统一）**：托盘菜单、热键 `Ctrl+Alt+B`、网页按钮都走
  `toggle_overlay_only_async()`，只升/降遮罩，**不碰状态机与 DPI**。状态与 DPI 只由
  Sunshine 会话生命周期驱动，避免手动切罩后状态/缩放错位。
  - 开罩仍以**真实远控是否在进行**为准（`_remote_active()`：会话信号优先，必要时 TCP 回退）；
  - IDLE 且无远控时**禁止**开罩，弹模态窗告知用户；覆盖层启动失败或抛异常同样弹窗，不静默失败。
- **托盘未运行时仍可开串流**：见时序第 2 步的 `signal_with_autostart()`。
- **远控结束后自动退出**：显式 `stream-end`（Sunshine undo）与 watchdog 自动还原，
  都在复原**完成后**退出托盘主进程；手动 toggle 不退出（会话仍在进行）。
  退出靠托盘层注入的 `app.set_exit_callback(icon.stop)` 终止 `icon.run()`；`KaguyaApp.shutdown()` 幂等。

### 4.4 跨 Session（关键约束）

- Sunshine 以 Windows 服务运行在 **session 0**；Kaguya 运行在**交互会话**。
- prep-cmd 子进程在 session 0，**禁止直接创建可见窗口**（创建也看不见）。
- 因此**唯一**可行的 IPC 是 loopback HTTP：子进程向 `127.0.0.1:<port>/api/stream-start|end`
  发请求后**立即退出**。
- 端口从**端口发现文件** `kaguya.port` 读取（Web 端口被占用时主进程会自动换端口并写该文件）。

### 4.5 不阻塞（关键约束）

- Sunshine 的 prep-cmd `do` 命令是**同步等待**的，会阻塞流启动。
- 因此 prep-cmd 入口必须在**毫秒级**返回，绝不能在本进程内做建窗、切 DPI 等耗时操作，
  只做「发 HTTP → 退出」。

### 4.6 单实例

- 使用**命名互斥体** `Global\Kaguya` 保证单实例。
- 第二实例启动时，把命令行参数**转发**给主进程（通过 loopback HTTP），随后退出。

### 4.7 全局热键

- 使用 `RegisterHotKey` + **隐藏消息窗口**（独立线程跑 `GetMessage` 循环）。
- 默认热键 `Ctrl+Alt+B`，与托盘菜单、网页按钮同一通路：只切遮罩，不改状态与 DPI。
- 不引入 `pywin32`，全部走 `ctypes`。

## 5. 目录结构（当前实际结构）

```
Kaguya/
├─ AGENTS.md                       # 本文件，唯一事实来源
├─ pyproject.toml                  # 包元数据与依赖
├─ config.toml                     # 便携配置样例（部署时随 exe 同目录）
├─ vendor/
│  ├─ SetDpi.exe                   # 第三方 DPI 切换工具（唯一存放位置）
│  └─ README.md                    # 二进制用途、路径约定与部署要求
├─ src/kaguya/
│  ├─ __init__.py
│  ├─ __main__.py                  # 入口：参数解析、单实例、信号转发、应用装配
│  ├─ log.py                       # 文件日志 + 托盘气泡 + 模态告警(alert)/询问(confirm)
│  ├─ core/
│  │  ├─ config.py                 # TOML 读写 + DPI_VALUES
│  │  ├─ state.py                  # 状态机 IDLE / PENDING / STREAMING + on_change 回调
│  │  ├─ supervisor.py             # PENDING 激活(1s) 与看门狗巡检(2s)
│  │  ├─ sunshine.py               # sunshine.log 会话解析/持续时长 + 日志发现 + 进程检查
│  │  ├─ detect.py                 # TCP/UDP 端口探测（会话信号不可用时的回退）
│  │  └─ ipc.py                    # loopback HTTP 客户端 + 端口发现 + 自动拉起
│  ├─ winapi/
│  │  ├─ overlay.py                # 隐私屏覆盖层 + 压制系统窗口
│  │  ├─ dpi_fallback.py           # 调用 SetDpi.exe（运行时的 DPI 实现）
│  │  ├─ dpi.py                    # 私有 API 历史实现，仅参考，勿调用
│  │  ├─ hotkey.py                 # RegisterHotKey + 消息循环
│  │  ├─ launch.py                 # 从 prep-cmd 拉起托盘（DETACHED_PROCESS）
│  │  └─ monitor.py                # 显示器电源（SC_MONITORPOWER，仅 monitoroff 模式）
│  ├─ tray/app.py                  # pystray 托盘 + 菜单
│  └─ web/server.py                # http.server 本地配置页面
├─ tools/build.ps1                 # PyInstaller onedir 打包脚本
└─ tests/                          # 单元/集成测试（unittest）
```

> `SetDpi.exe` **只放 `vendor/`**（源码）与部署目录 exe 同目录（运行时）。
> 不要在仓库根目录或 `src/` 里另存副本。

## 6. 配置项表

`config.toml` 样例：

```toml
[web]
port = 47989            # Web 页面端口；被占用时自动换端口并写端口发现文件

[hotkey]
keys = "ctrl+alt+b"     # 全局热键

[dpi]
target_percent = 175    # 远控期间目标缩放（DPI_VALUES 中的档位）
restore = true          # 结束后是否还原原始缩放

[privacy]
method = "overlay"      # overlay | monitoroff（需用户主动配置）
image = ""              # 遮罩图片路径，留空为纯黑；相对路径基于 Kaguya 目录
image_mode = "cover"    # cover | center | stretch

[detect]
ports = [47989, 47998, 48010]   # 会话日志不可用时的探测端口
watchdog = true         # 远控中断（Sunshine 崩溃）时自动还原并退出
grace_seconds = 5       # 无连接持续多少秒后判定结束并还原

[sunshine]
log_path = ""           # 留空则自动发现（按 mtime 取最新的 sunshine.log）
```

字段说明：

| 字段 | 说明 |
| --- | --- |
| `web.port` | 本地 Web 页面监听端口，默认 47989；冲突时自动换端口。 |
| `hotkey.keys` | 全局热键，默认 `Ctrl+Alt+B`。 |
| `dpi.target_percent` | 目标缩放档位（必须是 `DPI_VALUES` 中的值）。 |
| `dpi.restore` | 会话结束后是否还原原始 DPI。 |
| `privacy.method` | `overlay`（默认）或 `monitoroff`（用户主动选择的关屏方案）。 |
| `privacy.image` | 遮罩图片路径，留空为纯黑；相对路径基于 Kaguya 目录（即 `config.toml` 所在目录）。Web 上传的图片存到 `images/`。 |
| `privacy.image_mode` | `cover`（默认，铺满裁剪）、`center`（居中原尺寸）、`stretch`（拉伸填满）。非法值回退 `cover`。 |
| `detect.ports` | 端口探测列表（仅会话日志不可用时使用）。 |
| `detect.watchdog` | 远控中断时是否自动还原并退出（默认 true）。 |
| `detect.grace_seconds` | 无连接持续多少秒后判定结束并还原。 |
| `sunshine.log_path` | 指定 Sunshine 日志；留空则自动发现最新 `sunshine.log`。 |

所有字符串值由 `_dump()` 写成 TOML **字面字符串**（单引号），这样 Windows 路径的
反斜杠不会被当成转义符。改成双引号必须同时转义 `\\`，否则 `config.toml` 会解析失败。

## 7. 构建与运行

```powershell
# 安装依赖
pip install pystray pillow pyinstaller

# 运行（主进程，托盘）—— 需要 vendor/SetDpi.exe 存在
python -m kaguya

# prep-cmd 入口（由 Sunshine 调用，毫秒级返回）
python -m kaguya --stream-start
python -m kaguya --stream-end

# 打包为 onedir 目录（Kaguya.exe + _internal\）
powershell -ExecutionPolicy Bypass -File tools/build.ps1
```

- 打包使用 PyInstaller `--onedir --noconsole`：**不要用 `--onefile`**——
  onefile 每次启动解压到 `_MEI` 临时目录，退出时清理失败会弹模态窗
  「Failed to remove temporary directory」，且 `--noconsole` 下官方不支持禁用；
  onedir 无临时目录，彻底消除该弹窗，启动也更快。
- 产物在 `dist\Kaguya\`。部署到运行目录（如 `D:\Kaguya\`）时，需要三件套：
  - `Kaguya.exe` + `_internal\`（含打包进去的 `config.toml` 与 `SetDpi.exe` 后备副本）；
  - 同目录的 `config.toml`（便携配置）；
  - 同目录的 `SetDpi.exe`（**稳定副本，优先于 `_internal` 内的副本**，从 `vendor/SetDpi.exe` 复制）。
- prep-cmd 应指向打包后的 `Kaguya.exe --stream-start` / `--stream-end`。
- 无远控时不要直接调 `Overlay.start()` 验证遮罩：遮罩会盖住本机且没有自动恢复通道，
  只能靠远控会话内的网页遮罩开关来检验。

## 8. 编码规范

- **全量类型注解**（函数签名、关键变量）。
- 魔数必须命名为常量（如 `WDA_EXCLUDEFROMCAPTURE = 0x11`、`SC_MONITORPOWER`、`SWP_*` 等），
  禁止散落魔法数字；`ctypes` 结构体需声明 `_fields_` 并配置 `argtypes`/`restype`（64 位指针安全）。
- 错误处理：常规错误**只走日志 + 托盘气泡**，不弹对话框、不阻塞；
  **仅覆盖层启动失败等致命隐私错误**用 `log.alert()` 弹模态窗，且不得静默回退关屏。
- 不写无意义注释；只在「为什么」不显然处写注释。
- 不引入 GUI 框架（除 `pystray` + `Pillow`）。
- 不阻塞 prep-cmd 入口。

### Git 提交规范

- 使用**约定式提交（Conventional Commits）**：`<type>(<scope>): <简短描述>`，
  描述用中文、祈使语气、不加句号。
- `type` 取 `feat` / `fix` / `docs` / `test` / `refactor` / `chore` / `build` / `ci` / `perf` 等；
  `scope` 为模块名（如 `core`、`winapi`、`dpi`、`watchdog`、`docs`），可省略。
- 每次提交只包含一个逻辑关注点；破坏性变更在正文或脚注写 `BREAKING CHANGE:`。

## 9. 验收清单

- [ ] 远控时本机物理屏显示纯黑，Moonlight 远端画面正常，输入法/开始菜单弹窗不漏出。
- [ ] 热键 `Ctrl+Alt+B`、托盘菜单、Web 按钮都可切换遮罩，且状态与 DPI 不变；未远控禁止开罩并弹窗告知。
- [ ] 远控期间 DPI 切到目标值，结束后精确还原；DPI 失败不会崩溃、不弹模态窗。
- [ ] Web 端口被占用时自动换端口，prep-cmd 仍能通过端口发现文件找到主进程。
- [ ] 托盘未运行时 `--stream-start` 能自动拉起托盘并返回 0。
- [ ] 第二实例启动时参数被转发给主进程并退出。
- [ ] prep-cmd 入口毫秒级返回，不阻塞 Sunshine 流启动。
- [ ] Sunshine 崩溃/未执行 `undo` 时，看门狗在 `grace_seconds` 后自动还原并退出。
- [ ] `--stream-start` 后不立即黑屏，检测到真实连接才进入 STREAMING。
- [ ] 远控中反复开关遮罩后，状态仍为 STREAMING、DPI 不变，可再次开罩。
- [ ] 覆盖层启动失败时弹模态告警而非关屏。
- [ ] 远控结束复原后 Kaguya 自动退出；再次启动无 `_MEI` 清理弹窗。
- [ ] `SetDpi.exe` 缺失时提示清晰、不崩溃，且部署目录有稳定副本。

## 10. 风险与已知限制

- **外部二进制依赖**：DPI 切换依赖 `SetDpi.exe`，缺失/损坏会导致 DPI 不生效（有日志与气泡提示）。
  部署与更新时必须保证 `vendor/` 与运行目录副本版本一致。
- **Session 0 隔离**：prep-cmd 直接建窗不可见，必须走 loopback IPC。
- **便携配置写权限**：`Program Files` 等目录不可写时需回退 `%APPDATA%\Kaguya\config.toml`
  并在托盘提示。
- **端口冲突**：Web/IPC 端口被占用时必须有端口发现文件，否则子进程找不到主进程。
- **杀软误报**：`RegisterHotKey` + 置顶覆盖层易触发启发式扫描。
- **采集驱动**：少数采集驱动可能抓走覆盖层，导致隐私屏失效（用户可主动选 `monitoroff`）。
- **不改分辨率/刷新率**。

## 11. 路线图

- ~~覆盖层图片：cover / 居中 / 拉伸。~~（已实现）
- 分屏独立图片（多显示器不同 cover）。
- Wallpaper Engine 壁纸集成。
- DPI 预设管理。
- 日志 / 事件页面。
- （远期）分辨率/刷新率控制、开机自启。

## 12. 给后续 Agent 的提示

- **改动前先读本文件**，尤其是「关键机制与约束」。
- **DPI 只走 `SetDpi.exe`**，不要复活 `winapi/dpi.py` 的私有 API 方案；
  `SetDpi.exe` 只放 `vendor/` 与部署目录 exe 同目录，不要新增副本位置。
- **不要引入 GUI 框架**（只用 `pystray` + `Pillow`）。
- **不要阻塞 prep-cmd**（毫秒级返回）。
- **不要修改 `WDA_EXCLUDEFROMCAPTURE` 常量**（固定 `0x11`）。
- **不要静默回退关屏**：覆盖层失败时弹窗告知，保持单实例 + 参数转发 + loopback IPC。
- 便携配置不可写时回退 `%APPDATA%`。
- 提交遵循约定式提交规范（见第 8 节）。
