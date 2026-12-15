# -*- coding: utf-8 -*-
"""tray_app.py —— 2.4G 外设电量托盘（纯 ctypes，零第三方依赖）

自动扫描本机 2.4G 无线外设（鼠标 / 键盘 / 耳机接收器等），
在 Windows 任务栏通知区域用数字图标实时显示电量，颜色随电量变化：
绿 ≥60 / 黄 30-59 / 红 <30。

交互：
  左键图标 → 立即刷新一次
  右键图标 → 菜单（立即刷新 / 退出）
  悬停     → 设备名、电量、是否充电、更新时间
  插拔接收器 → 自动重新扫描（WM_DEVICECHANGE）

用法：
  pythonw tray_app.py               静默常驻
  python  tray_app.py --debug       前台运行并打印过程
  python  tray_app.py --once        命令行读一次就退出
  python  tray_app.py --quit        让正在运行的托盘退出
  python  tray_app.py --autostart on|off|status
"""

from __future__ import annotations

import argparse
import ctypes
import os
import sys
import threading
import time
import traceback
from ctypes import wintypes
from typing import Optional

import hid_win as hw
import win_icon
import win_shell
import devices

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
APP_NAME = "2.4G 电量托盘"
WND_CLASS = "BatteryTaskbarTrayWnd"
MSG_QUIT_NAME = "BatteryTaskbarTray_Quit"
LNK_NAME = "2.4G电量托盘.lnk"
DEFAULT_INTERVAL = 30          # 秒

USER32 = ctypes.WinDLL("user32", use_last_error=True)
KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
SHELL32 = ctypes.WinDLL("shell32", use_last_error=True)

WM_DESTROY = 0x0002
WM_TIMER = 0x0113
WM_NULL = 0x0000
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_DEVICECHANGE = 0x0219
WM_APP = 0x8000
MSG_TRAY_CALLBACK = WM_APP + 1
MSG_REFRESH_DONE = WM_APP + 2

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x01, 0x02, 0x04
MF_STRING, MF_SEPARATOR = 0x0000, 0x0800
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x0002, 0x0100, 0x0080

PLACEHOLDER_KEY = "__none__"

# --------------------------------------------------------------------------
# Win32 结构体与原型
# --------------------------------------------------------------------------
WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint,
                             ctypes.c_size_t, ctypes.c_ssize_t)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", ctypes.c_void_p),
        ("hIcon", ctypes.c_void_p),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", ctypes.c_void_p),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", ctypes.c_void_p),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", ctypes.c_void_p),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", ctypes.c_wchar * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", hw.GUID),
        ("hBalloonIcon", ctypes.c_void_p),
    ]


class MSG(ctypes.Structure):
    _fields_ = [("hWnd", ctypes.c_void_p), ("message", wintypes.UINT),
                ("wParam", ctypes.c_size_t), ("lParam", ctypes.c_ssize_t),
                ("time", wintypes.DWORD), ("pt_x", wintypes.LONG),
                ("pt_y", wintypes.LONG)]


USER32.RegisterClassExW.restype = wintypes.WORD
USER32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
USER32.CreateWindowExW.restype = ctypes.c_void_p
USER32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
USER32.DefWindowProcW.restype = ctypes.c_ssize_t
USER32.DefWindowProcW.argtypes = [ctypes.c_void_p, wintypes.UINT,
                                  ctypes.c_size_t, ctypes.c_ssize_t]
USER32.DestroyWindow.restype = wintypes.BOOL
USER32.DestroyWindow.argtypes = [ctypes.c_void_p]
USER32.SetTimer.restype = ctypes.c_size_t
USER32.SetTimer.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.UINT,
                            ctypes.c_void_p]
USER32.KillTimer.restype = wintypes.BOOL
USER32.KillTimer.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
USER32.GetMessageW.restype = ctypes.c_int
USER32.GetMessageW.argtypes = [ctypes.POINTER(MSG), ctypes.c_void_p,
                               wintypes.UINT, wintypes.UINT]
USER32.PostQuitMessage.restype = None
USER32.PostQuitMessage.argtypes = [ctypes.c_int]
USER32.TranslateMessage.restype = wintypes.BOOL
USER32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
USER32.DispatchMessageW.restype = ctypes.c_ssize_t
USER32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
USER32.RegisterWindowMessageW.restype = wintypes.UINT
USER32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
USER32.FindWindowW.restype = ctypes.c_void_p
USER32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
USER32.PostMessageW.restype = wintypes.BOOL
USER32.PostMessageW.argtypes = [ctypes.c_void_p, wintypes.UINT,
                                ctypes.c_size_t, ctypes.c_ssize_t]
USER32.CreatePopupMenu.restype = ctypes.c_void_p
USER32.CreatePopupMenu.argtypes = []
USER32.AppendMenuW.restype = wintypes.BOOL
USER32.AppendMenuW.argtypes = [ctypes.c_void_p, wintypes.UINT,
                               ctypes.c_size_t, wintypes.LPCWSTR]
USER32.TrackPopupMenu.restype = ctypes.c_int
USER32.TrackPopupMenu.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_void_p,
                                  ctypes.c_void_p]
USER32.DestroyMenu.restype = wintypes.BOOL
USER32.DestroyMenu.argtypes = [ctypes.c_void_p]
USER32.GetCursorPos.restype = wintypes.BOOL
USER32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
USER32.SetForegroundWindow.restype = wintypes.BOOL
USER32.SetForegroundWindow.argtypes = [ctypes.c_void_p]

SHELL32.Shell_NotifyIconW.restype = wintypes.BOOL
SHELL32.Shell_NotifyIconW.argtypes = [wintypes.DWORD,
                                      ctypes.POINTER(NOTIFYICONDATAW)]

KERNEL32.GetModuleHandleW.restype = ctypes.c_void_p
KERNEL32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]


# --------------------------------------------------------------------------
# 开机自启（启动文件夹快捷方式，任务管理器可见）
# --------------------------------------------------------------------------
def pythonw_path() -> str:
    exe = sys.executable or ""
    cand = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return cand if os.path.exists(cand) else exe


def startup_lnk() -> str:
    return os.path.join(win_shell.startup_dir(), LNK_NAME)


def set_autostart(enabled: bool) -> bool:
    lnk = startup_lnk()
    if enabled:
        return win_shell.create_shortcut(
            lnk, pythonw_path(),
            arguments=f'"{os.path.join(BASE_DIR, "tray_app.py")}"',
            workdir=BASE_DIR,
            description="2.4G 外设电量托盘：在任务栏实时显示电量")
    win_shell.remove_shortcut(lnk)
    return not win_shell.shortcut_exists(lnk)


def desktop_lnk() -> str:
    return os.path.join(win_shell.desktop_dir(), LNK_NAME)


def install_desktop_shortcut() -> bool:
    """在桌面创建启动快捷方式（目标是 pythonw，不弹黑窗）。"""
    return win_shell.create_shortcut(
        desktop_lnk(), pythonw_path(),
        arguments=f'"{os.path.join(BASE_DIR, "tray_app.py")}"',
        workdir=BASE_DIR,
        description="2.4G 外设电量托盘：在任务栏实时显示电量")


# --------------------------------------------------------------------------
# 托盘程序
# --------------------------------------------------------------------------
class TrayApp:
    def __init__(self, debug: bool = False, interval: int = DEFAULT_INTERVAL):
        self.debug = debug
        self.interval_ms = max(5, int(interval)) * 1000
        self.hwnd: Optional[int] = None
        self.wndproc_ref = None
        self.busy = False
        self.pending: list[devices.DeviceReading] = []
        self.slots: dict[str, int] = {}         # key -> 图标 uID
        self.sigs: dict[str, tuple] = {}        # key -> 上次渲染签名
        self.next_uid = 1
        self.msg_quit = USER32.RegisterWindowMessageW(MSG_QUIT_NAME)
        self.taskbar_created_msg = USER32.RegisterWindowMessageW("TaskbarCreated")

    def log(self, msg: str) -> None:
        if self.debug:
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)

    # ---- 图标 ----------------------------------------------------------
    @staticmethod
    def _color(level: Optional[int]) -> tuple[int, int, int]:
        if level is None:
            return (150, 155, 160)
        if level >= 60:
            return (93, 220, 138)
        if level >= 30:
            return (245, 196, 81)
        return (255, 107, 107)

    def _nid(self, uID: int) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = uID
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = MSG_TRAY_CALLBACK
        return nid

    def _apply(self, action: int, uID: int, text: str, color, plate: bool,
               tip: str) -> bool:
        nid = self._nid(uID)
        nid.hIcon = win_icon.make_hicon(text, color, plate)
        nid.szTip = tip[:127]
        return bool(SHELL32.Shell_NotifyIconW(action, ctypes.byref(nid)))

    def _display_list(self) -> list[devices.DeviceReading]:
        if self.pending:
            return list(self.pending)
        return [devices.DeviceReading(
            key=PLACEHOLDER_KEY, title="2.4G 电量", level=None,
            detail="未发现可读取电量的 2.4G 设备（插上接收器后会自动出现）")]

    def sync_icons(self) -> None:
        if not self.hwnd:
            return
        items = self._display_list()
        wanted = {r.key for r in items}

        # 消失的设备：删掉图标（NIM_MODIFY 改不回来，新设备必须重新 NIM_ADD）
        for key in list(self.slots):
            if key not in wanted:
                nid = self._nid(self.slots.pop(key))
                nid.uFlags = 0
                SHELL32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                self.sigs.pop(key, None)

        now = time.strftime("%H:%M:%S")
        for idx, r in enumerate(items):
            plate = idx > 0
            if r.online:
                text = str(r.level)
                extra = "充电中" if r.charging else ""
                typ = f"（{r.kind}）" if r.kind and r.kind != "设备" else ""
                tip = f"{r.title}{typ}：{r.level}%{' ' + extra if extra else ''}（{now} 更新）"
            else:
                text = "--"
                tip = f"{r.title}：{r.detail or '未读到电量'}"
            color = self._color(r.level if r.online else None)
            sig = (text, color, plate, tip)
            uID = self.slots.get(r.key)
            if uID is None:
                uID = self.next_uid
                self.next_uid += 1
                self.slots[r.key] = uID
                ok = self._apply(NIM_ADD, uID, text, color, plate, tip)
                self.sigs[r.key] = sig
                self.log(f"NIM_ADD {r.key} {text} -> {'ok' if ok else '失败'}")
            elif self.sigs.get(r.key) != sig:
                self._apply(NIM_MODIFY, uID, text, color, plate, tip)
                self.sigs[r.key] = sig
                self.log(f"NIM_MODIFY {r.key} {text}")

    def readd_all(self) -> None:
        """任务栏重建后重新添加已有图标。"""
        for key, uID in self.slots.items():
            sig = self.sigs.get(key)
            if not sig:
                continue
            text, color, plate, tip = sig
            self._apply(NIM_ADD, uID, text, color, plate, tip)

    def remove_icons(self) -> None:
        for uID in self.slots.values():
            nid = self._nid(uID)
            nid.uFlags = 0
            SHELL32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        self.slots.clear()
        self.sigs.clear()

    # ---- 刷新 ----------------------------------------------------------
    def refresh_now(self) -> None:
        if self.busy or not self.hwnd:
            return
        self.busy = True
        threading.Thread(target=self._worker, args=(self.hwnd,),
                         daemon=True).start()

    def _worker(self, hwnd: int) -> None:
        try:
            self.pending = devices.discover(debug=self.debug)
        except Exception:
            self.log("读取异常:\n" + traceback.format_exc())
            self.pending = []
        USER32.PostMessageW(hwnd, MSG_REFRESH_DONE, 0, 0)

    def on_refresh_done(self) -> None:
        self.busy = False
        summary = ", ".join(
            f"{r.title}={r.level}" if r.online else f"{r.title}=--"
            for r in self.pending) or "无设备"
        self.log(f"刷新完成：{summary}")
        self.sync_icons()

    # ---- 菜单 / 退出 ----------------------------------------------------
    def show_menu(self) -> None:
        hmenu = USER32.CreatePopupMenu()
        if not hmenu:
            return
        USER32.AppendMenuW(hmenu, MF_STRING, 1, "立即刷新")
        USER32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
        USER32.AppendMenuW(hmenu, MF_STRING, 2, "退出")
        pt = wintypes.POINT()
        USER32.GetCursorPos(ctypes.byref(pt))
        USER32.SetForegroundWindow(self.hwnd)
        cmd = USER32.TrackPopupMenu(
            hmenu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
            pt.x, pt.y, 0, self.hwnd, None)
        USER32.DestroyMenu(hmenu)
        USER32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        if cmd == 1:
            self.refresh_now()
        elif cmd == 2:
            self.quit()

    def quit(self) -> None:
        self.log("退出")
        self.remove_icons()
        try:
            win_icon.destroy_all()
            win_icon.cleanup_files()
        except Exception:
            pass
        if self.hwnd:
            # DestroyWindow 触发 WM_DESTROY -> PostQuitMessage，消息循环结束
            USER32.DestroyWindow(self.hwnd)

    # ---- 窗口过程 -------------------------------------------------------
    def wnd_proc(self, hwnd, msg, wparam, lparam):
        if msg == MSG_TRAY_CALLBACK:
            event = int(lparam) & 0xFFFF
            if event == WM_RBUTTONUP:
                self.show_menu()
            elif event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                self.refresh_now()
            return 0
        if msg == MSG_REFRESH_DONE:
            self.on_refresh_done()
            return 0
        if msg == WM_TIMER:
            if int(wparam) == 1:
                self.refresh_now()
            elif int(wparam) == 2:
                USER32.KillTimer(self.hwnd, 2)
                self.refresh_now()
            return 0
        if msg == WM_DEVICECHANGE:
            if int(wparam) in (0x8000, 0x8004, 0x0007):
                # 去抖 1.2 秒：插入设备时系统会连发多条消息
                USER32.SetTimer(self.hwnd, 2, 1200, None)
            return 1
        if msg == self.msg_quit:
            self.quit()
            return 0
        if msg == self.taskbar_created_msg:
            self.log("任务栏重建，重新添加图标")
            self.readd_all()
            return 0
        if msg == WM_DESTROY:
            USER32.PostQuitMessage(0)
            return 0
        return USER32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # ---- 启动 ----------------------------------------------------------
    def run(self) -> int:
        hinst = KERNEL32.GetModuleHandleW(None)
        self.wndproc_ref = WNDPROC(self.wnd_proc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self.wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = WND_CLASS
        if not USER32.RegisterClassExW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            if err not in (0, 1410):
                self.log(f"RegisterClassExW 失败 err={err}")
                return 1

        hwnd = USER32.CreateWindowExW(0, WND_CLASS, APP_NAME, 0, 0, 0, 0, 0,
                                      None, None, hinst, None)
        if not hwnd:
            self.log(f"CreateWindowExW 失败 err={ctypes.get_last_error()}")
            return 1
        self.hwnd = hwnd

        self.sync_icons()
        USER32.SetTimer(hwnd, 1, self.interval_ms, None)
        self.refresh_now()

        msg = MSG()
        while USER32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            USER32.TranslateMessage(ctypes.byref(msg))
            USER32.DispatchMessageW(ctypes.byref(msg))
        self.log("消息循环结束")
        return 0


# --------------------------------------------------------------------------
# 命令行
# --------------------------------------------------------------------------
def cli_once(debug: bool = False) -> int:
    readings = devices.discover(debug=debug)
    if not readings:
        print("未发现可读取电量的 2.4G 设备")
        return 0
    for r in readings:
        if r.online:
            bits = [f"{r.level}%"]
            if r.charging:
                bits.append("充电中")
            print(f"{r.title}（{r.kind}）: {' '.join(bits)}   [{r.source}]")
        else:
            print(f"{r.title}（{r.kind}）: 读取失败 —— {r.detail}")
    return 0


def find_tray_hwnd() -> int:
    h = USER32.FindWindowW(WND_CLASS, None)
    return int(h) if h else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="2.4G 外设电量托盘")
    parser.add_argument("--debug", action="store_true", help="前台运行并输出过程")
    parser.add_argument("--once", action="store_true", help="读取一次就退出")
    parser.add_argument("--quit", action="store_true", help="让正在运行的托盘退出")
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL,
                        help=f"刷新间隔（秒，默认 {DEFAULT_INTERVAL}）")
    parser.add_argument("--autostart", choices=["on", "off", "status"],
                        help="开机自启：on 打开 / off 关闭 / status 查看")
    parser.add_argument("--install-shortcut", action="store_true",
                        help="在桌面创建启动快捷方式")
    args = parser.parse_args()

    if args.once:
        return cli_once(args.debug)

    if args.install_shortcut:
        ok = install_desktop_shortcut()
        print("已创建桌面快捷方式：" + desktop_lnk() if ok else "创建桌面快捷方式失败")
        return 0 if ok else 1

    if args.autostart:
        if args.autostart == "status":
            enabled = win_shell.shortcut_exists(startup_lnk())
            print("开机自启：", "已启用" if enabled else "未启用")
            print("  快捷方式：", startup_lnk(),
                  "(存在)" if enabled else "(不存在)")
            print("  目标：", f'"{pythonw_path()}" "{os.path.join(BASE_DIR, "tray_app.py")}"')
        else:
            ok = set_autostart(args.autostart == "on")
            print("已" + ("加入" if args.autostart == "on" else "取消") + "开机自启",
                  "" if ok else "（失败）")
        return 0

    if args.quit:
        hwnd = find_tray_hwnd()
        if not hwnd:
            print("托盘没在运行")
            return 0
        USER32.PostMessageW(hwnd, USER32.RegisterWindowMessageW(MSG_QUIT_NAME), 0, 0)
        print("已通知托盘退出")
        return 0

    # 单实例：窗口在 = 实例在
    if find_tray_hwnd():
        print("已经在运行了（看看任务栏通知区域里的数字图标）")
        return 0

    try:
        USER32.SetProcessDPIAware()            # 图标不糊
    except Exception:
        pass

    app = TrayApp(debug=args.debug, interval=args.interval)
    try:
        return app.run()
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
