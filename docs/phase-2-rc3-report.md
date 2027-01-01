# SPAS v0.2.0-rc.3 · 首发预览候选验收

`v0.2.0-rc.3` Windows x64 候选已独立构建。完整 7z 程序包为 **94.79 MiB**，安装器为 **2.32 MiB**。本报告区分主机自动化结果、安装器静态检查和仍待执行的 Windows 来宾运行时验收。

## 对象与隔离

- Windows 11 家庭版 x64 `10.0.26300`，Core i7-10750H，6 核 12 线程，Python 3.12.15 AMD64。开发基线为 `feature/phase-2-desktop`，HEAD `e3b6a352062a5c89c21b10fda84bc48f3c9f0d00`，携带整个 2A–2E 及 RC.2 工作区改动。
- 版本为应用 `v0.2.0-rc.3`、Python `0.2.0rc3`、Windows 文件版本 `0.2.0.3`。生产 URL 和文件名均取自 `packaging/release.toml`。
- 运行 PyInstaller 前，从 Git 跟踪文件和未忽略的新文件生成干净目录 `build/v0.2.0-rc.3/source`。源快照具有逐文件长度和 SHA-256 清单，排除结果报告和 Git 清单等构建后生成件。工作区的个人数据和历史引用目录均未纳入。
- 各测试组单独设置 `LOCALAPPDATA` 和临时目录，Qt 测试默认离屏。冻结 `native` 自检使用 Windows 原生 Qt 插件和隐藏窗口。没有启动游戏、启动器、可见 SPAS、安装器或卸载器。没有接触使用者的真实配置、数据库或日志。外部联网用于核对官方文档、许可和获取构建工具，无真实台词源请求。

## 实现

| 项目 | 交付 |
| --- | --- |
| 精简程序包 | PyInstaller 在分析结果里精确命中并移除 `cv2/opencv_videoio_ffmpeg510_64.dll` 与 `PIL/_avif.cp312-win_amd64.pyd`。不触及原 RC.2 目录。采用 7z LZMA2，`-mx=3 -mmt=4 -ms=off`。保留 Qt、ONNX Runtime、三个 OCR 模型、采集和原生窗口支持。 |
| 小型安装器 | Inno Setup 当前用户安装，默认 `%LOCALAPPDATA%\Programs\SPAS`。内置固定标签 HTTPS URL、字节数和整包 SHA-256。优先校验相邻的同版 7z。认证签名与完整性校验独立，候选 EXE 未签名。 |
| 升级策略 | 压缩包先进入 Setup 独立临时目录，再解压到同一根目录下的独立版本路径。校验正式 EXE 后才创建入口。安装器检查新版本运行互斥量和既有实例锁，不强制结束程序。旧版和手动解压目录与新版本隔离。卸载保留用户数据。 |
| 首次教程 | 准备游戏、准备台词库、开启字幕。逻辑独立持久化教程版本、步骤、完成或跳过。已有配置或库的升级不强制重走。一次性联网需明确选择来源，使用 RC.2 的候选资格与切换流程，不写入联网、自动下载或固定偏好。 |
| 文档与图片 | [中文 README](../README.md)、[发行说明草稿](release-notes-v0.2.0-rc.3.md)、[第三方声明](../THIRD-PARTY-NOTICES.md)。六张图片用离屏 Qt、合成对白和模拟窗口生成。 |

工具锁定为 PyInstaller 6.22.3、7-Zip Extra 26.06 x64、Inno Setup 6.7.4。编译器通过 SHA-256 核对的上游安装分发文件解包取得。`ISCC.exe`、关键编译器文件和 `7za.exe` 的哈希在构建前核对。工具分发文件仅解包，未在主机运行工具安装程序。 [7-Zip 发布](https://github.com/ip7z/7zip/releases/tag/26.06) · [Inno Setup 发布](https://github.com/jrsoftware/issrc/releases/tag/is-6_7_4)

## 自动化结果

| 分组 | 结果 |
| --- | --- |
| 依赖锁、Ruff、格式 | 通过。锁包含 35 个包。共核对 74 个 Python 文件。 |
| 默认 pytest | **175 项通过**，61.31 秒。包含 RC.2 既有 152 项、5 项教程与一次性授权回归、18 项归档回归。 |
| 原 25 项更新专项 | **25 项通过**，38.66 秒。切库中断、候选撤回、同版本勘误和限流/取消断言原样运行。 |
| 桌面及教程矩阵 | **39 项通过**。100%、125%、150% 各 13 项，分别 22.06、15.49、13.67 秒。 |
| 处理合成单双行与 CPU OCR | 单行和短尾双行分别正确显示 8/8，截断、误显、闪烁均为 0。首条正确字幕 P50/P95 分别为 205.21/207.06 ms 和 252.63/586.89 ms。短尾双行抛弃过期结果 8 次。默认回归还覆盖姓名替换和预测。 |
| 30 分钟离屏稳定性 | **通过，1,830.05 秒**。61 轮启动、暂停与恢复、停止均完成。366 次合成字幕首次显示正确，误显、意外清屏和运行错误均为 0。 |
| 7z 完整性与冻结自检 | 归档 CRC、335 文件路径/长度/散列、38 个内嵌 SPAS 模块、PE x64 GUI、图标和版本核对通过。由最终 7z 解压至含中文和空格的目录后，六项冻结自检全部通过。 |

合成画面的首条正确字幕从虚拟时间线上完整正文出现计至完成离屏绘制，各布局 8 个片段，覆盖两个宽高比。冷进程首条 CPU OCR 为 821 ms，后续 20 次 P50/P95 为 49/162 ms。另起进程后台预热为 910 ms，首条 316 ms，后续 20 次为 86/159 ms。OCR 计时从进入 `read_region` 到返回。

在 `benchmark_latency` 瞬时换句和逐步出现模拟中，各采集参数和开关组合每场景 100 次，共 1,800 次。预测和临时加密开启时，BitBlt、DXGI、WGC 参数的首显 P50/P95 分别为 162/207、146/191、150/195 ms（瞬时）和 388/432、378/422、388/433 ms（逐步）。这里使用模拟采集调度和 OCR 延迟，实际桌面采集和游戏全屏性能仍待实机验收。

最终归档的 `fresh`、`migrate`、`reopen`、`diagnostics`、`native`、`updates` 渐次通过。前五个模式均运行真实 CPU OCR，合成字幕识别置信度 0.995，WGC、DXGI、BitBlt 模块均能加载，证书集可加载。`diagnostics` 通过 PNG、JPEG、WebP 背景中文路径导入，`native` 验证隐藏窗口图标保持，`updates` 验证中断恢复、回滚、重启后撤回和限流保留候选及状态。自检使用合成或空台词库。

### 离屏长测记录

每轮循环切换页面和主题，使用模拟采集源、真实 CPU OCR、离屏绘制和合成台词库。427 次绘制，模拟采集的 183 次打开均对应关闭。成功切换新台词库 21 次，正确拦截已撤回候选 20 次，回滚并固定上一版 20 次。根据合成画面注入到首次正确离屏绘制的计时，366 样本 P50/P95 为 245.81/305.98 ms。

| 采样阶段 | RSS（MiB） | 进程线程 | Windows 句柄 |
| --- | ---: | ---: | ---: |
| OCR 预热后启动 | 184.59 | 24 | 553 |
| 第一个 30 秒窗口结束 | 193.08 | 33 | 594 |
| 运行中的 29 个约 60 秒采样 | 192.94–194.51 | 22–29 | 564–587 |
| 最后一轮停止后 | 191.54 | 20 | 550 |
| 面板退出后 | 183.88 | 17 | 491 |

后台 OCR 预热为 1.088 秒。29 个约一分钟的窗口中，测试进程的 CPU 用量为单个逻辑核心的 5.51%–8.87%，均值 6.31%。RSS 在运行窗口内变化 1.57 MiB。退出后无新增 Python 线程、子进程或测试进程残留，单实例锁、候选库、切换标记、临时 Wiki 目录和 SQLite 日志均已清理。保留的当前及上一版合成库可移动并移回，读写句柄已释放。

## 实际体积与下载

交付目录为 `dist/v0.2.0-rc.3/`，两件资产的散列独立重算并与 `SHA256SUMS.txt` 一致。

| 文件或项目 | 字节 | MiB |
| --- | ---: | ---: |
| `SPAS-Setup-v0.2.0-rc.3-windows-x64.exe` | 2,430,750 | 2.32 |
| `SPAS-v0.2.0-rc.3-windows-x64.7z` | 99,389,713 | 94.79 |
| 首次在线安装的两件资产合计 | 101,820,463 | 97.10 |
| 解压后的 `SPAS` 文件内容 | 312,661,411 | 298.18 |
| RC.2 原 ZIP | 146,833,729 | 140.03 |

完整程序包比 RC.2 原 ZIP 小 **32.31%**。在线合计为资产净字节数，未计 HTTP/TLS 开销或重试。安装预检为目标卷 363 MiB、临时卷 111 MiB，同卷共 474 MiB。单份解压内容和暂存归档并存约 392.96 MiB，另有安装器、日志、文件系统开销及此前版本。该数值为内容估算，真实临时磁盘峰值、安装耗时和网络字节由来宾测试记录。首次台词同步取决于用户选择的来源，单个台词文件上限 64 MiB，另有版本文件及 GitHub 元数据请求。本次只测模拟同步。

| SHA-256 核对对象 | 散列 |
| --- | --- |
| 安装器 EXE | `ba6829dd2acc65ca0bcafd64bd50d3fe287a1a5fea573d4ef402e5ff201c0d77` |
| 完整 7z | `32a61363ebe17d406e6d5704ad5ca71e178d0bb8c3144013bbd82c610ef64c0a` |
| 内层 `SPAS.exe` | `bd6085a54e8f0ee77db6a66328908779c5aed50540e6f1ecc90361ae64eee145` |
| `build/v0.2.0-rc.3/source-manifest.json`，123 文件 | `1d529acecd896d93f3c974efa05a11c6ffe99f236e3fa7ec44f453a5ebe9e6d2` |
| `build/v0.2.0-rc.3/payload-manifest.json`，335 文件 | `280aabca97ca20a34932beb006064de7d8cbb53f736889bf6a397fc24d7f5bbd` |

RC.2 原交付目录前后各取逐文件 SHA-256 清单。309 个文件的相对路径和散列全部一致。

用户在预览资产公开前遇到了 HTTP 404，匿名请求也确认了该状态。随后单独重编 RC.3 安装器，让安装确认页、下载进度和出错对话框都明确标出 GitHub 来源。404 另外提示检查对应版本的公开 Release 附件。离线识别、程序包字节数和 SHA-256 校验沿用原流程。已静态核对中英文文案和固化下载常量，更新安装器和 `SHA256SUMS.txt`。7z 散列与六项自检所用归档一致。复编的源码快照、编译及检查记录在 `build/v0.2.0-rc.3/installer-copy-update/`，新界面和成功在线安装仍待来宾实测。

## 安装与升级验证范围

在主机上的安全界限为编译、静态核对、源归档清单及真实解压后的冻结自检。Windows Home 主机未发现 Windows Sandbox 或已配置的 Windows 来宾，现有 WSL 为 Ubuntu，不能替代 Windows 安装环境。下面的运行时项目不得以编译通过代替，通过条件和操作见 [Windows 来宾验收清单](windows-installer-qa.md)。

| 项目 | 状态 |
| --- | --- |
| 编译、资产锁定与 EXE 自身检查 | 通过。Inno 6.7.4 成功编译，innounp 2.71.4 检验并静态提取安装器，编译常量可找到固化 URL、归档名、99,389,713 字节、归档和内层 EXE 两个 SHA-256。Inno 引导 PE 为 x86 Windows GUI，安装目标和载荷均为 Windows x64。两个 EXE 均无 Authenticode 签名。 |
| 普通用户在线安装、公开 URL、HTTPS 重定向 | 待 Windows 来宾及公开访问条件。 |
| 同目录离线安装、中文路径实际安装、结束页与静默启动 | 待 Windows 来宾。中文与空格目录的程序自检独立记录。 |
| 错误哈希、下载中断、取消、HTTP 404、临时盘不足 | 截断副本在 7z 列表阶段拒绝，同长度篡改副本在 7z 测试阶段拒绝。两者散列均不符，均未建立目标目录，旧版合成夹具散列一致。安装器对这些错误的界面和恢复待来宾。 |
| 运行时实例拦截、快捷方式、跨目录升级、失败回退 | 应用单实例与台词库恢复的自动化通过。安装器失败后的旧快捷方式、安装记录、版本文件仍可用的行为待来宾。 |
| Windows 卸载保留资料、从实际安装路径跑六项自检 | 待来宾。主机没有执行安装或卸载。 |
| 实机全屏、前台热键、托盘与获准 Wiki | 待用户验收。之前用户确认的实机范围对应 RC.1。 |

## 许可、Git 与隐私

第三方组件及许可原文收入程序包的 `LICENSES` 与 `THIRD-PARTY-NOTICES.md`。自有代码的许可证仍由项目所有者选定。公开前还需核对图标公开使用范围、Qt 对应源码义务、Windows Rust 扩展嵌入依赖声明与 OCR 非模型资源声明。Wiki 的 GPL 说明针对其网站代码，不能据此重新发布游戏内容。程序包未带台词、数据库或真实画面。 [第三方分发说明](../THIRD-PARTY-NOTICES.md)

归档内 `rapidocr_onnxruntime/models` 三个权重的 SHA-256 全部匹配 RapidOCR 上游登记的 Apache-2.0 ONNX 资产。包内保留许可原文和模型版权、转换及来源声明。 [上游模型许可](https://github.com/RapidAI/RapidOCR/blob/7273a2a8f96ec140036b21888f7256e4d035078f/python/MODEL_LICENSES.md) · [对应模型登记](https://github.com/RapidAI/RapidOCR/blob/7273a2a8f96ec140036b21888f7256e4d035078f/python/rapidocr/default_models.yaml)

| 权重文件 | SHA-256 |
| --- | --- |
| `ch_PP-OCRv4_det_infer.onnx` | `d2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9` |
| `ch_PP-OCRv4_rec_infer.onnx` | `48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b` |
| `ch_ppocr_mobile_v2.0_cls_infer.onnx` | `e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c` |

Git 候选清单为 125 件，25 个既有未变、27 个既有修改、73 个新增。全部检查路径和文本凭据特征，公开文档中的个人绝对路径已清理，尤其是 RC.2 报告。六张合成 PNG 无 EXIF 或文本元数据。对本地 Git 历史文件名做了只读核查，未发现已知的私有配置、数据库、密钥或归档路径模式。构建产物、虚拟环境、临时原始素材、用户配置、数据库、诊断和日志均排除。完整程序包使用上述 123 文件的源快照。安装脚本更新后仅单独重编安装器，最新脚本散列记在复编的 `verified.json`。另有本报告和 Git 清单两件构建后文档。未暂存、提交、合并、打标签、推送或发布。 [待纳入文件清单](git-release-files.txt)

## 重现命令

隔离组同 [RC.1 命令与边界](phase-2-rc1-offline-results.md#执行命令与证据)。本轮证据目录为 `%TEMP%\SPAS-RC3-QA-80f2b29438fd4c76ac6f30cae892303b`。构建调用已从上游分发文件解包并校验的工具，用实际本机路径替换 `$sevenZip` 与 `$iscc`。

```powershell
& "$env:USERPROFILE/.local/bin/uv.exe" lock --check --offline
.venv/Scripts/ruff.exe check src tests packaging
.venv/Scripts/ruff.exe format --check src tests packaging
.venv/Scripts/python.exe tests/offline_rc1_runner.py pytest -q
.venv/Scripts/python.exe tests/offline_rc1_runner.py pytest -q tests/offline_rc1_updates.py
.venv/Scripts/python.exe tests/offline_rc1_runner.py pytest -q tests/offline_rc1_desktop.py tests/test_tutorial.py
.venv/Scripts/python.exe tests/offline_rc1_runner.py benchmark_latency --ocr cold
.venv/Scripts/python.exe tests/offline_rc1_runner.py benchmark_latency --ocr prewarm
.venv/Scripts/python.exe tests/offline_rc1_runner.py benchmark_latency
.venv/Scripts/python.exe tests/offline_rc1_runner.py benchmark_latency --visual
.venv/Scripts/python.exe tests/offline_rc1_runner.py benchmark_phase2b --repaired-only
.venv/Scripts/python.exe -X faulthandler tests/offline_rc1_runner.py offline_rc1_soak --seconds 1830 --content-updates
.venv/Scripts/python.exe packaging/release_build.py --sevenzip $sevenZip --iscc $iscc --work build/v0.2.0-rc.3 --output dist/v0.2.0-rc.3 --extracted "$env:SPAS_QA_GROUP\完整 解压 校验"
pwsh -NoProfile -File packaging/self-check.ps1 -Bundle "$env:SPAS_QA_GROUP\完整 解压 校验\SPAS" -IncludeUpdates
```

桌面命令用 `QT_SCALE_FACTOR=1`、`1.25`、`1.5` 在三个独立组执行。正式文件只从干净源快照生成，重建时使用全新的工作和输出目录。展示图片用 `tests/capture_rc3_guide.py` 在隔离目录采集。最终构建和冻结自检日志在 `build-final`，安装器静态审计在 `installer-final-verification`，稳定性逐窗口记录在 `soak`，隐私检查证据在 `privacy`。

## 发布结论

**交付本地候选供用户验收，暂不具备公开发布条件。** 精简包达到体积目标，安装器已编译并固化最终资产的校验信息。公开前需完成 Windows 来宾上的安装、升级失败回退和卸载验收，完成用户的游戏实测和分发许可确认。生产资产取得匿名公开权限后，再用全新匿名环境复核固定 GitHub 下载。 [Windows 来宾验收清单](windows-installer-qa.md) · [第三方分发说明](../THIRD-PARTY-NOTICES.md)
