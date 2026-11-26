# Kaguya

Kaguya 是用于增强 Sunshine 远程控制体验的工具。它可以为被控端创建隐私屏保，同时调整屏幕的 DPI，以确保你能够安全、高效地进行远程控制。我们将在后续的更新中增加更多功能。

这个项目由混元 4 Flash 模型和文心一言 5.5 Flash 模型开发。

## 运行环境

- Windows 10 2004（build 19041）及以上
- Sunshine 以 **Windows 服务** 方式运行

## 开始上手

首先在 Release 下载 Kaguya 并解压缩。

然后在 Sunshine 的 Web 管理页 → **Configuration → Commands → Prep Commands**，填入：

| 时机                        | 命令                                    |
| --------------------------- | --------------------------------------- |
| Command Prepend（开始串流） | `"Kaguya.exe" --stream-start` |
| Command Append（结束串流）  | `"Kaguya.exe" --stream-end`   |

**把路径改成实际放置 Kaguya.exe 的位置，路径含空格时必须加引号。**

最后在 Moonlight 中启动串流。剩下的尽管交给 Kaguya。

