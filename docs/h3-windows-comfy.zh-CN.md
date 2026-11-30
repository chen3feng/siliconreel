# 在 Windows 上用 ComfyUI 跑 MiniMax-H3

[English](h3-windows-comfy.md) | **简体中文**

本页记录 `h3-comfy` 适配器背后的实验。SiliconReel 原生的 H3 适配器依赖
vpipe，而 vpipe 没有 Windows 构建，所以 Windows 上的 H3 改跑社区的 8 GB
ComfyUI 图：适配器通过 HTTP 把它提交给 ComfyUI 服务器，再下载成片。

为了确认 H3 能否在一块小显存 NVIDIA 卡上生成视频，我们用无头方式跑了那张
图，并把抽帧和 vpipe 路径同尺寸的结果做了对比。结论是能跑，而且同一提示词
下画面比 macOS 路径看起来更好。本页保留完整配置、实测数据和可能的原因——
画质差异本身仍未解释清楚。

## 参考机器

- Windows 10 Pro（build 19045），NVIDIA GeForce RTX 3060 Ti，8 GB 显存，
  驱动 616.56。
- ComfyUI 0.46.0 便携版（Windows/NVIDIA），启动参数
  `--lowvram --fp16-vae`。
- 24 fps 输出，一次一个任务，不超分。

## 模型

| 角色 | 文件 | 大小 |
|---|---|---|
| DiT | `minimax_h3_fl2va_pruned_w4a8_mixed.safetensors` | 12.5 GB |
| 文本编码器 | `qwen3vl_4b_int8_convrot.safetensors` | 5.1 GB |
| 条件投影 | `mmh3-4b-ClipProj-v3-mlp.safetensors` | 480 MB |
| VAE | `minimax_h3_video_vae_int8_convrot.safetensors` | 3.0 GB |
| 加速 LoRA | `MiniMax-H3-FL2VA-Acc-8Step_pruned_comfy.safetensors` | 1.73 GB |

需要两个自定义节点：`ComfyUI-ClipProj`（应用投影）和
`ComfyUI-Spectrum-MiniMax-H3`（特征预测）。文本编码器是 Qwen3-VL-4B 加一个
学出来的投影，映射到 DiT 的条件空间——社区 8 GB 配方用它代替 32B 编码器。

LoRA 为 rank 64；ComfyUI 报告挂载了 308 个 patch。

## 计算图

- 注意力：`ModelAttentionBackend`，`comfy kitchen attention`（INT8）。
- Sigma shift：`shift_video` 12.0，`shift_audio` 3.0。
- Spectrum：启用，blend 0.5，degree 1，ridge 0.1，window 2.0，flex 0.75，
  warmup 1，tail 1，max history 8，历史放系统内存。
- 采样器：`euler`，调度器 `simple`，denoise 1.0。
- 帧网格 `17n+5`，尺寸对齐 32 px（与适配器一致）。

20 步时 Spectrum 实际执行了 11 次 transformer 评估、预测了 9 次，没有回退，
306.7 MB 历史驻留系统内存。

## 实测

文生视频，seed 42，提示词：*"Cinematic live-action video. A young woman slowly
turns toward a candle-lit window, warm rim light on her hair, fine skin
texture, shallow depth of field, subtle handheld camera push-in, dust motes in
the air, 35mm film look, natural continuous motion."*

| 分辨率 | 帧数 | 步数 | LoRA | 采样耗时 | 墙钟 |
|---|---|---|---|---|---|
| 608×352 | 124 | 20 | – | 1:53 | 6:07 |
| 608×352 | 124 | 12 | – | 0:54 | 2:42 |
| 608×352 | 124 | 8 | 8-step | 0:43 | 3:40 |
| 480×864 | 158 | 20 | – | 11:28 | 16:26 |
| 480×864 | 158 | 8 | 8-step | 1:40 | 6:10 |

墙钟取 ComfyUI 的 `execution_start` 到 `execution_success`，含模型加载。采样
耗时取自日志。第一次 8 步运行要额外付一次 LoRA 加载和模型重初始化（约
1.5 分钟），所以墙钟没有按比例下降。

观察：

- 不开 LoRA 的 12 步明显差于 20 步——发虚、有瑕疵。
- 8 步 + LoRA 在两种尺寸下都接近 20 步。480×864 下快 2.7 倍
  （16:26 → 6:10），肉眼分不出和 20 步基准的区别。
- 480×864×158 的抽帧里能看到根根发丝、轮廓光下的皮肤纹理和干净的烛光焦外。
  首帧比 20 步基准更贴近蜡烛，说明 LoRA 也轻微改变了构图。

这里的"画质"指"用 ffmpeg 抽帧后肉眼看"，没有算任何指标，样本也只有一条
提示词。

## 和 vpipe 路径的差异

以下是给 macOS 侧验证的假设，不是结论，按核对难度排序。

1. **DiT 权重。** ComfyUI 用的是 `fl2va_pruned_w4a8_mixed`，vpipe 加载自己的
   Sulphur-3 W4A8 构建。剪枝配方、校准集和版本都可能不同。先比对文件哈希
   和模型卡。
2. **文本编码器。** PC：Qwen3-VL-4B int8 加学出来的投影。Mac：vpipe 管线里
   声明的编码器。更大的编码器理应更好，所以如果 PC 领先，这大概率不是原因
   ——但针对这个 DiT 构建训练过的投影可能有影响，而且编码器从管线文件里就
   能确认。
3. **Sigma shift。** PC 用 `shift_video` 12.0。shift 越高，同样的步数越多花在
   结构上；如果 vpipe 默认更低，步数分配就不同。
4. **加速 LoRA。** 8 步 LoRA 是为 FL2VA 训练的，会改变采样轨迹。在 Mac 上
   用同样的 LoRA（或 vpipe 格式的等价物），在相同步数下试一次。
5. **注意力后端。** `comfy kitchen attention` 是 INT8 注意力。Metal 注意力
   的数值不同；INT8 注意力既能增加高频细节，也能增加瑕疵。
6. **采样器和调度器。** `euler` + `simple`。如果 vpipe 用别的采样器或 sigma
   调度，光这一项就能改变观感。
7. **VAE。** int8 `convrot` VAE 解码。即使 latent 完全一样，不同的解码也会
   改变感知上的锐度和对比度。
8. **构图。** 480×864 竖屏比 832×480 横屏给主体更多像素。"更好"里可能有一
   部分是构图带来的。下结论前先按相同宽高比对比。

Spectrum 跳过了约 45% 的 transformer 评估，画面依然锐利，所以它不太可能是
细节来源；真要说的话，它应该损失一些细节。

## 公平对比

对齐提示词、seed、分辨率、帧数（在 `17n+5` 网格上）和 fps。用 ffmpeg 抽帧
比静帧，而不是比播放。两侧都记录每个权重文件的哈希——任何一项版本不同，对
比都不成立。

## 从 SiliconReel 运行

按上面的参数启动 ComfyUI，然后让 SiliconReel 指向它并提交 `h3-comfy` 任务：

```bash
export SILICONREEL_COMFYUI_URL=http://127.0.0.1:8188
siliconreel serve
siliconreel submit --model h3-comfy --mode t2v --width 480 --height 864 \
  --frames 158 --steps 8 --seed 42 --prompt "..."
```

预检会向服务器查询它提供了哪些模型文件，服务器没启动或缺权重时直接拦下
任务。进度来自 ComfyUI 的 WebSocket，并用和 vpipe 相同的阶段词汇转发。取消
任务会把提示词从 ComfyUI 队列里删掉。所有名称都可配置，见
[configuration.zh-CN.md](configuration.zh-CN.md)。

## 复现原始计算图

模型布局、ComfyUI 启动参数和完整命令见
[tools/h3-comfy/README.md](../tools/h3-comfy/README.md)，那里也有不经
SiliconReel、直接驱动同一张图的脚本。`tools/h3-comfy/run_h3.py` 以 ComfyUI
的 API 格式提交它。
