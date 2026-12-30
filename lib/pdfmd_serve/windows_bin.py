"""The Windows Shell's ITransferSource.RecycleItem. There is deliberately no delete fallback."""

from __future__ import annotations

import ctypes as c
from contextlib import ExitStack
from uuid import UUID

PTR = c.c_void_p


def guid(value):
    return c.create_string_buffer(UUID(value).bytes_le)


def method(item, index, *types):
    table = c.cast(item, c.POINTER(c.POINTER(PTR))).contents
    return c.WINFUNCTYPE(c.c_long, PTR, *types)(table[index])


def release(item):
    method(item, 2)(item)  # IUnknown.Release


def recycle(handler, item, bin_folder):
    moved = PTR()
    # ITransferSource.RecycleItem, no overwrite and no prompts.
    status = method(handler, 8, PTR, PTR, c.c_uint, PTR)(handler, item, bin_folder, 0, c.byref(moved))
    if moved:
        release(moved)
    # Windows 11 can return 0x00270008 on success. move() also checks that the source is gone.
    return status >= 0 and bool(moved)


def move(path, operation=recycle):
    shell = c.WinDLL("shell32")
    ole = c.WinDLL("ole32")
    if c.windll.kernel32.GetDriveTypeW(path.anchor) != 3:  # fixed local drives only
        return False
    if ole.CoInitializeEx(None, 2) < 0:
        return False
    with ExitStack() as stack:
        stack.callback(ole.CoUninitialize)
        iid = guid("43826d1e-e718-42ee-bc55-a1e261c37bfe")  # IShellItem

        def get(function, *args):
            item = PTR()
            if function(*args, c.byref(item)) < 0 or not item:
                raise OSError("The Shell could not open this item.")
            stack.callback(release, item)
            return item

        try:
            parent = get(shell.SHCreateItemFromParsingName, str(path.parent), None, iid)
            item = get(shell.SHCreateItemFromParsingName, str(path), None, iid)
            bin_folder = get(shell.SHGetKnownFolderItem, guid("B7534046-3ECB-4C18-BE4E-64CD4CB7D6AC"), 0, None, iid)
            bind = method(parent, 3, PTR, PTR, PTR, PTR)  # IShellItem.BindToHandler
            handler = get(bind, parent, None, guid("d5e346a1-f753-4932-b403-4574800e2498"),
                          guid("00adb003-bde9-45c6-8e29-d09f9353e108"))
            return operation(handler, item, bin_folder) and not path.exists()
        except OSError:
            return False
