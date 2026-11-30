# SiliconReel

[English](README.md) | **简体中文**

[![CI](https://github.com/chen3feng/siliconreel/actions/workflows/ci.yml/badge.svg)](https://github.com/chen3feng/siliconreel/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)

面向 Apple Silicon 的本地视频生成工作台。SiliconReel 把 MiniMax-H3、LTX-2.5
和 Wan 2.2 收进同一个队列、同一套 API 和同一个产物库，让你用同一句提示词
横向对比，而不必在多个 shell 脚本之间来回切换。

![SiliconReel Web 界面](docs/screenshot.png)

> **状态：** 后端、任务队列、HTTP API 与 Web UI 均已实现并有测试覆盖。
> 本仓库**不包含**模型权重。

## 为什么还要再包一层

这三个后端的短板互补，选哪个是"按镜头决定"而不是"按项目决定"：

| | MiniMax-H3（Sulphur-3） | LTX-2.5 | Wan 2.2 TI2V-5B |
|---|---|---|---|
| 规模 | 33B，W4A8 | 22B 蒸馏 | 5B |
| 56 帧 @ 832×480 | 约 17 分钟 | 约 2 分钟 | 约 15 分钟 |
| 长处 | 结构、提示词服从性、手部 | 速度、肤色自然 | 快速草稿 |
| 短处 | 慢，480p 下皮肤偏蜡 | 人脸偏软、场景理解弱 | 写实人物不具备竞争力 |

SiliconReel 把每个后端隔离成独立适配器，因为 H3 峰值接近 49GB 而串行排队，
并对每个产物用 `ffprobe` 实数帧数——曾经有一次磁盘写满，后端以退出码 0
交出了一个被静默截断的片子。实测数据与各适配器固化的坑见
[docs/backends.zh-CN.md](docs/backends.zh-CN.md)。

在 Windows 上，H3 通过 ComfyUI 以 `h3-comfy` 后端运行，不再依赖 vpipe；
LTX 与 Wan 仍然只支持 macOS。见
[docs/h3-windows-comfy.zh-CN.md](docs/h3-windows-comfy.zh-CN.md)。

## 环境要求

- Apple Silicon（M 系列）上的 macOS；H3 的 ComfyUI 后端也支持 Windows x64。
  见 [docs/platforms.zh-CN.md](docs/platforms.zh-CN.md)。
- Python 3.11 或更新版本。
- 你要用的后端：
  - **H3** —— 已注册 Sulphur-3 权重的 vpipe。
  - **Windows 上的 H3** —— 一个跑着 8 GB H3 图的 ComfyUI。
  - **LTX** —— `ltx-2-mlx` 命令行与 `ltx-2.5-mlx-q4` 权重。
  - **Wan** —— 装有 `mlx_video` 的 Python 环境与转换后的权重。
- `PATH` 中有 `ffmpeg` 与 `ffprobe`。只有 2× 超分才需要 Real-ESRGAN。

## 安装

```bash
git clone https://github.com/chen3feng/siliconreel.git
cd siliconreel
uv venv
uv pip install -e ".[dev]"
```

不用 `uv` 的话，`python -m venv .venv && pip install -e ".[dev]"` 同样可行。

## 快速开始

把权重路径指给 SiliconReel（默认值见
[docs/configuration.zh-CN.md](docs/configuration.zh-CN.md)）：

```bash
export SILICONREEL_VPIPE="/Applications/Vpipe Manager.app/Contents/Helpers/vpipe"
export SILICONREEL_H3_DIT="$HOME/Models/minimax-h3/s3_w4a8_fixed.safetensors"
export SILICONREEL_H3_ENCODER="$HOME/Models/minimax-h3/qwen3vl_32b_minimax_h3_bf16.safetensors"
export SILICONREEL_H3_PIPELINES="$HOME/Models/minimax-h3"   # 存放 .vpipeline 文件
export SILICONREEL_LTX_MODEL="$HOME/Models/ltx-2.5-mlx-q4"
```

先看机器状态，再启动服务：

```bash
siliconreel system
siliconreel serve            # 界面：http://127.0.0.1:8765/
```

用命令行提交任务：

```bash
siliconreel submit --model h3 --prompt "a woman turns toward a candle-lit window" \
  --frames 56 --steps 16 --upscale 2
```

或者走 HTTP：

```bash
curl -s http://127.0.0.1:8765/api/v1/jobs \
  -H 'content-type: application/json' \
  -d '{"model":"ltx","prompt":"a fox in fresh snow","width":832,"height":448,"frames":57,"steps":8}'
```

API 文档在 `/docs` 实时生成。每个响应同时给出机器可读的 message key 和按协商语言
渲染好的 `message`（协商顺序：`?lang=`、`Accept-Language`、系统语言）。

## Web 界面

`siliconreel serve` 同时在 <http://127.0.0.1:8765/> 提供一个单页工作台。它就是
HTML、CSS 加随包分发的 Alpine.js：没有构建步骤、没有 CDN、不访问网络，因此离线
可用，从 wheel 安装也能直接打开。

- 模型卡片显示实时可用性；缺少二进制或权重的后端会被禁用，并给出与预检一致的
  原因。
- 表单边输入边检查环境，有错误时禁止提交。帧数与分辨率的规则不在前端重写，
  而是直接问服务端。
- 任务每两秒刷新一次，显示进度、阶段、日志和内嵌视频预览；取消与重试都是一键。
- 界面跟随系统语言，可在英文与简体中文之间切换，并记住选择。
- 浅色与深色主题跟随系统，布局可自适应到手机宽度。

## 工作原理

```text
CLI / HTTP ──► FastAPI ──► SQLite 队列 ──► 串行 worker ──► adapter ──► 后端
                    ▲                          │
                    └──── 进度、产物 ◄─────────┴── ffprobe 校验 ──► Real-ESRGAN
```

- **适配器**声明帧数网格、宽高对齐、内存峰值与支持的平台，预检因此能在
  消耗 GPU 时间之前拒掉不可能的任务。
- **Worker** 一次只跑一个任务，实时落盘后端日志，阻止机器休眠；进程重启后
  把仍处于运行中的任务标记为 `interrupted`。
- **校验**用 `ffprobe` 实数帧；帧数不符即判定失败，而不是发布一个截断的片子。

细节见 [docs/architecture.zh-CN.md](docs/architecture.zh-CN.md)。

## 文档

| 文档 | 内容 |
|---|---|
| [docs/backends.zh-CN.md](docs/backends.zh-CN.md) | 实测耗时、各后端的坑、如何选型 |
| [docs/architecture.zh-CN.md](docs/architecture.zh-CN.md) | 分层、数据模型、任务生命周期、失败处理 |
| [docs/configuration.zh-CN.md](docs/configuration.zh-CN.md) | 所有环境变量与默认值 |
| [docs/platforms.zh-CN.md](docs/platforms.zh-CN.md) | 当前 macOS、Windows 计划、哪些层可移植 |
| [docs/h3-windows-comfy.zh-CN.md](docs/h3-windows-comfy.zh-CN.md) | Windows 上通过 ComfyUI 跑 H3：配置、耗时、待查的画质问题 |
| [CONTRIBUTING.zh-CN.md](CONTRIBUTING.zh-CN.md) | 开发环境、检查项、提交规范 |

## 开发

```bash
ruff check . && ruff format --check .
mypy
pytest --cov
```

CI 在 Linux 上跑同样的三条命令，这同时证明了编排层不依赖 macOS。后端适配器
通过断言其生成的 argv 来测试，不会真的加载模型权重。

## 许可

MIT，见 [LICENSE](LICENSE)。模型权重与第三方二进制各自遵循其许可证；
SiliconReel 不下载、也不再分发它们。
