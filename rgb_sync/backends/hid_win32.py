import ctypes
from ctypes import c_int, c_uint16, c_uint32, c_void_p, c_wchar, c_wchar_p
from typing import Iterator

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = c_void_p(-1).value

DIGCF_PRESENT = 0x00000002
DIGCF_DEVICEINTERFACE = 0x00000010


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", c_uint32),
        ("Data2", c_uint16),
        ("Data3", c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", c_uint32),
        ("InterfaceClassGuid", GUID),
        ("Flags", c_uint32),
        ("Reserved", ctypes.c_size_t),
    ]


class SP_DEVICE_INTERFACE_DETAIL_DATA_W(ctypes.Structure):
    _fields_ = [
        ("cbSize", c_uint32),
        ("DevicePath", c_wchar * 512),
    ]


class HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("Size", c_uint32),
        ("VendorID", c_uint16),
        ("ProductID", c_uint16),
        ("VersionNumber", c_uint16),
    ]


class HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", c_uint16),
        ("UsagePage", c_uint16),
        ("InputReportByteLength", c_uint16),
        ("OutputReportByteLength", c_uint16),
        ("FeatureReportByteLength", c_uint16),
        ("Reserved", c_uint16 * 17),
        ("NumberLinkCollectionNodes", c_uint16),
        ("NumberInputButtonCaps", c_uint16),
        ("NumberInputValueCaps", c_uint16),
        ("NumberInputDataIndices", c_uint16),
        ("NumberOutputButtonCaps", c_uint16),
        ("NumberOutputValueCaps", c_uint16),
        ("NumberOutputDataIndices", c_uint16),
        ("NumberFeatureButtonCaps", c_uint16),
        ("NumberFeatureValueCaps", c_uint16),
        ("NumberFeatureDataIndices", c_uint16),
    ]


_setupapi = ctypes.windll.setupapi
_hid = ctypes.windll.hid
_kernel32 = ctypes.windll.kernel32

_hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(GUID)]
_hid.HidD_GetHidGuid.restype = None

_hid.HidD_GetAttributes.argtypes = [c_void_p, ctypes.POINTER(HIDD_ATTRIBUTES)]
_hid.HidD_GetAttributes.restype = ctypes.c_bool

_hid.HidD_GetPreparsedData.argtypes = [c_void_p, ctypes.POINTER(c_void_p)]
_hid.HidD_GetPreparsedData.restype = ctypes.c_bool

_hid.HidD_FreePreparsedData.argtypes = [c_void_p]
_hid.HidD_FreePreparsedData.restype = ctypes.c_bool

_hid.HidP_GetCaps.argtypes = [c_void_p, ctypes.POINTER(HIDP_CAPS)]
_hid.HidP_GetCaps.restype = c_int

_hid.HidD_SetFeature.argtypes = [c_void_p, c_void_p, c_uint32]
_hid.HidD_SetFeature.restype = ctypes.c_bool

_setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), c_wchar_p, c_void_p, c_uint32]
_setupapi.SetupDiGetClassDevsW.restype = c_void_p

_setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
    c_void_p,
    c_void_p,
    ctypes.POINTER(GUID),
    c_uint32,
    ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
]
_setupapi.SetupDiEnumDeviceInterfaces.restype = ctypes.c_bool

_setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
    c_void_p,
    ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
    c_void_p,
    c_uint32,
    ctypes.POINTER(c_uint32),
    c_void_p,
]
_setupapi.SetupDiGetDeviceInterfaceDetailW.restype = ctypes.c_bool

_setupapi.SetupDiDestroyDeviceInfoList.argtypes = [c_void_p]
_setupapi.SetupDiDestroyDeviceInfoList.restype = ctypes.c_bool

_kernel32.CreateFileW.argtypes = [
    c_wchar_p,
    c_uint32,
    c_uint32,
    c_void_p,
    c_uint32,
    c_uint32,
    c_void_p,
]
_kernel32.CreateFileW.restype = c_void_p

_kernel32.CloseHandle.argtypes = [c_void_p]
_kernel32.CloseHandle.restype = ctypes.c_bool


def open_hid_handle(path: str) -> c_void_p | None:
    handle = _kernel32.CreateFileW(
        path,
        GENERIC_READ | GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None,
        OPEN_EXISTING,
        0,
        None,
    )
    if not handle or handle == INVALID_HANDLE_VALUE:
        return None
    return handle


def close_hid_handle(handle: c_void_p | None) -> None:
    if handle and handle != INVALID_HANDLE_VALUE:
        _kernel32.CloseHandle(handle)


def send_feature_report(handle: c_void_p, report: bytes) -> bool:
    buf = (ctypes.c_ubyte * len(report))(*report)
    return bool(_hid.HidD_SetFeature(handle, ctypes.byref(buf), len(report)))


def _resolve_interface_path(dev_info: c_void_p, if_data: SP_DEVICE_INTERFACE_DATA) -> str | None:
    req_size = c_uint32(0)
    _setupapi.SetupDiGetDeviceInterfaceDetailW(
        dev_info, ctypes.byref(if_data), None, 0, ctypes.byref(req_size), None
    )
    if req_size.value == 0 or req_size.value > ctypes.sizeof(SP_DEVICE_INTERFACE_DETAIL_DATA_W):
        return None

    detail = SP_DEVICE_INTERFACE_DETAIL_DATA_W()
    detail.cbSize = 8 if ctypes.sizeof(c_void_p) == 8 else 6
    ok = _setupapi.SetupDiGetDeviceInterfaceDetailW(
        dev_info, ctypes.byref(if_data), ctypes.byref(detail), req_size.value, None, None
    )
    return detail.DevicePath if ok else None


def _inspect_hid_path(path: str, vendor_id: int) -> tuple[str, int, HIDP_CAPS] | None:
    handle = open_hid_handle(path)
    if handle is None:
        return None
    try:
        attrs = HIDD_ATTRIBUTES()
        attrs.Size = ctypes.sizeof(HIDD_ATTRIBUTES)
        if not _hid.HidD_GetAttributes(handle, ctypes.byref(attrs)) or attrs.VendorID != vendor_id:
            return None

        ppd = c_void_p()
        if not _hid.HidD_GetPreparsedData(handle, ctypes.byref(ppd)):
            return None
        try:
            caps = HIDP_CAPS()
            if _hid.HidP_GetCaps(ppd, ctypes.byref(caps)) >= 0:
                return (path, int(attrs.ProductID), caps)
        finally:
            _hid.HidD_FreePreparsedData(ppd)
    finally:
        close_hid_handle(handle)
    return None


def iter_hid_devices(vendor_id: int) -> Iterator[tuple[str, int, HIDP_CAPS]]:
    """Yields (device_path, product_id, hid_caps) for matching Windows HID interfaces."""
    hid_guid = GUID()
    _hid.HidD_GetHidGuid(ctypes.byref(hid_guid))

    dev_info = _setupapi.SetupDiGetClassDevsW(
        ctypes.byref(hid_guid), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    )
    if not dev_info or dev_info == INVALID_HANDLE_VALUE:
        return

    try:
        idx = 0
        if_data = SP_DEVICE_INTERFACE_DATA()
        if_data.cbSize = ctypes.sizeof(SP_DEVICE_INTERFACE_DATA)

        while _setupapi.SetupDiEnumDeviceInterfaces(
            dev_info, None, ctypes.byref(hid_guid), idx, ctypes.byref(if_data)
        ):
            idx += 1
            path = _resolve_interface_path(dev_info, if_data)
            if path is not None:
                match = _inspect_hid_path(path, vendor_id)
                if match is not None:
                    yield match
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(dev_info)
