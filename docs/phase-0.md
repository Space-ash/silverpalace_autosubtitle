# Phase 0 · v0.0.1 技术验证报告

2026-12-30 · Windows 本地交互式桌面 · 仅自建窗口

## 结论

在本机自建 Direct3D 11 程序中，**全屏时可以捕获变化的中文，英文悬浮窗的可见性尚未通过验证**。交换链报告全屏时，GDI 和 DXGI 在英文区域都只测得背景。无边框和普通窗口的同一组检查能检测到变化的英文像素。优先实测游戏原有设置，若画面在更新但英文看不见，可手动对照无边框模式。切换 OCR 无助于诊断这一显示问题。

测试程序调用 `SetFullscreenState(TRUE)` 并持续查询 `GetFullscreenState`。其报告值不能单独证明底层呈现路径。桌面捕获、Qt 绘制成功和窗口样式均不能代替屏幕前目视观察。按照本次范围，未启动或操作《白银之城》，没有实机通过结论，也未调整系统或游戏设置。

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
| 当前独占全屏 | 待验证 / 待验证 / 待验证 | 待验证 | 待验证 | 待验证 |
| 无边框全屏 | 待验证 / 待验证 / 待验证 | 待验证 | 待验证 | 待验证 |
| 窗口模式 | 待验证 / 待验证 / 待验证 | 待验证 | 待验证 | 待验证 |

按[操作说明](../README.md)分开测显示、采集、合并。在同一场景中人为换句或移动视角，检查画面长期静止和全黑情况。记录模式、游戏分辨率、输出屏、缩放、HDR、全屏优化已知状态、后端、耗时及肉眼现象。再测切出、最小化、重启、分辨率变化、双屏和 125% / 150% 缩放。游戏进程重启需重新选择，避免自动连接错误窗口。不得上传游戏截图或个人标识。

## 完成内容与复现

- 已实现独立 PySide6 透明顶层字幕窗、动态测试句、三种可切换采集模式、前台与窗口身份检查、最新帧预览、失焦清空、错误退避和统计。无新帧与访问丢失分别提示。DXcam 输出映射依赖已固定版本的内部列表，显示器热插拔后可能需重启。
- 本地 RapidOCR + ONNX Runtime CPU 推理按需加载。两张自制图片分别命中 demo-1、demo-2。阈值 0.85 为样本初值，分数不代表正确率。没有下载游戏台词库。
- 12 项 pytest 通过。覆盖负坐标与物理区域、带边框裁剪、过期帧、失焦与恢复、退避、无新帧、单图识别、歧义、占位符和面板状态。Ruff 检查与 wheel 构建通过。真实双屏和缩放仅有几何单元测试。
- 交互式 Qt 回归 `uv run --locked python tests/recovery.py` 有一次完整通过，复跑时也出现过启动等待前台超时。该项需测试窗口实际取得前台，超时时未开始采集，无法评估恢复。实际面板和自建窗口验证了 WGC 采集与字幕同时启动、最小化清空、恢复、调整窗口大小后重建和停止。未执行真实游戏 Alt+Tab。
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

下次先以用户原有游戏独占设置填写第一行，确认至少一组实际采集与目视显示同时通过后再宣称兼容。Phase 1 首项工作为手动启动后的中文变化检测、稳定等待和过期结果取消，随后接入 SQLite、校准和模糊检索。
