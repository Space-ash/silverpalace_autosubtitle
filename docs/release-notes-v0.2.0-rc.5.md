# SPAS v0.2.0-rc.5 · Windows x64 公开预览

SPAS 从游戏画面识别简体中文字幕，再用本地台词库显示英文。预览支持 Windows 11 和 Windows 10 22H2 x64，建议先用窗口或无边框模式体验。英文来自台词库，可能与配音措辞不同。

## 下载

- [在线安装器 EXE](https://github.com/Space-ash/silverpalace_autosubtitle/releases/download/v0.2.0-rc.5/SPAS-Setup-v0.2.0-rc.5-windows-x64.exe)。直接运行会下载并校验同版完整包。
- [完整 7z](https://github.com/Space-ash/silverpalace_autosubtitle/releases/download/v0.2.0-rc.5/SPAS-v0.2.0-rc.5-windows-x64.7z)。放在同版安装器旁可离线安装，也可完整解压后打开 `SPAS.exe`。
- [SHA256SUMS.txt](https://github.com/Space-ash/silverpalace_autosubtitle/releases/download/v0.2.0-rc.5/SHA256SUMS.txt)。安装器和程序未加 Authenticode 签名，可用此清单核对下载。

## 此版变化

- 内置 Lato、Atkinson Hyperlegible、Poppins、Crimson Text 和 Cousine。保留本地 TTF / OTF 导入和管理。新安装默认 Lato，原有字体偏好在升级时保留。
- 字幕样式支持随窗口调整的布局，预览、文字和位置设置分区。修正字色和描边色块，滚轮或触控板只滚动页面。
- 继续提供应用内使用教程、更新公告和独立的台词库更新。升级前请退出旧版 SPAS，并备份 `%LOCALAPPDATA%\SilverPalaceAutoSubtitle`。

真实安装、全屏显示、托盘和游戏前台热键等待预览反馈。报告时请附 Windows 版本、SPAS 版本、窗口模式和复现步骤，避免上传个人配置、台词库或含隐私的截图。 [图文教程](https://github.com/Space-ash/silverpalace_autosubtitle/blob/v0.2.0-rc.5/README.md) · [反馈问题](https://github.com/Space-ash/silverpalace_autosubtitle/issues)
