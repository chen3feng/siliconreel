# 平台支持

[English](platforms.md) | **简体中文**

SiliconReel 目前面向 Apple Silicon，但从一开始就按"加 Windows 时不改动队列、
存储、API 与后处理"来设计。

## 支持矩阵

| 层 | macOS（Apple Silicon） | Windows x64 | Linux |
|---|---|---|---|
| 队列、SQLite、API | 支持 | 支持（CI 覆盖） | 支持（CI 覆盖） |
| Web 界面 | 支持 | 支持 | 支持 |
| ffmpeg 校验与超分 | 支持 | 支持，回退 libx264 | 支持，回退 libx264 |
| 阻止休眠 | `caffeinate` | `SetThreadExecutionState` | 空操作 |
| H3 / LTX / Wan 适配器 | 支持 | H3 经 ComfyUI（`h3-comfy`）；LTX 与 Wan 尚未支持 | 尚未支持 |
| 默认数据目录 | `~/Library/Application Support` | `%LOCALAPPDATA%` | `$XDG_DATA_HOME` |

CI 在 `ubuntu-latest`、`macos-latest` 和 `windows-latest` 上跑测试，
可移植层不会在 Windows 上悄悄退化。生成后端不在 CI 中实际运行；
它们通过断言生成的 argv 来测试。

## 已经可移植的部分

- **领域模型与编排** —— 没有 POSIX 专属调用；路径统一用 `pathlib`。
- **SQLite** —— 单连接、WAL 模式，只用标准库。
- **进程启动** —— `asyncio.create_subprocess_exec`，Windows 上带
  `CREATE_NO_WINDOW`，从 GUI 启动时不会闪控制台。
- **可执行文件查找** —— `shutil.which`，在 Windows 上遵循 `PATHEXT`。
- **阻止休眠** —— `PowerKeeper` 在 macOS 上用 `caffeinate`，在 Windows 上
  用 `SetThreadExecutionState`。合盖仍会休眠，两个系统上都没有用户态办法绕过。
- **编码** —— macOS 用 `h264_videotoolbox`，其他平台用 `libx264`。
- **Web 界面** —— 静态文件加随包分发的 Alpine.js，无构建步骤；页面只通过 HTTP
  通信，因此在每个系统上都一样。

## 为什么原生后端只支持 macOS

- **H3** 通过 vpipe 运行，而 vpipe 是 Metal 专属运行时。
- **LTX-2.5** 通过 MLX（Apple 的数组框架）运行。
- **Wan 2.2** 通过 `mlx_video` 运行。

这三者都没有 Windows 版本。因此 Windows 适配器不是去移植现有命令行，
而是为同一个模型调用另一套运行时——例如 CUDA/DirectML 流水线，
或 ComfyUI 图。

这正是适配器边界存在的意义：`ModelAdapter` 只暴露 `spec`、
`environment_issues`、`build_command`、`parse_progress` 与 `verify_output`，
其上层与运行时无关。

H3 现在就有这样一个适配器。`h3-comfy` 在装有 NVIDIA 显卡的 Windows 机器上
运行社区 8 GB ComfyUI 图：适配器启动一个 runner，通过 HTTP 提交图、转发
进度并下载成片，因此 worker 看到的仍然是一个写出 `--output` 的子进程。配置
和一个仍未解决的画质问题见 [h3-windows-comfy.zh-CN.md](h3-windows-comfy.zh-CN.md)。

## 新增 Windows 后端

1. 在 `src/siliconreel/adapters/<name>.py` 实现 `ModelAdapter`，
   并设置 `platforms=frozenset({Platform.WINDOWS})`。
2. 用 `resolve_executable` 解析运行器，确保能找到 `.exe`。
3. 只构造 argv 列表，绝不传 shell 字符串。Worker 用
   `create_subprocess_exec` 与 `CREATE_NO_WINDOW` 启动。
4. 在 `environment_issues` 中报告缺失的权重与运行器，让预检能在开始前
   阻塞任务。
5. 把运行器的进度输出解析为 `Progress(fraction, stage_key)`。
6. 在 `adapters/__init__.py` 注册，并在两个语言目录中补齐消息键。

现有的 `h3.py`、`ltx.py`、`wan.py` 测试展示了预期形态：用指向临时路径的
配置构造适配器，调用 `build_command`，断言 argv。

`h3-comfy` 是"后端不是本地可执行文件"的范例：`build_command` 启动
`siliconreel.comfy.runner`，由它通过 HTTP 与 WebSocket 和 ComfyUI 通信；
worker 杀掉进程后，`cancel_hook` 负责把提示词从服务器队列里删掉。

## 已知的可移植性缺口

- **内存预检衡量的是系统内存，不是显存。** 统一内存的 Mac 上二者是同一个池；
  带独立显卡的 Windows 机器上不是。Windows 适配器应覆盖内存检查，
  或提供能感知显存的探测。
- **各运行时的进度格式不同。** 共享解析器处理阶段横幅与 tqdm 百分比；
  基于 ComfyUI 的适配器大概率需要自己的 `parse_progress`。
- **没有 GPU 争用检测。** 预检只检查可用内存与磁盘，不检查 GPU 是否
  已被别的进程占用。
- **路径长度。** 未启用长路径支持的 Windows 可能拒绝过深的输出目录；
  请把 `SILICONREEL_DATA_DIR` 设短一些。

## 报告平台问题

请在平台相关的 issue 中附上 `siliconreel system` 的输出，以及任务日志
（`GET /api/v1/jobs/{id}/log`）。
