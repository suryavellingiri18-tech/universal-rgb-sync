import ctypes
from ctypes import c_int, c_ssize_t, c_uint32, c_void_p, c_wchar_p


class CHOOSECOLORW(ctypes.Structure):
    _fields_ = [
        ("lStructSize", c_uint32),
        ("hwndOwner", c_void_p),
        ("hInstance", c_void_p),
        ("rgbResult", c_uint32),
        ("lpCustColors", ctypes.POINTER(c_uint32 * 16)),
        ("Flags", c_uint32),
        ("lCustData", c_ssize_t),
        ("lpfnHook", c_void_p),
        ("lpTemplateName", c_wchar_p),
    ]


def open_native_color_picker(
    initial_rgb: tuple[int, int, int],
    swatches: list[int] | None = None,
) -> tuple[tuple[int, int, int] | None, list[int]]:
    """Opens Windows ChooseColorW dialog and returns (rgb_or_None, swatches)."""
    CC_RGBINIT = 0x00000001
    CC_FULLOPEN = 0x00000002

    r0, g0, b0 = (max(0, min(255, int(c))) for c in initial_rgb)
    init_colorref = r0 | (g0 << 8) | (b0 << 16)

    swatch_arr = (c_uint32 * 16)()
    if swatches and len(swatches) == 16:
        for i, val in enumerate(swatches):
            swatch_arr[i] = int(val) & 0xFFFFFF
    else:
        for i in range(16):
            swatch_arr[i] = 0xFFFFFF

    cc = CHOOSECOLORW()
    cc.lStructSize = ctypes.sizeof(CHOOSECOLORW)
    cc.hwndOwner = None
    cc.hInstance = None
    cc.rgbResult = init_colorref
    cc.lpCustColors = ctypes.pointer(swatch_arr)
    cc.Flags = CC_RGBINIT | CC_FULLOPEN
    cc.lCustData = 0
    cc.lpfnHook = None
    cc.lpTemplateName = None

    comdlg32 = ctypes.windll.comdlg32
    comdlg32.ChooseColorW.argtypes = [ctypes.POINTER(CHOOSECOLORW)]
    comdlg32.ChooseColorW.restype = c_int

    accepted = bool(comdlg32.ChooseColorW(ctypes.byref(cc)))
    updated_swatches = [int(swatch_arr[i]) for i in range(16)]

    if accepted:
        res = int(cc.rgbResult)
        picked = (res & 0xFF, (res >> 8) & 0xFF, (res >> 16) & 0xFF)
        return (picked, updated_swatches)

    return (None, updated_swatches)
