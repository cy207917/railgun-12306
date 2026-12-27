# -*- coding: utf-8 -*-
"""日历浮层 + 起售列的回归测试。

背景：日历最早是 Toplevel + overrideredirect + transient + topmost，
在 Windows 上会被压到主窗口底下——窗口确实存在（viewable=1），
但鼠标点过去命中的还是主窗口控件，用户看到的是「打不开 / 闪一下就没」。
后来改成画在主窗口内部的 Frame（place 到日期框下面），坐标全在客户区。

这个脚本盯住回归点：
  1. 浮层能开、能翻月、点格子回填并自动关闭；
  2. 点浮层外面会收起、点「日历」按钮不会收起（bind_all 回调晚于控件
     class 绑定，必须把按钮本身排除，否则刚开的浮层被立刻关掉）；
  3. Esc 收起；
  4. _sale_text / _seat_text 的各个分支；
  5. 真查一个未开售日 + 一个已开售日，验证表格里「起售」列的标签。

用法：
    python _ref/picker_test.py
报告写 _ref/picker_report.txt。
"""
import os
import sys
import time
import traceback
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import gui  # noqa: E402
import grab  # noqa: E402

OUT = open(os.path.join(HERE, "picker_report.txt"), "w", encoding="utf-8")
FAIL = []
WARN = []


def say(*a):
    print(*a, file=OUT)
    OUT.flush()


def check(cond, label, detail=""):
    if cond:
        say(f"  [ok] {label}")
    else:
        FAIL.append(label)
        say(f"  [FAIL] {label}  {detail}")
    return cond


def pump(app, seconds=0.4):
    """让 Tk 处理一会儿事件。"""
    end = time.time() + seconds
    while time.time() < end:
        app.update()
        time.sleep(0.02)


def day_buttons(picker):
    """浮层里可点的日期按钮（tk.Button，排除星期表头和空格 Label）。"""
    out = []
    for child in picker._grid.winfo_children():
        try:
            if child.winfo_class() == "Button":
                out.append(child)
        except tk.TclError:
            continue
    return out


def test_picker_mechanics(app):
    say("\n=== 1. 浮层开关 ===")
    app.day.delete(0, "end")
    app.day.insert(0, date.today().isoformat())
    app.update()
    pump(app)

    app._open_picker()
    pump(app)
    p = app._picker
    check(p is not None and p.is_open(), "浮层能打开")
    check(p is not None and p.winfo_ismapped(), "浮层可见(ismapped)")

    # 浮层必须是主窗口的内部 Frame，不是 Toplevel
    check(p is not None and isinstance(p, gui.DatePicker)
          and not isinstance(p, gui.tk.Toplevel),
          "浮层是主窗口内部 Frame（不是 Toplevel）")

    # 坐标必须在主窗口客户区内
    if p is not None:
        mx = app.winfo_rootx()
        my = app.winfo_rooty()
        px = p.winfo_rootx() - mx
        py = p.winfo_rooty() - my
        inside = (0 <= px <= app.winfo_width()
                  and 0 <= py <= app.winfo_height())
        check(inside, "浮层落在主窗口客户区内",
              f"px={px} py={py} master={app.winfo_width()}x{app.winfo_height()}")

    say("\n=== 2. 翻月 ===")
    if p is not None:
        y0, m0 = p._year, p._month
        p._next_month()
        pump(app, 0.2)
        check((p._year, p._month) != (y0, m0), "下一月生效",
              f"{y0}-{m0} -> {p._year}-{p._month}")
        p._prev_month()
        pump(app, 0.2)
        check((p._year, p._month) == (y0, m0), "上一月回到原处",
              f"-> {p._year}-{p._month}")

    say("\n=== 3. 点格子回填并自动关闭 ===")
    if p is not None:
        btns = day_buttons(p)
        say(f"  [?] 可点日期按钮 {len(btns)} 个")
        target = None
        for b in btns:
            t = b.cget("text")
            if t and t.isdigit() and int(t) != date.today().day:
                target = b
                break
        if target is None and btns:
            target = btns[0]
        if target is not None:
            want = target.cget("text")
            before = app.day.get()
            target.invoke()
            pump(app, 0.3)
            after = app.day.get()
            check(after != before, "点格子后日期框变了", f"{before} -> {after}")
            check(after.endswith(f"-{int(want):02d}"), "回填的是点的那一天",
                  f"点了 {want}，框里是 {after}")
            check(app._picker is None or not app._picker.is_open(),
                  "选完浮层自动关闭")
        else:
            FAIL.append("找不到可点的日期按钮")

    say("\n=== 4. 点外面收起 / 点日历按钮不收起 ===")
    app._open_picker()
    pump(app)
    check(app._picker is not None and app._picker.is_open(), "重新打开浮层")
    # 点日志区（主窗口内的普通控件）→ 应该收起
    app.log.event_generate("<Button-1>", x=10, y=10)
    pump(app, 0.3)
    check(app._picker is None or not app._picker.is_open(),
          "点浮层外面会收起")
    # 点「日历」按钮 → 不能被 bind_all 立刻关掉
    app._open_picker()
    pump(app)
    app.btn_picker.event_generate("<Button-1>", x=3, y=3)
    pump(app, 0.3)
    check(app._picker is not None and app._picker.is_open(),
          "点「日历」按钮不会把刚开的浮层关掉")
    # 再点一次别的控件 → 这次应该收起
    app.log.event_generate("<Button-1>", x=10, y=10)
    pump(app, 0.3)
    check(app._picker is None or not app._picker.is_open(),
          "点别处之后浮层收起")

    say("\n=== 5. Esc 收起 ===")
    app._open_picker()
    pump(app)
    app.event_generate("<Escape>")
    pump(app, 0.3)
    check(app._picker is None or not app._picker.is_open(), "Esc 收起浮层")

    say("\n=== 6. contains_point ===")
    app._open_picker()
    pump(app)
    p = app._picker
    inside = p.contains_point(p.winfo_rootx() + 5, p.winfo_rooty() + 5)
    outside = p.contains_point(p.winfo_rootx() - 200, p.winfo_rooty() - 200)
    check(inside, "contains_point 认得出浮层内部")
    check(not outside, "contains_point 认得出浮层外部")
    app._close_picker()
    pump(app, 0.2)


def test_sale_seat_text():
    say("\n=== 7. _sale_text / _seat_text 分支 ===")
    S, T = gui.App._sale_text, gui.App._seat_text

    FUT = f"{datetime.now() + timedelta(hours=1):%Y%m%d%H%M}"
    PAST = "202001010000"
    check(S({"can_buy": "IS_TIME_NOT_BUY", "sale_time": FUT,
             "btn": "14点45分起售"}) == f"{FUT[8:10]}:{FUT[10:12]} 起售",
          "未开售（sale_time 指向未来）→ HH:MM 起售")
    check(S({"can_buy": "IS_TIME_NOT_BUY", "sale_time": PAST,
             "btn": "14点45分起售"}) == "",
          "sale_time 已过去 → 开了售，该列留空")
    check(S({"can_buy": "Y", "sale_time": FUT,
             "btn": "14点45分起售"}) == "",
          "已开售 → 该列留空")
    check(S({"can_buy": "IS_TIME_NOT_BUY", "sale_time": "",
             "btn": "列车运行图调整,暂停发售"}) == "列车运行图调整,暂停发售",
          "sale_time 空 + 停售文案 → 显示原文")
    check(S({"can_buy": "IS_TIME_NOT_BUY", "sale_time": "", "btn": ""})
          == "未开售", "啥都没有但没开售 → 未开售")

    check(T("*") == "未开售", "'*' → 未开售")
    check(T("") == "无", "空串 → 无")
    check(T(None) == "无", "None → 无")
    check(T("有") == "有", "'有' → 有")
    check(T("12") == "12", "数字原样")


def test_real_query(app):
    """真查未开售日 + 已开售日，验表格标签。"""
    say("\n=== 8. 真查询：起售列标签 ===")
    try:
        sess = app._get_session()
        stn = app.stations
    except Exception as e:                                   # noqa: BLE001
        WARN.append(f"拿不到 session/站名库: {e}")
        say(f"  [warn] 拿不到 session/站名库: {e}")
        return

    today = date.today()
    cases = [(today + timedelta(days=14), "未开售日"),
             (today + timedelta(days=1), "已开售日")]
    for day, label in cases:
        try:
            rows = grab.query_once(sess, stn, "BJP", "SHH", day.isoformat())
        except Exception as e:                               # noqa: BLE001
            WARN.append(f"{label} 查询失败: {e}")
            say(f"  [warn] {label} 查询失败: {e}")
            continue
        say(f"  [?] {label} {day} → {len(rows)} 趟")
        if not rows:
            WARN.append(f"{label} 没查到车次")
            continue
        unsold = [r for r in rows if grab.sale_status(r) != "on"]
        sold = [r for r in rows if grab.sale_status(r) == "on"]
        say(f"     未开售 {len(unsold)} / 已开售 {len(sold)}")
        for r in unsold[:3]:
            txt = gui.App._sale_text(r)
            # 未开售行这一列必须有内容：要么是 sale_time 算出来的
            # 「HH:MM 起售」，要么退回 btn 原文（例如「列车运行图调整,暂停发售」）
            ok = bool(txt) and ("起售" in txt or txt == r.get("btn"))
            check(ok, f"未开售行起售列有内容（{r['code']}）",
                  f"{txt!r} btn={r.get('btn')!r} sale_time={r.get('sale_time')!r}")
            check(grab.want_seats(r, ["O"]) == [],
                  f"未开售行不会被误判成有票（{r['code']}）")
        for r in sold[:3]:
            check(gui.App._sale_text(r) == "",
                  f"已开售行起售列留空（{r['code']}）")


def main():
    app = gui.App()
    app.update()
    pump(app, 1.0)
    try:
        test_picker_mechanics(app)
        test_sale_seat_text()
        test_real_query(app)
    except Exception:                                       # noqa: BLE001
        traceback.print_exc(file=OUT)
        OUT.flush()
        FAIL.append("脚本自身异常")
    finally:
        try:
            app.destroy()
        except Exception:                                   # noqa: BLE001
            pass
    say(f"\n== WARN: {WARN if WARN else 'none'}")
    say(f"== FAILS: {FAIL if FAIL else 'none'}")
    OUT.close()
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
