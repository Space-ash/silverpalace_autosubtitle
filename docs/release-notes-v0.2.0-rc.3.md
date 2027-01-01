# SPAS v0.2.0-rc.3 · 首个公开预览草稿

**本页是发行说明草稿。** 面向 Windows 11 与 Windows 10 22H2 的 x64 机器。SPAS 从画面识别简体中文字幕，在本机台词库匹配英文。英文可能与配音措辞不同。预览请优先使用窗口或无边框模式，独占全屏和更多 Windows 组合仍需实机验证。

## 下载与安装

以下是发布后的固定地址，候选阶段从本地交付目录取文件。

| 资产 | 用法 |
| --- | --- |
| [SPAS-Setup-v0.2.0-rc.3-windows-x64.exe](https://github.com/Space-ash/silverpalace_autosubtitle/releases/download/v0.2.0-rc.3/SPAS-Setup-v0.2.0-rc.3-windows-x64.exe) | 2.32 MiB 安装器。在线时取得同版完整程序包，校验后安装至当前用户目录。 |
| [SPAS-v0.2.0-rc.3-windows-x64.7z](https://github.com/Space-ash/silverpalace_autosubtitle/releases/download/v0.2.0-rc.3/SPAS-v0.2.0-rc.3-windows-x64.7z) | 94.79 MiB 完整 Windows 程序包。放在安装器旁可离线安装，也可自行解压并打开 `SPAS.exe`。 |
| [SHA256SUMS.txt](https://github.com/Space-ash/silverpalace_autosubtitle/releases/download/v0.2.0-rc.3/SHA256SUMS.txt) | 验证上面两件资产。预览候选未加 Authenticode 签名。 |

台词库由用户在 SPAS 中单独导入或获取，未包含在程序包里。自动同步默认关闭。已有可用台词库继续复用。首次教程介绍游戏语言、获取或导入台词、选择窗口并开启字幕，可跳过或从侧栏重看。

## 此版变化

- 压缩完整程序包并加入小型安装器。在线和离线安装使用相同的 7z。
- 首次三步教程支持一次性获取台词、本地生成剧情图、离线导入和稍后设置。
- 台词库继续使用 RC.2 的原子切换、上一版保护、撤回校验、回滚及分离状态提示。
- OCR、剧情预测、字幕绘制和已有用户偏好继续使用当前实现。

## 升级、回退和隐私

先完全退出 SPAS（含托盘），备份 `%LOCALAPPDATA%\SilverPalaceAutoSubtitle\`，再运行安装器或将新版解压到新位置。Windows 设置的卸载项保留本地配置和台词。回退客户端时优先使用升级前的数据副本。台词库更新独立进行，可在程序内回滚并固定已恢复的库。

需要报告问题时，写明版本、Windows 版本、窗口模式、可复现步骤和提示。诊断模式可导出脱敏报告，分享前请检查。请勿附原始台词库、玩家配置、录屏或详细追踪日志。 [反馈渠道](https://github.com/Space-ash/silverpalace_autosubtitle/issues) · [中文图文教程](../README.md)

发布操作预案为 GitHub **Pre-release**，标签与三件资产保持同一版。需先完成 Windows 实机安装/升级/卸载、真实游戏体验、许可确认，并在发布获批后用匿名环境复验安装器下载。 [GitHub 发行流程](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)
