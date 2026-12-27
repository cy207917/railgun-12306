# -*- coding: utf-8 -*-
"""GUI 冒烟测试：不进 mainloop，手动 pump 事件，把每个按钮的真实路径跑一遍。

注意：App() 会把 sys.stdout/sys.stderr 换成界面日志 sink，
所以测试报告全部写进 _ref/smoke_report.txt，不能靠管道拿。
"""
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import gui  # noqa: E402

OUT = open(os.path.join(HERE, "smoke_report.txt"), "w", encoding="utf-8")


def say(*a):
    print(*a, file=OUT)
    OUT.flush()


FAIL = []


def wait_until(app, pred, timeout, label):
    end = time.time() + timeout
    while time.time() < end:
        app.update()
        time.sleep(0.02)
        if pred():
            return True
    FAIL.append(f"超时: {label}")
    return False


class _Key:
    """伪造一个 <KeyRelease> 事件对象给 StationEntry._on_key 用。"""

    def __init__(self, widget, keysym="a"):
        self.widget = widget
        self.keysym = keysym
        self.char = keysym


def main():
    app = gui.App()
    app.update()
    say("window:", app.winfo_width(), "x", app.winfo_height())

    # 1) 站名库异步加载
    if wait_until(app, lambda: app.stations is not None, 30, "站名库加载"):
        say("[ok] stations:", len(app.stations.by_code))
    else:
        say("[FAIL] 站名库没加载完")

    # 2) 站名自动补全
    app.frm.insert(0, "上海")
    app.frm._on_key(_Key(app.frm))
    cands = list(app.frm._list.get(0, "end")) if app.frm._list else []
    say("[?] autocomplete 上海 ->", cands[:5], f"({len(cands)} 条)")

    # 3) 参数收集与校验
    app.frm.delete(0, "end")
    app.frm.insert(0, "上海虹桥")
    app.to.delete(0, "end")
    app.to.insert(0, "北京南")
    app.day.delete(0, "end")
    app.day.insert(0, "2026-12-28")
    try:
        p = app._collect()
        say("[ok] collect:", p["f_code"], p["t_code"], p["seats"],
            "interval", p["interval"], "duration", p["duration"])
    except ValueError as e:
        FAIL.append(f"_collect: {e}")
        say("[FAIL] collect:", e)

    # 3b) 反例：日期写错必须被拦下，且不崩
    app.day.delete(0, "end")
    app.day.insert(0, "2026-13-45")
    try:
        app._collect()
        FAIL.append("非法日期没被拦下")
        say("[FAIL] 非法日期通过了校验")
    except ValueError as e:
        say("[ok] 非法日期被拦下:", e)
    app.day.delete(0, "end")
    app.day.insert(0, "2026-12-28")

    # 3c) 反例：站名不存在
    app.frm.delete(0, "end")
    app.frm.insert(0, "不存在站XYZ")
    try:
        app._collect()
        FAIL.append("未知站名没被拦下")
        say("[FAIL] 未知站名通过了校验")
    except ValueError as e:
        say("[ok] 未知站名被拦下:", e)
    app.frm.delete(0, "end")
    app.frm.insert(0, "上海虹桥")

    # 4) 查余票
    app.on_query()
    if wait_until(app, lambda: len(app.table.get_children()) > 0, 60, "查余票"):
        rows = app.table.get_children()
        say("[ok] rows:", len(rows),
            "first:", app.table.item(rows[0], "values"))
    else:
        say("[FAIL] 查余票无结果（网络或该日无车次）")

    # 5) dry-run 抢票（15 秒）
    app.dry_run.set(True)
    app.on_grab()
    wait_until(app, lambda: not app.busy, 90, "dry-run")
    say("[?] dry-run 结束 · progress:", app.prog_label.cget("text"),
        "· status:", app.status.cget("text"))

    # 6) 停止按钮：开一个长任务，中途打断
    app.duration.set(600)
    app.dry_run.set(True)
    app.on_grab()
    time.sleep(2)
    app.update()
    busy_before = app.busy
    app.on_stop()
    ok = wait_until(app, lambda: not app.busy, 30, "停止按钮")
    say("[ok] 停止按钮:" if ok else "[FAIL] 停止按钮:",
        "busy_before", busy_before, "-> stopped", ok)

    # 7) 二维码窗口能建起来（不真扫码）
    app._show_qr(os.path.join(os.path.dirname(HERE), "qr_login.png"))
    app.update()
    say("[?] qr win:", app._qr_win is not None,
        "img:", app._qr_img is not None,
        app._qr_img.width() if app._qr_img else "-")
    app.q.put(("qr_close",))
    app.update()
    say("[?] qr closed:", app._qr_win is None)

    log_text = app.log.get("1.0", "end").strip().splitlines()
    say("[?] log lines:", len(log_text))
    for line in log_text[-15:]:
        say("   ", line)

    app.destroy()
    say("\n== FAILS:", FAIL if FAIL else "none")
    OUT.close()
    return 1 if FAIL else 0


if __name__ == "__main__":
    try:
        rc = main()
    except Exception:
        traceback.print_exc(file=OUT)
        OUT.flush()
        OUT.close()
        rc = 1
    sys.exit(rc)
