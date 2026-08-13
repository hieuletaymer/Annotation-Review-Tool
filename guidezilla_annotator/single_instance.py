from __future__ import annotations

import os


APP_MUTEX_NAME = r"Local\Taymer.AnnotationReview.SingleInstance"
APP_WINDOW_TITLE_PREFIX = "Annotation Review "
ERROR_ALREADY_EXISTS = 183


class SingleInstanceGuard:
    """Own a Windows mutex for the lifetime of one application process."""

    def __init__(self, name: str = APP_MUTEX_NAME) -> None:
        self.name = name
        self._handle: object | None = None
        self._portable_acquired = False

    @property
    def acquired(self) -> bool:
        return self._handle is not None or self._portable_acquired

    def acquire(self) -> bool:
        if self.acquired:
            return True
        if os.name != "nt":
            self._portable_acquired = True
            return True

        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_mutex = kernel32.CreateMutexW
        create_mutex.argtypes = (
            wintypes.LPVOID,
            wintypes.BOOL,
            wintypes.LPCWSTR,
        )
        create_mutex.restype = wintypes.HANDLE
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = (wintypes.HANDLE,)
        close_handle.restype = wintypes.BOOL

        ctypes.set_last_error(0)
        handle = create_mutex(None, False, self.name)
        error_code = ctypes.get_last_error()
        if not handle:
            raise ctypes.WinError(error_code)
        if error_code == ERROR_ALREADY_EXISTS:
            close_handle(handle)
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        if self._handle is not None and os.name == "nt":
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            close_handle = kernel32.CloseHandle
            close_handle.argtypes = (wintypes.HANDLE,)
            close_handle.restype = wintypes.BOOL
            close_handle(self._handle)
        self._handle = None
        self._portable_acquired = False

    def __enter__(self) -> SingleInstanceGuard:
        self.acquire()
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.release()


def _restore_existing_window() -> bool:
    if os.name != "nt":
        return False

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_callback = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HWND,
        wintypes.LPARAM,
    )
    enum_windows = user32.EnumWindows
    enum_windows.argtypes = (enum_callback, wintypes.LPARAM)
    enum_windows.restype = wintypes.BOOL
    is_window_visible = user32.IsWindowVisible
    is_window_visible.argtypes = (wintypes.HWND,)
    is_window_visible.restype = wintypes.BOOL
    get_window_text_length = user32.GetWindowTextLengthW
    get_window_text_length.argtypes = (wintypes.HWND,)
    get_window_text_length.restype = ctypes.c_int
    get_window_text = user32.GetWindowTextW
    get_window_text.argtypes = (
        wintypes.HWND,
        wintypes.LPWSTR,
        ctypes.c_int,
    )
    get_window_text.restype = ctypes.c_int
    show_window = user32.ShowWindow
    show_window.argtypes = (wintypes.HWND, ctypes.c_int)
    show_window.restype = wintypes.BOOL
    set_foreground_window = user32.SetForegroundWindow
    set_foreground_window.argtypes = (wintypes.HWND,)
    set_foreground_window.restype = wintypes.BOOL
    matching_window: list[int] = []

    @enum_callback
    def visit_window(window: int, _parameter: int) -> bool:
        if not is_window_visible(window):
            return True
        length = get_window_text_length(window)
        if length <= 0:
            return True
        title = ctypes.create_unicode_buffer(length + 1)
        get_window_text(window, title, len(title))
        if title.value.startswith(APP_WINDOW_TITLE_PREFIX):
            matching_window.append(window)
            return False
        return True

    enum_windows(visit_window, 0)
    if not matching_window:
        return False
    window = matching_window[0]
    show_window(window, 9)  # SW_RESTORE
    set_foreground_window(window)
    return True


def notify_already_running() -> None:
    """Notify the second launch, then restore the existing app if possible."""
    if os.name != "nt":
        return

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    message_box = user32.MessageBoxW
    message_box.argtypes = (
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.UINT,
    )
    message_box.restype = ctypes.c_int
    message_box(
        None,
        "Annotation Review is already running.\n\n"
        "Please continue in the existing application window.",
        "Annotation Review",
        0x00000040 | 0x00010000,  # MB_ICONINFORMATION | MB_SETFOREGROUND
    )
    _restore_existing_window()
