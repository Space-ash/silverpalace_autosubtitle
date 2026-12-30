# SilverPalace AutoSubtitle

《白银之城》的 Windows 英文字幕辅助工具。保留中文界面和英文配音，手动监听剧情中的中文台词，再从本地台词库查找对应的完整英文。

**v0.1.0 · Phase 1E.3**　支持连续中文 OCR、本地 Wiki JSON 导入、台词检索和单线剧情预测。预测的离线结果和实机测试步骤见[Phase 1E.3 报告](docs/phase-1e3.md)。

## 启动

使用 Windows x64 和 Python 3.12。安装 [uv](https://docs.astral.sh/uv/) 后，在项目根目录运行以下命令。

```powershell
uv sync --locked
uv run --locked python -m spas
```

依赖装好后也可双击 `start.cmd`。更新代码后请先重新执行 `uv sync --locked`。

## 使用

1. 通过 **导入 Wiki JSON** 选择已有的 SilverPalaceWiki `commissions_dialogues.json`。程序在本地验证文件并构建带剧情图的 SQLite 库。库默认位于 `%LOCALAPPDATA%\SilverPalaceAutoSubtitle\dialogues.sqlite3`。已导入的旧库可继续做 OCR 匹配，重新导入后可用预测。
2. 刷新窗口列表并选择游戏主窗口。在 **连续英文字幕** 模式点击 **开始监听**，切回正常显示中文字幕的剧情。默认 WGC 按窗口采集，DXGI 和 BitBlt 按显示器裁取，遮挡物可能出现在后两者的预览中。
3. 游戏前台按 **F8** 或 **Ctrl+Shift+P** 暂停或恢复，按 **F10** 隐藏或显示英文，按 **Ctrl+F8** 重新识别。切出时清除画面并暂停，回到游戏后重建采集会话。快捷键冲突会显示在面板。
4. 如果漏句，切回面板查看 **最近识别**。其中显示 OCR 原文、匹配分数、未命中原因和耗时。停止监听后可在 **区域与角色** 调整中文区域百分比，并填写用于替换占位符的玩家名或性别。设置当前仅保留在本次进程。
5. **仅测试字幕**、**仅采集**、**采集 + 测试字幕** 仍可用于诊断。没有游戏时，另开终端运行 `uv run --locked python -m spas.demo` 打开自制对话窗口，或用 **单图测试** 验证本地推理。
6. **单线剧情预测**默认开启。OCR 首次确认剧情位置后，只在画面检测到换句且存在唯一直接对白后继时预测，随后用 OCR 验证。选项和不确定位置等待 OCR。停止监听后可关闭预测做对照，两档均使用画面提前 OCR 和模型预热。**字幕延迟**页分别记录预测首次上屏、最终确认及 OCR 首次上屏的 P50/P95。[实测步骤](docs/phase-1e3.md#实机验收)

程序在本地使用 CPU 推理。识别结果和画面预览保留在内存，默认日志仅记录运行错误。复测字幕切换时可手动启用独立诊断日志，详见[阶段报告](docs/phase-1.md#phase-1e1--字幕渲染修复与低延迟优化)。模糊匹配分数表示文本相似度。英文来自本地台词库，其用词可能与配音有出入。

## 开发验证

```powershell
uv run --locked pytest -q
uv run --locked ruff check src tests
uv run --locked ruff format --check src tests
```

测试使用自制文本和 Windows 微软雅黑字体。全屏采集的历史验证见 [Phase 0 报告](docs/phase-0.md)，项目路线见[开发计划](DEVELOPMENT_PLAN.md)。
