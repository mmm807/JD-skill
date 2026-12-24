"""Windows 高速 GUI 操作助手（毫秒级，替代逐条 agent-desktop 调用）。

依赖: pywin32, Pillow
用法:
    python fast_gui.py actions.json

actions.json 示例:
[
  {"op": "focus",  "title": "JDPaint"},
  {"op": "click",  "x": 164, "y": 615},
  {"op": "double", "x": 400, "y": 700},
  {"op": "drag",   "x1": 100, "y1": 200, "x2": 600, "y2": 900},
  {"op": "key",    "combo": "ctrl+a"},
  {"op": "type",   "text": "BCX2"},
  {"op": "shot",   "path": "C:/tmp/screen.png"},
  {"op": "wait",   "ms": 300}
]

坐标是屏幕绝对像素。DPI 缩放时以精雕状态栏坐标为准。
"""
import json
import sys
import time
from pathlib import Path

import win32api
import win32clipboard
import win32con
import win32gui
from PIL import ImageGrab

VK = {
    "ctrl": win32con.VK_CONTROL, "shift": win32con.VK_SHIFT,
    "alt": win32con.VK_MENU, "enter": win32con.VK_RETURN,
    "esc": win32con.VK_ESCAPE, "tab": win32con.VK_TAB,
    "space": win32con.VK_SPACE, "backspace": win32con.VK_BACK,
    "delete": win32con.VK_DELETE, "up": win32con.VK_UP,
    "down": win32con.VK_DOWN, "left": win32con.VK_LEFT,
    "right": win32con.VK_RIGHT,
}


def click(x, y, button="left", delay=0.02):
    win32api.SetCursorPos((int(x), int(y)))
    down = (win32con.MOUSEEVENTF_LEFTDOWN if button == "left"
            else win32con.MOUSEEVENTF_RIGHTDOWN)
    up = (win32con.MOUSEEVENTF_LEFTUP if button == "left"
          else win32con.MOUSEEVENTF_RIGHTUP)
    win32api.mouse_event(down, 0, 0, 0, 0)
    win32api.mouse_event(up, 0, 0, 0, 0)
    time.sleep(delay)


def double_click(x, y, delay=0.08):
    click(x, y, delay=0.01)
    time.sleep(0.05)
    click(x, y, delay=delay)


def drag(x1, y1, x2, y2, steps=20, hold=0.05):
    win32api.SetCursorPos((int(x1), int(y1)))
    time.sleep(hold)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    for i in range(1, steps + 1):
        win32api.SetCursorPos((int(x1 + (x2 - x1) * i / steps),
                               int(y1 + (y2 - y1) * i / steps)))
        time.sleep(0.008)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    time.sleep(hold)


def key(combo):
    parts = combo.lower().split("+")
    mods = [VK[p] for p in parts[:-1] if p in VK]
    last = parts[-1]
    vk = VK.get(last)
    if vk is None and len(last) == 1:
        vk = ord(last.upper())
    if vk is None:
        raise ValueError(f"未知按键: {last}")
    for m in mods:
        win32api.keybd_event(m, 0, 0, 0)
    win32api.keybd_event(vk, 0, 0, 0)
    win32api.keybd_event(vk, 0, win32con.KEYEVENTF_KEYUP, 0)
    for m in reversed(mods):
        win32api.keybd_event(m, 0, win32con.KEYEVENTF_KEYUP, 0)
    time.sleep(0.03)


def type_text(text):
    """走剪贴板，可输入中文与路径。"""
    win32clipboard.OpenClipboard()
    win32clipboard.EmptyClipboard()
    win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, str(text))
    win32clipboard.CloseClipboard()
    key("ctrl+v")
    time.sleep(0.05)


def focus(title):
    hwnd = win32gui.FindWindow(None, None)
    target = None

    def cb(h, _):
        nonlocal target
        if target is None and win32gui.IsWindowVisible(h):
            t = win32gui.GetWindowText(h)
            if title.lower() in t.lower():
                target = h
        return True

    win32gui.EnumWindows(cb, None)
    if target is None:
        hwnd = win32gui.FindWindow(None, title)
        target = hwnd
    if not target:
        raise RuntimeError(f"找不到窗口: {title}")
    win32gui.ShowWindow(target, win32con.SW_RESTORE)
    win32gui.SetForegroundWindow(target)
    time.sleep(0.3)


def shot(path=None):
    img = ImageGrab.grab()
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        img.save(path)
    return img


def run(actions):
    for i, a in enumerate(actions, 1):
        op = a["op"]
        if op == "click":
            click(a["x"], a["y"], a.get("button", "left"), a.get("delay", 0.02))
        elif op == "double":
            double_click(a["x"], a["y"])
        elif op == "drag":
            drag(a["x1"], a["y1"], a["x2"], a["y2"], a.get("steps", 20))
        elif op == "key":
            key(a["combo"])
        elif op == "type":
            type_text(a["text"])
        elif op == "focus":
            focus(a["title"])
        elif op == "shot":
            shot(a.get("path"))
        elif op == "wait":
            time.sleep(a.get("ms", 100) / 1000.0)
        else:
            raise ValueError(f"第 {i} 步未知 op: {op}")
        print(f"{i:03d} {op} ok")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    run(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
