# -*- coding: utf-8 -*-
"""devices.py —— 自动发现 2.4G 外设并读取电量

扫描本机所有 HID 设备，按物理设备分组，对每个设备自动尝试：
  1. 已收录的厂商协议（YJX / ATK·VXE / Endgame / VAXEE / Nordic / DARKRIM）
  2. 罗技 HID++ 2.0
  3. 标准 HID 电量字段（Feature Report）
  4. 接口声明了电量字段的 Input Report

读不到电量（且不是已收录的 2.4G 设备）的设备不会出现在结果里。
新增协议只需要在下面的 _PROTOCOL_READERS 里加一项。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import battery as bt
import darkrim_proto as drp
import hid_win as hw
import protocol_yjx
from hid_win import HidDevice, HidP_Input, HidError

LOGITECH_VID = 0x046D


@dataclass
class DeviceReading:
    key: str
    title: str
    kind: str = "设备"
    level: Optional[int] = None
    charging: Optional[bool] = None
    status_text: str = ""
    source: str = ""
    detail: str = ""
    extra: str = ""
    ok: bool = False

    @property
    def online(self) -> bool:
        return self.ok and self.level is not None


# --------------------------------------------------------------------------
# 工具
# --------------------------------------------------------------------------
def _kind_of(ifaces: list[hw.HidInterface]) -> str:
    if any(it.usage_page == 0x0001 and it.usage == 0x0002 for it in ifaces):
        return "鼠标"
    if any(it.usage_page == 0x0001 and it.usage == 0x0006 for it in ifaces):
        return "键盘"
    if any(it.vid == drp.VID for it in ifaces):
        return "耳机"
    return "设备"


def _is_candidate(ifaces: list[hw.HidInterface]) -> bool:
    """只探测可能是 2.4G 外设的设备，避免去碰触控板/内置键盘之类。"""
    if any("hidi2c" in (it.product or "").lower() for it in ifaces):
        return False        # 主板内置 I2C HID 设备（触控板 / 触控笔）
    for it in ifaces:
        if it.is_vendor_page:
            return True
        if it.vid == LOGITECH_VID and (it.output_len or it.input_len):
            return True
        if it.feature_len:
            return True
    return False


def _result_to_reading(r: bt.BatteryResult, title: str, kind: str) -> DeviceReading:
    charging: Optional[bool] = None
    if r.status == "charging":
        charging = True
    elif r.status in ("discharging", "full"):
        charging = False
    return DeviceReading(
        key="", title=title, kind=kind,
        level=r.level if r.ok else None,
        charging=charging,
        status_text=r.status_text if r.ok else "",
        source=r.source,
        detail=r.detail,
        ok=bool(r.ok and r.level is not None),
    )


# --------------------------------------------------------------------------
# 各类协议读取器：返回 DeviceReading（命中协议，成功或失败）或 None（不适用）
# --------------------------------------------------------------------------
def _read_yjx(ifaces, title, kind) -> Optional[DeviceReading]:
    if not protocol_yjx.matches(ifaces):
        return None
    res = protocol_yjx.read(ifaces)
    if res is None:
        return None
    if res.get("ok"):
        return DeviceReading(key="", title=title, kind=kind,
                             level=res["level"], charging=res.get("charging"),
                             status_text="充电中" if res.get("charging") else "",
                             source="YJX 私有协议（0x30 电量命令）",
                             detail=res.get("detail", ""), ok=True)
    return DeviceReading(key="", title=title, kind=kind,
                         source="YJX 私有协议", detail=res.get("detail", ""))


def _read_darkrim(ifaces, title, kind) -> Optional[DeviceReading]:
    iface = next((it for it in ifaces
                  if it.vid == drp.VID and it.usage_page == drp.USAGE_PAGE
                  and it.output_len == drp.REPORT_LEN), None)
    if iface is None:
        return None
    info = drp.read_info(iface, timeout=0.35)
    extra = " · ".join(x for x in (
        f"固件 {info.dongle_firmware}" if info.dongle_firmware else "",
        f"耳机固件 {info.headset_firmware}" if info.headset_firmware else "",
    ) if x)
    if info.battery is None:
        return DeviceReading(key="", title=title or (info.name or "DARKRIM 耳机"),
                             kind=kind, source="DARKRIM 私有协议（TLV）",
                             detail=info.detail or "耳机没有上报电量（确认已开机并连上）")
    return DeviceReading(key="", title=title or info.name or "DARKRIM 耳机",
                         kind=kind, level=info.battery,
                         source="DARKRIM 私有协议（TLV 0x01）",
                         detail=info.detail, extra=extra, ok=True)


def _read_vendor_or_logitech(ifaces, title, kind) -> Optional[DeviceReading]:
    last_err: Optional[DeviceReading] = None
    for it in ifaces:
        if it.vid == LOGITECH_VID and it.output_len:
            try:
                res = bt.strategy_logitech_hidpp(it)
            except Exception as e:
                res = bt.BatteryResult(ok=False, source="罗技 HID++", detail=str(e))
            if res is not None:
                rd = _result_to_reading(res, title, kind)
                if rd.ok:
                    return rd
                last_err = rd
        if it.is_vendor_page:
            try:
                res = bt.strategy_vendor_protocol(it)
            except Exception as e:
                res = bt.BatteryResult(ok=False, source="厂商协议", detail=str(e))
            if res is not None:
                rd = _result_to_reading(res, title, kind)
                if rd.ok:
                    return rd
                last_err = rd
    return last_err


def _read_standard(ifaces, title, kind) -> Optional[DeviceReading]:
    last: Optional[DeviceReading] = None
    for it in ifaces:
        if not it.feature_len:
            continue
        try:
            res = bt.strategy_standard_battery_usage(it)
        except Exception:
            res = None
        if res is None:
            continue
        rd = _result_to_reading(res, title, kind)
        if rd.ok:
            return rd
        last = rd
    return last


def _declares_input_battery(it: hw.HidInterface) -> bool:
    if not it.input_len or not it.num_input_value_caps:
        return False
    try:
        with HidDevice(it.path, write=False) as dev:
            for cap in dev.value_caps(HidP_Input):
                key = (cap.UsagePage, cap.u.NotRange.Usage)
                if any(b[0] == key[0] and b[1] == key[1]
                       for b in hw.BATTERY_USAGES if b[1] != 0x0029):
                    return True
    except HidError:
        return False
    return False


def _read_input_listen(ifaces, title, kind) -> Optional[DeviceReading]:
    for it in ifaces:
        if not _declares_input_battery(it):
            continue
        try:
            res, _ = bt.monitor_input_reports(it, seconds=1.5)
        except Exception:
            continue
        if res is not None:
            rd = _result_to_reading(res, title, kind)
            if rd.ok:
                return rd
    return None


# 顺序即优先级
_PROTOCOL_READERS = [
    _read_yjx,
    _read_darkrim,
    _read_vendor_or_logitech,
    _read_standard,
    _read_input_listen,
]


# --------------------------------------------------------------------------
# 对外接口
# --------------------------------------------------------------------------
def group_interfaces() -> list[tuple[str, list[hw.HidInterface]]]:
    groups: dict[str, list[hw.HidInterface]] = {}
    for it in hw.enumerate_hid():
        groups.setdefault(hw.physical_group_key(it.path), []).append(it)
    return list(groups.items())


def discover(debug: bool = False) -> list[DeviceReading]:
    """扫描所有 2.4G 外设，返回能识别的设备读数列表。"""
    readings: list[DeviceReading] = []
    for gkey, ifaces in group_interfaces():
        if not ifaces or not _is_candidate(ifaces):
            continue
        vid, pid = ifaces[0].vid, ifaces[0].pid
        title = hw.pick_device_name(ifaces)
        kind = _kind_of(ifaces)
        key = f"{vid:04X}:{pid:04X}"
        reading: Optional[DeviceReading] = None
        for reader in _PROTOCOL_READERS:
            try:
                reading = reader(ifaces, title, kind)
            except Exception as e:
                if debug:
                    print(f"[discover] {key} {reader.__name__} 异常: {e}")
                reading = None
            if reading is not None:
                if debug:
                    print(f"[discover] {key} {title} -> {reader.__name__} "
                          f"ok={reading.ok} level={reading.level} detail={reading.detail}")
                reading.key = key
                break
        if reading is not None:
            readings.append(reading)
        elif debug:
            print(f"[discover] {key} {title} 未命中任何协议（不支持）")
    readings.sort(key=lambda r: r.key)
    return readings
