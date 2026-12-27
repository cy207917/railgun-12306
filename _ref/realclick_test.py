# -*- coding: utf-8 -*-
"""真鼠标点击回归测试（ctypes user32.mouse_event）。

为什么不用 event_generate：
    Tk 的 event_generate 是合成事件，不带指针位置，也不走 Windows 的
    命中测试链路——它能触发控件自己的绑定，但**测不出「窗口被压在
    主窗口底下」这类 z 序问题**。之前那个 bug 就是：日历 Toplevel
    确实创建了（viewable=1、ismapped=1），但鼠标点过去命中的还是
    主窗口的控件，用户看到的是「打不开 / 闪一下就没」。
    只有真鼠标点屏幕坐标才暴露得了。

两个必须处理的现实问题（踩过）：
  1. **前台窗口不一定是我们的**。这个机器上常驻一个全屏的 Minecraft，
     SetForegroundWindow 会被系统拒绝（Windows 的抢前台限制）。解法是
     AttachThreadInput：把自己的线程临时挂到前台线程的输入队列上，
     再 SetForegroundWindow / BringWindowToTop。
  2. **WindowFromPoint 只做几何命中，不看遮挡**。它返回我们的 TkChild
     并不代表那一点上真的有我们的窗口。所以点之前必须先确认「前台
     窗口是我们」+「该点最上层的窗口属于我们」，否则这次点击会落到
     别的程序上，测试结果毫无意义。
  3. 单次点击可能因为焦点切换丢事件 → 每次点击带重试。

前置：需要真实桌面会话（远程桌面也行，但不能是纯 headless）。
     窗口会被拉到屏幕左上角再点，测试期间别抢鼠标。

用法：
    python _ref/realclick_test.py
报告写 _ref/realclick_report.txt。
"""
import ctypes
import ctypes.wintypes
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

# gui.App 构造时会把 sys.stdout / sys.stderr 换成往队列塞消息的 sink
# （gui.py:_patch_grab_log），所以先把真正的 stdout 存下来，报告写文件。
import gui  # noqa: E402

OUT = open(os.path.join(HERE, "realclick_report.txt"), "w", encoding="utf-8")
FAIL = []

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
user32.SetProcessDPIAware()

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
HWND_TOPMOST = -1
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001


def say(*a):
    print(*a, file=OUT)
    OUT.flush()


def check(cond, label, detail=""):
    if cond:
        say(f"  [ok] {label}")
    else:
        FAIL.append(label)
        say(f"  [FAIL] {label}  {detail}")
    return bool(cond)


def pump(app, seconds=0.5):
    end = time.time() + seconds
    while time.time() < end:
        app.update()
        time.sleep(0.02)


def wtext(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(int(hwnd), buf, 512)
    return buf.value


def wclass(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(int(hwnd), buf, 256)
    return buf.value


def pid_of(hwnd):
    pid = ctypes.c_ulong()
    user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
    return pid.value


def steal_foreground(hwnd):
    """把自己的窗口抢成前台。

    Windows 不允许后台进程直接 SetForegroundWindow；AttachThreadInput
    把两个线程的输入队列接起来之后就可以。返回是否成功。
    """
    fg = int(user32.GetForegroundWindow())
    fg_thread = int(user32.GetWindowThreadProcessId(fg, None))
    cur_thread = int(kernel32.GetCurrentThreadId())
    attached = False
    try:
        attached = bool(user32.AttachThreadInput(cur_thread, fg_thread, True))
    except Exception:                                       # noqa: BLE001
        attached = False
    try:
        user32.ShowWindow(int(hwnd), 9)                     # SW_RESTORE
        user32.SetWindowPos(int(hwnd), HWND_TOPMOST, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE)
        user32.BringWindowToTop(int(hwnd))
        user32.SetForegroundWindow(int(hwnd))
        user32.SetActiveWindow(int(hwnd))
    finally:
        if attached:
            user32.AttachThreadInput(cur_thread, fg_thread, False)
    return attached


def top_window_at(x, y):
    return int(user32.WindowFromPoint(
        ctypes.wintypes.POINT(int(x), int(y))))


def real_click(x, y):
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.15)
    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.08)
    user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    time.sleep(0.15)


def center_of(widget):
    widget.update_idletasks()
    x = widget.winfo_rootx() + widget.winfo_width() // 2
    y = widget.winfo_rooty() + widget.winfo_height() // 2
    return x, y


def click_and_wait(app, widget, predicate, tries=3):
    """真点 widget，直到 predicate() 为真（或用尽次数）。

    单次点击可能因为抢前台/焦点切换丢事件，所以带重试。
    """
    bx, by = center_of(widget)
    last = None
    for i in range(tries):
        steal_foreground(int(user32.GetAncestor(int(app.winfo_id()), 2)))
        pump(app, 0.25)
        top = top_window_at(bx, by)
        last = (top, wclass(top), pid_of(top))
        if pid_of(top) != os.getpid():
            say(f"  [?] 第 {i + 1} 次点击前，该点最上层窗口是 "
                f"{wclass(top)!r} pid={pid_of(top)}（不是我们），重新抢前台")
            continue
        real_click(bx, by)
        pump(app, 0.6)
        if predicate():
            return True, last
    return False, last


def main():
    app = gui.App()
    try:
        app.geometry("1040x760+0+0")
    except Exception:                                       # noqa: BLE001
        pass
    app.update()
    pump(app, 1.0)

    mypid = os.getpid()
    root_hwnd = int(user32.GetAncestor(int(app.winfo_id()), 2))
    say(f"我们的窗口 hwnd={root_hwnd} pid={mypid} "
        f"title={wtext(root_hwnd)!r}")
    say(f"当前前台窗口: {wtext(int(user32.GetForegroundWindow()))!r} "
        f"class={wclass(int(user32.GetForegroundWindow()))!r}")

    try:
        # ---- 1. 点「日历」按钮，浮层必须真的开出来
        say("\n=== 1. 真点「日历」按钮 ===")
        bx, by = center_of(app.btn_picker)
        say(f"  [?] 按钮屏幕坐标 ({bx}, {by})")
        ok, last = click_and_wait(
            app, app.btn_picker,
            lambda: app._picker is not None and app._picker.is_open())
        check(ok, "真点日历按钮后浮层开着",
              f"该点最上层窗口={last}")
        if app._picker is None or not app._picker.is_open():
            app.destroy()
            return 1
        p = app._picker

        # ---- 2. 浮层上的坐标处，祖先窗口必须是主窗口
        say("\n=== 2. 浮层是主窗口内部 Frame（原生层验证）===")
        px, py = p.winfo_rootx() + 12, p.winfo_rooty() + 12
        hwnd = top_window_at(px, py)
        root = int(user32.GetAncestor(hwnd, 2))
        say(f"  [?] 点到 hwnd={hwnd} root={root} class={wclass(hwnd)!r} "
            f"pid={pid_of(hwnd)}")
        check(int(root) == int(root_hwnd),
              "浮层上的点命中的是主窗口 HWND（不是被压在底下）",
              f"root={root} != {root_hwnd}")

        # ---- 3. 真点一个日期格子：日期框必须变、浮层必须自动关
        say("\n=== 3. 真点日期格子 ===")
        before = app.day.get()
        btns = [c for c in p._grid.winfo_children()
                if c.winfo_class() == "Button"]
        say(f"  [?] 可点格子 {len(btns)} 个")
        target = None
        for b in btns:
            t = b.cget("text")
            if t and t.isdigit():
                target = b
                break
        check(target is not None, "找到可点的日期格子")
        if target is not None:
            gx, gy = center_of(target)
            day_text = target.cget("text")
            say(f"  [?] 格子 '{day_text}' 屏幕坐标 ({gx}, {gy})")
            ok, last = click_and_wait(
                app, target,
                lambda: app.day.get() != before, tries=3)
            after = app.day.get()
            check(after != before, "真点格子后日期框变了", f"{before} -> {after}")
            check(after.endswith(f"-{int(day_text):02d}"),
                  "回填的是点中的那一天", f"{after}")
            check(app._picker is None or not app._picker.is_open(),
                  "选完浮层自动关闭")

        # ---- 4. 再开一次，真点外面（日志区）应收起
        say("\n=== 4. 真点浮层外面 ===")
        ok, _ = click_and_wait(app, app.btn_picker,
                               lambda: app._picker is not None
                               and app._picker.is_open())
        check(ok, "重新打开浮层")
        ok, _ = click_and_wait(
            app, app.log,
            lambda: app._picker is None or not app._picker.is_open())
        check(ok, "真点浮层外面会收起")

        # ---- 5. 再开一次，真点「日历」按钮本身不应被立刻关掉
        say("\n=== 5. 真点「日历」按钮不应自关 ===")
        ok, _ = click_and_wait(app, app.btn_picker,
                               lambda: app._picker is not None
                               and app._picker.is_open())
        check(ok, "点日历按钮后浮层仍开着（bind_all 没有误伤）")
        if app._picker is not None:
            ok, _ = click_and_wait(
                app, app.log,
                lambda: app._picker is None or not app._picker.is_open())
            check(ok, "随后点别处能正常收起")

        # ---- 6. 日历浮层不越出主窗口
        say("\n=== 6. 浮层不越出主窗口 ===")
        app._open_picker()
        pump(app, 0.5)
        p = app._picker
        if p is not None:
            x = p.winfo_rootx() - app.winfo_rootx()
            y = p.winfo_rooty() - app.winfo_rooty()
            w, h = p.winfo_width(), p.winfo_height()
            check(x >= 0 and y >= 0 and x + w <= app.winfo_width()
                  and y + h <= app.winfo_height(),
                  "浮层完全落在主窗口内",
                  f"rect=({x},{y},{w},{h}) master={app.winfo_width()}x"
                  f"{app.winfo_height()}")

    except Exception:                                       # noqa: BLE001
        traceback.print_exc(file=OUT)
        OUT.flush()
        FAIL.append("脚本自身异常")
    finally:
        try:
            app.destroy()
        except Exception:                                   # noqa: BLE001
            pass

    say(f"\n== FAILS: {FAIL if FAIL else 'none'}")
    OUT.close()
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
