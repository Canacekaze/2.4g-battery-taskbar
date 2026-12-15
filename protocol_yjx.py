# -*- coding: utf-8 -*-
"""protocol_yjx.py —— 永佳新（YJX-CHIP）2.4G 接收器电量读取

适用设备：VID 0xA8A5（2.4G 接收器）/ 0xA8A4（有线），PID 0x2255。
本机实测：EWEADN X23SE（A8A5:2255）读取成功。

接口：Usage Page 0xFF01 / Usage 0x0010，65 字节报文（Report ID 0 + 64 字节）。

请求（去掉开头的 Report ID 0 后）：
    形式 0: 55 30 A5 2E 2E 00 ...    （0x2E 是 0x2E 之后所有字节之和的低 8 位）
    形式 1: 55 30 A5 0B 2E 01 01 00 ...（厂商网页版发的形式）
回复：
    AA 30 A5 ... 第 9 字节 = 电量百分比，第 10 字节非 0 表示正在 USB 供电/充电。
    （Windows 收到的完整 65 字节报文第 0 字节是 Report ID 0）

注意：这个接口必须用 WriteFile 发 Output Report；用 HidD_SetOutputReport
设备不会回复（实测）。
"""

from __future__ import annotations

import time
from typing import Optional

from hid_win import HidDevice, HidError, HidInterface

VIDS_RECEIVER = {0xA8A5}
VIDS_CABLE = {0xA8A4}
PID = 0x2255
USAGE_PAGE = 0xFF01
USAGE = 0x0010
REPORT_LEN = 65
TIMEOUT = 0.7


def matches(ifaces: list[HidInterface]) -> bool:
    for it in ifaces:
        if ((it.vid in VIDS_RECEIVER or it.vid in VIDS_CABLE)
                and it.pid == PID and it.usage_page == USAGE_PAGE
                and it.usage == USAGE
                and it.input_len >= REPORT_LEN and it.output_len >= REPORT_LEN):
            return True
    return False


def _request(form: int) -> bytes:
    r = bytearray(REPORT_LEN)
    r[1] = 0x55
    r[2] = 0x30
    r[3] = 0xA5
    r[5] = 0x2E
    if form == 0:
        r[4] = sum(r[5:]) & 0xFF
    else:
        r[4] = 0x0B
        r[6] = 0x01
        r[7] = 0x01
    return bytes(r)


def _is_reply(r: bytes) -> bool:
    return len(r) >= 11 and r[1] == 0xAA and r[2] == 0x30


def read(ifaces: list[HidInterface]) -> Optional[dict]:
    """读取电量。返回 {'ok', 'level', 'charging', 'detail'}；不适用返回 None。"""
    iface = next((it for it in ifaces
                  if it.vid in (VIDS_RECEIVER | VIDS_CABLE) and it.pid == PID
                  and it.usage_page == USAGE_PAGE and it.usage == USAGE
                  and it.input_len >= REPORT_LEN and it.output_len >= REPORT_LEN),
                 None)
    if iface is None:
        return None
    try:
        with HidDevice(iface.path, write=True) as dev:
            for form in (0, 1):
                dev.drain()
                try:
                    dev.write_output(_request(form), use_hidd=False)
                except HidError as e:
                    return {"ok": False, "detail": f"发送命令失败：{e}"}
                deadline = time.monotonic() + TIMEOUT
                while time.monotonic() < deadline:
                    r = dev.read_input(timeout_ms=200)
                    if r and _is_reply(r):
                        level = r[9]
                        charging = r[10] != 0
                        if level > 100 or (level == 0 and not charging):
                            return {"ok": False,
                                    "detail": "接收器没有收到鼠标回复（鼠标可能休眠/关机，动一下鼠标重试）"}
                        return {"ok": True, "level": level, "charging": charging,
                                "detail": f"YJX 私有协议（0x30 命令，形式 {form}）"}
            return {"ok": False, "detail": "设备没有回复（动一下鼠标后重试）"}
    except HidError as e:
        return {"ok": False, "detail": f"打开接口失败：{e}"}
