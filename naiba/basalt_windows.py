"""只核验 Cat Chat 自启记录中的 Windows Basalt；参数不得来自进程控制请求。"""
from __future__ import annotations

import ctypes as c
import os
import socket
import struct
import time
from contextlib import ExitStack
from pathlib import Path

if os.name == "nt":
    import _winapi
    from ctypes import wintypes as w

    class _ProcessEntry(c.Structure):
        _fields_ = [
            ("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", c.c_size_t),
            ("module", w.DWORD), ("threads", w.DWORD), ("parent", w.DWORD),
            ("priority", w.LONG), ("flags", w.DWORD), ("name", w.WCHAR * w.MAX_PATH),
        ]

    _kernel = c.WinDLL("kernel32", use_last_error=True)
    _kernel.GetProcessTimes.argtypes = [w.HANDLE] + [c.POINTER(w.FILETIME)] * 4
    _kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, w.PDWORD]
    _kernel.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
    _kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
    _kernel.Process32FirstW.argtypes = _kernel.Process32NextW.argtypes = [w.HANDLE, c.POINTER(_ProcessEntry)]
    _tcp_table = c.WinDLL("iphlpapi").GetExtendedTcpTable
    _tcp_table.argtypes = [w.LPVOID, w.PDWORD, w.BOOL, w.ULONG, c.c_int, w.ULONG]
    _tcp_table.restype = w.DWORD


def _open(stack: ExitStack, pid: int, stopping: bool) -> int:
    access = _winapi.SYNCHRONIZE | 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
    if stopping:
        access |= 0x0001  # PROCESS_TERMINATE
    handle = _winapi.OpenProcess(access, False, pid)
    stack.callback(_winapi.CloseHandle, handle)
    return handle


def _alive(handle: int) -> bool:
    return _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT


def _created(handle: int) -> int:
    times = [w.FILETIME() for _ in range(4)]
    if not _kernel.GetProcessTimes(handle, *(c.byref(t) for t in times)):
        raise c.WinError(c.get_last_error())
    return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime


def _identity(handle: int) -> tuple[str, str]:
    # 与 updater 的格式一致，但核验和停止必须使用同一个句柄，不能按 PID 再开一次。
    size = w.DWORD(32768)
    path = c.create_unicode_buffer(size.value)
    if not _kernel.QueryFullProcessImageNameW(handle, 0, path, c.byref(size)):
        raise c.WinError(c.get_last_error())
    return str(Path(path.value).resolve()), str(_created(handle))


def identity(pid: int) -> tuple[str, str] | None:
    if os.name != "nt" or type(pid) is not int or not 0 < pid <= 0xFFFFFFFF:
        return None
    try:
        with ExitStack() as stack:
            handle = _open(stack, pid, False)
            return _identity(handle) if _alive(handle) else None
    except OSError:
        return None


def _listeners(port: int) -> set[int]:
    size = w.DWORD(4096)
    for _ in range(3):
        data = c.create_string_buffer(size.value)
        error = _tcp_table(data, c.byref(size), False, socket.AF_INET, 3, 0)  # TCP_TABLE_OWNER_PID_LISTENER
        if error != 122:  # ERROR_INSUFFICIENT_BUFFER，取表期间监听数可能变化
            break
    if error:
        raise c.WinError(error)
    # MIB_TCPROW_OWNER_PID；通配监听同样占用回环地址，不能当作端口空闲。
    count, = struct.unpack_from("<I", data)
    row = struct.Struct("<I4sIIII")
    network_port = socket.htons(port)
    addresses = (socket.inet_aton("127.0.0.1"), bytes(4))
    owners = set()
    for i in range(count):
        _, addr, local_port, _, _, pid = row.unpack_from(data, 4 + i * row.size)
        if (local_port & 0xFFFF) == network_port and addr in addresses:
            owners.add(pid)
    return owners


def _parents() -> dict[int, int]:
    snapshot = _kernel.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if snapshot == _winapi.INVALID_HANDLE_VALUE:
        raise c.WinError(c.get_last_error())
    try:
        entry = _ProcessEntry(size=c.sizeof(_ProcessEntry))
        parents = {}
        ok = _kernel.Process32FirstW(snapshot, c.byref(entry))
        while ok:
            parents[entry.pid] = entry.parent
            ok = _kernel.Process32NextW(snapshot, c.byref(entry))
        if c.get_last_error() != 18:  # ERROR_NO_MORE_FILES
            raise c.WinError(c.get_last_error())
        return parents
    finally:
        _winapi.CloseHandle(snapshot)


_OlderChildren = dict[int, tuple[int, int]]  # 子 PID -> (快照中的父 PID, 已核时的子进程句柄)


def _current_parents(older: _OlderChildren) -> dict[int, int]:
    parents = _parents()
    # 只排除仍是原父子记录、且原句柄仍存活的老进程，不能按数字 PID 永久豁免。
    for child, (parent, handle) in older.items():
        if parents.get(child) == parent and _alive(handle):
            del parents[child]
    return parents


def _verify(stack: ExitStack, pid: int, exe: str, created: str, port: int,
            *, stopping: bool) -> tuple[str, dict[int, int], _OlderChildren]:
    if (os.name != "nt" or type(pid) is not int or not 0 < pid <= 0xFFFFFFFF
            or type(port) is not int or not 1 <= port <= 65535
            or not isinstance(exe, str) or not Path(exe).is_absolute()
            or not isinstance(created, str) or not created.isdecimal()):
        return "unknown", {}, {}
    try:
        root = _open(stack, pid, stopping)
    except OSError as exc:
        if exc.winerror == 87:  # ERROR_INVALID_PARAMETER：有效范围内的 PID 不存在
            return "gone", {}, {}
        raise
    if not _alive(root):
        return "gone", {}, {}
    image, stamp = _identity(root)
    if stamp != created or os.path.normcase(image) != os.path.normcase(exe):
        return "gone", {}, {}

    handles = {pid: root}
    older: _OlderChildren = {}
    listeners = _listeners(port)
    if stopping or listeners - {pid}:
        parents = _parents()
        children: dict[int, list[int]] = {}
        for child, parent in parents.items():
            children.setdefault(parent, []).append(child)
        queue = [(pid, int(stamp))]
        for parent, born in queue:
            for child in children.get(parent, ()):
                if child in handles:
                    continue
                handle = _open(stack, child, stopping)
                started = _created(handle)
                if started < born:  # 旧进程遗留的父 PID 已复用
                    older[child] = (parent, handle)
                    continue
                handles[child] = handle
                queue.append((child, started))
        # 首次快照和 OpenProcess 之间子 PID 也可能复用。持有句柄后重新核对整条父链。
        current = _current_parents(older)
        if (pid not in parents or pid not in current
                or any(current.get(p) != parents[p] for p in handles if p != pid)
                or (stopping and any(parent in handles and p not in handles for p, parent in current.items()))
                or _listeners(port) != listeners):
            return "unknown", {}, {}
    if not _alive(root):
        return "gone", {}, {}
    if 0 in listeners or any(not _alive(h) for p, h in handles.items() if p != pid):
        return "unknown", {}, {}
    if listeners - handles.keys():
        return "foreign", {}, {}
    return ("match" if listeners else "loading"), handles, older


def check_owner(pid: int, exe: str, created: str, port: int) -> str:
    try:
        with ExitStack() as stack:
            return _verify(stack, pid, exe, created, port, stopping=False)[0]
    except OSError:
        return "unknown"


def stop_owner(pid: int, exe: str, created: str, port: int) -> bool:
    if not isinstance(exe, str) or Path(exe).name.lower() != "basalt.exe":
        return False
    try:
        with ExitStack() as stack:
            state, handles, older = _verify(stack, pid, exe, created, port, stopping=True)
            if state not in ("match", "loading"):
                return False
            # 从根向下停止，避免父进程重启引擎。全部句柄确认退出前不释放。
            for handle in handles.values():
                if _alive(handle):
                    _winapi.TerminateProcess(handle, 1)
            deadline = time.monotonic() + 15
            for handle in handles.values():
                remaining = max(0, int((deadline - time.monotonic()) * 1000))
                if _winapi.WaitForSingleObject(handle, remaining) != _winapi.WAIT_OBJECT_0:
                    return False
            # 核验后新派生的进程不能按 PID 补杀，也不能误报已全部停止。
            return not _listeners(port) and not any(parent in handles for parent in _current_parents(older).values())
    except OSError:
        return False
