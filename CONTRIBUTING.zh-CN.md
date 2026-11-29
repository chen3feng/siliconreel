# 贡献指南

[English](CONTRIBUTING.md) | **简体中文**

感谢你愿意花时间贡献。本项目更偏好小而聚焦、带测试的改动，而不是大规模重写。

## 开发环境

```bash
git clone https://github.com/chen3feng/siliconreel.git
cd siliconreel
uv venv
uv pip install -e ".[dev]"
```

需要 Python 3.11 或更新版本。测试不需要模型权重、GPU 或 `ffmpeg`——
所有会碰到它们的地方都通过注入或 mock 隔离。

## 提交 PR 之前

```bash
ruff check .
ruff format --check .
mypy
pytest --cov
```

这四条会在 Linux、macOS 和 Windows 的 CI 上运行。只改文档的 PR 也会跑，
因为文档测试会检查中英文目录与文档是否保持一致。

## 该测什么

- **适配器** —— 断言 `build_command` 生成的 argv，测试中不要真的启动后端。
- **预检** —— 每条规则都对应一次真实故障；为故障模式补测试，而不只是happy path。
- **Worker** —— 使用 `tests/conftest.py` 中的 `FakeAdapter`。成功路径需要
  monkeypatch `siliconreel.worker.probe_video`。
- **i18n** —— 任何新的用户可见文案都要在 `locales/en.json` 与
  `locales/zh-CN.json` **两边**同时添加，且占位符完全一致。

## 新增后端

1. 新建 `src/siliconreel/adapters/<name>.py`。
2. 实现 `spec`、`environment_issues`、`build_command`、`parse_progress`
   与 `verify_output`（后两个可继承 `BaseAdapter`）。
3. 在 `adapters/__init__.py` 注册。
4. 在两个语言目录中添加 `model.<name>.name` 与 `model.<name>.description`。
5. 新增测试模块，覆盖每种支持模式的命令行。
6. 在两份配置文档中记录新增的环境变量。

## Web 界面

界面位于 `src/siliconreel/web/`：`index.html`、`app.js`、`styles.css` 与随包
分发的 `vendor/alpine.min.js`。这里刻意没有构建步骤、没有包管理器、没有 CDN，
因此页面可离线使用，也会随 wheel 一起发布。

- 运行 `siliconreel serve`，打开 <http://127.0.0.1:8765/>。
- 界面文案就是两份目录中的 `ui.*`。`tests/test_web.py` 会在"用了缺失的 key"
  或"声明了没人用的 key"时失败。
- 保持服务端为唯一权威：不要在 JavaScript 里重写帧数或分辨率规则，调用
  `/api/v1/preflight` 并渲染它返回的问题。
- `app.js` 必须先于 Alpine 加载；随包分发的构建一执行就会启动。`index.html`
  已保证这个顺序。
- 升级 Alpine 时替换 vendored 文件，并在提交信息中写明版本。

## 提交信息

使用祈使句、带作用域的主语：

```text
api: localise job payloads per request
adapters/h3: pass an explicit bitrate to save-video
docs: explain the 64-pixel alignment for LTX
```

保持每个提交都可构建：`ruff`、`mypy`、`pytest` 在每次提交时都应通过。

## 代码风格

- 行宽 100，由 ruff 强制。
- 完整类型标注；必须通过 `mypy --strict`。
- 优先写直白的代码，而不是聪明的代码。注释解释**为什么**，
  尤其是在为后端 bug 做规避的地方。
- 新增运行时依赖前先在 issue 中讨论。核心依赖刻意保持精简
  （FastAPI、uvicorn、pydantic、psutil）。

## 报告问题

请附上：

- `siliconreel system` 的输出；
- 任务 id，以及 `GET /api/v1/jobs/{id}/log` 的日志；
- 完整的提示词、分辨率、帧数与步数。

不要粘贴 Hugging Face token 或其他凭据。SiliconReel 运行时不需要它们。

## 许可

提交贡献即表示你同意按 [LICENSE](LICENSE) 中的 MIT 许可证授权你的贡献。
