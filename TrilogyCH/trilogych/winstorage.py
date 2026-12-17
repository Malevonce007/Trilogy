"""Read drive health on Windows.

Everything here only reads. The ATA commands sent are IDENTIFY DEVICE,
SMART READ DATA / READ THRESHOLDS / RETURN STATUS and SMART READ LOG; the
NVMe requests are Get Log Page 02h (SMART / Health) and Identify Controller.
None of them change anything on the drive.

Most of it needs administrator rights, because Windows only hands out a raw
handle to a physical disk to admins.
"""

from __future__ import annotations

import ctypes
import json
import struct
import subprocess
from ctypes import wintypes

from trilogych.util import IS_WINDOWS

CREATE_NO_WINDOW = 0x08000000

GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
FILE_SHARE_READ, FILE_SHARE_WRITE = 1, 2
OPEN_EXISTING = 3
INVALID_HANDLE = ctypes.c_void_p(-1).value

IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400
IOCTL_ATA_PASS_THROUGH = 0x0004D02C
SMART_RCV_DRIVE_DATA = 0x0007C088

StorageDeviceProperty = 0
StorageDeviceSeekPenaltyProperty = 7
StorageAdapterProtocolSpecificProperty = 49
StorageDeviceProtocolSpecificProperty = 50
ProtocolTypeNvme = 3
NVMeDataTypeIdentify, NVMeDataTypeLogPage = 1, 2

ATA_FLAGS_DRDY_REQUIRED, ATA_FLAGS_DATA_IN, ATA_FLAGS_48BIT = 0x01, 0x02, 0x08

BUS_TYPES = {1: "SCSI", 2: "ATAPI", 3: "ATA", 7: "USB", 8: "RAID", 9: "iSCSI", 10: "SAS", 11: "SATA",
             12: "SD", 13: "MMC", 14: "Virtual", 15: "Virtual", 16: "Storage Spaces", 17: "NVMe",
             18: "SCM", 19: "UFS"}


class ATA_PASS_THROUGH_EX(ctypes.Structure):
    _fields_ = [("Length", ctypes.c_uint16), ("AtaFlags", ctypes.c_uint16), ("PathId", ctypes.c_uint8),
                ("TargetId", ctypes.c_uint8), ("Lun", ctypes.c_uint8), ("ReservedAsUchar", ctypes.c_uint8),
                ("DataTransferLength", ctypes.c_uint32), ("TimeOutValue", ctypes.c_uint32),
                ("ReservedAsUlong", ctypes.c_uint32), ("DataBufferOffset", ctypes.c_size_t),
                ("PreviousTaskFile", ctypes.c_uint8 * 8), ("CurrentTaskFile", ctypes.c_uint8 * 8)]


def task_file(features=0, count=0, lba_low=0, lba_mid=0, lba_high=0, device=0xA0, command=0) -> bytes:
    return bytes([features, count, lba_low, lba_mid, lba_high, device, command, 0])


SMART_MID, SMART_HIGH = 0x4F, 0xC2


def smart_task(feature: int, count: int = 1, lba_low: int = 1) -> bytes:
    return task_file(feature, count, lba_low, SMART_MID, SMART_HIGH, 0xA0, 0xB0)


def nvme_query(property_id: int, data_type: int, value: int, length: int) -> bytes:
    """STORAGE_PROPERTY_QUERY header + STORAGE_PROTOCOL_SPECIFIC_DATA + room for the data."""
    head = struct.pack("<II", property_id, 0)
    proto = struct.pack("<10I", ProtocolTypeNvme, data_type, value, 0, 40, length, 0, 0, 0, 0)
    return head + proto + bytes(length)


def nvme_answer(buf: bytes) -> bytes | None:
    """Pull the payload out of a STORAGE_PROTOCOL_DATA_DESCRIPTOR."""
    if len(buf) < 48:
        return None
    version, size = struct.unpack_from("<II", buf, 0)
    if version != 48 or size != 48:
        return None
    off, length = struct.unpack_from("<II", buf, 8 + 16)
    start = 8 + off
    data = buf[start:start + length]
    return data if length and len(data) == length else None


class AccessDenied(OSError):
    pass


class Disk:
    """Raw handle to \\\\.\\PhysicalDriveN."""

    def __init__(self, number: int):
        self.number = number
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k = self.k32
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k.CreateFileW.restype = wintypes.HANDLE
        k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                      wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                      wintypes.LPVOID]
        k.DeviceIoControl.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        path = f"\\\\.\\PhysicalDrive{number}"
        self.full = True
        self.h = k.CreateFileW(path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
                               None, OPEN_EXISTING, 0, None)
        if not self.h or self.h == INVALID_HANDLE:
            err = ctypes.get_last_error()
            # without admin, a handle with no access rights still answers property queries
            self.full = False
            self.h = k.CreateFileW(path, 0, FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0, None)
            if not self.h or self.h == INVALID_HANDLE:
                raise OSError(err, f"cannot open disk {number}")
            self.open_error = err
        else:
            self.open_error = 0

    def close(self):
        if self.h and self.h != INVALID_HANDLE:
            self.k32.CloseHandle(self.h)
            self.h = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def ioctl(self, code: int, inbuf: bytes, out_size: int) -> bytes | None:
        buf = ctypes.create_string_buffer(bytes(inbuf), max(len(inbuf), out_size))
        got = wintypes.DWORD(0)
        ok = self.k32.DeviceIoControl(self.h, code, buf, len(inbuf), buf, max(len(inbuf), out_size),
                                      ctypes.byref(got), None)
        if not ok:
            err = ctypes.get_last_error()
            if err == 5:
                raise AccessDenied(err, "access denied")
            return None
        return buf.raw[:max(got.value, 0) or len(buf.raw)]

    # -- descriptors --------------------------------------------------------------------

    def descriptor(self) -> dict | None:
        out = self.ioctl(IOCTL_STORAGE_QUERY_PROPERTY, struct.pack("<III", StorageDeviceProperty, 0, 0), 1024)
        if not out or len(out) < 36:
            return None

        def s(off):
            o = struct.unpack_from("<I", out, off)[0]
            if not o or o >= len(out):
                return ""
            end = out.find(b"\x00", o)
            return out[o:end if end > 0 else len(out)].decode("ascii", "replace").strip()

        bus = struct.unpack_from("<I", out, 28)[0]
        return {"vendor": s(12), "product": s(16), "revision": s(20), "serial": s(24),
                "bus": BUS_TYPES.get(bus, "Unknown")}

    def seek_penalty(self) -> bool | None:
        out = self.ioctl(IOCTL_STORAGE_QUERY_PROPERTY,
                         struct.pack("<III", StorageDeviceSeekPenaltyProperty, 0, 0), 12)
        if not out or len(out) < 9:
            return None
        return bool(out[8])

    # -- NVMe -----------------------------------------------------------------------------

    def _nvme(self, data_type: int, value: int, length: int) -> bytes | None:
        for prop in (StorageDeviceProtocolSpecificProperty, StorageAdapterProtocolSpecificProperty):
            q = nvme_query(prop, data_type, value, length)
            out = self.ioctl(IOCTL_STORAGE_QUERY_PROPERTY, q, len(q))
            data = nvme_answer(out) if out else None
            if data:
                return data
        return None

    def nvme_health(self) -> bytes | None:
        return self._nvme(NVMeDataTypeLogPage, 0x02, 512)

    def nvme_identify(self) -> bytes | None:
        return self._nvme(NVMeDataTypeIdentify, 0x01, 4096)

    # -- ATA ------------------------------------------------------------------------------

    def ata(self, regs: bytes, length: int, data_in: bool = True, ext: bool = False,
            prev: bytes = bytes(8)) -> tuple[bytes, bytes] | None:
        """ATA pass-through. Returns (data, task file after the command)."""
        hdr = ATA_PASS_THROUGH_EX()
        size = ctypes.sizeof(hdr)
        hdr.Length = size
        hdr.AtaFlags = ATA_FLAGS_DRDY_REQUIRED | (ATA_FLAGS_DATA_IN if data_in and length else 0) | \
            (ATA_FLAGS_48BIT if ext else 0)
        hdr.DataTransferLength = length
        hdr.TimeOutValue = 10
        hdr.DataBufferOffset = size
        hdr.PreviousTaskFile[:] = prev
        hdr.CurrentTaskFile[:] = regs
        raw = bytes(hdr) + bytes(length)
        out = self.ioctl(IOCTL_ATA_PASS_THROUGH, raw, len(raw))
        if not out or len(out) < size:
            return None
        back = ATA_PASS_THROUGH_EX.from_buffer_copy(out[:size])
        status = back.CurrentTaskFile[6]
        # ERR bit; ignore it when the driver just left our command byte in place
        if status != regs[6] and status & 0x01:
            return None
        return out[size:size + length], bytes(back.CurrentTaskFile)

    def smart_rcv(self, regs: bytes, length: int = 512) -> bytes | None:
        """Older SMART_RCV_DRIVE_DATA path, for drivers without ATA pass-through."""
        inp = struct.pack("<I", length) + regs + bytes([0, 0, 0, 0]) + bytes(16)
        out = self.ioctl(SMART_RCV_DRIVE_DATA, inp + b"\x00", 16 + length)
        if not out or len(out) < 16 + length:
            return None
        return out[16:16 + length]

    def _read(self, regs: bytes, length: int = 512) -> bytes | None:
        r = self.ata(regs, length)
        if r:
            return r[0]
        return self.smart_rcv(regs, length)

    def ata_identify(self) -> bytes | None:
        return self._read(task_file(count=1, command=0xEC))

    def ata_smart(self) -> bytes | None:
        return self._read(smart_task(0xD0))

    def ata_thresholds(self) -> bytes | None:
        return self._read(smart_task(0xD1))

    def ata_status(self) -> bool | None:
        """True = passed, False = threshold exceeded, None = drive/driver didn't say."""
        r = self.ata(smart_task(0xDA, 0, 0), 0, data_in=False)
        if not r:
            return None
        mid, high = r[1][3], r[1][4]
        if (mid, high) == (SMART_MID, SMART_HIGH):
            return True
        if (mid, high) == (0xF4, 0x2C):
            return False
        return None

    def ata_device_stats(self) -> bytes | None:
        """Device Statistics log 04h, pages 0..7."""
        r = self.ata(smart_task(0xD5, 8, 0x04), 8 * 512)
        if r:
            return r[0]
        # READ LOG EXT (2Fh), 48-bit
        r = self.ata(task_file(0, 8, 0x04, 0, 0, 0x40, 0x2F), 8 * 512, ext=True)
        return r[0] if r else None


# -- PowerShell ------------------------------------------------------------------------------

def run_ps(script: str, timeout: int = 90) -> str:
    cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
           "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; " + script]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, creationflags=CREATE_NO_WINDOW if IS_WINDOWS else 0)
    return (p.stdout or "").strip()


def parse_json_list(text: str) -> list[dict]:
    """ConvertTo-Json gives an object for one item and an array for many."""
    text = (text or "").strip()
    if not text:
        return []
    start = min((i for i in (text.find("["), text.find("{")) if i >= 0), default=-1)
    if start < 0:
        return []
    data = json.loads(text[start:])
    if isinstance(data, dict):
        return [data]
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


DISKS_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$out = foreach ($p in Get-PhysicalDisk) {
  $n = [int]$p.DeviceId
  $letters = @(Get-Partition -DiskNumber $n | Where-Object { $_.DriveLetter } | ForEach-Object { [string]$_.DriveLetter })
  $r = $p | Get-StorageReliabilityCounter
  $rel = $null
  if ($r) {
    $rel = [pscustomobject]@{ Wear = $r.Wear; Temperature = $r.Temperature; TemperatureMax = $r.TemperatureMax;
      PowerOnHours = $r.PowerOnHours; ReadErrorsTotal = $r.ReadErrorsTotal; ReadErrorsUncorrected = $r.ReadErrorsUncorrected;
      WriteErrorsTotal = $r.WriteErrorsTotal; WriteErrorsUncorrected = $r.WriteErrorsUncorrected;
      StartStopCycleCount = $r.StartStopCycleCount; LoadUnloadCycleCount = $r.LoadUnloadCycleCount }
  }
  [pscustomobject]@{ Number = $n; Name = $p.FriendlyName; Serial = $p.SerialNumber; Firmware = $p.FirmwareVersion;
    Size = $p.Size; Media = [string]$p.MediaType; Bus = [string]$p.BusType; Health = [string]$p.HealthStatus;
    Letters = $letters; Reliability = $rel }
}
ConvertTo-Json -InputObject @($out) -Depth 4 -Compress
"""


class WinReader:
    """What drives.collect() needs, backed by real Windows calls."""

    def list_disks(self) -> list[dict]:
        return parse_json_list(run_ps(DISKS_PS))

    def open(self, number: int) -> Disk:
        return Disk(number)

    def probe_numbers(self, limit: int = 32) -> list[int]:
        """Fallback when PowerShell can't list the disks."""
        found = []
        for n in range(limit):
            try:
                Disk(n).close()
                found.append(n)
            except OSError:
                pass
        return found
