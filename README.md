# 深圳大学校园网保活

支持宿舍区和教学区登录，断线后自动重试。提供 Windows、macOS 和 Linux 版本。Linux 教学区使用学校官方 [portal](https://www1.szu.edu.cn/nc/view.asp?id=639)。

## 下载和启动

选一个适合自己的版本即可，每个包只包含对应系统的文件。

| 版本 | 下载页面 | 解压后怎么启动 |
| --- | --- | --- |
| 版本1 Windows | [下载 Windows 包](https://github.com/xisusu-mutu/szu-campus-keepalive/releases/tag/version1-windows) | 双击第一层的 `校园网保活-版本1.exe` |
| 版本2 Windows | [下载 Windows 包](https://github.com/xisusu-mutu/szu-campus-keepalive/releases/tag/version2-windows) | 双击第一层的 `校园网保活-版本2.exe` |
| 版本1 macOS | [下载 macOS 包](https://github.com/xisusu-mutu/szu-campus-keepalive/releases/tag/version1-macos) | 把 `SZU 校园网保活.app` 拖进“应用程序”后打开 |
| 版本1 Linux | [下载 Linux 包](https://github.com/xisusu-mutu/szu-campus-keepalive/releases/tag/version1-linux) | 在解压目录运行 `sh start.sh` |

版本1使用浅色界面。版本2在相同保活功能上加入图片轮换，默认每15秒换一张，切换时渐隐渐明，也可以暂停或手动换图。

| 系统 | 要求 |
| --- | --- |
| Windows | 自带运行环境，无需安装 Python、Anaconda 或浏览器驱动。完整解压，保留 EXE 旁的 `_internal` 文件夹 |
| macOS | macOS 13 或更新版本，Apple 芯片和 Intel 均可；需要 Python 3.10+ |
| Linux | Python 3.10+、systemd 用户服务，依赖见 [Linux 使用说明](linux/README.md) |

下载页面中的 `Source code` 是源码，日常使用选择上表对应的压缩包即可。

## 第一次使用

打开“账号与设置”，填写账号、密码、认证区域和保活间隔，保存后到“概览”点击“开始保活”。默认每15分钟检查一次，可设置为0.5～1440分钟。

“概览”分别显示校园网认证、外网连接、最近检查和下次检查时间。“日志”记录每轮检查结果。网络地址变化或电脑从休眠恢复后，程序会提前检查。

自动模式兼容宿舍区和教学区，也可以手动选择。检测到其他账号在线时，程序会继续定时等待，等对方离线后再登录自己的账号。

## Windows 后台运行和开机启动

- 点右上角 ×，窗口会收进右下角托盘，保活继续运行。
- 点击托盘中的蓝色 N 图标，或再次双击 EXE，可以重新打开窗口。
- 勾选“开机自动保活”，会保存设置、开始保活，并在以后登录 Windows 时启动程序。
- 点击“停止保活”，会停止检查并记住关闭状态。
- 在“程序”菜单或托盘菜单里选择“退出程序”，会结束进程，保留原来的保活开关。下次启动按上次状态恢复。

缺少账号或密码时，程序会在日志里提示；填写后点击“开始保活”。更多操作见 [Windows 使用说明](outputs/使用说明.md)。

## macOS 后台运行和开机启动

- 软件没有 Apple 开发者签名，第一次打开时在“应用程序”里右键点软件，选“打开”。
- 关闭窗口后软件留在顶部菜单栏，保活继续运行。点菜单栏的 Wi-Fi 图标可以打开主窗口、开始、停止或立即检查。
- 打开“登录时自动保活”，会按已保存的账号开始保活，以后登录 macOS 也会自动运行。缺少账号或密码时，日志会提示先填写。
- “退出界面”只关闭软件，保活继续；“停止后台并退出”会结束保活进程，下次打开软件时按上次状态恢复。
- 密码保存在系统钥匙串。

保活由系统的 launchd 后台服务运行，不依赖软件窗口。命令行用法、数据位置和卸载方法见 [macOS 使用说明](macos/README.md)。

## Linux 启动

桌面用户在解压后的文件夹中运行：

```bash
sh start.sh
```

程序会安装当前用户的后台服务和桌面入口，打开管理面板。以后从应用菜单里的“SZU 校园网保活”打开即可。关闭网页不会停止后台，停止保活和退出后台的按钮都在面板内。

没有桌面的主机可以运行：

```bash
sh start.sh configure
sh start.sh install --enable --start
```

学校官方说明：**[教学办公区Linux用户脚本认证指南](https://www1.szu.edu.cn/nc/view.asp?id=639)**。安装依赖、自启和远程打开面板的方法见 [Linux 使用说明](linux/README.md)。

## 更新和配置

Windows：先从菜单退出程序，解压新包，保留原来的 `data` 文件夹。换了目录或从旧脚本升级时，在新程序里重新勾选开机启动。版本1和版本2放在不同文件夹，各自使用自己的配置。

macOS：从菜单栏选“停止后台并退出”，用新版 `SZU 校园网保活.app` 替换旧的，再打开即可。账号保存在 `~/Library/Application Support/szu-campus-keepalive/`，密码在钥匙串，日志在 `~/Library/Logs/szu-campus-keepalive/`。

Linux：运行 `sh start.sh quit`，用新版文件替换程序，再运行 `sh start.sh`。账号保存在 `~/.config/szu-campus-keepalive/`，日志保存在 `~/.local/state/szu-campus-keepalive/`。

## 从源码运行

Windows 需要 Python 3.10+ 和 Tkinter，在项目第一层运行 `python start.pyw`。版本2还需 `python -m pip install -r requirements.txt`。源码中的 Windows 配置保存在 `outputs/data/`。

macOS 需要 Python 3.10+ 和 Command Line Tools（`xcode-select --install`），在项目第一层运行 `sh start.sh`，会构建并打开 `dist/SZU 校园网保活.app`。

Linux 在项目第一层运行 `sh start.sh`。

版本1源码在 `main`，版本2源码在 `sub`。
