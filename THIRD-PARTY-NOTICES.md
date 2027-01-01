# 第三方组件与分发核对

SPAS 自有代码的许可证由项目所有者决定。项目尚未添加根目录 `LICENSE`。下列随包组件各自适用其声明和许可正文。

## Windows 程序包

随 7z 解压的 `SPAS/LICENSES/` 收录 Python、构建工具及运行依赖的适用声明。`wheel-*` 来自构建环境所锁定的 wheel，保留其许可和附带声明。`NumPy` 自带的 notices 也保留在运行目录。精确依赖版本见 `uv.lock`。

| 组件 | 当前所用副本和许可 |
| --- | --- |
| CPython 3.12 | 使用可再分发的 Windows 运行时。完整 CPython `LICENSE.txt` 随包提供，包含 Python 标准库所用的其他声明。 [Python 3.12 许可](https://docs.python.org/3.12/license.html) |
| Qt 6.12.1、PySide6 Essentials、Shiboken6 | 使用锁定的未修改 Windows wheel 下的独立 DLL、插件和 Python 绑定。采用 LGPL-3.0，GPL 与 LGPL 原文随包，版本匹配的官方源码和替换方式见下文。 [Qt 开源分发要求](https://www.qt.io/development/open-source-lgpl-obligations) · [Qt for Python 许可](https://doc.qt.io/qtforpython-6/licenses.html) · [PySide6 Essentials 6.12.1](https://pypi.org/project/PySide6-Essentials/6.12.1/) |
| Lato、Atkinson Hyperlegible、Poppins、Crimson Text、Cousine | 采用 SIL Open Font License 1.1，各选一个未修改的直立字重。原版权和 OFL 随每个字体保存在 `SPAS/_internal/spas/resources/fonts/`，同目录 `catalog.json` 收录提交、字体和许可散列。 [Google Fonts 固定源版本](https://github.com/google/fonts/tree/d50d12f162efc7bde4ce60f64b03949c56c9f317/ofl) |
| OpenCV / opencv-python、Pillow | 保留 OpenCV Apache-2.0 与 wheel 第三方声明，以及 Pillow 的 MIT-CMU 文本。精简包省略 OpenCV 的 FFmpeg 视频解码扩展和 Pillow 的 AVIF 插件。 [opencv-python](https://github.com/opencv/opencv-python) · [Pillow](https://github.com/python-pillow/Pillow) |
| ONNX Runtime、RapidOCR | ONNX Runtime MIT，并保留其 ThirdPartyNotices。RapidOCR 运行库的 Apache-2.0 原文随包。三个模型来自未修改的 rapidocr-onnxruntime 1.4.4 wheel，分别用于 PP-OCRv4 检测、识别和 PP-OCRv2 方向分类。三件 ONNX 均按 SHA-256 匹配 RapidOCR 上游登记，模型同为 Apache-2.0，权重版权归 Baidu 或适用的 PaddleOCR 权利人。模型署名及转换信息在 `LICENSES/RapidOCR-models-NOTICE.txt`。 [ONNX Runtime](https://github.com/microsoft/onnxruntime) · [RapidOCR 1.4.4](https://pypi.org/project/rapidocr-onnxruntime/1.4.4/) · [RapidOCR 模型许可](https://github.com/RapidAI/RapidOCR/blob/7273a2a8f96ec140036b21888f7256e4d035078f/python/MODEL_LICENSES.md) |
| windows-capture、DXcam、MSS、pywin32、comtypes | 采集和 Windows 绑定的声明随包。MIT 项目及 pywin32 的 PSF 类许可按各自正文适用。`LICENSES/windows-capture-rust-NOTICES.txt` 提供发布源包 Cargo.lock 所列 registry 依赖的版本和许可，含构建与其他平台依赖。 [windows-capture 2.0.1](https://pypi.org/project/windows-capture/2.0.1/) · [DXcam](https://github.com/ra1nty/DXcam) · [MSS](https://github.com/BoboTiG/python-mss) · [pywin32](https://github.com/mhammond/pywin32) · [comtypes](https://github.com/enthought/comtypes) |
| NumPy、RapidFuzz、psutil、Shapely、GEOS、Pyclipper、其他运行依赖 | 以包内对应文件为准，含 NumPy 第三方声明、RapidFuzz MIT、psutil BSD-3-Clause、Shapely / GEOS 与 Windows 构建声明。轻量 Python 依赖的 wheel 或上游声明也在 `LICENSES`。 |
| PyInstaller 6.22.3 | 采用其带例外条款的引导程序和运行钩子。原始 `COPYING` 和例外随包。 [PyInstaller 许可](https://pyinstaller.org/en/stable/license.html) |
| Inno Setup 6.7.4、7-Zip 26.06 | 安装器用官方 Inno Setup 编译，支持离线提取 7z。程序包使用 7-Zip Extra 压缩。两份许可原文随包，简体中文安装消息保留同版本社区翻译署名。此轮为免费预览，编译器的非商业使用授权用于本次构建。 [Inno Setup 6.7.4](https://github.com/jrsoftware/issrc/releases/tag/is-6_7_4) · [7-Zip 许可](https://www.7-zip.org/license.txt) |

`LICENSES` 也保留 PyInstaller、安装器和解压组件的工具链许可文本。随包未附另一个 7-Zip 程序或开发工具。需要替换 Qt 动态库时，保留原 `SPAS` 目录，使用同架构和相容接口的自建副本，在独立目录核验。

### Qt 对应源码及替换

此版同时提供出货组件的官方源码获取入口，涵盖 Qt Core、Gui、Network、Widgets、Windows 平台插件、Qt Svg 及 PySide6/Shiboken 的绑定和构建输入。 [QtBase 6.12.1](https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/qtbase-everywhere-src-6.12.1.tar.xz) · [QtSvg 6.12.1](https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/qtsvg-everywhere-src-6.12.1.tar.xz) · [PySide6/Shiboken 6.12.1](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/pyside-setup-everywhere-src-6.12.1.tar.xz)

可按上游构建指引生成兼容的 Windows x64 库。将 7z 完整解压到独立位置，备份 `_internal/PySide6` 与 `_internal/shiboken6`，替换其中相应的 DLL、绑定和插件，保持相对目录结构，再运行 `SPAS.exe`。应用允许 LGPL 所要求的库修改、替换及为调试这些修改而进行的逆向工程。 [Qt 源码构建说明](https://doc.qt.io/qt-6/build-sources.html) · [Qt for Python 构建说明](https://doc.qt.io/qtforpython-6/building_from_source/index.html)

## 游戏资料与图标

- 预览包不含真实游戏图、游戏对白 JSON、衍生台词数据库、玩家配置和录屏。文档插图用离屏面板和自制对白。
- Wiki 对自身网站代码的 GPL 说明不能用于授权游戏文本与衍生数据。台词库默认离线，用户可选择获准来源获取或同步，也可导入已有本地 JSON。应用版本检查使用独立设置，只查询本项目的公开 GitHub Release 元数据。 [上游 Wiki 说明](https://github.com/mc-ctrl/SilverPalaceWiki#readme)
- 应用图标来自项目既有的用户提供素材，用于 SPAS 程序、安装器和文档预览。文档正文与插图使用合成示例。

## 项目与素材声明

1. 为自有代码选定许可并添加根目录 `LICENSE`，确认图标和应用命名可对外使用。
2. 使用 Wiki 数据时请遵守来源的授权。公开包不随附游戏对白及衍生库。
3. 本轮为公开预览分发，安装器和程序未加 Authenticode 数字签名。
