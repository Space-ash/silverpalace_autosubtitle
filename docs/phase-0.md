# Phase 0 · v0.0.1 技术验证报告

2026-12-30 · Windows 本地交互式桌面 · 自建窗口与《白银之城》实机

## 结论

**本机《白银之城》当前独占全屏选项下，三种后端均通过同时采集和显示英文测试句的实机检查。** 玩家目视确认英文递增编号、三组可见、点击有效、无遮挡，切回后正常。采集到持续变化的画面，尚未稳定辨认出不同的中文台词。测试英文与游戏剧情无关。

自建测试程序调用 `SetFullscreenState(TRUE)` 并持续查询 `GetFullscreenState`。交换链报告全屏时 GDI 和 DXGI 的英文区域都只测得背景。无边框和普通窗口能检测到英文。游戏选项和自建交换链报告值均不能单独证明底层呈现路径。实机由玩家操作，未调整系统或游戏设置，未保存游戏原图、台词、音频及玩家标识。

## 自建程序实测

Windows 11 家庭版中文 Build 26300，Intel Core i7-10750H，NVIDIA GeForce GTX 1650，驱动 32.0.16.2140。测试输出 DISPLAY4，2560 × 1440，96 DPI（100%）。HDR、全屏优化状态及底层呈现路径未知。Python 3.12.15 x64、PySide6 6.12.1、windows-capture 2.0.1、DXcam 0.3.0、MSS 10.2.0。

| 自建场景 | DXGI 报告 | 仅采集，WGC / DXGI / BitBlt | 合并时中文换句 | 合并时 GDI 英文区域变化数¹ | 独立 DXGI 英文亮像素² |
|---|---|---|---|---|---|
| 2560 × 1440 请求独占全屏 | TRUE | 通过 / 通过 / 通过 | 三者均通过 | 0 / 0 / 0 | 0、0、0 |
| 2560 × 1440 无边框 | FALSE | 通过 / 通过 / 通过 | 三者均通过 | 3 / 3 / 3 | 3399、3268、3190 |
| 1280 × 720 窗口 | FALSE | 通过 / 通过 / 通过 | 三者均通过 | 3 / 3 / 3 | 649、677、717 |

1. 顺序为 WGC、DXGI、BitBlt。自建场景中英文带只有纯色背景和被测字幕。每次更新测试句后用 MSS 取英文区域，统计绿色通道大于 200 的像素超过 60 个的不同图像数。至少两张才计为检出。此探针仅在测试脚本使用。
2. 在各后端测试结束后额外用桌面复制读取三次英文区域，背景角点均为 BGR (52, 32, 17)。独占全屏组合检查返回码为 1，表示三项英文区域检查未通过。无边框和窗口返回码均为 0。未将独占失败改为跳过或预期成功。

仅显示阶段没有运行采集后端。三个模式下 Qt 均绘制出文字，检查到分层、穿透、工具窗和不激活样式，前台仍为目标。对字形不透明像素调用 `WindowFromPoint` 命中下方目标。实际点击和目视可见性待确认。

采集线程约 10 Hz。每种组合采样至少约 2 秒，最后一轮每项读取到 15～19 个不同序号的样本。要求同时观察到红蓝标记和两种中文字幕像素内容。合并时英文计数不断变化，中文中心带仍只有两种图像。默认物理区域为中文 x 15%～85%、y 79%～89%，英文中心 y 95%，高度约 6.5%。此检查覆盖默认布局，不能外推到自定义布局或实际游戏 UI。

| 单次 read 调用中位耗时，毫秒 | WGC | DXGI | BitBlt |
|---|---:|---:|---:|
| 请求独占，仅采集 / 合并 | 0.008 / 0.007 | 0.895 / 0.846 | 14.334 / 14.708 |
| 无边框，仅采集 / 合并 | 0.008 / 0.007 | 1.016 / 1.208 | 14.371 / 15.978 |
| 窗口，仅采集 / 合并 | 0.010 / 0.009 | 0.633 / 0.588 | 11.079 / 12.588 |

WGC 的 read 只取异步回调已裁好的最新帧，不含系统采集、回调和拷贝。上述数字不能直接比较端到端速度。游戏帧率、资源占用、长驻稳定性和字幕延迟均未基准测试。

## 游戏实测表

| 游戏设置 | WGC / DXGI / BitBlt 读到换句 | 仅英文目视可见 | 同时运行无回读、无抢焦点、点击有效 | Alt+Tab 后恢复 |
|---|---|---|---|---|
| 当前独占全屏 | 均有动态帧，稳定换句待验证 | 通过 | 三组可见，点击有效，无测试词回读 | 玩家确认恢复 |
| 无边框全屏 | 待验证 / 待验证 / 待验证 | 待验证 | 待验证 | 待验证 |
| 窗口模式 | 待验证 / 待验证 / 待验证 | 待验证 | 待验证 | 待验证 |

与上方相同的本机配置。游戏客户区为 2560 × 1440，DISPLAY4，100% 缩放。游戏主进程为 SilverPalaceClient-Win64-Shipping.exe。HDR、全屏优化及底层呈现路径未知。仅显示阶段累计前台 16 秒，采集和 OCR 均关闭，17 次窗口命中检查均指向游戏。

| 游戏剧情测试 | 仅采集 7 秒观察帧数 | 合并 12 秒观察帧数 | 合并 read 中位 ms | 英文字形匹配 | 命中游戏窗口 |
|---|---:|---:|---:|---:|---:|
| WGC | 19 | 38 | 0.011 | 12/12 | 12/12 |
| DXGI | 42 | 80 | 19.638 | 12/12 | 12/12 |
| BitBlt | 63 | 107 | 19.405 | 12/12 | 12/12 |

仅采集阶段关闭悬浮窗，保留低频中文 OCR 抽样。两种模式均无近黑帧。合并阶段每秒左右用 MSS 单独检查英文区域，将 Qt 绘制的不透明白字和黑描边位置与桌面亮暗像素对照，两者匹配比例都高于 85% 才计一次匹配。另用 WindowFromPoint 检查英文带中心位置。玩家手动点击并确认有效。

第二轮合并测试每组累计前台 14 秒，玩家主动切出、切回并推进各组台词。采集按前台状态暂停和重建。WGC 最后一次恢复时测试已到时限，末条状态为启动采集，未单独确认该次重建后的首帧。各组的计数均跨会话累计。

| 后端 | 观察帧数 | 近黑帧 | 英文字形匹配 | 有效中文样本 / 完成 OCR | 单图 OCR 中位 ms | 重复出现的中文串种数 |
|---|---:|---:|---:|---:|---:|---:|
| WGC | 46 | 0 | 15/15 | 10/10 | 582 | 2 |
| DXGI | 93 | 0 | 15/15 | 8/13 | 580 | 1 |
| BitBlt | 122 | 0 | 15/15 | 9/16 | 226 | 1 |

有效中文样本要求至少 3 个汉字且最低识别分数达到 0.75。39 次完成的识别中没有发现预选的英文测试关键词。按默认布局，中文裁剪区和英文窗不相交。未对游戏中文做人工逐字标注，样本命中率不能作为准确率。换句判定要求至少两个各出现两次的汉字串，且二者 SequenceMatcher 相似度低于 0.6。三组均未满足，动态画面和玩家推进剧情只能证明场景发生变化。后续需要区分逐字显示、背景干扰、相似台词和 OCR 误差。

第二轮针对狭长裁图将检测长边上限设为 1280，关闭按宽高比补边。在 1792 × 144 的两张自制样图上交替各跑两次，旧参数四次耗时中位数 1904 ms，新参数 227.5 ms，均识别正确。此短测试含首次推理，不能外推为游戏性能。实机每组负载和剧情不同，耗时不用于后端排名或端到端延迟验收。

### 实机复现

关闭其他 SPAS 测试，保持单个游戏主窗口。按顺序单独执行以下命令，运行后由玩家切回游戏。每个命令最多等待 180 秒，失焦时暂停，不会主动激活或操作游戏。采集和合并默认按 WGC、DXGI、BitBlt 顺序轮换，可追加 `--backend 0`、`1` 或 `2` 单测。前两轮的历史采样使用调参前的 OCR。现有脚本各轮均使用新参数。

```powershell
uv run --locked python tests/live.py display --seconds 16
uv run --locked python tests/live.py capture --seconds 7
uv run --locked python tests/live.py combined --seconds 12
uv run --locked python tests/live.py combined --seconds 14
```

最后一轮在计数 006 左右手动推进一句，观察切回后的显示。控制台仅输出汇总及状态。后续可按[面板操作说明](../README.md)补测游戏最小化、重启、分辨率变化、双屏和 125% / 150% 缩放。进程重启后需重新选择窗口。

## 完成内容与复现

- 已实现独立 PySide6 透明顶层字幕窗、动态测试句、三种可切换采集模式、前台与窗口身份检查、最新帧预览、失焦清空、错误退避和统计。无新帧与访问丢失分别提示。DXcam 输出映射依赖已固定版本的内部列表，显示器热插拔后可能需重启。
- 本地 RapidOCR + ONNX Runtime CPU 推理按需加载。两张自制图片分别命中 demo-1、demo-2。阈值 0.85 为样本初值，分数不代表正确率。没有下载游戏台词库。
- 14 项 pytest 通过。覆盖负坐标与物理区域、带边框裁剪、过期帧、失焦与恢复、退避、无新帧、单图识别、歧义、占位符和面板状态。Ruff 检查与 wheel 构建通过。真实双屏和缩放仅有几何单元测试。
- 交互式 Qt 回归 `uv run --locked python tests/recovery.py` 有一次完整通过，复跑时也出现过启动等待前台超时。该项需测试窗口实际取得前台，超时时未开始采集，无法评估恢复。实际面板和自建窗口验证了 WGC 采集与字幕同时启动、最小化清空、恢复、调整窗口大小后重建和停止。该脚本仅覆盖自建窗口，实际游戏 Alt+Tab 结果见上表。
- 排查期间一次窗口测试在进程退出时发生访问冲突。调整 COM 绑定导入线程和工作线程初始化、释放顺序后，三个模式的回归均未再现该崩溃。仍需长时间循环验证。

仅复现 D3D11 测试需要带 Windows SDK 头文件的 MinGW-w64。本次使用 x64 GCC 6.3.0。项目根目录下执行以下 PowerShell 命令，每次仅运行一个模式，等待退出，避免中途操作其他窗口。测试窗可按 Esc 提前结束。若前台请求被 Windows 拒绝，需在等待期间激活自建窗口。

```powershell
uv sync --locked
New-Item -ItemType Directory -Force .local
g++ -O2 -std=c++11 -static -municode tests/native_target.cpp -o .local/target.exe -ld3d11 -ldxgi -lgdi32 -luser32 -luuid
uv run --locked python tests/probe.py exclusive
uv run --locked python tests/probe.py borderless
uv run --locked python tests/probe.py window
```

## 设计依据与下一步

核对 BetterGI 0.69.0 固定提交的[捕获工厂](https://github.com/babalae/better-genshin-impact/blob/1ce92977a9e24457c2b7b88c58b614f08b7f5d13/Fischless.GameCapture/GameCaptureFactory.cs)、[窗口帧池](https://github.com/babalae/better-genshin-impact/blob/1ce92977a9e24457c2b7b88c58b614f08b7f5d13/Fischless.GameCapture/Graphics/GraphicsCapture.cs)、[遮罩窗](https://github.com/babalae/better-genshin-impact/blob/1ce92977a9e24457c2b7b88c58b614f08b7f5d13/BetterGenshinImpact/View/MaskWindow.xaml)和[穿透行为](https://github.com/babalae/better-genshin-impact/blob/1ce92977a9e24457c2b7b88c58b614f08b7f5d13/BetterGenshinImpact/View/Behavior/WindowClickThroughBehavior.cs)。独立实现统一采集接口、HWND 定位、最新帧和透明窗，未移植上游代码或建立跨进程父子窗口关系。另参考微软的[全屏优化说明](https://devblogs.microsoft.com/directx/demystifying-full-screen-optimizations/)和[窗口捕获接口](https://learn.microsoft.com/en-us/windows/win32/api/windows.graphics.capture.interop/nf-windows-graphics-capture-interop-igraphicscaptureiteminterop-createforwindow)。

Phase 1 首项工作为手动启动后的中文变化检测、稳定等待和过期结果取消。优先复核实机中文区域及取样间隔，再接入 SQLite、校准和模糊检索。保留按窗口采集的 WGC 作为初始选项，并允许手动使用 DXGI 或 BitBlt。
