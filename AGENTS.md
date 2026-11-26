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
   原始缩放。

定位与边界：

- Kaguya **不是**远控服务端，也**不是**抓屏/编码工具。抓屏、编码、传输全部由 Sunshine 负责。
- Kaguya **不修改**分辨率与刷新率（首版明确不做）。
- Kaguya 只做「本机侧」的窗口与显示配置操作，通过 loopback HTTP 与 Sunshine 的 prep-cmd 集成。
- 形态为**无窗口、仅托盘**；所有配置修改通过本地 Web 页面完成，不弹出对话框。

## 2. 运行环境与前置条件

| 项 | 要求 |
| --- | --- |
| 操作系统 | Windows 10 2004（build 19041）及以上。`WDA_EXCLUDEFROMCAPTURE` 依赖该版本。 |
| 运行时 | Python 3.11（使用标准库 `tomllib` 读取 TOML）。 |
| 权限 | 普通用户权限即可，无需管理员。 |
| Sunshine | 以 **Windows 服务**方式运行（session 0）。 |
| 打包 | 后续使用 PyInstaller 打包为单 exe（`--onefile --noconsole`）。 |
| 第三方依赖 | 仅 `pystray` + `Pillow`（托盘）；Web 用标准库 `http.server`；热键用 `ctypes` 原生 API。 |

## 3. 架构总览

### 组件图

```
                 ┌──────────────────────────────────────────────┐
                 │                Kaguya 主进程                  │
                 │  (python -m kaguya / Kaguya.exe)              │
                 │                                               │
  托盘图标 ──────▶│  tray/app.py (pystray)                        │
                 │        │  状态变更                            │
                 │        ▼                                      │
                 │  core/state.py  (状态机)                      │
                 │        │              │                       │
                 │        ▼              ▼                       │
                 │  winapi/overlay.py  winapi/dpi.py             │
                 │  (隐私屏覆盖层)      (DPI 切换/还原)          │
                 │        ▲              ▲                       │
                 │        │              │                       │
                 │  core/ipc.py  ◀── loopback HTTP ──┐           │
                 │  (127.0.0.1:<port>/api/...)        │           │
                 │        ▲                           │           │
                 │  web/server.py (http.server)       │           │
                 │        ▲                           │           │
                 │  core/detect.py (端口探测)          │           │
                 └────────┼───────────────────────────┼──────────┘
                          │                           │
        Sunshine prep-cmd   │                           │ 本地浏览器
   (session 0, 子进程)      │                           │ (127.0.0.1)
   Kaguya.exe --stream-start / --stream-end             │
                          │                           │
                          └──── HTTP POST ────────────┘
```

### 一次远控的时序

1. Moonlight 发起连接 → Sunshine 准备会话。
2. Sunshine 执行 prep-cmd 的 `do`：`Kaguya.exe --stream-start`。
   - 该子进程运行在 session 0，**禁止创建任何窗口**。
   - 子进程读取端口发现文件拿到主进程 Web 端口，向
     `http://127.0.0.1:<port>/api/stream-start` 发 HTTP POST，**毫秒级返回后退出**。
3. Kaguya 主进程收到信号 → 状态机进入 `STREAMING`：
   - 创建/显示隐私屏覆盖层（叠加 `WDA_EXCLUDEFROMCAPTURE`）。
   - 对「跟随隐私屏」的显示器执行 DPI 切换到目标值。
4. 远控结束 → Sunshine 执行 prep-cmd 的 `undo`：`Kaguya.exe --stream-end`。
   - 同样走 loopback HTTP，立即返回。
5. Kaguya 收到 `stream-end` → 状态机回到 `IDLE`：
   - 按原始 `curScaleRel` **精确还原** DPI。
   - 销毁覆盖层。
6. Sunshine 的 `undo` 在**会话终止时**执行（不是客户端断开时），因此 Kaguya 的还原时机与之对齐。

## 4. 关键机制与约束（最重要）

> 本节解释「为什么」，实现时不得随意更改常量与结构体布局。

### 4.1 隐私屏（Overlay）

- 创建一个**分层、置顶、点击穿透、不激活、不进任务栏**的覆盖窗口，扩展样式：
  `WS_EX_TOPMOST | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE`。
- 使用 `SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)` 设置整体 alpha。
- 使用 `SetWindowDisplayAffinity(hwnd, 0x11)`（即 `WDA_EXCLUDEFROMCAPTURE`）把窗口从
  Moonlight 的抓屏中排除。**不要修改该常量值**。
- 每秒通过 `SetWindowPos(HWND_TOPMOST, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)` 重新置顶，
  防止被其他置顶窗口遮挡。
- 拦截 `Alt+F4`：处理 `WM_CLOSE` / `OnFormClosing` 等价的关闭消息并取消，防止用户误关覆盖层。
- **回退策略**：若 `SetWindowDisplayAffinity` 失败（旧系统/驱动不支持），回退到
  `SendMessage(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2)` 每秒关闭显示器；
  恢复时用 `SC_MONITORPOWER, -1`。
- 首版覆盖层为**纯黑**；图片 / 壁纸渲染仅预留接口（见路线图）。
- **注意**：参考实现中控制面板故意不被抓屏排除（仅 `WS_EX_NOACTIVATE`），以便远端可见可点；
  在 Kaguya 中该角色由**本地 Web 页面**承担，因此覆盖层本身必须被排除。

### 4.2 DPI 控制（复刻 SetDPI，未公开 API）

- 通过 `GetDisplayConfigBufferSizes` + `QueryDisplayConfig`（`QDC_ONLY_ACTIVE_PATHS`）枚举活动路径。
- DPI 是 **source（源）** 的属性；从 `targetInfo.adapterId` 取适配器 LUID，从 `sourceInfo.id` 取源 ID。
- 自定义设备信息类型：GET = `-3`，SET = `-4`（强制转换为 `DISPLAYCONFIG_DEVICE_INFO_TYPE`）。
- 结构体大小**必须**为：
  - `DISPLAYCONFIG_SOURCE_DPI_SCALE_GET`：header + 3×`int32`（minScaleRel, curScaleRel, maxScaleRel），
    总大小 **`0x20`**。
  - `DISPLAYCONFIG_SOURCE_DPI_SCALE_SET`：header + `int32 scaleRel`，总大小 **`0x18`**。
- 档位表 `DpiVals = [100,125,150,175,200,225,250,300,350,400,450,500]`。
- 相对值计算：`scaleRel = idx(target) - idx(recommended)`，其中
  `recommended = DpiVals[minAbs]`，`minAbs = abs(minScaleRel)`。
- 还原：记录原始 `curScaleRel`，结束时按原值写回。
- 该方案**无需注销/重新登录**（区别于注册表 `LogPixels` / `Win8DpiScaling` 路线）。
- 上游还会对主路径（index 0）写 `HKCU\Control Panel\Desktop\WindowMetrics\AppliedDPI = DPI * 0.96`。
- **结构体大小断言失败即视为 OS 不兼容**：记录日志并**回退为「不改 DPI」**，不得崩溃。

### 4.3 检测（Detection）

- **优先**使用 prep-cmd 参数（`--stream-start` / `--stream-end`）作为权威信号。
- 无参数时**仅做端口探测**：轮询 TCP 连接表，判断端口 `47989` / `47998` / `48010` 是否存在
  `ESTABLISHED` 连接（端口族基于 47989，若 Sunshine 配置改了 `port` 则整体偏移）。
- 端口族（base 47989）：TCP `47984/47989/47990/48010`，UDP `47998/47999/48000/48002/48010`。

### 4.4 跨 Session（关键约束）

- Sunshine 以 Windows 服务运行在 **session 0**；Kaguya 运行在**交互会话**。
- prep-cmd 子进程在 session 0，**禁止直接创建可见窗口**（创建也看不见）。
- 因此**唯一**可行的 IPC 是 loopback HTTP：子进程向 `127.0.0.1:<port>/api/stream-start|end`
  发请求后**立即退出**。
- 端口从**端口发现文件**读取（Web 端口被占用时主进程会自动换端口并写该文件）。

### 4.5 不阻塞（关键约束）

- Sunshine 的 prep-cmd `do` 命令是**同步等待**的，会阻塞流启动。
- 因此 Kaguya 的 prep-cmd 入口必须在**毫秒级**返回，绝不能在本进程内做建窗、切 DPI 等耗时操作，
  只做「发 HTTP → 退出」。

### 4.6 单实例

- 使用**命名互斥体**保证单实例。
- 第二实例启动时，把命令行参数**转发**给主进程（通过 loopback HTTP），随后退出。

### 4.7 全局热键

- 使用 `RegisterHotKey` + **隐藏消息窗口**（独立线程跑 `GetMessage` 循环）。
- 默认热键 `Ctrl+Alt+B`，用于手动切换隐私屏（调试/应急）。
- 不引入 `pywin32`，全部走 `ctypes`。

## 5. 目录结构（规划中）

> 以下为**规划中**的目标结构，尚未创建。实现时按此组织。

```
Kaguya/
├─ AGENTS.md
├─ config.toml                      # 便携配置（exe 同目录）
├─ src/
│  └─ kaguya/
│     ├─ __main__.py                # 入口：参数解析、单实例、信号转发
│     ├─ winapi/
│     │  ├─ dpi.py                  # DisplayConfig GET/SET 封装
│     │  ├─ overlay.py              # 隐私屏覆盖层
│     │  ├─ hotkey.py               # RegisterHotKey + 消息循环
│     │  └─ monitor.py              # 显示器枚举 / 电源（SC_MONITORPOWER）
│     ├─ core/
│     │  ├─ config.py               # TOML 读写（tomllib + 手写 writer）
│     │  ├─ state.py                # 状态机 IDLE / STREAMING
│     │  ├─ ipc.py                  # loopback HTTP 客户端/服务端路由
│     │  └─ detect.py               # 端口探测
│     ├─ tray/
│     │  └─ app.py                  # pystray 托盘 + 菜单
│     ├─ web/
│     │  └─ server.py               # http.server 配置页面
│     └─ log.py                     # 日志（文件 + 托盘气泡）
├─ tools/
│  └─ build.ps1                     # PyInstaller 打包脚本
└─ tests/                           # 单元/集成测试
```

## 6. 配置项表

`config.toml` 样例：

```toml
[web]
port = 47989            # Web 页面端口；被占用时自动换端口并写端口发现文件

[hotkey]
keys = "ctrl+alt+b"     # 全局热键

[dpi]
target_percent = 100    # 远控期间目标缩放（DpiVals 中的档位）
restore = true          # 结束后是否还原原始缩放

[privacy]
method = "overlay"      # overlay | monitoroff（回退）
image = ""              # 预留：覆盖层图片路径（首版忽略）

[detect]
ports = [47989, 47998, 48010]   # 无 prep-cmd 参数时的探测端口

[sunshine]
log_path = ""           # 预留：Sunshine 日志路径（默认 C:\Program Files\Sunshine\config\sunshine.log）
```

字段说明：

| 字段 | 说明 |
| --- | --- |
| `web.port` | 本地 Web 页面监听端口，默认 47989；冲突时自动换端口。 |
| `hotkey.keys` | 全局热键，默认 `Ctrl+Alt+B`。 |
| `dpi.target_percent` | 目标缩放档位（必须是 `DpiVals` 中的值）。 |
| `dpi.restore` | 会话结束后是否还原原始 DPI。 |
| `privacy.method` | `overlay`（默认）或 `monitoroff`（回退）。 |
| `privacy.image` | 预留，首版忽略。 |
| `detect.ports` | 端口探测列表。 |
| `sunshine.log_path` | 预留，首版不解析日志。 |

## 7. 构建与运行

```powershell
# 安装依赖
pip install pystray pillow

# 运行（主进程，托盘）
python -m kaguya

# prep-cmd 入口（由 Sunshine 调用，毫秒级返回）
python -m kaguya --stream-start
python -m kaguya --stream-end

# 打包为单 exe
powershell -ExecutionPolicy Bypass -File tools/build.ps1
```

- 打包使用 PyInstaller `--onefile --noconsole`。
- prep-cmd 应指向打包后的 `Kaguya.exe --stream-start` / `--stream-end`。

## 8. 编码规范

- **全量类型注解**（函数签名、关键变量）。
- `ctypes` 结构体必须声明 `_fields_`，并在运行时**断言结构体大小**（`0x20` / `0x18`）。
- 魔数必须命名为常量（如 `WDA_EXCLUDEFROMCAPTURE = 0x11`、`QDC_ONLY_ACTIVE_PATHS`、
  `SC_MONITORPOWER`、`SWP_*` 等），禁止散落魔法数字。
- 错误处理：**只走日志 + 托盘气泡**，不弹对话框、不阻塞。
- 不写无意义注释；只在「为什么」不显然处写注释。
- 不引入 GUI 框架（除 `pystray` + `Pillow`）。
- 不阻塞 prep-cmd 入口。

## 9. 验收清单

- [ ] 远控时本机物理屏显示纯黑，Moonlight 远端画面正常。
- [ ] 热键 `Ctrl+Alt+B` 可手动切换隐私屏。
- [ ] 远控期间 DPI 切到目标值，结束后精确还原。
- [ ] Web 端口被占用时自动换端口，prep-cmd 仍能通过端口发现文件找到主进程。
- [ ] 第二实例启动时参数被转发给主进程并退出。
- [ ] prep-cmd 入口毫秒级返回，不阻塞 Sunshine 流启动。
- [ ] 结构体大小断言失败时回退「不改 DPI」而非崩溃。

## 10. 风险与已知限制

- **未公开 DPI API**：`DISPLAYCONFIG_DEVICE_INFO_GET/SET_DPI_SCALE` 为逆向接口，Windows 版本
  变化可能导致结构体大小改变而失败；已要求运行时断言并回退「不改 DPI」。
- **Session 0 隔离**：prep-cmd 直接建窗不可见，必须走 loopback IPC。
- **便携配置写权限**：`Program Files` 等目录不可写时需回退 `%APPDATA%\Kaguya\config.toml`
  并在托盘提示。
- **端口冲突**：Web/IPC 端口被占用时必须有端口发现文件，否则子进程找不到主进程。
- **杀软误报**：`RegisterHotKey` + 置顶覆盖层易触发启发式扫描。
- **采集驱动**：少数采集驱动可能抓走覆盖层，导致隐私屏失效（回退 `monitoroff`）。
- **不改分辨率/刷新率**。

## 11. 路线图

- 覆盖层图片：cover / 居中 / 拉伸。
- 分屏独立图片（多显示器不同 cover）。
- Wallpaper Engine 壁纸集成。
- DPI 预设管理。
- 日志 / 事件页面。
- （远期）分辨率/刷新率控制、开机自启。

## 12. 给后续 Agent 的提示

- **改动前先读本文件**，尤其是「关键机制与约束」。
- **不要引入 GUI 框架**（只用 `pystray` + `Pillow`）。
- **不要阻塞 prep-cmd**（毫秒级返回）。
- **不要修改 `WDA_EXCLUDEFROMCAPTURE` 常量**（固定 `0x11`）。
- **不要改变** DPI GET/SET 结构体大小（`0x20` / `0x18`）与类型（`-3` / `-4`）。
- 保持单实例 + 参数转发；保持 loopback HTTP 作为唯一 IPC。
- 便携配置不可写时回退 `%APPDATA%`。