"""Built-in Windows Kernel ETW DiskIO tracer (no .NET SDK / external binary required)."""
import ctypes
from ctypes import wintypes
import os
import struct
import threading
import time

import psutil

PTR_SIZE = ctypes.sizeof(ctypes.c_void_p)

ERROR_SUCCESS = 0
ERROR_ACCESS_DENIED = 5
ERROR_ALREADY_EXISTS = 183

WNODE_FLAG_TRACED_GUID = 0x00020000
EVENT_TRACE_REAL_TIME_MODE = 0x00000100
EVENT_TRACE_SYSTEM_LOGGER_MODE = 0x02000000
EVENT_TRACE_CONTROL_STOP = 1

EVENT_TRACE_FLAG_PROCESS = 0x00000001
EVENT_TRACE_FLAG_THREAD = 0x00000002
EVENT_TRACE_FLAG_DISK_IO = 0x00000100

PROCESS_TRACE_MODE_REAL_TIME = 0x00000100
PROCESS_TRACE_MODE_EVENT_RECORD = 0x10000000

EVENT_HEADER_FLAG_32_BIT_HEADER = 0x0020
EVENT_HEADER_FLAG_64_BIT_HEADER = 0x0040

THREAD_QUERY_LIMITED_INFORMATION = 0x0800
INVALID_PID = 0xFFFFFFFF

DISK_IO_GUID_BYTES = struct.pack(
    "<IHH8B", 0x3D6FA8D4, 0xFE05, 0x11D0, 0x9D, 0xDA, 0x00, 0xC0, 0x4F, 0xD7, 0xBA, 0x7C
)
THREAD_GUID_BYTES = struct.pack(
    "<IHH8B", 0x3D6FA8D1, 0xFE05, 0x11D0, 0x9D, 0xDA, 0x00, 0xC0, 0x4F, 0xD7, 0xBA, 0x7C
)
PROCESS_GUID_BYTES = struct.pack(
    "<IHH8B", 0x3D6FA8D0, 0xFE05, 0x11D0, 0x9D, 0xDA, 0x00, 0xC0, 0x4F, 0xD7, 0xBA, 0x7C
)


def parse_disk_io_event(data, version, flags, header_pid):
    """Parse DiskIo_TypeGroup1 UserData into (disk_number, transfer_size, issuing_tid, fallback_pid)."""
    if not data or len(data) < 12:
        return None
    disk_number, _irp_flags, transfer_size = struct.unpack_from("<III", data, 0)
    if transfer_size <= 0:
        return None
    is_64 = bool(flags & EVENT_HEADER_FLAG_64_BIT_HEADER) or (
        not (flags & EVENT_HEADER_FLAG_32_BIT_HEADER) and PTR_SIZE == 8
    )
    tid_offset = 48 if is_64 else 40
    issuing_tid = None
    if version >= 3 and len(data) >= tid_offset + 4:
        issuing_tid = struct.unpack_from("<I", data, tid_offset)[0]
    fallback_pid = header_pid if header_pid not in (0, INVALID_PID) else None
    return disk_number, transfer_size, issuing_tid, fallback_pid


def parse_thread_event(data):
    """Parse Thread_TypeGroup1 UserData into (pid, tid)."""
    if not data or len(data) < 8:
        return None
    pid, tid = struct.unpack_from("<II", data, 0)
    return pid, tid


if os.name == "nt":
    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class SYSTEMTIME(ctypes.Structure):
        _fields_ = [
            ("wYear", wintypes.WORD),
            ("wMonth", wintypes.WORD),
            ("wDayOfWeek", wintypes.WORD),
            ("wDay", wintypes.WORD),
            ("wHour", wintypes.WORD),
            ("wMinute", wintypes.WORD),
            ("wSecond", wintypes.WORD),
            ("wMilliseconds", wintypes.WORD),
        ]

    class TIME_ZONE_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("Bias", wintypes.LONG),
            ("StandardName", ctypes.c_wchar * 32),
            ("StandardDate", SYSTEMTIME),
            ("StandardBias", wintypes.LONG),
            ("DaylightName", ctypes.c_wchar * 32),
            ("DaylightDate", SYSTEMTIME),
            ("DaylightBias", wintypes.LONG),
        ]

    class WNODE_HEADER(ctypes.Structure):
        _fields_ = [
            ("BufferSize", wintypes.ULONG),
            ("ProviderId", wintypes.ULONG),
            ("HistoricalContext", ctypes.c_uint64),
            ("TimeStamp", ctypes.c_int64),
            ("Guid", GUID),
            ("ClientContext", wintypes.ULONG),
            ("Flags", wintypes.ULONG),
        ]

    class EVENT_TRACE_PROPERTIES(ctypes.Structure):
        _fields_ = [
            ("Wnode", WNODE_HEADER),
            ("BufferSize", wintypes.ULONG),
            ("MinimumBuffers", wintypes.ULONG),
            ("MaximumBuffers", wintypes.ULONG),
            ("MaximumFileSize", wintypes.ULONG),
            ("LogFileMode", wintypes.ULONG),
            ("FlushTimer", wintypes.ULONG),
            ("EnableFlags", wintypes.ULONG),
            ("AgeLimit", wintypes.LONG),
            ("NumberOfBuffers", wintypes.ULONG),
            ("FreeBuffers", wintypes.ULONG),
            ("EventsLost", wintypes.ULONG),
            ("BuffersWritten", wintypes.ULONG),
            ("LogBuffersLost", wintypes.ULONG),
            ("RealTimeBuffersLost", wintypes.ULONG),
            ("LoggerThreadId", ctypes.c_void_p),
            ("LogFileNameOffset", wintypes.ULONG),
            ("LoggerNameOffset", wintypes.ULONG),
        ]

    class SessionProperties(ctypes.Structure):
        _fields_ = [
            ("Properties", EVENT_TRACE_PROPERTIES),
            ("LoggerName", ctypes.c_wchar * 128),
        ]

    class EVENT_TRACE_HEADER(ctypes.Structure):
        _fields_ = [
            ("Size", wintypes.USHORT),
            ("HeaderType", ctypes.c_ubyte),
            ("MarkerFlags", ctypes.c_ubyte),
            ("Type", ctypes.c_ubyte),
            ("Level", ctypes.c_ubyte),
            ("Version", wintypes.USHORT),
            ("ThreadId", wintypes.ULONG),
            ("ProcessId", wintypes.ULONG),
            ("TimeStamp", ctypes.c_int64),
            ("Guid", GUID),
            ("KernelTime", wintypes.ULONG),
            ("UserTime", wintypes.ULONG),
        ]

    class EVENT_TRACE(ctypes.Structure):
        _fields_ = [
            ("Header", EVENT_TRACE_HEADER),
            ("InstanceId", wintypes.ULONG),
            ("ParentInstanceId", wintypes.ULONG),
            ("ParentGuid", GUID),
            ("MofData", ctypes.c_void_p),
            ("MofLength", wintypes.ULONG),
            ("ClientContext", wintypes.ULONG),
        ]

    class TRACE_LOGFILE_HEADER(ctypes.Structure):
        _fields_ = [
            ("BufferSize", wintypes.ULONG),
            ("Version", wintypes.ULONG),
            ("ProviderVersion", wintypes.ULONG),
            ("NumberOfProcessors", wintypes.ULONG),
            ("EndTime", ctypes.c_int64),
            ("TimerResolution", wintypes.ULONG),
            ("MaximumFileSize", wintypes.ULONG),
            ("LogFileMode", wintypes.ULONG),
            ("BuffersWritten", wintypes.ULONG),
            ("LogInstanceGuid", GUID),
            ("LoggerName", wintypes.LPWSTR),
            ("LogFileName", wintypes.LPWSTR),
            ("TimeZone", TIME_ZONE_INFORMATION),
            ("BootTime", ctypes.c_int64),
            ("PerfFreq", ctypes.c_int64),
            ("StartTime", ctypes.c_int64),
            ("ReservedFlags", wintypes.ULONG),
            ("BuffersLost", wintypes.ULONG),
        ]

    class EVENT_DESCRIPTOR(ctypes.Structure):
        _fields_ = [
            ("Id", wintypes.USHORT),
            ("Version", ctypes.c_ubyte),
            ("Channel", ctypes.c_ubyte),
            ("Level", ctypes.c_ubyte),
            ("Opcode", ctypes.c_ubyte),
            ("Task", wintypes.USHORT),
            ("Keyword", ctypes.c_uint64),
        ]

    class EVENT_HEADER(ctypes.Structure):
        _fields_ = [
            ("Size", wintypes.USHORT),
            ("HeaderType", wintypes.USHORT),
            ("Flags", wintypes.USHORT),
            ("EventProperty", wintypes.USHORT),
            ("ThreadId", wintypes.ULONG),
            ("ProcessId", wintypes.ULONG),
            ("TimeStamp", ctypes.c_int64),
            ("ProviderId", GUID),
            ("EventDescriptor", EVENT_DESCRIPTOR),
            ("KernelTime", wintypes.ULONG),
            ("UserTime", wintypes.ULONG),
            ("ActivityId", GUID),
        ]

    class ETW_BUFFER_CONTEXT(ctypes.Structure):
        _fields_ = [
            ("ProcessorNumber", ctypes.c_ubyte),
            ("Alignment", ctypes.c_ubyte),
            ("LoggerId", wintypes.USHORT),
        ]

    class EVENT_RECORD(ctypes.Structure):
        _fields_ = [
            ("EventHeader", EVENT_HEADER),
            ("BufferContext", ETW_BUFFER_CONTEXT),
            ("ExtendedDataCount", wintypes.USHORT),
            ("UserDataLength", wintypes.USHORT),
            ("ExtendedData", ctypes.c_void_p),
            ("UserData", ctypes.c_void_p),
            ("UserContext", ctypes.c_void_p),
        ]

    EVENT_RECORD_CALLBACK = ctypes.WINFUNCTYPE(None, ctypes.POINTER(EVENT_RECORD))

    class EVENT_TRACE_LOGFILEW(ctypes.Structure):
        _fields_ = [
            ("LogFileName", wintypes.LPWSTR),
            ("LoggerName", wintypes.LPWSTR),
            ("CurrentTime", ctypes.c_int64),
            ("BuffersRead", wintypes.ULONG),
            ("ProcessTraceMode", wintypes.ULONG),
            ("CurrentEvent", EVENT_TRACE),
            ("LogfileHeader", TRACE_LOGFILE_HEADER),
            ("BufferCallback", ctypes.c_void_p),
            ("BufferSize", wintypes.ULONG),
            ("Filled", wintypes.ULONG),
            ("EventsLost", wintypes.ULONG),
            ("EventRecordCallback", EVENT_RECORD_CALLBACK),
            ("IsKernelTrace", wintypes.ULONG),
            ("Context", ctypes.c_void_p),
        ]


class WindowsDiskETW:
    """Streams per-physical-drive DiskIO Read/Write totals by process using Windows ETW."""

    def __init__(self, on_batch, on_status):
        self.on_batch = on_batch
        self.on_status = on_status
        self.session_name = f"StanPC-Disk-{os.getpid()}"
        self._session_handle = ctypes.c_uint64(0)
        self._trace_handle = ctypes.c_uint64(0)
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._counters = {}
        self._tid_to_pid = {}
        self._pid_cache = {4: ("System", 0, float("inf"))}
        self._callback = None
        self._advapi = None
        self._kernel = None

    def _init_dlls(self):
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        advapi.StartTraceW.argtypes = [ctypes.POINTER(ctypes.c_uint64), wintypes.LPCWSTR, ctypes.c_void_p]
        advapi.StartTraceW.restype = wintypes.ULONG
        advapi.ControlTraceW.argtypes = [ctypes.c_uint64, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.ULONG]
        advapi.ControlTraceW.restype = wintypes.ULONG
        advapi.OpenTraceW.argtypes = [ctypes.POINTER(EVENT_TRACE_LOGFILEW)]
        advapi.OpenTraceW.restype = ctypes.c_uint64
        advapi.ProcessTrace.argtypes = [
            ctypes.POINTER(ctypes.c_uint64), wintypes.ULONG, ctypes.c_void_p, ctypes.c_void_p
        ]
        advapi.ProcessTrace.restype = wintypes.ULONG
        advapi.CloseTrace.argtypes = [ctypes.c_uint64]
        advapi.CloseTrace.restype = wintypes.ULONG

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenThread.restype = wintypes.HANDLE
        kernel.GetProcessIdOfThread.argtypes = [wintypes.HANDLE]
        kernel.GetProcessIdOfThread.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL

        self._advapi = advapi
        self._kernel = kernel

    def _make_properties(self):
        props = SessionProperties()
        props.Properties.Wnode.BufferSize = ctypes.sizeof(SessionProperties)
        props.Properties.Wnode.Flags = WNODE_FLAG_TRACED_GUID
        props.Properties.Wnode.ClientContext = 1
        props.Properties.BufferSize = 64
        props.Properties.MinimumBuffers = 4
        props.Properties.MaximumBuffers = 32
        props.Properties.LogFileMode = EVENT_TRACE_REAL_TIME_MODE | EVENT_TRACE_SYSTEM_LOGGER_MODE
        props.Properties.FlushTimer = 1
        props.Properties.EnableFlags = (
            EVENT_TRACE_FLAG_DISK_IO | EVENT_TRACE_FLAG_PROCESS | EVENT_TRACE_FLAG_THREAD
        )
        props.Properties.LoggerNameOffset = ctypes.sizeof(EVENT_TRACE_PROPERTIES)
        props.LoggerName = self.session_name
        return props

    def _pid_for_thread(self, tid):
        if not tid:
            return None
        pid = self._tid_to_pid.get(tid)
        if pid is not None:
            return pid
        handle = self._kernel.OpenThread(THREAD_QUERY_LIMITED_INFORMATION, False, tid)
        if handle:
            try:
                resolved = int(self._kernel.GetProcessIdOfThread(handle))
                if resolved > 0:
                    self._tid_to_pid[tid] = resolved
                    return resolved
            finally:
                self._kernel.CloseHandle(handle)
        return None

    def _process_info(self, pid):
        now = time.monotonic()
        cached = self._pid_cache.get(pid)
        if cached is not None and now - cached[2] < 30.0:
            return cached[0], cached[1]
        name = f"PID {pid}"
        started = 0
        try:
            proc = psutil.Process(pid)
            name = proc.name() or name
            started = int(proc.create_time() * 1000)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
            if cached is not None:
                return cached[0], cached[1]
        self._pid_cache[pid] = (name, started, now)
        if len(self._pid_cache) > 4096:
            cutoff = now - 60.0
            self._pid_cache = {k: v for k, v in self._pid_cache.items() if k == 4 or v[2] >= cutoff}
        return name, started

    def _on_event(self, record_ptr):
        try:
            rec = record_ptr.contents
            hdr = rec.EventHeader
            guid_bytes = bytes(ctypes.string_at(ctypes.byref(hdr.ProviderId), 16))
            opcode = hdr.EventDescriptor.Opcode
            data_len = rec.UserDataLength
            if not rec.UserData or data_len == 0:
                return

            if guid_bytes == THREAD_GUID_BYTES:
                if opcode in (1, 2, 3, 4) and data_len >= 8:
                    raw = ctypes.string_at(rec.UserData, 8)
                    parsed = parse_thread_event(raw)
                    if parsed:
                        pid, tid = parsed
                        if opcode in (1, 3) and pid > 0:
                            self._tid_to_pid[tid] = pid
                        elif opcode in (2, 4):
                            self._tid_to_pid.pop(tid, None)
                return

            if guid_bytes == PROCESS_GUID_BYTES:
                if opcode in (1, 2) and hdr.ProcessId not in (0, 4, INVALID_PID):
                    self._pid_cache.pop(hdr.ProcessId, None)
                return

            if guid_bytes != DISK_IO_GUID_BYTES or opcode not in (10, 11):
                return

            raw = ctypes.string_at(rec.UserData, min(data_len, 64))
            parsed = parse_disk_io_event(raw, hdr.EventDescriptor.Version, hdr.Flags, hdr.ProcessId)
            if not parsed:
                return
            disk_number, transfer_size, issuing_tid, fallback_pid = parsed
            pid = self._pid_for_thread(issuing_tid) if issuing_tid else None
            if not pid:
                pid = fallback_pid
            if not pid or pid <= 0:
                return

            name, started = self._process_info(pid)
            key = (f"PhysicalDrive{disk_number}", pid, started, name)
            is_write = opcode == 11
            with self._lock:
                prev_r, prev_w = self._counters.get(key, (0, 0))
                self._counters[key] = (prev_r, prev_w + transfer_size) if is_write else (prev_r + transfer_size, prev_w)
        except Exception:
            pass

    def _flush_loop(self):
        while not self._stop_event.wait(2.0):
            with self._lock:
                if not self._counters:
                    continue
                batch = self._counters
                self._counters = {}
            rows = [
                {"disk": disk, "pid": pid, "start": start, "name": name, "read": read_b, "write": write_b}
                for (disk, pid, start, name), (read_b, write_b) in batch.items()
            ]
            self.on_batch(rows)

    def run(self):
        if os.name != "nt":
            self.on_status("unavailable", "unsupported_os")
            return
        try:
            self._init_dlls()
        except OSError:
            self.on_status("unavailable", "etw_dll_error")
            return

        props = self._make_properties()
        rc = self._advapi.StartTraceW(ctypes.byref(self._session_handle), self.session_name, ctypes.byref(props))
        if rc == ERROR_ALREADY_EXISTS:
            stop_props = self._make_properties()
            self._advapi.ControlTraceW(0, self.session_name, ctypes.byref(stop_props), EVENT_TRACE_CONTROL_STOP)
            props = self._make_properties()
            rc = self._advapi.StartTraceW(ctypes.byref(self._session_handle), self.session_name, ctypes.byref(props))

        if rc == ERROR_ACCESS_DENIED:
            self.on_status("unavailable", "needs_admin")
            return
        if rc != ERROR_SUCCESS:
            self.on_status("unavailable", f"etw_error_{rc}")
            return

        self._callback = EVENT_RECORD_CALLBACK(self._on_event)
        logfile = EVENT_TRACE_LOGFILEW()
        logfile.LoggerName = self.session_name
        logfile.ProcessTraceMode = PROCESS_TRACE_MODE_REAL_TIME | PROCESS_TRACE_MODE_EVENT_RECORD
        logfile.EventRecordCallback = self._callback

        invalid_handle = ctypes.c_uint64(-1).value
        handle = self._advapi.OpenTraceW(ctypes.byref(logfile))
        if handle == invalid_handle or handle == 0:
            self.stop()
            self.on_status("unavailable", "open_trace_failed")
            return
        self._trace_handle = ctypes.c_uint64(handle)

        self.on_status("active", None)
        flusher = threading.Thread(target=self._flush_loop, daemon=True)
        flusher.start()
        try:
            self._advapi.ProcessTrace(ctypes.byref(self._trace_handle), 1, None, None)
        finally:
            self.stop()
            self.on_status("unavailable", "stopped")

    def stop(self):
        self._stop_event.set()
        if self._advapi is None:
            return
        if self._trace_handle.value:
            try:
                self._advapi.CloseTrace(self._trace_handle.value)
            except OSError:
                pass
            self._trace_handle = ctypes.c_uint64(0)
        if self._session_handle.value:
            try:
                stop_props = self._make_properties()
                self._advapi.ControlTraceW(
                    self._session_handle.value, self.session_name, ctypes.byref(stop_props), EVENT_TRACE_CONTROL_STOP
                )
            except OSError:
                pass
            self._session_handle = ctypes.c_uint64(0)
