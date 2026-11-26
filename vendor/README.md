# vendor — 第三方二进制

本目录存放 Kaguya 依赖的、非本项目维护的可执行文件。

## SetDpi.exe

- **用途**：在远控期间切换 Windows 显示缩放（DPI），会话结束后按原值还原。
- **调用方**：`src/kaguya/winapi/dpi_fallback.py`（`current_percent` / `apply` / `restore`）。
- **用法**：
  - `SetDpi.exe value` —— 输出当前缩放百分比（如 `175`），用于 enter 前记录原值。
  - `SetDpi.exe <百分比>` —— 切换到目标档位（如 `SetDpi.exe 100`）。
- **为何内置**：逆向 `DisplayConfig` 私有 API 的方案曾因结构体/参数问题失败
  （`QueryDisplayConfig failed: 87`），改用这个成熟工具，运行稳定且无需注销重登。

### 路径约定

| 场景 | 期望位置 | 查找方 |
| --- | --- | --- |
| 源码运行 | `<repo>/vendor/SetDpi.exe`（本文件） | `dpi_fallback.exe_path()` |
| 打包构建 | 由 `tools/build.ps1` 的 `--add-binary` 打入 `_internal/` | PyInstaller |
| 便携部署 | `D:\Kaguya\SetDpi.exe`（与 `Kaguya.exe` 同目录） | 运行时优先读取 |

运行时**优先**使用与 `Kaguya.exe` 同目录的稳定副本（`D:\Kaguya\SetDpi.exe`），
`_internal/` 内的副本仅作后备。部署/更新时请确保同目录副本存在且与本文件版本一致，
否则 DPI 切换会失败并提示用户查看日志。
