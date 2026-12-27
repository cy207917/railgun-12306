#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
12306 抢票脚本 —— 图形界面版

复用 grab.py 里全部接口逻辑（站名库、查询、下单链路、cookie 持久化），
GUI 只负责：输入、进度、日志、停止按钮。

线程模型（重要，别改坏）：
  * 所有网络请求都在 worker 线程里跑，主线程永远不阻塞；
  * worker 不碰任何 tk 控件，只往 self.q 里塞元组消息；
  * 主线程每 60ms 排空队列并更新界面（Tk 不是线程安全的，这是硬约束）。

用法:
    pythonw gui.py     # 无控制台窗口（推荐，run.bat 默认走这个）
    python  gui.py     # 带控制台，调试用
"""

import base64
import calendar
import queue
import os
import sys
import threading
import time
import traceback
from datetime import date, datetime, timedelta

try:
    import tkinter as tk
    from tkinter import ttk, font as tkfont
except ImportError:
    sys.stderr.write("缺少 tkinter，用 run_console.bat 走控制台版\n")
    raise SystemExit(1)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import grab  # noqa: E402  接口逻辑全在这里

APP_TITLE = "12306 抢票"

# 席别默认优先级（中文名，对应 grab.SEAT_CHARS 里的 name）
DEFAULT_SEATS = ["二等座", "一等座", "无座"]

SEAT_NAME_TO_CHAR = {v[0]: k for k, v in grab.SEAT_CHARS.items()}

LOG_COLORS = {
    "info": "#3c4043",
    "ok": "#0a7d32",
    "warn": "#a86400",
    "err": "#b00020",
}


# ---------------------------------------------------------------- 站名自动补全

class StationEntry(ttk.Entry):
    """带下拉候选的站名输入框：输两个字就列出包含它的站名。

    12306 的坑是「上海」≠「上海虹桥」，光靠用户记站名不现实，
    所以这里直接从 StationDB 里做子串匹配，选中即填准确站名。
    """

    MAX_HINTS = 8

    def __init__(self, master, db_getter, **kw):
        super().__init__(master, **kw)
        self._db_getter = db_getter
        self._popup = None
        self._list = None
        self.bind("<KeyRelease>", self._on_key)
        self.bind("<Down>", self._on_down)
        self.bind("<Up>", self._on_up)
        self.bind("<Return>", self._on_enter)
        self.bind("<Escape>", lambda e: self._hide())
        self.bind("<FocusOut>", lambda e: self.after(120, self._hide))
        self.bind("<Tab>", lambda e: self._hide())

    # -- 候选列表
    def _candidates(self, text):
        db = self._db_getter()
        if db is None or not text.strip():
            return []
        key = text.strip()
        hits = [n for n in db.by_name if key in n and not n.isascii()]
        # 越短越靠前（"上海" 优先于 "上海虹桥西"），再按长度
        hits.sort(key=lambda n: (len(n), n))
        return hits[:self.MAX_HINTS]

    def _on_key(self, event):
        if event.keysym in ("Down", "Up", "Return", "Escape", "Tab"):
            return
        cands = self._candidates(self.get())
        if not cands:
            self._hide()
            return
        self._show(cands)

    def _show(self, cands):
        if self._popup is None:
            self._popup = tk.Toplevel(self)
            self._popup.overrideredirect(True)
            self._popup.attributes("-topmost", True)
            self._list = tk.Listbox(
                self._popup, activestyle="none", exportselection=False,
                font=self.cget("font"), height=len(cands), width=14,
                relief="solid", borderwidth=1, highlightthickness=0)
            self._list.pack()
            self._list.bind("<ButtonRelease-1>", self._on_click)
        self._list.delete(0, "end")
        for c in cands:
            self._list.insert("end", c)
        self._list.configure(height=len(cands))
        self._popup.deiconify()
        x = self.winfo_rootx()
        y = self.winfo_rooty() + self.winfo_height()
        self._popup.geometry(f"+{x}+{y}")
        self._popup.lift()

    def _hide(self):
        if self._popup is not None:
            self._popup.withdraw()

    def _pick(self, value):
        self.delete(0, "end")
        self.insert(0, value)
        self._hide()
        self.icursor("end")

    def _on_click(self, event):
        sel = self._list.curselection()
        if sel:
            self._pick(self._list.get(sel[0]))

    def _on_down(self, event):
        if self._popup is None or not self._popup.winfo_viewable():
            self._on_key(event)
            return "break"
        sel = self._list.curselection()
        idx = 0 if not sel else min(sel[0] + 1, self._list.size() - 1)
        self._list.selection_clear(0, "end")
        self._list.selection_set(idx)
        return "break"

    def _on_up(self, event):
        if self._popup is None or not self._popup.winfo_viewable():
            return "break"
        sel = self._list.curselection()
        idx = 0 if not sel else max(sel[0] - 1, 0)
        self._list.selection_clear(0, "end")
        self._list.selection_set(idx)
        return "break"

    def _on_enter(self, event):
        sel = self._list.curselection() if self._list else ()
        if self._popup is not None and self._popup.winfo_viewable() and sel:
            self._pick(self._list.get(sel[0]))
            return "break"
        self._hide()
        return None


# ---------------------------------------------------------------- 日历选日期

class DatePicker(tk.Frame):
    """点开弹出的月历，选一天回填到目标 Entry。

    为什么不用 Toplevel：Windows 上 overrideredirect + transient + topmost
    这套组合会把窗口压到主窗口底下——窗口确实创建了（viewable=1），
    但鼠标点过去命中的还是主窗口的控件，用户看到的就是「日历打不开」
    或者「闪一下就没」。原生层验证过：格子的屏幕坐标处，
    WindowFromPoint 的祖先是主窗口 HWND，不是日历 HWND。

    所以直接画成主窗口内部的一个 Frame（place 到日期框下面），
    坐标全在主窗口客户区里，没有跨窗口 z 序问题。

    不用 ttk 的 date picker（标准库没有），自己拼 7 列按钮。
    过去的日期置灰不可点；预售期外（今天+15 天起）标灰但仍可选——
    12306 的预售期会临时调整，脚本不替用户拦，只做提示。
    """

    WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"]
    SALE_DAYS = 15          # 12306 当前预售期，用于置灰提示，不做硬拦截

    def __init__(self, master, target):
        super().__init__(master, bg="#f7f7f7", highlightthickness=1,
                         highlightbackground="#c8c8c8")
        self.target = target
        self._closed = False

        today = date.today()
        try:
            cur = datetime.strptime(target.get().strip(), "%Y-%m-%d").date()
        except ValueError:
            cur = today
        self._year, self._month = cur.year, cur.month
        self._today = today
        self._sale_end = today + timedelta(days=self.SALE_DAYS - 1)

        self._head = tk.Frame(self, bg="#f7f7f7")
        self._head.pack(fill="x")
        tk.Button(self._head, text="‹", width=3, relief="flat", bd=0,
                  bg="#f7f7f7", activebackground="#e3e8f0",
                  command=self._prev_month).pack(side="left")
        self._title = tk.Label(self._head, anchor="center", width=16,
                               bg="#f7f7f7", fg="#222222")
        self._title.pack(side="left", fill="x", expand=True)
        tk.Button(self._head, text="›", width=3, relief="flat", bd=0,
                  bg="#f7f7f7", activebackground="#e3e8f0",
                  command=self._next_month).pack(side="left")

        self._grid = tk.Frame(self, bg="#f7f7f7")
        self._grid.pack()
        for i, w in enumerate(self.WEEKDAYS):
            tk.Label(self._grid, text=w, width=4, anchor="center",
                     bg="#f7f7f7", fg="#666666").grid(row=0, column=i)

        self._foot = tk.Frame(self, bg="#f7f7f7")
        self._foot.pack(fill="x")
        tk.Button(self._foot, text="今天", width=6, relief="flat", bd=0,
                  bg="#f7f7f7", activebackground="#e3e8f0",
                  command=lambda: self._pick(self._today)).pack(side="left")
        tk.Button(self._foot, text="明天", width=6, relief="flat", bd=0,
                  bg="#f7f7f7", activebackground="#e3e8f0",
                  command=lambda: self._pick(
                      self._today + timedelta(days=1))).pack(side="left")
        tk.Button(self._foot, text="预售期末", width=9, relief="flat", bd=0,
                  bg="#f7f7f7", activebackground="#e3e8f0",
                  command=lambda: self._pick(self._sale_end)).pack(side="left")
        tk.Button(self._foot, text="关闭", width=6, relief="flat", bd=0,
                  bg="#f7f7f7", activebackground="#e3e8f0",
                  command=self.close).pack(side="right")

        self._render()

    # -- 摆放

    def show(self):
        """贴到目标输入框正下方（主窗口客户区坐标），下缘不够就往上翻。"""
        self.master.update_idletasks()
        w = self.winfo_reqwidth()
        h = self.winfo_reqheight()
        tx = self.target.winfo_rootx() - self.master.winfo_rootx()
        ty = self.target.winfo_rooty() - self.master.winfo_rooty()
        ty += self.target.winfo_height()
        mh = self.master.winfo_height()
        if ty + h > mh - 8:
            ty = max(0, ty - self.target.winfo_height() - h)
        # 别跑出右边缘
        mw = self.master.winfo_width()
        x = min(tx, max(0, mw - w))
        self.place(x=x, y=ty)
        self.lift()
        self.update_idletasks()

    # -- 关闭

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.place_forget()
            self.destroy()
        except tk.TclError:
            pass

    def is_open(self):
        if self._closed:
            return False
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def contains_point(self, x_root, y_root):
        """屏幕坐标是否落在浮层矩形内（主窗口用它判断「点了外面」）。"""
        if not self.is_open():
            return False
        try:
            x0 = self.winfo_rootx()
            y0 = self.winfo_rooty()
            return (x0 <= x_root < x0 + self.winfo_width()
                    and y0 <= y_root < y0 + self.winfo_height())
        except tk.TclError:
            return False

    # -- 月份导航

    def _shift(self, delta):
        m = self._month + delta
        y = self._year + (m - 1) // 12
        m = (m - 1) % 12 + 1
        self._year, self._month = y, m
        self._render()

    def _prev_month(self):
        self._shift(-1)

    def _next_month(self):
        self._shift(1)

    # -- 渲染

    def _render(self):
        self._title.configure(text=f"{self._year} 年 {self._month} 月")
        for child in self._grid.winfo_children():
            if int(child.grid_info().get("row", 0)) > 0:
                child.destroy()

        # calendar.monthcalendar 周一为首列，正好对上 WEEKDAYS
        weeks = calendar.monthcalendar(self._year, self._month)
        try:
            chosen = datetime.strptime(
                self.target.get().strip(), "%Y-%m-%d").date()
        except ValueError:
            chosen = None

        for r, week in enumerate(weeks, start=1):
            for c, d in enumerate(week):
                if d == 0:
                    tk.Label(self._grid, text="", width=4, bg="#f7f7f7").grid(
                        row=r, column=c)
                    continue
                day = date(self._year, self._month, d)
                if day < self._today:
                    tk.Label(self._grid, text=str(d), width=4, anchor="center",
                             bg="#f7f7f7", fg="#bbbbbb").grid(row=r, column=c)
                    continue
                past_sale = day > self._sale_end
                bg, fg = "#ffffff", "#222222"
                if day == chosen:
                    bg, fg = "#1a73e8", "#ffffff"
                elif day == self._today:
                    bg, fg = "#e8f0fe", "#1a73e8"
                elif past_sale:
                    bg, fg = "#f2f2f2", "#999999"
                tk.Button(self._grid, text=str(d), width=4, relief="flat",
                          bd=0, bg=bg, fg=fg, activebackground="#d2e3fc",
                          cursor="hand2",
                          command=lambda dd=day: self._pick(dd)).grid(
                              row=r, column=c, padx=1, pady=1)

    def _pick(self, day):
        try:
            self.target.delete(0, "end")
            self.target.insert(0, day.isoformat())
        except tk.TclError:
            pass
        self.close()


# ---------------------------------------------------------------- 主窗口

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1040x760")
        self.minsize(900, 640)
        self._setup_font()

        self.q = queue.Queue()
        self.stop_event = threading.Event()
        self.busy = False
        self.stations = None          # StationDB，后台加载
        self.sess = None              # 复用的 TicketSession
        self.logged_in = False
        self.passengers = []
        self._grab_started = 0.0
        self._grab_total = 0.0
        self._last_rows = []
        self._qr_win = None
        self._qr_stage = None
        self._qr_img = None
        self._picker = None

        self._patch_grab_log()
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        # 日历浮层画在主窗口内部，没有 grab（grab 会把 Esc/输入焦点搞乱），
        # 改用全局点击判断；Esc 单独绑一个。
        self.bind_all("<Button-1>", self._on_root_click, add="+")
        self.bind_all("<Escape>", self._on_escape, add="+")
        self.after(60, self._drain)
        self._load_stations_async()

    def _on_escape(self, event=None):
        """Esc 关掉日历浮层（别的事件不吞）。"""
        p = getattr(self, "_picker", None)
        if p is not None and p.is_open():
            p.close()
            return "break"
        return None

    def _on_root_click(self, event):
        """主窗口被点到时收起日历（点在浮层里不算，浮层自己处理）。

        注意绑定顺序：bind_all 的回调晚于控件自己的 class 绑定，所以点
        「日历」按钮时 _open_picker 已经先跑完了。这里必须把按钮本身排除，
        否则刚开的浮层会被立刻关掉。
        """
        p = getattr(self, "_picker", None)
        if p is None or not p.is_open():
            return
        if event.widget is self.btn_picker:
            return
        if p.contains_point(event.x_root, event.y_root):
            return
        p.close()

    def _on_close(self):
        # worker 都是 daemon，关窗后进程会一起退出；先给个停止信号，
        # 免得它还在发请求时被硬切断（12306 那边看到的是半截请求）。
        self.stop_event.set()
        self._close_picker()
        self.destroy()

    # -- 外观
    def _setup_font(self):
        fams = set(tkfont.families())
        for cand in ("Microsoft YaHei UI", "微软雅黑", "Microsoft YaHei",
                     "Segoe UI", "Tahoma"):
            if cand in fams:
                base = cand
                break
        else:
            base = "TkDefaultFont"
        for name, size in (("TkDefaultFont", 10), ("TkTextFont", 10),
                           ("TkMenuFont", 10), ("TkHeadingFont", 10)):
            try:
                tkfont.nametofont(name).configure(family=base, size=size)
            except tk.TclError:
                pass

    def _patch_grab_log(self):
        """把 grab.log 的输出接到界面日志区。

        grab.py 里所有 `log(...)` 都是模块级函数调用，所以替换
        grab.log 就能截获全部内部日志，不用改 grab.py 的每一行。
        """
        def gui_log(msg, level="info"):
            self.q.put(("log", level, str(msg)))
        grab.log = gui_log

        # 兜底：grab.py 里还有零星 print()，pythonw 下 stdout 可能是 None
        q = self.q          # 注意：_Sink 不是方法，拿不到 self，必须先绑好

        class _Sink:
            encoding = "utf-8"
            errors = "replace"

            def write(self, s):
                for line in str(s).splitlines():
                    if line.strip():
                        q.put(("log", "info", line.strip()))
                return len(s)

            def flush(self):
                pass

            def isatty(self):
                return False

            def reconfigure(self, **kw):
                pass

        sink = _Sink()
        sys.stdout = sink
        sys.stderr = sink

    # -- 布局
    def _build_ui(self):
        pad = dict(padx=6, pady=3)
        root = ttk.Frame(self, padding=8)
        root.pack(fill="both", expand=True)

        # ---- 查询条件
        cond = ttk.LabelFrame(root, text="查询条件", padding=8)
        cond.pack(fill="x")

        ttk.Label(cond, text="出发站").grid(row=0, column=0, sticky="e", **pad)
        self.frm = StationEntry(cond, lambda: self.stations, width=12)
        self.frm.grid(row=0, column=1, sticky="w", **pad)

        ttk.Label(cond, text="到达站").grid(row=0, column=2, sticky="e", **pad)
        self.to = StationEntry(cond, lambda: self.stations, width=12)
        self.to.grid(row=0, column=3, sticky="w", **pad)

        ttk.Button(cond, text="⇄", width=3,
                   command=self._swap).grid(row=0, column=4, **pad)

        ttk.Label(cond, text="日期").grid(row=0, column=5, sticky="e", **pad)
        self.day = ttk.Entry(cond, width=12)
        self.day.grid(row=0, column=6, sticky="w", **pad)
        self.day.insert(0, (date.today() + timedelta(days=1)).isoformat())

        daybox = ttk.Frame(cond)
        daybox.grid(row=0, column=7, sticky="w", **pad)
        self.btn_picker = ttk.Button(daybox, text="📅 日历", width=7,
                                     command=self._open_picker)
        self.btn_picker.pack(side="left")
        for text, delta in (("今天", 0), ("明天", 1), ("+2", 2)):
            ttk.Button(daybox, text=text, width=4,
                       command=lambda d=delta: self._set_day(d)).pack(side="left")

        ttk.Label(cond, text="车次(可选)").grid(row=1, column=0, sticky="e", **pad)
        self.trains = ttk.Entry(cond, width=12)
        self.trains.grid(row=1, column=1, sticky="w", **pad)

        ttk.Label(cond, text="乘车人（逗号分隔）").grid(row=1, column=2, sticky="e", **pad)
        self.pax = ttk.Combobox(cond, width=26, state="normal", values=[])
        self.pax.grid(row=1, column=3, sticky="w", **pad)

        ttk.Label(cond, text="轮询(秒)").grid(row=1, column=5, sticky="e", **pad)
        self.interval = ttk.Spinbox(cond, from_=0.5, to=10.0, increment=0.5,
                                    width=6)
        self.interval.set(2.0)
        self.interval.grid(row=1, column=6, sticky="w", **pad)

        ttk.Label(cond, text="总时长(秒)").grid(row=1, column=7, sticky="e", **pad)
        self.duration = ttk.Spinbox(cond, from_=10, to=3600, increment=30,
                                    width=6)
        self.duration.set(900)
        self.duration.grid(row=1, column=8, sticky="w", **pad)

        # ---- 席别优先级
        seatbox = ttk.LabelFrame(root, text="席别优先级（从上到下依次尝试）",
                                 padding=8)
        seatbox.pack(fill="x", pady=(6, 0))

        self.seat_list = tk.Listbox(seatbox, height=5, exportselection=False,
                                    activestyle="none", width=18)
        self.seat_list.pack(side="left")
        for s in DEFAULT_SEATS:
            self.seat_list.insert("end", s)

        btns = ttk.Frame(seatbox)
        btns.pack(side="left", fill="y", padx=8)
        ttk.Button(btns, text="↑ 上移", width=8,
                   command=lambda: self._move_seat(-1)).pack(pady=2)
        ttk.Button(btns, text="↓ 下移", width=8,
                   command=lambda: self._move_seat(1)).pack(pady=2)
        ttk.Button(btns, text="移除", width=8,
                   command=self._del_seat).pack(pady=2)

        addrow = ttk.Frame(seatbox)
        addrow.pack(side="left", fill="y", padx=4)
        self.seat_add = ttk.Combobox(
            addrow, width=12, state="readonly",
            values=[n for _, (n, _f) in sorted(grab.SEAT_CHARS.items())])
        self.seat_add.pack(pady=2)
        ttk.Button(addrow, text="添加", width=8,
                   command=self._add_seat).pack(pady=2)

        hint = ttk.Label(
            seatbox, foreground="#666",
            text="命中最靠前、且有票的席别就下单。\n"
                 "「无座」有官方降级：无座没票时自动拿硬座/二等座下单。\n"
                 "车次栏留空 = 任何车次命中就抢。")
        hint.pack(side="left", padx=12, anchor="n")

        # ---- 操作按钮
        bar = ttk.Frame(root)
        bar.pack(fill="x", pady=8)
        self.btn_login = ttk.Button(bar, text="扫码登录", command=self.on_login)
        self.btn_login.pack(side="left", padx=3)
        self.btn_query = ttk.Button(bar, text="查余票", command=self.on_query)
        self.btn_query.pack(side="left", padx=3)
        self.btn_grab = ttk.Button(bar, text="开始抢票", command=self.on_grab)
        self.btn_grab.pack(side="left", padx=3)
        self.btn_stop = ttk.Button(bar, text="停止", command=self.on_stop,
                                   state="disabled")
        self.btn_stop.pack(side="left", padx=3)
        self.btn_doctor = ttk.Button(bar, text="自检", command=self.on_doctor)
        self.btn_doctor.pack(side="left", padx=3)

        self.dry_run = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="只查不买（dry-run）",
                        variable=self.dry_run).pack(side="left", padx=12)

        # ---- 进度
        prog = ttk.Frame(root)
        prog.pack(fill="x")
        self.bar = ttk.Progressbar(prog, mode="determinate", maximum=100)
        self.bar.pack(side="left", fill="x", expand=True)
        self.prog_label = ttk.Label(prog, text="就绪", width=34, anchor="e")
        self.prog_label.pack(side="left", padx=8)

        # ---- 结果表
        tablebox = ttk.LabelFrame(root, text="余票（双击一行可填进车次栏）",
                                  padding=4)
        tablebox.pack(fill="both", expand=True, pady=(6, 0))

        cols = ("code", "start", "arrive", "dur", "from", "to", "sale", "seats")
        self.table = ttk.Treeview(tablebox, columns=cols, show="headings",
                                  height=7)
        heads = {"code": ("车次", 78), "start": ("发", 56),
                 "arrive": ("到", 56), "dur": ("历时", 64),
                 "from": ("出发站", 104), "to": ("到达站", 104),
                 "sale": ("起售", 108),
                 "seats": ("余票", 300)}
        for c in cols:
            text, width = heads[c]
            self.table.heading(c, text=text)
            self.table.column(c, width=width, anchor="center",
                              stretch=(c == "seats"))
        self.table.tag_configure("nosale", foreground="#9aa0a6")
        self.table.tag_configure("soldout", foreground="#b00020")
        sb = ttk.Scrollbar(tablebox, orient="vertical",
                           command=self.table.yview)
        self.table.configure(yscrollcommand=sb.set)
        self.table.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.table.bind("<Double-1>", self._on_row_dclick)

        # ---- 日志
        logbox = ttk.LabelFrame(root, text="运行日志", padding=4)
        logbox.pack(fill="both", expand=True, pady=(6, 0))
        self.log = tk.Text(logbox, height=10, wrap="word", state="disabled",
                           relief="flat", background="#fbfbfb")
        lsb = ttk.Scrollbar(logbox, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=lsb.set)
        self.log.pack(side="left", fill="both", expand=True)
        lsb.pack(side="right", fill="y")
        for tag, color in LOG_COLORS.items():
            self.log.tag_configure(tag, foreground=color)
        self.log.tag_configure("time", foreground="#9aa0a6")

        # ---- 状态栏
        self.status = ttk.Label(self, text="站名库加载中…", anchor="w",
                                relief="sunken", padding=(6, 2))
        self.status.pack(side="bottom", fill="x")

    # -- 小工具
    def _swap(self):
        a, b = self.frm.get(), self.to.get()
        self.frm.delete(0, "end")
        self.frm.insert(0, b)
        self.to.delete(0, "end")
        self.to.insert(0, a)

    def _set_day(self, delta):
        self.day.delete(0, "end")
        self.day.insert(0, (date.today() + timedelta(days=delta)).isoformat())

    def _open_picker(self):
        # 同一个浮层只开一个，避免连点叠出好几层
        if getattr(self, "_picker", None) is not None \
                and self._picker.is_open():
            self._picker.close()
        self._picker = DatePicker(self, self.day)
        self._picker.show()

    def _close_picker(self):
        p = getattr(self, "_picker", None)
        if p is not None and p.is_open():
            p.close()

    def _add_seat(self):
        s = self.seat_add.get()
        if not s:
            return
        if s in self.seat_list.get(0, "end"):
            return
        self.seat_list.insert("end", s)

    def _del_seat(self):
        sel = self.seat_list.curselection()
        if sel:
            self.seat_list.delete(sel[0])

    def _move_seat(self, delta):
        sel = self.seat_list.curselection()
        if not sel:
            return
        i = sel[0]
        j = i + delta
        if not (0 <= j < self.seat_list.size()):
            return
        items = list(self.seat_list.get(0, "end"))
        items[i], items[j] = items[j], items[i]
        self.seat_list.delete(0, "end")
        for it in items:
            self.seat_list.insert("end", it)
        self.seat_list.selection_set(j)

    def _seats(self):
        return list(self.seat_list.get(0, "end"))

    def log_line(self, msg, level="info"):
        ts = datetime.now().strftime("%H:%M:%S")
        self.log.configure(state="normal")
        self.log.insert("end", f"[{ts}] ", "time")
        self.log.insert("end", f"{msg}\n", level)
        self.log.see("end")
        self.log.configure(state="disabled")

    def set_status(self, text):
        self.status.configure(text=text)

    def set_progress(self, value, text=None):
        self.bar["value"] = max(0.0, min(100.0, value))
        if text is not None:
            self.prog_label.configure(text=text)

    def _busy(self, on, stop_enabled=False):
        self.busy = on
        state = "disabled" if on else "normal"
        for b in (self.btn_login, self.btn_query, self.btn_grab, self.btn_doctor):
            b.configure(state=state)
        self.btn_stop.configure(state="normal" if stop_enabled else "disabled")

    # -- 队列
    def _drain(self):
        try:
            while True:
                msg = self.q.get_nowait()
                self._handle(msg)
        except queue.Empty:
            pass
        self.after(60, self._drain)

    def _handle(self, msg):
        kind = msg[0]
        if kind == "log":
            self.log_line(msg[2], msg[1])
        elif kind == "stations":
            self.stations = msg[1]
            self.set_status(f"站名库就绪：{len(self.stations.by_code)} 站  |  "
                            f"登录状态：未登录")
            self.log_line(f"站名库已载入 {len(self.stations.by_code)} 站", "ok")
        elif kind == "rows":
            self._fill_table(msg[1])
        elif kind == "progress":
            self.set_progress(msg[1], msg[2] if len(msg) > 2 else None)
        elif kind == "status":
            self.set_status(msg[1])
        elif kind == "login_state":
            self._on_login_state(msg[1], msg[2] if len(msg) > 2 else "")
        elif kind == "passengers":
            self.passengers = msg[1]
            names = [p.get("passenger_name", "") for p in self.passengers]
            self.pax.configure(values=names)
            if names and not self.pax.get():
                self.pax.set(names[0])
            self.log_line(f"常用乘车人 {len(names)} 位：{'、'.join(names)}")
        elif kind == "qr":
            self._show_qr(msg[1])
        elif kind == "qr_img":
            # 续码：原地换图，不重建窗口
            if self._qr_win is not None:
                self._refresh_qr(msg[1])
            else:
                self._show_qr(msg[1])
        elif kind == "qr_stage":
            if self._qr_win is not None:
                try:
                    self._qr_stage.configure(text=msg[1])
                except tk.TclError:
                    pass
        elif kind == "qr_close":
            self._close_qr()
        elif kind == "idle":
            self._busy(False)
            self.set_progress(100 if msg[1] == "done" else 0,
                              "完成" if msg[1] == "done" else "就绪")
        elif kind == "fatal":
            self.log_line(msg[1], "err")

    @staticmethod
    def _sale_text(row):
        """起售列文本。

        [55] sale_time 是**这一趟车自己的开售时刻**（'202612231800'），
        指向未来才是「还没放票」；已经过去就说明开售了，该列留空。
        停了的（btn 含「停售」）单独标出来。
        """
        st = grab.sale_status(row)
        if st == "on":
            return ""
        if st == "not_yet":
            t = row.get("sale_time") or ""
            if len(t) == 12 and t.isdigit():
                return f"{t[8:10]}:{t[10:12]} 起售"
            return row.get("btn") or "未开售"
        return row.get("btn") or "停售"

    @staticmethod
    def _seat_text(left):
        """余票值 -> 显示文本。'*' 是 12306 的「未开售」占位，不是星号票。"""
        if left == "*":
            return "未开售"
        return left or "无"

    def _fill_table(self, rows):
        self._last_rows = rows
        self.table.delete(*self.table.get_children())
        wanted = self._seats()
        chars = [SEAT_NAME_TO_CHAR[n] for n in wanted if n in SEAT_NAME_TO_CHAR]
        for r in rows:
            seats = []
            for ch in chars:
                info = r["seats"].get(ch)
                if info:
                    seats.append(f"{info['name']}:{self._seat_text(info['left'])}")
            unsold = grab.sale_status(r) != "on"
            if unsold:
                tag = "nosale"
            elif not grab.want_seats(r, chars):
                tag = "soldout"
            else:
                tag = ""
            self.table.insert("", "end", tags=(tag,) if tag else (),
                             values=(
                                 r["code"], r["start"], r["arrive"],
                                 r["duration"], r["from_name"], r["to_name"],
                                 self._sale_text(r), "  ".join(seats)))

    def _on_row_dclick(self, _event):
        sel = self.table.selection()
        if not sel:
            return
        code = self.table.item(sel[0], "values")[0]
        cur = [c.strip() for c in self.trains.get().split(",") if c.strip()]
        if code not in cur:
            cur.append(code)
        self.trains.delete(0, "end")
        self.trains.insert(0, ",".join(cur))
        self.log_line(f"车次栏加入 {code}", "ok")

    # -- 后台线程
    def _load_stations_async(self):
        def work():
            try:
                self.q.put(("stations", grab.StationDB()))
            except Exception as e:              # noqa: BLE001
                self.q.put(("fatal", f"站名库加载失败：{e}"))
        threading.Thread(target=work, daemon=True).start()

    def run_bg(self, fn, stop_enabled=False):
        if self.busy:
            self.log_line("还有任务在跑，先等它结束或点停止", "warn")
            return
        # 上一轮任务留下的停止信号不能带到这一轮，否则新任务一启动就退出
        self.stop_event.clear()
        self._busy(True, stop_enabled)
        self.set_progress(0, "运行中…")

        def wrap():
            try:
                fn()
            except SystemExit as e:
                self.q.put(("log", "err", str(e).strip() or "任务中止"))
            except Exception as e:              # noqa: BLE001
                self.q.put(("log", "err", f"{e.__class__.__name__}: {e}"))
                for line in traceback.format_exc().splitlines()[-4:]:
                    self.q.put(("log", "err", "  " + line))
            finally:
                self.q.put(("idle", "done"))
        threading.Thread(target=wrap, daemon=True).start()

    # -- 参数收集（出错抛 ValueError，别抛 SystemExit）
    def _collect(self, need_seats=True):
        frm = self.frm.get().strip()
        to = self.to.get().strip()
        day = self.day.get().strip()
        if not frm or not to:
            raise ValueError("出发站和到达站都要填")
        if self.stations is None:
            raise ValueError("站名库还没加载完，稍等一下")
        try:
            f_code = self.stations.telecode(frm)
            t_code = self.stations.telecode(to)
        except SystemExit as e:
            raise ValueError(str(e).strip().replace("\n", " ")) from None
        try:
            grab.check_date(day)
        except SystemExit as e:
            raise ValueError(str(e).strip()) from None

        seats = []
        if need_seats:
            names = self._seats()
            if not names:
                raise ValueError("至少选一个席别")
            for n in names:
                if n not in SEAT_NAME_TO_CHAR:
                    raise ValueError(f"无法识别的席别: {n}")
                seats.append(SEAT_NAME_TO_CHAR[n])

        try:
            interval = float(self.interval.get())
        except ValueError:
            raise ValueError("轮询间隔要是数字") from None
        if interval < 0.5:
            raise ValueError("轮询间隔别低于 0.5 秒，容易被 12306 限流")
        try:
            duration = int(float(self.duration.get()))
        except ValueError:
            raise ValueError("总时长要是数字") from None

        return dict(frm=frm, to=to, day=day, f_code=f_code, t_code=t_code,
                    seats=seats, seat_names=names if need_seats else [],
                    trains=self.trains.get().strip(),
                    pax=self.pax.get().strip(),
                    interval=interval, duration=duration)

    def _get_session(self):
        if self.sess is None:
            self.sess = grab.TicketSession()
            self.sess.bootstrap()
        return self.sess

    # -- 查余票
    def on_query(self):
        try:
            p = self._collect(need_seats=False)
        except ValueError as e:
            self.log_line(str(e), "err")
            return

        def work():
            sess = self._get_session()
            self.q.put(("log", "info", "查询中…"))
            rows = grab.query_once(sess, self.stations,
                                   p["f_code"], p["t_code"], p["day"])
            if p["trains"]:
                codes = {c.strip().upper()
                         for c in p["trains"].split(",") if c.strip()}
                rows = [r for r in rows if r["code"].upper() in codes]
            self.q.put(("log", "ok",
                        f"{self.stations.cname(p['f_code'])}→"
                        f"{self.stations.cname(p['t_code'])} {p['day']} "
                        f"共 {len(rows)} 趟"))
            self.q.put(("rows", rows))
            if not rows:
                self.q.put(("log", "warn",
                            "一趟都没有：查站名对不对（上海 ≠ 上海虹桥）、"
                            "日期是否超出预售期"))
        self.run_bg(work)

    # -- 抢票
    def on_grab(self):
        try:
            p = self._collect()
        except ValueError as e:
            self.log_line(str(e), "err")
            return
        dry = self.dry_run.get()
        if not dry and not self.logged_in:
            self.log_line("没登录，没法下单。先点「扫码登录」，或勾上 dry-run 只看票",
                          "err")
            return

        self.stop_event.clear()
        total = 15 if dry else p["duration"]
        self._grab_started = time.time()
        self._grab_total = total

        def work():
            sess = self._get_session()
            if not dry:
                ok, _ = sess.check_login()
                if not ok:
                    self.q.put(("log", "err", "登录态已失效，请重新扫码登录"))
                    self.q.put(("login_state", False))
                    return
            chosen = []
            if not dry:
                plist = sess.passengers()
                self.q.put(("passengers", plist))
                raw = [n.strip() for n in p["pax"].split(",") if n.strip()]
                if raw:
                    chosen = [x for x in plist
                              if x.get("passenger_name") in raw]
                    missing = set(raw) - {p.get("passenger_name") for p in chosen}
                    if missing:
                        self.q.put(("log", "err",
                                    f"找不到乘车人: {', '.join(sorted(missing))}；"
                                    f"可用: "
                                    f"{', '.join(x.get('passenger_name','') for x in plist)}"))
                        return
                else:
                    chosen = plist[:1]
                if not chosen:
                    self.q.put(("log", "err", "没有可用乘车人，去 12306 添加"))
                    return

            pax_names = [x.get("passenger_name", "") for x in chosen]
            self.q.put(("log", "info",
                        f"目标 {self.stations.cname(p['f_code'])}→"
                        f"{self.stations.cname(p['t_code'])} {p['day']} "
                        f"席别 {'/'.join(p['seat_names'])}"
                        + (f"  车次 {p['trains']}" if p["trains"] else "")
                        + (f"  乘车人 {','.join(pax_names)}" if pax_names else "")
                        + ("  [dry-run]" if dry else "")))

            train_filter = None
            if p["trains"]:
                train_filter = {c.strip().upper()
                                for c in p["trains"].split(",") if c.strip()}

            deadline = time.time() + total
            attempt = 0
            hits_total = 0
            tries_total = 0
            while time.time() < deadline:
                if self.stop_event.is_set():
                    self.q.put(("log", "warn", "已手动停止"))
                    return
                attempt += 1
                rows = grab.query_once(sess, self.stations,
                                       p["f_code"], p["t_code"], p["day"])
                cands = []
                for r in rows:
                    if train_filter and r["code"].upper() not in train_filter:
                        continue
                    hits = grab.want_seats(r, p["seats"])
                    if hits:
                        cands.append((r, hits[0]))
                hits_total += len(cands)

                elapsed = time.time() - self._grab_started
                pct = elapsed / total * 100 if total else 0
                left = max(0, int(deadline - time.time()))
                self.q.put(("progress", pct,
                            f"第 {attempt} 轮 · 命中 {len(cands)} 趟 · "
                            f"剩余 {left // 60}:{left % 60:02d}"))
                self.q.put(("status",
                            f"轮询中：第 {attempt} 轮，累计命中 {hits_total} 次，"
                            f"已试下单 {tries_total} 次  |  票源 {len(rows)} 趟"))

                if cands:
                    self.q.put(("log", "ok",
                                f"第 {attempt} 轮命中 {len(cands)} 趟"))
                    self.q.put(("rows", [c[0] for c in cands[:30]]))
                    if dry:
                        self.q.put(("log", "ok",
                                    "dry-run 完成：目标能命中，可以去掉 dry-run 正式抢"))
                        self.q.put(("status",
                                    f"dry-run 完成：命中 {len(cands)} 趟，"
                                    f"去掉勾选即可正式抢"))
                        return
                    for r, (ch, nm, lv) in cands:
                        if self.stop_event.is_set():
                            self.q.put(("log", "warn", "已手动停止"))
                            return
                        tries_total += 1
                        self.q.put(("log", "info",
                                    f"尝试下单 {r['code']} {nm}(余{lv})"))
                        ok, oid, msg = grab.submit_order(
                            sess, self.stations, r, ch, chosen, p["day"])
                        self.q.put(("log", "ok" if ok else "err", msg))
                        if ok:
                            self.q.put(("log", "ok",
                                        f"订单号 {oid or '(直连版无单号)'}，"
                                        f"30 分钟内去 12306 支付"))
                            self.q.put(("status", f"抢到了！{r['code']} {nm}"))
                            self.q.put(("progress", 100, "已出票，去支付"))
                            self.bell()
                            return
                        time.sleep(1)
                elif attempt % 10 == 1:
                    self.q.put(("log", "info", f"第 {attempt} 轮：无符合条件的票"))

                # 可中断的等待
                self.stop_event.wait(p["interval"])
            self.q.put(("log", "err", "到时间还没抢到"))
        self.run_bg(work, stop_enabled=True)

    def on_stop(self):
        self.stop_event.set()
        self.log_line("收到停止请求，等当前这一轮结束…", "warn")

    # -- 登录
    _qr_win = None
    _qr_stage = None
    _qr_img = None
    _qr_label = None
    _qr_tip = None
    _qr_tick = None
    _qr_deadline = 0.0

    def on_login(self):
        def work():
            sess = grab.TicketSession()
            sess.bootstrap()
            # 先建立 passport 会话（官方 login.html 加载时先干这个），
            # 再去要二维码，这样 uuid 和 _passport_session 属于同一套会话。
            ok, why = sess.prime_passport()
            self.q.put(("log", "info", f"passport 会话: {why}"))

            def on_new(slot):
                # 服务端的码只有 20 秒寿命，滚动续码：每隔几秒换一张新的，
                # 旧的也继续留着轮询，用户扫哪张都算数。
                with open(grab.QR_FILE, "wb") as f:
                    f.write(slot["png"])
                self.q.put(("qr_img", grab.QR_FILE))

            def on_event(code, slot):
                stage = {"0": "等待扫码…", "1": "已扫码，请在手机上确认",
                         "2": "登录成功", "3": "二维码已失效",
                         "5": "系统异常，重试中"}.get(code, code)
                self.q.put(("qr_stage", stage))
                self.q.put(("log", "info", stage))

            keeper = grab.QrKeeper(
                sess, rotate=grab.QR_ROTATE,
                on_new=on_new, on_event=on_event,
                should_stop=self.stop_event.is_set)

            deadline = time.time() + 180
            code, detail = keeper.run(deadline=deadline)
            self.q.put(("qr_close",))
            if code != "2":
                if code == "err":
                    self.q.put(("log", "err", f"二维码生成失败：{detail}"))
                elif code == "stop":
                    self.q.put(("log", "warn", "已取消登录"))
                else:
                    self.q.put(("log", "err",
                                "等待扫码超时，重新点「扫码登录」"))
                return

            ok, why = grab.exchange_ticket(
                sess, log=lambda msg, kind="info": self.q.put(("log", kind, msg)))
            if not ok:
                self.q.put(("log", "err",
                            f"uamtk 失败，拿不到登录票据 → {why}"))
                self.q.put(("login_state", False))
                return
            sess.save_cookies()
            self.sess = sess
            self.q.put(("log", "ok", "登录成功，cookie 已保存"))
            self.q.put(("login_state", True, "已登录"))
            try:
                self.q.put(("passengers", sess.passengers()))
            except SystemExit:
                pass
        self.run_bg(work, stop_enabled=True)

    def _on_login_state(self, ok, text=""):
        self.logged_in = bool(ok)
        base = f"站名库 {len(self.stations.by_code)} 站" if self.stations else "站名库加载中"
        self.set_status(f"{base}  |  登录状态：{text or ('已登录' if ok else '未登录')}")

    def _show_qr(self, path):
        """开二维码窗口（只开一次），之后靠 _refresh_qr 原地换图。"""
        if self._qr_win is None:
            win = tk.Toplevel(self)
            win.title("扫码登录 12306")
            win.transient(self)
            win.resizable(False, False)
            self._qr_win = win
            self._qr_label = tk.Label(win)
            self._qr_label.pack(padx=16, pady=(12, 4))
            self._qr_stage = tk.Label(win, text="等待扫码…", foreground="#0a7d32")
            self._qr_stage.pack(pady=(0, 2))
            self._qr_tip = tk.Label(win, text="", foreground="#666")
            self._qr_tip.pack(pady=(0, 10))
            tk.Label(win, text="用手机 12306 App 扫码并确认",
                     foreground="#666").pack(pady=(0, 12))
            ttk.Button(win, text="取消", command=self.on_stop).pack(pady=(0, 12))
            win.protocol("WM_DELETE_WINDOW", self.on_stop)
        self._refresh_qr(path)

    def _refresh_qr(self, path):
        """原地换一张新码 —— 不能重建窗口，否则会闪一下还丢状态。"""
        if self._qr_win is None:
            return
        try:
            img = tk.PhotoImage(file=path)
            # 199px 原图太小，放大 2 倍扫码更稳
            self._qr_img = img.zoom(2)
            self._qr_label.configure(image=self._qr_img)
        except tk.TclError as e:
            self._qr_img = None
            self.log_line(f"二维码显示失败：{e}，去 {path} 打开", "warn")
            return
        self._qr_deadline = time.time() + grab.QR_TTL
        self._qr_countdown()

    def _qr_countdown(self):
        """显示当前这张码还剩几秒，顺便提示会自动换。"""
        if self._qr_win is None:
            return
        left = int(self._qr_deadline - time.time())
        if left > 0:
            self._qr_tip.configure(text=f"本张码还剩约 {left} 秒（会自动换新）")
        else:
            self._qr_tip.configure(text="正在换新二维码…")
        try:
            self._qr_tick = self._qr_win.after(1000, self._qr_countdown)
        except tk.TclError:
            self._qr_tick = None

    def _close_qr(self):
        if self._qr_win is not None:
            try:
                if self._qr_tick:
                    self._qr_win.after_cancel(self._qr_tick)
            except tk.TclError:
                pass
            self._qr_tick = None
            try:
                self._qr_win.destroy()
            except tk.TclError:
                pass
        self._qr_win = None
        self._qr_img = None

    # -- 自检
    def on_doctor(self):
        def work():
            import requests
            self.q.put(("log", "info", "=== 1. 运行环境 ==="))
            self.q.put(("log", "ok", f"Python: {sys.version.split()[0]}"))
            self.q.put(("log", "ok", f"requests: {requests.__version__}"))
            self.q.put(("log", "ok", f"工作目录: {grab.WORKDIR}"))
            self.q.put(("log", "info", "=== 2. 网络连通 ==="))
            try:
                r = requests.get(grab.BASE + "/otn/resources/login.html",
                                 headers={"User-Agent": grab.UA}, timeout=15)
                self.q.put(("log", "ok",
                            f"12306 首页: HTTP {r.status_code}, "
                            f"{len(r.content)} 字节"))
            except Exception as e:              # noqa: BLE001
                self.q.put(("log", "err", f"12306 首页: {e}"))
            if self.stations:
                self.q.put(("log", "ok",
                            f"站名库: {len(self.stations.by_code)} 站"))
            self.q.put(("log", "info", "=== 3. 登录态 ==="))
            if not os.path.exists(grab.COOKIE_FILE):
                self.q.put(("log", "warn", "没有 cookies.json，先扫码登录"))
                return
            try:
                sess = self._get_session()
                ok, _ = sess.check_login()
                if ok:
                    self.q.put(("log", "ok", "cookie 有效，已登录"))
                    self.q.put(("login_state", True, "已登录"))
                    try:
                        self.q.put(("passengers", sess.passengers()))
                    except SystemExit:
                        pass
                else:
                    self.q.put(("log", "err", "cookie 已失效，重新扫码登录"))
                    self.q.put(("login_state", False))
            except Exception as e:              # noqa: BLE001
                self.q.put(("log", "err", f"登录校验失败: {e}"))
        self.run_bg(work)


def main():
    app = App()
    app.log_line("界面已启动。第一次用：先「自检」，再「扫码登录」，然后「查余票」"
                 "确认站名和车次，最后「开始抢票」。", "info")
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
