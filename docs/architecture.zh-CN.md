# 架构

[English](architecture.md) | **简体中文**

SiliconReel 是一个本地、单用户的服务：没有账号体系，不监听回环之外的地址，
不依赖云端。设计目标只有一个——让又长又贵又容易失败的任务变得无聊：
排队、看进度，并且绝不发布一个被截断的文件。

## 分层

```text
┌──────────────────────────────────────────────────────────────┐
│  CLI（__main__.py）            HTTP API（api.py，FastAPI）    │
├──────────────────────────────────────────────────────────────┤
│  Worker（worker.py）—— 一次一个任务，掌管完整生命周期        │
├──────────────────────────────────────────────────────────────┤
│  Preflight（preflight.py）     Store（db.py，SQLite）        │
├──────────────────────────────────────────────────────────────┤
│  Adapters（adapters/）—— h3 | ltx | wan，只负责拼 argv       │
├──────────────────────────────────────────────────────────────┤
│  Host（host.py）· Media（media.py）· Upscale（postprocess.py）│
└──────────────────────────────────────────────────────────────┘
```

依赖只能向下。`models.py` 与 `i18n.py` 是叶子模块，所有层都可以用。
适配器不知道队列的存在，队列也不知道 vpipe 的存在。各后端的实测数据与适配器
固化的坑见 [backends.zh-CN.md](backends.zh-CN.md)。

## 模块地图

| 模块 | 职责 |
|---|---|
| `models.py` | `Job`、`GenerationRequest`、`ModelSpec`、`Issue`、`Asset` 与状态 |
| `host.py` | 平台识别、磁盘/内存探测、阻止休眠 |
| `i18n.py` | 语言协商与消息目录（`en`、`zh-CN`） |
| `settings.py` | 数据目录、监听地址、环境变量覆盖 |
| `db.py` | SQLite 表结构、队列抢占、崩溃恢复、产物索引 |
| `preflight.py` | 请求与环境校验 |
| `adapters/` | 每个后端一个模块：拼命令行、解析进度 |
| `media.py` | `ffprobe` 封装，实数帧数 |
| `postprocess.py` | Real-ESRGAN 4x + Lanczos 2x 流水线 |
| `worker.py` | 串行执行、日志、取消、校验 |
| `api.py` | REST 接口、按语言渲染的响应，并托管 UI |
| `web/` | 无构建步骤的界面：HTML、CSS 与随包分发的 Alpine.js |
| `__main__.py` | `serve`、`submit`、`drain`、`system` |

UI 是 `web/` 下的静态文件，由 `api.py` 挂在 `/` 与 `/static`。它不承载业务
规则：模型是否可用来自 `/api/v1/models`，校验来自 `/api/v1/preflight`，文案来自
启动时拉取的 locale 目录。因此浏览器与 worker 不可能对"什么任务能跑"产生分歧。

## 数据模型

### 任务状态

```text
queued ──► preflight ──► running ──► postprocess ──► done
              │              │             │
              ├──► blocked   ├──► failed   └──► failed
              └──► interrupted（重启时）
```

`blocked` 表示预检在消耗 GPU 之前就拒绝了任务，环境修好后可以直接重试。
`interrupted` 在启动时写入，针对进程死亡时仍在运行的任务——后端子进程
无法在父进程消失后继续正常工作。

### 表

`jobs` 把请求存为 JSON，同时冗余出用于列表的列（`model`、`status`、
`created_at`）和进度列（`progress`、`stage_key`）。`assets` 记录每个产物
的实测元数据：宽、高、真实帧数、时长、字节数。产物通过 `ON DELETE
CASCADE` 关联任务，删任务即可清理媒体库。

表结构变更会递增 `PRAGMA user_version`。如果数据库版本比当前程序新，
程序会拒绝启动，而不是静默误读。

## 预检

预检一次性返回**所有**问题，每条都是可本地化的 `Issue`：

- **模型规则** —— 帧数网格（`17n+5`、`8n+1`、`4n+1`）、宽高对齐、
  最大分辨率、步数与随机种子范围。
- **平台** —— 适配器支持的平台必须包含当前主机。
- **资源** —— 可用磁盘低于适配器要求是错误。物理内存低于峰值的 60% 是错误；
  可用内存低于峰值只是警告——macOS 会把可回收缓存算作已用，而 H3 采用流式加载
  （48GB 机器可以跑 49GB 峰值的任务）。电池供电始终只是警告。
- **输入** —— 图生视频需要可读的首帧图。
- **适配器环境** —— 缺少二进制或权重。

错误会阻塞任务；警告只记录并展示，不阻止执行。

## Worker

Worker 原子地领取最旧的 `queued` 行，执行预检，然后用
`asyncio.create_subprocess_exec` 启动适配器给出的命令。它逐行读取 stdout，
追加到 `<work_dir>/<job_id>.log`，并且最多每两秒写一次进度，避免写放大。

进度解析刻意做得宽容：阶段横幅设定基线，tqdm 百分比用于去噪阶段的插值，
且上报的比例**永不回退**（LTX 的第二段去噪会从 0% 重新开始）。

成功之后，Worker 用 `ffprobe -count_frames` 校验文件，按需超分并再次校验，
索引产物，最后才把任务标为 `done`。

取消会终止子进程并记录 `error.cancelled`。服务关闭时会先终止所有子进程，
因此 49GB 的 H3 任务不会变成孤儿进程。

## 校验

后端退出码为 0 并不证明文件有效。我们遇到过磁盘写满时 57 帧只写出 42 帧、
退出码仍为 0 的情况。因此每个产物都要检查：文件存在、大小非零、视频流可读、
帧数与请求完全一致。不一致即判定任务失败。

## 超分

超分属于后处理，不是后端能力。流水线用 ffmpeg 拆帧，Real-ESRGAN 跑 4x
（ncnn 版本上唯一正确的倍率），再以 2x 尺寸用 Lanczos 缩放重编码，并保留
原始音轨。macOS 上用 `h264_videotoolbox`，其他平台回退到 libx264。

## API

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/health` | 存活与版本 |
| GET | `/api/v1/system` | 主机信息、队列计数、当前任务 |
| GET | `/api/v1/models` | 能力与可用性 |
| GET | `/api/v1/locales` | 已支持的语言 |
| GET | `/api/v1/locales/{locale}` | 供 UI 使用的消息目录 |
| POST | `/api/v1/preflight` | 只校验，不入队 |
| POST | `/api/v1/jobs` | 入队 |
| GET | `/api/v1/jobs` | 列表，可按状态过滤 |
| GET | `/api/v1/jobs/{id}` | 详情与产物 |
| POST | `/api/v1/jobs/{id}/cancel` | 终止或出队 |
| POST | `/api/v1/jobs/{id}/retry` | 重新入队已结束的任务 |
| GET | `/api/v1/jobs/{id}/assets` | 产物文件 |
| GET | `/api/v1/jobs/{id}/log` | 后端日志尾部 |
| GET | `/api/v1/files/{asset_id}` | 下载产物 |

响应同时包含 message key 和按协商语言渲染好的消息，客户端既可以用目录做
完整 i18n，也可以直接显示 `message`。

## 扩展

新后端实现 `ModelAdapter`（`spec`、`environment_issues`、`build_command`、
`parse_progress`、`verify_output`），并在 `adapters/__init__.py` 注册即可。
其余部分无需改动：预检、队列、校验、API 与 UI 都会从 spec 自动获得信息。

Windows 后端走同一条路。哪些层已经可移植、Windows 适配器还缺什么，
见 [platforms.zh-CN.md](platforms.zh-CN.md)。
