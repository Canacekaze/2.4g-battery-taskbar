# 2.4G 外设电量托盘

在 Windows 任务栏通知区域**自动发现 2.4G 无线外设并实时显示电量**的小工具。
零第三方依赖（只用 Python 标准库 + `ctypes`），不联网、不写日志。

> 本项目基于 B站 UP 主 **硅基SZ酱** 的开源项目
> [2.4G-battery-viewer](https://github.com/yszyszysz233/2.4G-battery-viewer)
> 的思路与底层实现，在其基础上增加了**自动发现设备**、**YJX / EWEADN 协议**和**动态托盘图标**。

## 功能

- **自动适配**：不写死设备清单。启动和定时刷新时枚举本机所有 HID 接口，按物理设备分组，
  依次尝试内置协议库、罗技 HID++、标准 HID 电量字段和 Input Report 监听。
- **任务栏实时电量**：每个可读设备一个数字图标（绿 ≥60 / 黄 30–59 / 红 <30），
  悬停显示设备名、电量、充电状态和更新时间。
- **热插拔感知**：插入/拔出接收器时自动重新扫描（`WM_DEVICECHANGE`）。
- **低占用**：默认每 30 秒刷新一次（`--interval` 可调），计时器驱动，空闲不轮询。
- **开机自启**：启动文件夹快捷方式，任务管理器 →「启动」标签可见。
- 左键图标立即刷新；右键菜单可刷新或退出；单实例运行。

## 已验证设备

| 设备 | VID:PID | 协议 / 接口 |
|---|---|---|
| EWEADN X23SE（本机实测） | `A8A5:2255` | YJX 私有协议，`FF01:0010`，65 字节报文，命令 `0x30` |
| ATK / VXE 无线鼠标 | `373B:1216` | 原项目协议，`FF05`，Report ID `0x08` |
| DARKRIM SHADOW 耳机 | `3654:6901` | 原项目杰理 TLV 协议 |
| Endgame / VAXEE / Nordic 等 | 见 `battery.py` | 原项目内置协议表 |
| 罗技 HID++ 2.0 设备 | `046D:*` | 电池状态 / 统一电池 / 电池电压特性 |
| 带标准 HID 电量字段的设备 | 任意 | `0x0006/0x0020` 等标准 Usage |

EWEADN 的 YJX 协议同时兼容同接收器方案（`A8A5:2255` / 有线 `A8A4:2255`）的鼠标
（AJAZZ AJ139 V2 MC、K-Snake X11、Noir M2-NEX、MCHOSE G7 Pro 等）。

> 注意：2.4G 接收器没有统一的电量协议。不在协议库里的设备读不到电量（不会显示），
> 需要按「新增协议」补一条。纯有线设备（例如 MCHOSE Ace 60 Pro 有线键盘）没有电池，不会显示。

## 使用方法

环境要求：Windows 10 / 11，Python 3.10+（官方安装包自带 `tkinter` 不是必须，本工具只用 `ctypes`）。

```bash
# 命令行读一次，确认能识别到设备
python tray_app.py --once

# 前台运行并打印调试信息（排查用）
python tray_app.py --debug

# 静默常驻（推荐；双击 start_tray.bat 或桌面快捷方式也可以）
pythonw tray_app.py

# 其他命令
python tray_app.py --install-shortcut # 在桌面创建启动快捷方式（不弹黑窗）
python tray_app.py --interval 15      # 每 15 秒刷新（默认 30 秒）
python tray_app.py --quit             # 让正在运行的托盘退出
python tray_app.py --autostart on     # 开机自启（启动文件夹快捷方式）
python tray_app.py --autostart off
python tray_app.py --autostart status
```

**退出后怎么重新打开**：双击桌面快捷方式「2.4G电量托盘」，或双击项目目录里的
`start_tray.bat`，或在项目目录运行 `pythonw tray_app.py`。已经开着时重复启动不会有副作用。

**Windows 11 提示**：新出现的托盘图标默认收在右下角「隐藏的图标（^）」里。
把图标从溢出区拖到任务栏上，或在「设置 → 个性化 → 任务栏 → 其他系统托盘图标」里打开即可常显。

## 新增设备协议

1. 参考 `protocol_yjx.py` 写一个读取函数：输入该物理设备的 HID 接口列表，返回电量/充电状态；
2. 在 `devices.py` 的 `_PROTOCOL_READERS` 里加一项，并写好匹配条件（VID/PID/Usage Page）；
3. 用 `python tray_app.py --once --debug` 验证，然后提 PR。

调试时可以用 `python tray_app.py --once --debug` 查看每个设备匹配了哪个读取器、
哪些设备未命中任何协议。

## 项目结构

| 文件 | 说明 |
|---|---|
| `tray_app.py` | 托盘主程序：动态图标、定时刷新、热插拔、右键菜单、开机自启 |
| `devices.py` | 自动发现设备 + 协议调度，返回设备电量读数 |
| `protocol_yjx.py` | YJX（A8A5:2255）2.4G 接收器电量协议 |
| `battery.py` | 多策略电量读取、厂商协议表、罗技 HID++、标准 HID 电量字段 |
| `darkrim_proto.py` | DARKRIM 杰理 TLV 私有协议 |
| `hid_win.py` | 纯 ctypes 的 Windows HID 访问层 |
| `win_icon.py` | 点阵数字 → ICO → HICON（托盘图标就是电量数字） |
| `win_shell.py` | 已知文件夹路径 + 纯 ctypes 创建 `.lnk` 快捷方式 |
| `start_tray.bat` | 双击静默启动托盘 |

## 致谢与许可

- 基于 B站 UP 主 **硅基SZ酱** 的项目
  [yszyszysz233/2.4G-battery-viewer](https://github.com/yszyszysz233/2.4G-battery-viewer)
  （`hid_win.py`、`battery.py`、`darkrim_proto.py`、`win_icon.py`、`win_shell.py` 来自该项目）。
- YJX / AJAZZ 电量协议参考了开源的
  [yjx-sdk-mouse](https://www.npmjs.com/package/yjx-sdk-mouse) 与
  [BatteryTray](https://github.com/qu1ncky/BatteryTray)（MIT）。
- 本项目采用 MIT 许可证，见 [LICENSE](LICENSE)。

## 隐私

- 不联网：没有任何 http / socket / urllib 调用。
- 不写日志文件：只有加 `--debug` 时向控制台输出。
- 不落盘设备信息。
