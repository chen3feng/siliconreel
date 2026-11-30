# 配置

[English](configuration.md) | **简体中文**

SiliconReel 只从环境变量读取配置。没有需要同步的配置文件，因此打包应用、
源码检出和 systemd/launchd 单元的行为完全一致。

`siliconreel serve --data-dir PATH` 可在单次运行中覆盖
`SILICONREEL_DATA_DIR`；`--host`、`--port`、`--lang` 同理。

## 数据目录

| 变量 | 默认值（macOS） | 默认值（Windows） | 用途 |
|---|---|---|---|
| `SILICONREEL_DATA_DIR` | `~/Library/Application Support/SiliconReel` | `%LOCALAPPDATA%\SiliconReel` | 以下所有目录的根 |
| `SILICONREEL_OUTPUT_DIR` | `<data>/outputs` | `<data>\outputs` | 成片 |
| `SILICONREEL_WORK_DIR` | `<data>/work` | `<data>\work` | 任务日志与临时文件 |
| `SILICONREEL_DB` | `<data>/jobs.sqlite3` | `<data>\jobs.sqlite3` | 队列数据库 |

Linux 上的数据目录是 `$XDG_DATA_HOME/siliconreel`，未设置时回退到
`~/.local/share/siliconreel`。

## 服务

| 变量 | 默认值 | 说明 |
|---|---|---|
| `SILICONREEL_HOST` | `127.0.0.1` | 保持在回环地址；API 没有鉴权 |
| `SILICONREEL_PORT` | `8765` | |
| `SILICONREEL_LANG` | 系统语言 | `en` 或 `zh-CN`；无法识别的值回退到 `en` |

## MiniMax-H3

| 变量 | 默认值 | 说明 |
|---|---|---|
| `SILICONREEL_VPIPE` | `/Applications/Vpipe Manager.app/Contents/Helpers/vpipe` | 是 helper 二进制，不是 GUI 启动器 |
| `SILICONREEL_H3_KEY` | `local/MiniMax-H3-FL2VA-bf16enc` | 在 vpipe 中登记的模型键 |
| `SILICONREEL_H3_DIT` | `~/Models/minimax-h3/s3_w4a8_fixed.safetensors` | 量化后的 33B DiT |
| `SILICONREEL_H3_ENCODER` | `~/Models/minimax-h3/qwen3vl_32b_minimax_h3_bf16.safetensors` | 文本编码器（bf16） |
| `SILICONREEL_H3_PIPELINES` | `~/Models/minimax-h3` | 存放 `.vpipeline` 文件与 vpipe 模型注册表（`data.mdb`）的目录。vpipe 会相对当前目录解析两者，因此后端在此目录下运行，适配器也传绝对管线路径 |
| `SILICONREEL_H3_CODEC` | `h264_videotoolbox` | |
| `SILICONREEL_H3_BITRATE` | `12000000` | 比特/秒；编码器默认码率对 832×480 太低 |
| `SILICONREEL_H3_I8_GEMM` | `false` | 只在 M5 级硬件上有收益；M4 上是空开关 |

## LTX-2.5

| 变量 | 默认值 | 说明 |
|---|---|---|
| `SILICONREEL_LTX` | `ltx-2-mlx` | 命令名或绝对路径 |
| `SILICONREEL_LTX_MODEL` | `~/Models/ltx-2.5-mlx-q4` | 本地权重目录 |
| `SILICONREEL_LTX_FPS` | `24` | 传给命令行的帧率 |

LTX 两阶段会把宽高吸附到 64 的倍数。请请求 832×448，而不是 832×480。

## 通过 ComfyUI 跑 MiniMax-H3（Windows）

`h3-comfy` 后端把 8 GB 的 ComfyUI 图提交给一个已经在运行的服务器，自己
不加载权重。模型名是跟服务器上报的列表比对的，所以服务器可以装在另一台
机器上。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `SILICONREEL_COMFYUI_URL` | `http://127.0.0.1:8188` | ComfyUI 的 HTTP API |
| `SILICONREEL_COMFYUI_UNET` | `minimax_h3_fl2va_pruned_w4a8_mixed.safetensors` | 扩散模型 |
| `SILICONREEL_COMFYUI_CLIP` | `qwen3vl_4b_int8_convrot.safetensors` | 文本编码器 |
| `SILICONREEL_COMFYUI_PROJECTION` | `mmh3-4b-ClipProj-v3-mlp.safetensors` | ClipProj 投影 |
| `SILICONREEL_COMFYUI_VAE` | `minimax_h3_video_vae_int8_convrot.safetensors` | 视频 VAE |
| `SILICONREEL_COMFYUI_LORA` | `MiniMax-H3-FL2VA-Acc-8Step_pruned_comfy.safetensors` | 设为空字符串即关闭 |
| `SILICONREEL_COMFYUI_LORA_STRENGTH` | `1.0` | |
| `SILICONREEL_COMFYUI_ATTENTION` | `comfy kitchen attention` | INT8 注意力后端 |
| `SILICONREEL_COMFYUI_SHIFT_VIDEO` | `12.0` | Sigma shift |
| `SILICONREEL_COMFYUI_SHIFT_AUDIO` | `3.0` | |

LoRA 是为 8 步训练的，请配 `--steps 8`（Web 界面预设就是这个值）。预检会
向 `/object_info` 查询每个文件，服务器没启动或缺权重时直接拦下任务。

## Wan 2.2

| 变量 | 默认值 | 说明 |
|---|---|---|
| `SILICONREEL_WAN_PYTHON` | `python3` | 必须是装有 `mlx_video` 的解释器 |
| `SILICONREEL_WAN_MODEL` | `~/Models/Wan2.2-TI2V-5B-MLX-Q8` | 转换后的 MLX 权重 |
| `SILICONREEL_WAN_GUIDE` | `5.0` | TI2V-5B 固定用 5.0 |
| `SILICONREEL_WAN_SHIFT` | `5.0` | |

## 超分

| 变量 | 默认值 | 说明 |
|---|---|---|
| `SILICONREEL_ESRGAN` | `realesrgan-ncnn-vulkan` | 命令名或绝对路径 |
| `SILICONREEL_ESRGAN_MODEL` | `realesrgan-x4plus` | |
| `SILICONREEL_ESRGAN_SCALE` | `4` | 不要调低：这个版本的 `-s 2` 会输出马赛克 |
| `SILICONREEL_ESRGAN_TILE` | `0` | 0 表示由工具自动选择 |
| `SILICONREEL_ESRGAN_BITRATE` | `20000000` | macOS 编码器使用 |
| `SILICONREEL_FFMPEG` | `ffmpeg` | 也用于定位 `ffprobe` |

## 示例

```bash
export SILICONREEL_DATA_DIR="$HOME/Videos/siliconreel"
export SILICONREEL_VPIPE="/Applications/Vpipe Manager.app/Contents/Helpers/vpipe"
export SILICONREEL_H3_DIT="$HOME/Models/minimax-h3/s3_w4a8_fixed.safetensors"
export SILICONREEL_H3_ENCODER="$HOME/Models/minimax-h3/qwen3vl_32b_minimax_h3_bf16.safetensors"
export SILICONREEL_H3_PIPELINES="$HOME/Models/minimax-h3"
export SILICONREEL_LTX_MODEL="$HOME/Models/ltx-2.5-mlx-q4"
export SILICONREEL_LANG=zh-CN

siliconreel serve
```

## 检查配置

`siliconreel system` 会打印解析后的平台、内存、可用磁盘与供电状态。
`GET /api/v1/models` 还会逐个后端报告是否找到二进制与权重——这正是
预检在任务开始前执行的同一组检查。
