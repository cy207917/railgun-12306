#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
12306 抢票脚本（单文件，仅依赖 requests）

用法:
    python grab.py login                       # 扫码登录，cookie 落盘
    python grab.py query --from 北京 --to 上海 --date 2026-12-25
    python grab.py grab  --from 北京 --to 上海 --date 2026-12-25 \
                         --trains G1,G3 --seats 二等座 --passengers 张三

接口全部按 12306 官方前端 JS 逆向结果实现，详见 README.md。

Copyright (C) 2026 cy207917
This program is free software: you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation, either version 3 of the License, or
(at your option) any later version.
This program is distributed in the hope that it will be useful, but
WITHOUT ANY WARRANTY; see the LICENSE file for details.

注意: 查询链路已实测可用；下单链路参数按官方 JS 逐字段还原，
      但未经真实登录态端到端验证（见 README「验证状态」）。
"""

import argparse
import base64
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, date, timedelta, timezone

try:
    import requests
except ImportError:
    sys.exit("缺少依赖: pip install requests")


def _init_console():
    """Windows 控制台编码坑的三层兜底。

    1. 真控制台（tty）：Python 3.6+ 走 PEP 528，stdout 本来就是 utf-8，
       只需把 errors 放宽到 replace，别让个别字符把整条日志炸掉。
    2. 管道/重定向（非 tty）：强制 utf-8，这样 `| more`、`> log.txt` 都是
       干净的 utf-8，不会按 cp936 写出一堆乱码。
    3. 界面符号（✓ ✗ →）在 GBK 控制台里编不出来 —— 见 _safe()，运行时降级。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream.isatty():
                stream.reconfigure(errors="replace")
            else:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    # stdin 保持系统原生编码（真控制台下 PEP 528 已是 utf-8，能直接读中文）；
    # 只放宽 errors，免得重定向时一个坏字节就 traceback。
    try:
        sys.stdin.reconfigure(errors="replace")
    except (AttributeError, ValueError, OSError):
        pass


_init_console()

# 控制台编不出来的符号 -> ASCII 降级
_ASCII_FALLBACK = {"✓": "+", "✗": "x", "→": "->", "·": "-", "…": "..."}


def _safe(text):
    """把界面符号降级成当前输出流能编码的形式。

    GBK 控制台 encode('✓') 会抛 UnicodeEncodeError —— 用户看到的是
    "不能运行"，实际只是图标画不出来。这里统一降级，绝不抛异常。
    """
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        text.encode(enc)
        return text
    except (UnicodeEncodeError, LookupError):
        pass
    out = []
    for ch in text:
        if ch in _ASCII_FALLBACK:
            out.append(_ASCII_FALLBACK[ch])
        else:
            try:
                ch.encode(enc)
                out.append(ch)
            except (UnicodeEncodeError, LookupError):
                out.append("?")
    return "".join(out)

BASE = "https://kyfw.12306.cn"
CTX = BASE + "/otn/"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

WORKDIR = os.path.dirname(os.path.abspath(__file__))
COOKIE_FILE = os.path.join(WORKDIR, "cookies.json")
STATION_FILE = os.path.join(WORKDIR, "stations.json")
QR_FILE = os.path.join(WORKDIR, "qr_login.png")
QR_HTML = os.path.join(WORKDIR, "qr_login.html")

# 已知浏览器可执行文件，按优先级排。
# 为什么不能光用 os.startfile：Windows 的「.html 文件关联」经常还挂着
# Internet Explorer（HTMLFile="...\iexplore.exe" %1），而 IE 早就被系统
# 阉割成残废状态，startfile 会拉起一个秒退的进程，页面根本不会显示。
# 2025-12-23 在本机实测就是踩了这个坑：startfile 返回成功，
# 但 Edge 进程里没有 qr_login，浏览器历史里也没有这次访问记录。
_BROWSER_EXES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe",
    r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
)


def _find_browser():
    """找一个能用的浏览器可执行文件，找不到返回 None。"""
    for p in _BROWSER_EXES:
        p = os.path.expandvars(p)
        if os.path.isfile(p):
            return p
    return None


def _open_qr_viewer():
    """在默认程序里打开二维码。

    二维码每 10 秒换一张，直接开 PNG 的话图片查看器会缓存住旧图，
    看着还是那张已经失效的码 —— 这是最容易把人坑到的细节。
    所以开的是一个 HTML 页面：每 2 秒自动刷新，并给 <img> 加随机查询串
    破掉浏览器缓存。

    返回 True/False，失败时日志里会说清楚原因，调用方要把本地路径
    打给用户（万一这台机器一个浏览器都没有）。
    """
    page = (
        "<!doctype html><meta charset='utf-8'>"
        "<title>12306 扫码登录</title>"
        "<style>body{background:#f5f5f5;font-family:system-ui;"
        "display:flex;align-items:center;justify-content:center;"
        "height:100vh;margin:0}img{width:360px;height:360px;"
        "image-rendering:pixelated;background:#fff;padding:14px;"
        "border-radius:12px;box-shadow:0 2px 16px rgba(0,0,0,.12)}</style>"
        "<img id='q' src='qr_login.png'>"
        "<script>"
        # 每秒换一次带时间戳的 src，强制浏览器重新读盘。
        # 之前这个 ?t= 是写死在 HTML 里的常量，而 HTML 只在建码时写一次，
        # 于是浏览器 reload 之后请求的还是同一个 URL —— 命中缓存，
        # 屏幕上一直是**第一张**已经过期的码。这个坑很隐蔽：页面在刷新，
        # 图片看着也在闪（重新渲染），但内容永远不变。
        "var q=document.getElementById('q');"
        "function tick(){q.src='qr_login.png?t='+Date.now();}"
        "tick();setInterval(tick,1000);"
        "</script>"
    )
    try:
        with open(QR_HTML, "w", encoding="utf-8") as f:
            f.write(page)
    except OSError as e:
        log(f"写二维码页面失败({e.__class__.__name__})", "warn")
        return False

    url = "file:///" + QR_HTML.replace("\\", "/").lstrip("/")

    # 1) 首选：直接点名 Edge / Chrome 起进程，绕开 .html 的 IE 关联
    exe = _find_browser()
    if exe:
        try:
            flags = [exe, "--new-window", url] if sys.platform == "win32" else [exe, url]
            subprocess.Popen(flags, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            return True
        except OSError:
            pass

    # 2) 退路：交给系统默认关联（可能还是 IE，但万一是 Chrome 就对了）
    try:
        if sys.platform == "win32":
            os.startfile(QR_HTML)         # noqa: S606
        elif sys.platform == "darwin":
            os.system(f"open {QR_HTML} >/dev/null 2>&1")
        else:
            os.system(f"xdg-open {QR_HTML} >/dev/null 2>&1")
        return True
    except Exception as e:                  # noqa: BLE001
        log(f"自动打开二维码失败({e.__class__.__name__})", "warn")
        return False


# ---------------------------------------------------------------- 席别映射

# 单字符席别码 -> (中文名, 余票字段)
# 字符集来自 seat_types 字段；中文/字段对应关系来自官方 aU()/cO() 函数
SEAT_CHARS = {
    "9": ("商务座",   "swz_num"),
    "M": ("一等座",   "zy_num"),
    "O": ("二等座",   "ze_num"),
    "P": ("特等座",   "tz_num"),
    "1": ("硬座",     "yz_num"),
    "2": ("软座",     "rz_num"),
    "3": ("硬卧",     "yw_num"),
    "4": ("软卧",     "rw_num"),
    "6": ("高级软卧", "gr_num"),
    "F": ("动卧",     "srrb_num"),
    "W": ("无座",     "wz_num"),
    "A": ("高级动卧", "yb_num"),
    "D": ("优选一等座", "gg_num"),
}

# 注意: seatTypeCodeForName 里还有 I=一等卧 / J=二等卧，但 59 字段里没有对应
# 余票列（只有 da[20..33] 这 12 个），它们的余票要走 queryTicketPrice 拿，
# 这里不做假映射，免得把硬卧/软卧的余票当成一等卧/二等卧报出去。

# 中文席别名 -> 单字符码（用户输入友好化）
SEAT_ALIASES = {
    "商务座": "9", "商务": "9", "特等座": "P", "特等": "P",
    "一等座": "M", "一等": "M", "二等座": "O", "二等": "O",
    "硬座": "1", "软座": "2", "硬卧": "3", "软卧": "4",
    "高级软卧": "6", "高软": "6", "动卧": "F", "高级动卧": "A",
    "优选一等座": "D", "优选一等": "D", "优选": "D",
    "无座": "W", "站票": "W",
    # D/G 动车卧铺口语
    "二等卧": "3", "一等卧": "4",
}

# 余票字段 -> 中文名（反向，用于打印整行）
NUM_FIELDS = [
    ("swz_num", "商务"), ("tz_num", "特等"), ("zy_num", "一等"),
    ("ze_num", "二等"), ("gr_num", "高软"), ("rw_num", "软卧"),
    ("yw_num", "硬卧"), ("yz_num", "硬座"), ("rz_num", "软座"),
    ("srrb_num", "动卧"), ("wz_num", "无座"), ("qt_num", "其他"),
]

# 查询结果 59 字段下标（官方 cO() 函数）
IDX = dict(
    secret=0, btn=1, train_no=2, code=3, start_sta=4, end_sta=5,
    from_sta=6, to_sta=7, start_time=8, arrive_time=9, duration=10,
    can_buy=11, yp_info=12, date=13, feature=14, location=15,
    from_no=16, to_no=17, card=18, controlled=19, gg=20, gr=21,
    qt=22, rw=23, rz=24, tz=25, wz=26, yb=27, yw=28, yz=29,
    ze=30, zy=31, swz=32, srrb=33, yp_ex=34, seat_types=35,
    exchange=36, houbu=37, houbu_limit=38, yp_info_new=39,
    dw_flag=46, stop_time=48, country=49, local_arrive=50,
    local_start=51, bed_level=53, discount=54, sale_time=55,
)

FIELD_LEN = 59


def log(msg, level="info"):
    tag = {"info": "·", "ok": "✓", "warn": "!", "err": "✗"}.get(level, "·")
    ts = datetime.now().strftime("%H:%M:%S")
    print(_safe(f"[{ts}] {tag} {msg}"), flush=True)


# ---------------------------------------------------------------- 站名库

class StationDB:
    """站名库：中文名/拼音/简拼 -> 电报码"""

    def __init__(self):
        self.by_name = {}
        self.by_code = {}
        self._load()

    def _load(self):
        if os.path.exists(STATION_FILE):
            with open(STATION_FILE, encoding="utf-8") as f:
                data = json.load(f)
        else:
            log("下载站名库 station_name.js ...")
            r = requests.get(
                CTX + "resources/js/framework/station_name.js",
                headers={"User-Agent": UA}, timeout=30)
            r.raise_for_status()
            body = re.search(r"'@(.+)'", r.text, re.S).group(1)
            data = []
            for seg in body.split("@"):
                if not seg:
                    continue
                p = seg.split("|")
                if len(p) < 8:
                    continue
                data.append([p[1], p[2], p[3], p[4], p[7]])  # 中文,电报码,拼音,简拼,城市
            with open(STATION_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            log(f"站名库已缓存: {len(data)} 站", "ok")

        for name, code, py, abbr, city in data:
            self.by_name[name] = code
            self.by_code[code] = name
            if py:
                self.by_name.setdefault(py.lower(), code)
            if abbr:
                self.by_name.setdefault(abbr.lower(), code)

    def telecode(self, name):
        name = name.strip()
        if re.fullmatch(r"[A-Za-z]{3}", name) and name.upper() in self.by_code:
            return name.upper()
        if name in self.by_name:
            return self.by_name[name]
        if name.lower() in self.by_name:
            return self.by_name[name.lower()]
        # 模糊匹配：帮用户找出到底该写哪个站名（"上海" vs "上海虹桥" 差一个字就查不到）
        fuzzy = [n for n in self.by_name if name and (name in n or n in name)]
        hint = ""
        if fuzzy:
            hint = "\n  相近站名: " + "、".join(sorted(fuzzy)[:8])
        elif name:
            hint = "\n  用 python grab.py stations <关键词> 搜索站名"
        raise SystemExit(f"未知车站: {name}{hint}")

    def cname(self, code):
        return self.by_code.get(code, code)


# ---------------------------------------------------------------- 会话

def _strip_jsonp(text):
    """把 JSONP 包装剥掉，返回 dict；不是 JSONP/JSON 就返回 None。

    官方 passport 用 jQuery 的 `dataType:'jsonp', jsonp:'callback'`，
    响应体形如：
        /**/jQuery123({"result_message":"用户未登录","result_code":1});
    也见过 `callback({...})` 和裸 `{...}`。
    """
    if not text:
        return None
    t = text.strip()
    if t.startswith("/*"):
        # /**/cb({...});  —— 去掉注释前缀
        i = t.find("*/")
        if i >= 0:
            t = t[i + 2:].strip()
    if t.endswith(";"):
        t = t[:-1].strip()
    # cb({...}) / ({...}) 形式
    if "(" in t and t.endswith(")"):
        a = t.find("(")
        name = t[:a].strip()
        inner = t[a + 1:-1].strip()
        if not name or all(c.isalnum() or c in "_$." for c in name):
            t = inner
    try:
        j = json.loads(t)
    except (ValueError, TypeError):
        return None
    return j if isinstance(j, dict) else None


def _extract_tk(j):
    """从 uamtk 响应里挖出票据 tk，返回字符串。

    官方 JS（login_new_v*.js）里有这么一段：

        var apptk = data.newapptk || data.apptk;
        $.popup_login_control(apptk);
        ...
        popup_login_control: function (apptk) {
            data: { tk: typeof apptk == 'object' ? apptk.tk : apptk }

    官方自己判断了 `typeof apptk == 'object'` —— 说明 newapptk **有时候是个
    对象**（形如 {"tk": "..."}），不一定是裸字符串。

    踩坑点：直接把 dict 塞进 requests 的 data 会被 urlencode 成
    `tk=%7B%27tk%27%3A...%7D`，服务端肯定认不出这张票据，症状是
    「扫码明明成功了，却报 uamtk 失败 / 登录校验失败」。

    这里统一处理：dict 就取其中的 tk 字段（顺带兼容几个可能的别名）。
    """
    raw = j.get("newapptk") or j.get("apptk")
    if isinstance(raw, dict):
        for k in ("tk", "newapptk", "apptk", "token", "value"):
            v = raw.get(k)
            if isinstance(v, str) and v:
                return v
        # 对象里没有明显叫 tk 的字段，就退而求其次找第一个字符串值
        for v in raw.values():
            if isinstance(v, str) and v:
                return v
        return ""
    if isinstance(raw, str):
        return raw.strip()
    return ""


class TicketSession:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({
            "User-Agent": UA,
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Origin": BASE,
        })
        self.left_ticket_url = None
        self.repeat_token = None
        self.json_att = None
        self._load_cookies()

    # -- cookie 持久化
    def _load_cookies(self):
        if not os.path.exists(COOKIE_FILE):
            return
        try:
            with open(COOKIE_FILE, encoding="utf-8") as f:
                for c in json.load(f):
                    self.s.cookies.set(c["name"], c["value"],
                                       domain=c.get("domain"), path=c.get("path", "/"))
            log("已载入本地 cookie")
        except Exception as e:
            log(f"cookie 载入失败: {e}", "warn")

    def save_cookies(self):
        data = [{"name": c.name, "value": c.value, "domain": c.domain,
                 "path": c.path, "expires": c.expires}
                for c in self.s.cookies]
        with open(COOKIE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        log(f"cookie 已保存 -> {COOKIE_FILE}", "ok")

    # -- 基础请求
    def get(self, path, params=None, **kw):
        return self._req("GET", path, params=params, **kw)

    def post(self, path, data=None, **kw):
        return self._req("POST", path, data=data, **kw)

    def _req(self, method, path, data=None, params=None, referer=None,
             timeout=20, retry=2, allow_redirects=True, headers_extra=None):
        if path.startswith("http"):
            url = path
        elif path.startswith("/"):
            url = BASE + path          # passport 系列在站点根下，不在 /otn/ 下
        else:
            url = CTX + path
        headers = {}
        if referer:
            headers["Referer"] = referer
        if headers_extra:
            headers.update(headers_extra)
        for attempt in range(retry + 1):
            try:
                r = self.s.request(method, url, data=data, params=params,
                                   headers=headers, timeout=timeout,
                                   allow_redirects=allow_redirects)
                if r.status_code == 429:
                    log("被限流 429，退避 10s", "warn")
                    time.sleep(10)
                    continue
                return r
            except requests.RequestException as e:
                if attempt == retry:
                    raise
                log(f"请求异常({e.__class__.__name__})，重试 {attempt + 1}/{retry}", "warn")
                time.sleep(1.5)
        return None

    def json(self, r):
        """解析响应；顺带把响应里的 attributes / repeatSubmitToken 收进会话。

        官方 ots_global 的 ajax 包装（passenger_js.js / common_js.js 里那段
        `$.ajax=function(...)`）就是干这事的：
            if(y.attributes){j=y.attributes}
            if(y.repeatSubmitToken&&y.repeatSubmitToken!=""){a=y.repeatSubmitToken}
        之后每个请求自动带上 _json_att 和 REPEAT_SUBMIT_TOKEN。
        """
        if r is None:
            return {}
        try:
            j = r.json()
        except ValueError:
            # 可能是 JSONP：/**/callback({...}); —— 官方 passport 用 dataType:'jsonp'
            j = _strip_jsonp(r.text or "")
            if j is None:
                return {}
        if isinstance(j, dict):
            if j.get("attributes"):
                self.json_att = j["attributes"]
            tok = j.get("repeatSubmitToken")
            if tok:
                self.repeat_token = tok
        return j

    # -- 初始化：拿到当前查询路径
    def bootstrap(self):
        self.get("login/init", referer=BASE + "/otn/resources/login.html")
        r = self.get("leftTicket/init?linktypeid=dc",
                     referer=BASE + "/otn/leftTicket/init")
        m = re.search(r"CLeftTicketUrl\s*=\s*'([^']+)'", r.text or "")
        if m:
            self.left_ticket_url = m.group(1)
        else:
            self.left_ticket_url = "leftTicket/query"
            log("未能从页面取到 CLeftTicketUrl，回退默认值", "warn")
        log(f"查询路径: {self.left_ticket_url}")
        return self.left_ticket_url

    # -- 登录态
    def check_login(self):
        """login/checkUser：同时刷新 _json_att（官方 checkusermdId = data.attributes）"""
        r = self.post("login/checkUser", data={})
        j = self.json(r)
        att = j.get("attributes")
        if att:
            self.json_att = att
        return bool((j.get("data") or {}).get("flag")), j

    # -- 扫码登录换票据
    def prime_passport(self):
        """建立 passport 会话（官方 login.html 加载时干的事）。

        官方 popup_uamIsLogin() 会 POST /passport/web/auth/uamtk-static，
        这次调用会种下 **/_passport_session** cookie。不种这个 cookie，
        后面 uamtk 拿不到票据（或者拿到一个不认账的会话）。

        幂等：重复调用无害。
        """
        r = self.post("/passport/web/auth/uamtk-static", data={"appid": "otn"},
                      referer=BASE + "/otn/resources/login.html")
        j = self.json(r)
        code = str(j.get("result_code", ""))
        has = "_passport_session" in self.s.cookies.get_dict()
        if code == "0":
            return True, "已登录"
        if has:
            return True, "passport 会话已建立"
        return False, (f"uamtk-static 异常: result_code={code} "
                       f"{j.get('result_message') or ''}")

    def fetch_apptk(self):
        """向统一认证中心要票据（apptk），返回 (tk, 说明)。

        路径是硬知识，别想当然：
        官方 login_new_v*.js 里写的是
            var popup_passport_uamtk = popup_passport_baseUrl + 'web/auth/uamtk'
            var popup_passport_apptk_static = popup_passport_baseUrl + 'web/auth/uamtk-static'
        即 **/passport/web/auth/uamtk**。
        而 '/passport/web/uamtk' 这个路径在 12306 上根本不存在——
        服务器直接 302 到 www.12306.cn/mormhweb/logFiles/error.html，
        响应体是一张「铁路客户服务中心」的错误页 HTML，不是 JSON。
        老脚本打的就是这个错路径，于是 r.json() 抛 ValueError -> sess.json()
        吞掉返回 {} -> newapptk 取不到 -> 报「uamtk 失败，拿不到登录票据」。

        官方用 dataType:'jsonp' + jsonp:'callback'，带 callback 参数时响应体是
        /**/callback({...}); 这种 JSONP 包装，得先剥掉再 json.loads。
        这里不传 callback（服务端照样回纯 JSON），但剥壳逻辑留着，
        因为有些账号/节点会强制走 JSONP。

        返回 (tk, 说明)：tk 为空时说明里带真实原因（result_message / HTTP 状态）。
        """
        paths = ("/passport/web/auth/uamtk", "/passport/web/uamtk")
        notes = []
        for path in paths:
            r = self.post(path, data={"appid": "otn"},
                          referer=BASE + "/otn/resources/login.html",
                          allow_redirects=False)
            if r is None:
                notes.append(f"{path}: 无响应")
                continue
            # 302 到错误页 = 这个路径不存在或被 WAF 挡了，换下一个
            if r.status_code in (301, 302, 303, 307, 308):
                loc = r.headers.get("Location") or ""
                notes.append(f"{path}: HTTP {r.status_code} -> {loc}")
                continue
            txt = (r.text or "").strip()
            j = _strip_jsonp(txt)
            if j is None:
                notes.append(f"{path}: 响应不是 JSON"
                             f"（HTTP {r.status_code}，{len(txt)} 字节，"
                             f"开头 {(txt[:60] or '(空)')!r}）")
                continue
            code = str(j.get("result_code", ""))
            if code == "0":
                tk = _extract_tk(j)
                if tk:
                    return tk, f"{path}: 拿到票据"
                notes.append(f"{path}: result_code=0 但没有票据字段")
                continue
            msg = j.get("result_message") or j.get("message") or ""
            notes.append(f"{path}: result_code={code} {msg}".strip())
        # 优先报「真实业务原因」（有 result_code 的那条），再报路径层面的问题
        for n in notes:
            if "result_code=" in n:
                return None, n
        return None, " | ".join(notes) if notes else "所有候选路径都失败"

    def passengers(self):
        r = self.post("confirmPassenger/getPassengerDTOs", data=_order_tokens(self),
                      referer=CTX + "view/index.html")
        j = self.json(r)
        d = j.get("data") or {}
        if d.get("noLogin") == "true":
            raise SystemExit("未登录或登录已失效，先执行: python grab.py login")
        return d.get("normal_passengers") or []


# 扫码成功后，服务端要把登录态从「passport 已授权」同步到「otn 已登录」，
# 这中间有个几百毫秒到几秒的传播延迟。立刻去换票据有时会拿到
# 「用户未登录」—— 这不是失败，只是还没同步完。
TICKET_RETRY = 6        # 最多试几次
TICKET_RETRY_WAIT = 1.2  # 每次失败等多久再试（会累加一点随机，避免节奏太规律）
TICKET_SETTLE = 0.8     # 扫码成功后先静默等这么久，让服务端同步


def exchange_ticket(sess, log=None):
    """扫码成功之后换登录票据。返回 (成功?, 说明)。

    完整链路（照抄官方 login_new_v*.js）：

        checkqr 返回 2（手机已授权）
          → POST /passport/web/auth/uamtk   {appid: otn}     拿 newapptk
          → POST /otn/uamauthclient          {tk: ...}        换 otn 会话
          → POST /otn/login/checkUser        {}                校验登录态

    这里比 cmd_login 多了两件事：

    1. **重试**。扫码确认到 passport 会话真正生效之间有传播延迟，
       第一次去换票据偶尔会拿到「用户未登录」。重试几次就好。
    2. **每一步都打原始响应**。真出问题时（用户手机上明明点了确认，
       日志却写「uamtk 失败」）光看「失败」两个字没法定位，必须能看到
       服务端到底说了什么。

    说明里会带上最后一次失败的真实原因。

    `log` 参数默认用模块级的 log()。注意不能写成 `log=log` 当默认值——
    默认值在函数定义时就绑定了，而 gui.py 是运行时把 `grab.log` 整个换掉的，
    那样界面版就收不到这里的日志了。这里在调用时才去取。
    """
    if log is None:
        log = globals()["log"]
    last = "未知原因"
    for attempt in range(1, TICKET_RETRY + 1):
        if attempt == 1:
            time.sleep(TICKET_SETTLE)
        else:
            time.sleep(TICKET_RETRY_WAIT + random.uniform(0, 0.5))

        tk, why = sess.fetch_apptk()
        if not tk:
            last = why
            log(f"换票据第 {attempt}/{TICKET_RETRY} 次没拿到票据：{why}", "warn")
            continue

        r = sess.post("uamauthclient", data={"tk": tk})
        j = sess.json(r)
        code = str(j.get("result_code", ""))
        if code != "0":
            last = (f"uamauthclient result_code={code} "
                    f"{j.get('result_message') or ''}").strip()
            log(f"换票据第 {attempt}/{TICKET_RETRY} 次 uamauthclient 失败：{last}",
                "warn")
            continue

        ok, _ = sess.check_login()
        if ok:
            log(f"登录票据换取成功（第 {attempt} 次）", "ok")
            return True, f"第 {attempt} 次尝试成功，票据 {len(tk)} 字符"
        last = "uamauthclient 通过但 login/checkUser 返回未登录"
        log(f"换票据第 {attempt}/{TICKET_RETRY} 次 checkUser 未通过", "warn")

    return False, last


# ---------------------------------------------------------------- 扫码登录：二维码管家

# 服务端给扫码登录的二维码只有 ~20 秒寿命。下面几个数都是实测值，
# 别拍脑袋改小 —— 改小只会让码更早失效。
QR_TTL = 20.5        # 码的服务端寿命，实测 20.3~20.7s
QR_ROTATE = 10.0     # 每隔多久换一个新码（屏幕上的码至少还剩 10s 可扫）
QR_POLL_GAP = 0.7    # 轮询两个码之间的间隔（单码轮询周期 ≈ 码数 × 这个值）
QR_PIN_GAP = 0.4     # 已经识别（code=1）之后盯紧那个码
QR_MAX_LIVE = 4      # 最多同时保留几个活码
QR_GRACE = 4.0       # 过了 TTL 再宽限一会儿，别把「刚好卡边界」的码误杀

# 状态优先级：2 登录成功 > 1 待授权 > 5 系统异常 > 0 等待扫码
_QR_PRIO = {"0": 0, "5": 1, "1": 2, "2": 3}


class QrKeeper:
    """滚动续码的二维码管家。

    背景（都是实测结论，别再重复踩一遍）：

    * 12306 服务端给扫码登录的二维码只有 **~20 秒**寿命。create-qr64 之后的
      20.3~20.7 秒，checkqr 就返回 ``result_code=3``「二维码已失效」。
    * 官方网页页面（Edge 真浏览器抓包实测）建的码寿命**完全一样**，
      也是 20.1 秒；过期后页面停在「二维码已失效 / 刷新」，
      **不会自动续码**，得人点一下刷新按钮。
    * 但 **建新码不会顶掉旧码**：服务端每个 uuid 独立计时，互不干扰。
      连续建 10 个码，前 4 个照常在 20 秒后过期，后面的照常有效。
      （_ref/probe_qrlife6.py、_ref/probe_qrrotate.py）

    所以这里用「滚动窗口」：

    * 每 QR_ROTATE 秒建一个新码，屏幕显示最新那个 —— 它至少还有 10 秒
      寿命，够人扫完再点确认。
    * 旧码不摘，**同时轮询所有活码**。用户扫的是上一张旧图也一样能捕捉到
      ``code=1`` → ``code=2``，不会漏。
    * 一旦任何码返回 1（手机已识别、待授权），冻结续码，专注盯那一个码。

    用法::

        keeper = QrKeeper(sess, on_new=lambda slot: ...)
        code, slot = keeper.run(deadline=time.time() + 180)
    """

    def __init__(self, sess, rotate=QR_ROTATE, max_live=QR_MAX_LIVE,
                 on_new=None, on_event=None, should_stop=None):
        self.sess = sess
        self.rotate = rotate
        self.max_live = max_live
        self.on_new = on_new        # callable(slot)：新码建好了
        self.on_event = on_event    # callable(code, slot)：状态变了
        self.should_stop = should_stop or (lambda: False)
        self.slots = []             # 活码列表
        self.frozen = False
        self.created = 0
        self.last_code = "0"

    # -- 建码
    def _create(self):
        r = self.sess.post("/passport/web/create-qr64", data={"appid": "otn"},
                            referer=BASE + "/otn/resources/login.html")
        j = self.sess.json(r)
        if str(j.get("result_code")) != "0":
            return None, (j.get("result_message") or
                          f"result_code={j.get('result_code')}")
        try:
            png = base64.b64decode(j["image"])
        except (KeyError, ValueError, TypeError):
            return None, "响应里没有可解码的 image 字段"
        return (j.get("uuid"), png), None

    def rotate_now(self):
        """建一个新码挂上。返回 (slot, None) 或 (None, 原因)。"""
        got, err = self._create()
        if not got:
            return None, err
        uuid, png = got
        if not uuid:
            return None, "响应里没有 uuid"
        now = time.time()
        slot = {"uuid": uuid, "png": png, "born": now,
                "deadline": now + QR_TTL, "state": "0",
                "last_poll": 0.0, "retry_at": 0.0, "pinned": False}
        self.slots.append(slot)
        self.created += 1
        self._prune()
        if self.on_new:
            try:
                self.on_new(slot)
            except Exception as e:              # noqa: BLE001
                log(f"新码回调出错: {e.__class__.__name__}", "warn")
        return slot, None

    def _prune(self):
        now = time.time()
        keep = []
        for s in self.slots:
            if s.get("dead"):
                continue
            if s["state"] == "3" and now > s["retry_at"]:
                continue
            if now - s["born"] > QR_TTL + QR_GRACE and not s.get("pinned"):
                continue
            keep.append(s)
        if len(keep) > self.max_live:
            keep.sort(key=lambda s: s["born"])
            keep = keep[-self.max_live:]
        self.slots = keep
        # 被钉住的码如果死了（用户扫了个快过期的码，手机那边失败了），
        # 得解冻回去继续换码，否则就卡死在这了。
        if self.frozen and not any(s.get("pinned") for s in keep):
            self.frozen = False
            for s in keep:
                s["pinned"] = False

    def _check(self, slot):
        """问一次服务端这个码的状态。

        官方浏览器发的 body 只有 uuid + appid（RAIL_DEVICEID / RAIL_EXPIRATION
        在官方页面上压根不存在，jQuery 遇到 undefined 会整个 key 省掉），
        这里就照抄官方，只发 uuid + appid。
        """
        r = self.sess.post("/passport/web/checkqr",
                            data={"uuid": slot["uuid"], "appid": "otn"})
        return str(self.sess.json(r).get("result_code", "5"))

    def poll_all(self):
        """轮询所有活码一轮。返回 (code, slot)。

        code 的优先级：2 > 1 > 5 > 0。
        "1"（手机已识别、待授权）不提前返回 —— 要把这一轮里其他码也扫完，
        免得某个码在别的码之前一步就成功了。
        """
        best_code, best_slot = "0", None
        for s in list(self.slots):
            if self.should_stop():
                return "stop", None
            now = time.time()
            if now < s.get("retry_at", 0):
                continue
            gap = QR_PIN_GAP if s.get("pinned") else QR_POLL_GAP
            if now - s["last_poll"] < gap:
                continue
            s["last_poll"] = now
            try:
                c = self._check(s)
            except Exception:                    # noqa: BLE001
                c = "5"
            if c == "2":
                s["state"] = c
                return "2", s
            if c == "1":
                s["state"] = c
                s["pinned"] = True
                self.frozen = True
            elif c == "3":
                s["state"] = "3"
                # 可能是用户刚好在失效那一瞬扫的。先留 1.5s 复检一次再判死。
                if s.get("retry_at"):
                    s["dead"] = True
                    s["pinned"] = False
                else:
                    s["retry_at"] = now + 1.5
                continue
            else:
                s["state"] = c
                s["retry_at"] = 0.0
            if best_slot is None or _QR_PRIO.get(c, 0) > _QR_PRIO.get(best_code, 0):
                best_code, best_slot = c, s
        self._prune()
        return best_code, best_slot

    def current(self):
        """当前应该显示的码：最新那个还没死的。"""
        alive = [s for s in self.slots if not s.get("dead")]
        if not alive:
            return None
        return max(alive, key=lambda s: s["born"])

    def run(self, deadline, poll_every=0.25):
        """主循环：滚动续码 + 轮询，直到登录成功 / 超时 / 被取消。

        返回 (code, slot)：
          '2'   登录成功（扫码并已在手机上确认）
          '0'   超时没扫到
          'stop' 被调用方取消
          'err' 建码就失败了
        """
        slot, err = self.rotate_now()
        if not slot:
            return "err", err
        next_create = time.time() + self.rotate

        while time.time() < deadline:
            if self.should_stop():
                return "stop", None

            code, s = self.poll_all()
            if code != self.last_code:
                self.last_code = code
                if self.on_event:
                    try:
                        self.on_event(code, s)
                    except Exception as e:      # noqa: BLE001
                        log(f"状态回调出错: {e.__class__.__name__}", "warn")
            if code == "2":
                return "2", s
            if code == "stop":
                return "stop", None

            # 续码：没冻结、也到期了该换，就换一个新的
            if not self.frozen and time.time() >= next_create:
                ns, err = self.rotate_now()
                next_create = time.time() + (self.rotate if ns else 5.0)
                if not ns:
                    log(f"换码失败，5 秒后再试: {err}", "warn")

            time.sleep(poll_every)

        return "0", None


# ---------------------------------------------------------------- 扫码登录

def cmd_login(args):
    sess = TicketSession()
    sess.bootstrap()

    # 先建立 passport 会话（官方 login.html 加载时先干这个），
    # 再去要二维码，这样 uuid 和 _passport_session 是同一套会话。
    ok, why = sess.prime_passport()
    log(f"passport 会话: {why}")

    state = {"opened": False}

    def on_new(slot):
        with open(QR_FILE, "wb") as f:
            f.write(slot["png"])
        if not state["opened"]:
            state["opened"] = True
            _open_qr_viewer()
            print("\n  用手机 12306 App 扫描上面的二维码并确认登录")
            print(f"  （二维码每 {args.rotate:.0f} 秒自动换一张，扫哪张都算数）\n")
        log(f"二维码已更新（第 {keeper.created} 个，有效期 {QR_TTL:.0f} 秒）", "ok")

    def on_event(code, slot):
        msg = {"0": "等待扫码", "1": "已扫码，请在手机上确认",
               "2": "登录成功", "3": "二维码失效", "5": "系统异常"}.get(code, code)
        log(msg)

    # 注意：on_new / on_event 必须真的传给 keeper。
    # 之前这里漏传了，结果二维码不落盘、不弹窗、日志也不打 ——
    # 命令行跑起来就是「打了两行日志然后干等」，看着像卡死。
    keeper = QrKeeper(sess, rotate=args.rotate,
                      on_new=on_new, on_event=on_event)

    code, detail = keeper.run(deadline=time.time() + args.timeout)
    if code == "err":
        log(f"二维码生成失败: {detail}", "err")
        return 1
    if code == "0":
        log("等待扫码超时", "err")
        return 1
    if not state["opened"]:
        _open_qr_viewer()

    # 换取登录态：向统一认证中心要 apptk，再换 uamauthclient 票据
    ok, why = exchange_ticket(sess)
    if not ok:
        log(f"uamtk 失败，拿不到登录票据 -> {why}", "err")
        return 1
    sess.save_cookies()
    log("登录成功", "ok")
    n = len(sess.passengers())
    log(f"常用乘车人 {n} 位")
    return 0


# ---------------------------------------------------------------- 余票查询

def parse_row(raw, stations):
    f = urllib.parse.unquote(raw).split("|")
    if len(f) < FIELD_LEN:
        return None
    g = lambda k: f[IDX[k]] if IDX[k] < len(f) else ""

    seats = {}
    for ch in sorted(set(g("seat_types"))):
        if ch not in SEAT_CHARS:
            continue
        name, field = SEAT_CHARS[ch]
        idx = IDX.get(field[:-4] if field.endswith("_num") else field)
        val = f[idx] if idx is not None and idx < len(f) else ""
        seats[ch] = {"name": name, "left": val}

    return {
        "raw": f,
        "secret": g("secret"),
        "train_no": g("train_no"),
        "code": g("code"),
        "from_sta": g("from_sta"),
        "to_sta": g("to_sta"),
        "from_name": stations.cname(g("from_sta")),
        "to_name": stations.cname(g("to_sta")),
        "start": g("start_time"),
        "arrive": g("arrive_time"),
        "duration": g("duration"),
        "can_buy": g("can_buy"),
        "btn": g("btn"),
        "sale_time": g("sale_time"),
        "seat_types": g("seat_types"),
        "bed_level": g("bed_level"),
        "discount": g("discount"),
        "seats": seats,
        "date": g("date"),
    }


def left_num(v):
    """余票值 -> 可购数量估计；0 表示不可买"""
    if v == "有":
        return 99
    if v == "无":
        return 0
    if not v:
        return 0
    try:
        return int(v)
    except ValueError:
        return 0


def query_once(sess, stations, from_sta, to_sta, day, purpose_codes="ADULT"):
    """查余票。purpose_codes 官方 c3()：成人 "ADULT"、学生 "0X00"/"0X1C"。"""
    if not sess.left_ticket_url:
        sess.bootstrap()
    params = {
        "leftTicketDTO.train_date": day,
        "leftTicketDTO.from_station": from_sta,
        "leftTicketDTO.to_station": to_sta,
        "purpose_codes": purpose_codes,
    }
    r = sess.get(f"{sess.left_ticket_url}?{urllib.parse.urlencode(params)}",
                 referer=CTX + "leftTicket/init")
    j = sess.json(r)
    if not j.get("status") and not j.get("data"):
        # 路径可能轮换，重新探测
        log("查询返回异常，重新探测查询路径", "warn")
        sess.bootstrap()
        return []
    rows = (j.get("data") or {}).get("result") or []
    out = []
    for raw in rows:
        row = parse_row(raw, stations)
        if row:
            out.append(row)
    return out


def want_seats(row, seats_wanted):
    """返回可买的 (char, name, left) 列表，按用户偏好顺序"""
    hits = []
    for ch in seats_wanted:
        info = row["seats"].get(ch)
        if not info:
            continue
        if left_num(info["left"]) > 0:
            hits.append((ch, info["name"], info["left"]))
    # WZ 无座降级规则（官方 JS 行为）：无座没票但有硬座/二等座时，用后者下单
    if not hits and "W" in seats_wanted:
        for fallback in ("1", "O"):
            info = row["seats"].get(fallback)
            if info and left_num(info["left"]) > 0:
                hits.append((fallback, info["name"], info["left"]))
                break
    return hits


def resolve_seats(text):
    out = []
    for tok in re.split(r"[,\s]+", text.strip()):
        if not tok:
            continue
        if tok in SEAT_ALIASES:
            out.append(SEAT_ALIASES[tok])
        elif len(tok) == 1 and tok.upper() in SEAT_CHARS:
            out.append(tok.upper())
        else:
            raise SystemExit(f"无法识别的席别: {tok}")
    return out


def sale_status(row, now=None):
    """起售状态：'not_yet' / 'suspended' / 'on'。

    [55] sale_time 是**这一趟车自己的开售时刻**（'202612231800' =
    2026-12-23 18:00），不是「当天已开售时刻」，也不是放票批次时刻。
    指向未来 = 还没到放票时间；已经过去 = 开售了（含余票为「无」的 'N' 行）。
    [1] btn 是按钮文案（'预订' / '18点起售' / '列车运行图调整,暂停发售'）。
    sale_time 缺失时按 btn 兜底：停售文案归 suspended，含「起售」归 not_yet。
    """
    now = now or datetime.now()
    if row.get("can_buy") == "Y":
        return "on"
    st = row.get("sale_time") or ""
    if len(st) == 12 and st.isdigit():
        try:
            sale_dt = datetime.strptime(st, "%Y%m%d%H%M")
        except ValueError:
            sale_dt = None
        if sale_dt is not None:
            return "not_yet" if sale_dt > now else "on"
    btn = row.get("btn") or ""
    if "停售" in btn or "调整" in btn:
        return "suspended"
    # sale_time 缺失、按钮文案也没有：只要 can_buy 还标着没到时间，
    # 就当「未开售」，别静默当成已开售（那会漏掉真正还没放票的车次）
    if btn:
        return "not_yet" if "起售" in btn else "on"
    return "not_yet" if row.get("can_buy") != "Y" else "on"


def print_rows(rows, seats_wanted, limit=None):
    shown = rows if limit is None else rows[:limit]
    for r in shown:
        seats = []
        for ch in seats_wanted:
            info = r["seats"].get(ch)
            if info:
                left = info["left"]
                seats.append(f"{info['name']}:"
                             f"{'未开售' if left == '*' else (left or '无')}")
        sale = ""
        st = sale_status(r)
        if st == "not_yet":
            t = r.get("sale_time") or ""
            sale = (f" [{t[8:10]}:{t[10:12]} 起售]"
                    if len(t) == 12 and t.isdigit() else f" [{r.get('btn')}]")
        elif st == "suspended":
            sale = f" [{r.get('btn') or '停售'}]"
        print(_safe(f"  {r['code']:<8} {r['start']}→{r['arrive']} "
                    f"{r['duration']:<6} {r['from_name']}→{r['to_name']}  "
                    f"{' '.join(seats)}{sale}"))


def check_date(day):
    """日期必须是 YYYY-MM-DD 且可解析；否则 12306 只会静默返回 0 趟，
    看起来像脚本坏了。"""
    try:
        d = datetime.strptime(day, "%Y-%m-%d").date()
    except ValueError:
        raise SystemExit(f"日期格式不对: {day}（要 YYYY-MM-DD，如 2026-12-28）")
    if d < date.today():
        raise SystemExit(f"日期已过: {day}")
    return d


def cmd_query(args):
    check_date(args.date)
    stations = StationDB()
    f_code = stations.telecode(args.frm)
    t_code = stations.telecode(args.to)
    seats_wanted = resolve_seats(args.seats) if args.seats else list("9MPO12346FW")
    sess = TicketSession()
    sess.bootstrap()
    rows = query_once(sess, stations, f_code, t_code, args.date)
    log(f"{stations.cname(f_code)}→{stations.cname(t_code)} {args.date} 共 {len(rows)} 趟")
    if args.trains:
        codes = {c.strip().upper() for c in args.trains.split(",")}
        rows = [r for r in rows if r["code"].upper() in codes]
    print_rows(rows, seats_wanted, args.limit)
    return 0


# ---------------------------------------------------------------- 下单

def js_date_to_string(ms):
    """复刻 JS ``new Date(ms).toString()`` 的输出。

    官方 getQueueCount 用的是
    ``new Date(orderRequestDTO.train_date.time).toString()``，
    也就是 **出发日零点** 的本地时间，不是「现在」。

    V8 在中文 locale 下的格式是：
    ``Wed Dec 30 2026 00:00:00 GMT+0800 (China Standard Time)``
    """
    if not ms:
        return ""
    tz = timezone(timedelta(hours=8))
    d = datetime.fromtimestamp(ms / 1000, tz)
    week = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][d.weekday()]
    month = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
             "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][d.month - 1]
    return (f"{week} {month} {d.day:02d} {d.year} "
            f"{d.strftime('%H:%M:%S')} GMT+0800 (China Standard Time)")


_JS_LITERALS = {"null": "None", "true": "True", "false": "False"}


def _js_literal_to_py(blob):
    """把 JS 对象字面量里的 null/true/false 换成 Python 的 None/True/False。

    只处理字符串**外面**的裸关键字 —— 字符串里面的 'null' 是数据不是关键字，
    得原样留着。
    """
    out = []
    i, n = 0, len(blob)
    while i < n:
        c = blob[i]
        if c in "'\"":
            q = c
            out.append(c)
            i += 1
            while i < n:
                ch = blob[i]
                if ch == "\\" and i + 1 < n:
                    out.append(blob[i:i + 2])
                    i += 2
                    continue
                out.append(ch)
                if ch == q:
                    i += 1
                    break
                i += 1
            continue
        if c.isalpha() or c == "_":
            j = i
            while j < n and (blob[j].isalnum() or blob[j] == "_"):
                j += 1
            word = blob[i:j]
            out.append(_JS_LITERALS.get(word, word))
            i = j
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _extract_js_object(html, varname):
    """从 HTML 里抠出一个 JS 对象字面量变量，返回 dict（失败返回 {}）。"""
    m = re.search(r"var\s+" + re.escape(varname) + r"\s*=\s*", html)
    if not m:
        return {}
    start = html.find("{", m.end())
    if start < 0:
        return {}
    depth, i = 0, start
    in_str, esc = False, False
    while i < len(html):
        c = html[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c in "'\"":
                in_str = False
        else:
            if c in "'\"":
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    break
        i += 1
    blob = html[start:i + 1]
    # 先按 JSON 试（少数情况页面会给双引号的合法 JSON）
    try:
        return json.loads(blob)
    except ValueError:
        pass
    # 再按 JS 字面量试：单引号 + null/true/false
    try:
        import ast
        return ast.literal_eval(_js_literal_to_py(blob))
    except (ValueError, SyntaxError):
        return {}


def parse_init_dc(html):
    """从 initDc 页面里抠出下单四要素和 repeat token。

    关键点（踩过的坑）：

    1. 四要素 **不在** checkOrderInfo 响应里。新版 checkOrderInfo 只回
       ``data.submitStatus`` / ``canChooseSeats`` / ``choose_Seats`` 之类，
       没有 ``result`` 字段 —— 官方老代码里
       ``result.split('#')`` 那套取法已经失效了。

    2. 四要素在 initDc 页面里的两个 JS 对象变量中：
       ``var ticketInfoForPassengerForm = {...}`` 给 key_check_isChange /
       leftTicketStr / isAsync，``var orderRequestDTO = {...}`` 给 train_location。

    3. 这两个变量是 **JavaScript 对象字面量**，不是 JSON：键和值用**单引号**，
       空值写 ``null``，布尔写 ``true``/``false``。所以 json.loads 直接失败，
       ast.literal_eval 也会在 null 上失败 —— 早先的代码 catch 掉异常返回 {}，
       于是四要素全是 None，链路在「未取到 key_check_isChange，无法下单」处断掉，
       而且**不报错**，看起来像服务端拒绝。

    4. repeat token：页面里 ``globalRepeatSubmitToken`` 有时是 null，
       真 token 由 checkOrderInfo 响应带回来（见 submit_order 第 4 步）。
    """
    info = {}
    m = re.search(r"globalRepeatSubmitToken\s*=\s*[\'\"]?([^\'\"\s;]+)[\'\"]?", html)
    if m:
        tok = m.group(1).strip()
        # 新版 initDc 里这个变量恒为 null，真 token 由 checkOrderInfo 响应回填。
        # 不过滤的话会把字符串 "null" 当成 token 一路发出去。
        if tok.lower() not in ("null", "undefined", "false"):
            info["token"] = tok

    form = _extract_js_object(html, "ticketInfoForPassengerForm")
    info.update(form)

    # orderRequestDTO 里才有 train_location（ticketInfoForPassengerForm
    # 里那个 train_location 是 null）
    order_dto = _extract_js_object(html, "orderRequestDTO")
    if order_dto.get("train_location"):
        info["train_location"] = order_dto["train_location"]
    if not info.get("purpose_codes") and form.get("purpose_codes"):
        info["purpose_codes"] = form["purpose_codes"]
    return info


# 官方 ticket_submit_order.passenger_type / ticket_type 取值
PASSENGER_TYPES = ("1", "2", "3", "4")   # 成人 / 儿童 / 学生 / 残疾


def build_passenger_strings(seat_char, chosen, ticket_type=None):
    """按官方 getpassengerTickets() / getOldPassengers() 原样拼。

    官方 passengerInfo_js.js：

        getpassengerTickets  字段序 =
            seat_type, "0", ticket_type, name, id_type, id_no,
            phone, save_status, allEncStr          （用 "_" 连接，去掉尾 "_"）

        getOldPassengers    字段序 =
            name, id_type, id_no, passenger_type    （用 "_" 连接，**保留尾 "_"**）

    两个坑：
      1. 第 2 位是**字面量 "0"**，不是票种。位置写错整串会被服务端拒。
      2. 第 3 位是 ticket_type（1 成人 / 2 儿童 / 3 学生 / 4 残疾），
         不是 passenger_type —— 两者取值域相同但含义不同，学生票是特例。

    save_status：官方普通乘车人是 "" → 转成 "N"；手动新增的乘车人才是 "Y"。
    """
    ptk, old = [], []
    for p in chosen:
        name = p.get("passenger_name", "")
        id_type = p.get("passenger_id_type_code", "1")
        id_no = p.get("passenger_id_no", "")
        ptype = p.get("passenger_type", "1")
        phone = p.get("mobile_no") or p.get("phone_no") or ""
        enc = p.get("allEncStr", "")
        if ticket_type:
            tt = ticket_type
        elif ptype in PASSENGER_TYPES:
            tt = ptype
        else:
            tt = "1"
        ptk.append(",".join([seat_char, "0", tt, name, id_type,
                             id_no, phone, "N", enc]))
        old.append(",".join([name, id_type, id_no, ptype]) + "_")
    return "_".join(ptk), "".join(old)


def _order_tokens(sess):
    """官方 ots_global 包装会给每个 ajax 追加 _json_att 与 REPEAT_SUBMIT_TOKEN。
    两者来源不同：_json_att 来自任一响应的 attributes，REPEAT_SUBMIT_TOKEN
    来自 globalRepeatSubmitToken。"""
    d = {}
    if sess.json_att:
        d["_json_att"] = sess.json_att
    if sess.repeat_token and sess.repeat_token.lower() not in ("null", "undefined"):
        d["REPEAT_SUBMIT_TOKEN"] = sess.repeat_token
    return d


def submit_order(sess, stations, row, seat_char, chosen, day, dry=False,
                 use_check_order=True, choose_seats="", purpose_codes="ADULT"):
    """完整下单，顺序严格对齐官方 queryLeftTicket 前端 JS：

        login/checkUser
          -> leftTicket/submitOrderRequest
          -> confirmPassenger/initDc?N|Y
          -> confirmPassenger/checkOrderInfo
          -> confirmPassenger/getQueueCount
          -> confirmSingleForQueue | confirmSingle
          -> queryOrderWaitTime 轮询 -> resultOrderForDcQueue

    四要素（train_location / key_check_isChange / leftTicketStr / isAsync）
    **不再**从 checkOrderInfo 的 result 字段切 —— 新版响应里根本没有 result，
    官方前端是从 initDc 页面的两个 JS 变量里拿的：
        ticketInfoForPassengerForm -> key_check_isChange / leftTicketStr / isAsync
        orderRequestDTO            -> train_no / station_train_code / train_date.time

    返回 (成功?, order_id, 说明)
    """
    # ---- 0. 登录态：官方 submitOrderRequest 前必先打 login/checkUser
    ok, cu = sess.check_login()
    if not ok:
        return False, None, "登录已失效，请重新 login"

    # ---- 1. leftTicket/submitOrderRequest（表单串拼法照抄官方 ah()）
    from_name = stations.cname(row["from_sta"])
    to_name = stations.cname(row["to_sta"])
    data = {
        "secretStr": row["secret"],
        "train_date": day,
        "back_train_date": day,
        "tour_flag": "dc",
        "purpose_codes": purpose_codes,
        "query_from_station_name": from_name,
        "query_to_station_name": to_name,
        "bed_level_info": row["bed_level"],
        "seat_discount_info": row["discount"],
    }
    data.update(_order_tokens(sess))
    r = sess.post("leftTicket/submitOrderRequest", data=data,
                  referer=CTX + "leftTicket/init")
    j = sess.json(r)
    if not j.get("status"):
        msg = (j.get("messages") or [""])[0]
        return False, None, f"submitOrderRequest 失败: {msg}"
    # data == "1" 或 data 以 "2" 开头，都只是"距开车很近"的提示，官方继续往下走
    log(f"submitOrderRequest ok (data={j.get('data')})", "ok")
    if dry:
        return False, None, "dry-run: 已通过 submitOrderRequest，停止"

    # ---- 2. initDc：POST，URL 尾上 N/Y（港澳台等特殊站组为 Y）
    special = ("VCM", "VOM", "VBM", "VFM", "VJM", "YTM")
    flag = "Y" if (row["from_sta"] in special or row["to_sta"] in special) else "N"
    r = sess.post(f"confirmPassenger/initDc?{flag}", data=_order_tokens(sess),
                  referer=CTX + "leftTicket/init")
    html = r.text or ""
    form = parse_init_dc(html)
    order_dto = _extract_js_object(html, "orderRequestDTO")
    qleft = form.get("queryLeftTicketRequestDTO") or {}
    if not form.get("token") and not sess.repeat_token:
        # initDc 页面里 token 常为 null（官方由 checkOrderInfo 的
        # repeatSubmitToken 字段回填），所以这里只在两者都没有时才报错
        log(f"initDc 页面无 token（{len(html)} 字节），等 checkOrderInfo 回填", "warn")
    if form.get("token"):
        sess.repeat_token = form["token"]   # 页面为 null 时保留旧值
    purpose = form.get("purpose_codes") or "00"
    tour_flag = form.get("tour_flag") or "dc"
    log(f"initDc ok (token 已更新，purpose={purpose})", "ok")

    # ---- 3. 乘车人票据串
    ptk, old = build_passenger_strings(seat_char, chosen)

    # ---- 4. checkOrderInfo：只做校验，不取四要素
    # 官方字段（passengerInfo_js.js 的 N()）：没有 purpose_codes，
    # 有 randCode / whatsSelect / tour_flag / sessionId / sig / scene。
    check_order_flag = ""       # 官方把响应里的 isCheckOrderInfo 原样带给 getQueueCount
    if use_check_order:
        co = {
            "cancel_flag": "2",
            "bed_level_order_num": "000000000000000000000000000000",
            "passengerTicketStr": ptk,
            "oldPassengerStr": old,
            "tour_flag": tour_flag,
            "randCode": "",
            "whatsSelect": "1",
            # 官方 N() 里这三个字段来自滑块 noCaptcha 的回调（csessionid / sig），
            # 不走滑块时是空串，服务端照样接受
            "sessionId": "",
            "sig": "",
            "scene": "nc_login",
        }
        co.update(_order_tokens(sess))
        r = sess.post("confirmPassenger/checkOrderInfo", data=co,
                      referer=CTX + "view/confirmPassenger.html")
        j = sess.json(r)
        d = j.get("data") or {}
        if not j.get("status"):
            return False, None, f"checkOrderInfo 失败: {(j.get('messages') or [''])[0]}"
        if not d.get("submitStatus"):
            return False, None, f"checkOrderInfo 未通过: {d.get('errMsg', '')}"
        if d.get("isCheckOrderInfo"):
            check_order_flag = str(d["isCheckOrderInfo"])
        log(f"checkOrderInfo ok (submitStatus=True, "
            f"canChooseSeats={d.get('canChooseSeats')}, "
            f"choose_Seats={d.get('choose_Seats')})", "ok")

    # ---- 5. 四要素（官方前端就是从 initDc 页面变量里读的）
    key_check = form.get("key_check_isChange", "")
    left_ticket = form.get("leftTicketStr", "")
    train_location = form.get("train_location", "")
    is_async = str(form.get("isAsync") or "")
    if not key_check:
        return False, None, "未取到 key_check_isChange，无法下单"
    if not left_ticket:
        # 官方取的是 queryLeftTicketRequestDTO.ypInfoDetail，
        # 实测它和 leftTicketStr 是同一个值，留个兜底
        left_ticket = qleft.get("ypInfoDetail", "")
    if not train_location:
        train_location = order_dto.get("train_location") or ""
    log(f"四要素 ok (isAsync={is_async}, train_location={train_location})", "ok")

    # ---- 6. getQueueCount（官方叫 getQueueCount，没有 Async 后缀）
    # 官方函数 I()：只有 isAsync == "1" 且 ypInfoDetail 非空时才调；
    # 纯提示用，失败不阻断下单。
    if is_async == "1" and qleft.get("ypInfoDetail"):
        train_ms = (order_dto.get("train_date") or {}).get("time")
        qc = {
            "train_date": js_date_to_string(train_ms),
            "train_no": order_dto.get("train_no", ""),
            "stationTrainCode": order_dto.get("station_train_code", row["code"]),
            "seatType": seat_char,
            "fromStationTelecode": order_dto.get("from_station_telecode", row["from_sta"]),
            "toStationTelecode": order_dto.get("to_station_telecode", row["to_sta"]),
            "leftTicket": qleft.get("ypInfoDetail"),
            "purpose_codes": purpose,
            "train_location": train_location,
            "isCheckOrderInfo": check_order_flag,
        }
        qc.update(_order_tokens(sess))
        try:
            r = sess.post("confirmPassenger/getQueueCount", data=qc,
                          referer=CTX + "view/confirmPassenger.html")
            j = sess.json(r)
        except ValueError:
            j = {}
        if j.get("status"):
            d = j.get("data") or {}
            if d.get("isRelogin") == "Y":
                return False, None, "登录态失效，请重新 login"
            log(f"余票/排队: {d.get('ticket', '?')}"
                + (f"，排队 {d.get('countT')} 人" if d.get("countT") else ""), "ok")
        else:
            log(f"getQueueCount 异常，继续: {(j.get('messages') or [''])[0]}", "warn")

    # ---- 7. 提交：isAsync 命中走队列版，否则走直连版（失败互相兜底）
    # 官方 E()（队列版）的 data：passengerTicketStr / oldPassengerStr /
    # randCode / purpose_codes / key_check_isChange / leftTicketStr /
    # train_location / choose_seats / seatDetailType / is_jy / is_cj /
    # encryptedData / whatsSelect / roomType="00" / dwAll
    # 官方 O()（直连版）比队列版少 leftTicketStr、encryptedData，
    # roomType 只在动卧（isDw）时才带，多 tour_flag
    #
    # is_cj = "是否接受系统自动分配的席位"。
    #
    # 官方 passengerInfo_js.js 里，payload 里的 is_cj 取的是 M("Y"/"N") 的参数：
    #   M(Z) -> E/O(tour_flag, Z)
    # "Y" 来自弹窗"是否接受系统自动分配的席位？"点"是"，"N" 来自点"否"。
    # 页面变量 var is_cj='N' 是**另一个**变量，只用来决定要不要弹这个窗，
    # 不是要发给服务端的值 —— 早先把它当成默认值发出去是错的。
    #
    # 我们不选座（choose_seats 为空），语义上就是"接受系统自动分配"，
    # 必须传 "Y"；官方页面在没选满席位时也是这么走的。
    # 反过来，用户显式指定了席位，就表示不接受自动分配，传 "N"。
    is_cj = "N" if choose_seats else "Y"
    # is_jy：官方 initDc.html 里 isShowMute='Y'，走的是
    #   is_jy: $("input[name='quitecar']:checked').val() || "0"
    # 两个复选框（静音车厢优先=J / 不要静音车厢=F）默认都没勾，
    # 且 JS 里有 $(".seat-jy").prop("checked",false)，所以取值为 "0"。
    is_jy = "0"
    queue_payload = {
        "passengerTicketStr": ptk,
        "oldPassengerStr": old,
        "randCode": "",
        "purpose_codes": purpose,
        "key_check_isChange": key_check,
        "leftTicketStr": left_ticket,
        "train_location": train_location,
        "choose_seats": choose_seats,
        "seatDetailType": "000",
        "is_jy": is_jy,
        "is_cj": is_cj,
        # 官方 n() = window.json_ua.toString()，拿不到时返回空串
        "encryptedData": "",
        "whatsSelect": "1",
        "roomType": "00",
        "dwAll": "N",
    }
    queue_payload.update(_order_tokens(sess))

    direct_payload = {
        "passengerTicketStr": ptk,
        "oldPassengerStr": old,
        "tour_flag": tour_flag,
        "randCode": "",
        "purpose_codes": purpose,
        "key_check_isChange": key_check,
        "train_location": train_location,
        "choose_seats": choose_seats,
        "seatDetailType": "000",
        "is_jy": is_jy,
        "is_cj": is_cj,
        "whatsSelect": "1",
        "dwAll": "N",
    }
    direct_payload.update(_order_tokens(sess))

    # 官方自动提交老路径（queryLeftTicket_end_js.js 的 u()）用的端点，
    # payload 更精简、没有 whatsSelect / is_jy / is_cj，拿来兜底
    asys_payload = {
        "passengerTicketStr": ptk,
        "oldPassengerStr": old,
        "randCode": "",
        "purpose_codes": purpose,
        "key_check_isChange": key_check,
        "leftTicketStr": left_ticket,
        "train_location": train_location,
        "choose_seats": choose_seats,
        "seatDetailType": "000",
    }
    asys_payload.update(_order_tokens(sess))

    # 官方 M()：if(isAsync == request_flag.isAsync) E() else O()
    # 其中 request_flag.isAsync == "1"，E() 是队列版，O() 是直连版
    if is_async == "1":
        endpoints = [("confirmPassenger/confirmSingleForQueue", queue_payload),
                     ("confirmPassenger/confirmSingle", direct_payload),
                     ("confirmPassenger/confirmSingleForQueueAsys", asys_payload)]
    else:
        endpoints = [("confirmPassenger/confirmSingle", direct_payload),
                     ("confirmPassenger/confirmSingleForQueue", queue_payload),
                     ("confirmPassenger/confirmSingleForQueueAsys", asys_payload)]

    got = None
    resp_async = None
    for ep, payload in endpoints:
        r = sess.post(ep, data=payload, referer=CTX + "view/confirmPassenger.html")
        j = sess.json(r)
        if not j.get("status"):
            log(f"{ep.split('/')[-1]} 状态失败: {(j.get('messages') or [''])[0]}", "warn")
            continue
        d = j.get("data") or {}
        if not d.get("submitStatus"):
            log(f"{ep.split('/')[-1]} 出票失败: {d.get('errMsg', '')}", "warn")
            if "余票不足" in (d.get("errMsg") or ""):
                return False, None, f"余票不足: {d.get('errMsg')}"
            continue
        got = ep
        # 官方成功回调读的是**响应里**的 data.isAsync，跟端点选择是两件事
        resp_async = str(d.get("isAsync") or "")
        log(f"{ep.split('/')[-1]} 提交成功 (响应 isAsync={resp_async or '无'})", "ok")
        break
    if not got:
        return False, None, "所有提交端点均失败"
    if got.endswith("confirmSingle"):
        # 直连版：官方成功后直接跳支付页，没有 orderId 返回
        return True, None, "下单成功，去支付（直连版，无队列 orderId）"
    if resp_async != "1":
        # 官方 E()：成功回调里读的是**响应**的 data.isAsync，
        #   if("1"==af){ 排队 } else { 直接跳 payOrder/init }
        # 所以字段缺失（undefined）也走"不排队"分支，和官方一致。
        return True, None, "下单成功，去支付（响应 isAsync!=1，无需排队）"

    # ---- 7. 队列轮询（官方 OrderQueueWaitTime）
    # 官方 getWaitTime()：e=response.data
    #     if(!e.queryOrderWaitTimeStatus) -> 登录态没了，跳回首页
    #     if(e.waitTime != -100){ dispTime = e.waitTime;
    #                              下一轮问的时刻 = waitTime - min(waitTime/1.5, 60) }
    # 官方 finishMethod(tourFlag, dispTime, waitObj) 在 dispTime<=0 时触发，
    # waitObj 就是最后一次 queryOrderWaitTime 的响应 data（orderId 在里面）。
    order_id = None
    end_reason = None
    deadline = time.time() + 300
    wait = 3
    while time.time() < deadline:
        # 官方 ots_global 包装对 GET 也会把 _json_att / REPEAT_SUBMIT_TOKEN
        # 塞进 data，jQuery 再拼到 query string，所以这里一样带上
        qp = {"random": int(time.time() * 1000), "tourFlag": "dc"}
        qp.update(_order_tokens(sess))
        r = sess.get("confirmPassenger/queryOrderWaitTime", params=qp,
                     referer=CTX + "view/confirmPassenger.html")
        d = sess.json(r).get("data") or {}
        # 官方：if(!e.queryOrderWaitTimeStatus) 跳回首页 —— 即登录态没了
        if not d.get("queryOrderWaitTimeStatus"):
            return False, None, "登录态失效，请重新 login"
        order_id = d.get("orderId") or order_id
        try:
            wt = int(d.get("waitTime"))
        except (TypeError, ValueError):
            wt = None
        if wt in (-1, -100, 0):
            # 官方 U() 的三种结束态：
            #   dispTime==-1   -> 调 resultOrderForDcQueue 确认订单，再跳支付页
            #   dispTime==-100 -> 服务端不给排队信息，跳"未完成订单"列表
            #   dispTime==0    -> 倒计时走完，同样跳"未完成订单"列表
            end_reason = {-1: "queued", -100: "unknown", 0: "timeout"}[wt]
            break
        if wt is not None and wt > 0:
            # 官方每 min(waitTime/1.5, 60) 秒问一次；这里收紧到 5 秒，
            # 抢票场景多问几次没坏处
            wait = max(1, min(int(wt / 1.5), 5))
            log(f"排队中，预计等待 {wt} 秒")
        else:
            wait = 2
            log("排队中（服务端未给等待时间）")
        time.sleep(wait)
    else:
        return False, order_id, "轮询超时（订单可能仍在队列中，去 12306 查未完成订单）"

    if end_reason in ("unknown", "timeout"):
        # 官方这两种情况走 P() 分支：跳"未完成订单"列表，
        # 不去调 resultOrderForDcQueue（那个只在 dispTime==-1 时调）
        return True, order_id, "订单已提交，去 12306「未完成订单」查看"

    # ---- 8. resultOrderForDcQueue
    # 官方 U()：data:{orderSequence_no: aa.orderId} —— 键名是小写 o 的
    # orderSequence_no，写成 order_sequence_no 服务端收不到单号。
    data = {"orderSequence_no": order_id}
    data.update(_order_tokens(sess))
    r = sess.post("confirmPassenger/resultOrderForDcQueue", data=data,
                  referer=CTX + "view/confirmPassenger.html")
    j = sess.json(r)
    d = j.get("data") or {}
    if d.get("submitStatus"):
        return True, order_id, "出票成功，30 分钟内去支付"
    if not j.get("status"):
        msg = (j.get("messages") or [""])[0]
        return True, order_id, f"下单成功（resultOrderForDcQueue 未确认: {msg}）"
    return True, order_id, f"下单成功（resultOrderForDcQueue 未确认: {d.get('errMsg', '')}）"


def cmd_grab(args):
    check_date(args.date)
    stations = StationDB()
    f_code = stations.telecode(args.frm)
    t_code = stations.telecode(args.to)
    seats_wanted = resolve_seats(args.seats)
    train_filter = None
    if args.trains:
        train_filter = {c.strip().upper() for c in args.trains.split(",")}

    sess = TicketSession()
    sess.bootstrap()
    ok, _ = sess.check_login()
    if not ok:
        log("当前未登录，只做查询不做下单（先跑 login）", "warn")
        if not args.dry_run:
            return 1
    plist = []
    if ok:
        plist = sess.passengers()
        if args.passengers:
            wanted = {n.strip() for n in args.passengers.split(",")}
            chosen = [p for p in plist if p.get("passenger_name") in wanted]
            missing = wanted - {p.get("passenger_name") for p in chosen}
            if missing:
                log(f"找不到乘车人: {', '.join(missing)}；可用: "
                    f"{', '.join(p.get('passenger_name','') for p in plist)}", "err")
                return 1
        else:
            chosen = plist[:1]
            log(f"未指定乘车人，默认使用 {chosen[0].get('passenger_name') if chosen else '(无)'}")
    else:
        chosen = []

    log(f"目标 {stations.cname(f_code)}→{stations.cname(t_code)} {args.date} "
        f"席别 {[SEAT_CHARS[c][0] for c in seats_wanted]} "
        f"乘车人 {','.join(p.get('passenger_name','') for p in chosen)}")

    deadline = time.time() + args.duration
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        rows = query_once(sess, stations, f_code, t_code, args.date)
        cands = []
        for r in rows:
            if train_filter and r["code"].upper() not in train_filter:
                continue
            hits = want_seats(r, seats_wanted)
            if hits:
                cands.append((r, hits[0]))
        if cands:
            log(f"第 {attempt} 轮命中 {len(cands)} 趟", "ok")
            print_rows([c[0] for c in cands], seats_wanted, 10)
            if args.dry_run:
                return 0
            if not chosen:
                log("无可用乘车人，无法下单", "err")
                return 1
            for r, (ch, nm, left) in cands:
                log(f"尝试下单 {r['code']} {nm}(余{left})")
                ok, oid, msg = submit_order(
                    sess, stations, r, ch, chosen, args.date,
                    use_check_order=not args.no_check_order,
                    choose_seats=args.choose_seats)
                log(msg, "ok" if ok else "err")
                if ok:
                    log(f"订单号 {oid}，请在 12306 App/网页 30 分钟内支付", "ok")
                    return 0
                time.sleep(1)
            # 下单失败则继续轮询
        else:
            if attempt % 10 == 1:
                log(f"第 {attempt} 轮：无符合条件的票")
        time.sleep(args.interval + random.uniform(0, args.jitter))
    log("超时未抢到", "err")
    return 1


def cmd_doctor(args):
    """逐层自检，把"不能运行"定位到具体哪一层。"""
    hard_fail = []
    soft_fail = []

    def chk(name, fn, fatal=True):
        try:
            msg = fn()
            log(f"{name}: {msg}", "ok")
            return True
        except Exception as e:                  # noqa: BLE001
            log(f"{name}: {e.__class__.__name__}: {e}", "err")
            (hard_fail if fatal else soft_fail).append(name)
            return False

    log("=== 1. 运行环境 ===")
    chk("Python", lambda: f"{sys.version.split()[0]} ({sys.executable})")
    chk("requests", lambda: requests.__version__)
    chk("输出编码", lambda: f"{sys.stdout.encoding} (errors={getattr(sys.stdout, 'errors', '?')})")
    chk("工作目录", lambda: WORKDIR)

    log("=== 2. 网络连通 ===")

    def net():
        r = requests.get(BASE + "/otn/resources/login.html",
                         headers={"User-Agent": UA}, timeout=15)
        return f"HTTP {r.status_code}, {len(r.content)} 字节"
    chk("12306 首页", net)

    def station_db():
        st = StationDB()
        return f"{len(st.by_code)} 站（缓存 {STATION_FILE}）"
    chk("站名库", station_db)

    log("=== 3. 登录态 ===")

    def cookie():
        if not os.path.exists(COOKIE_FILE):
            raise RuntimeError("没有 cookies.json，先跑 python grab.py login")
        with open(COOKIE_FILE, encoding="utf-8") as f:
            cs = json.load(f)
        age = (time.time() - os.path.getmtime(COOKIE_FILE)) / 3600
        return f"{len(cs)} 个 cookie，{age:.1f} 小时前保存"
    has_cookie = chk("cookie 文件", cookie, fatal=False)

    if has_cookie:
        def login_state():
            sess = TicketSession()
            sess.bootstrap()
            ok, _ = sess.check_login()
            if not ok:
                raise RuntimeError("login/checkUser 返回未登录，cookie 已失效")
            return "已登录"
        chk("登录校验", login_state, fatal=False)

    print()
    if hard_fail:
        log(f"有 {len(hard_fail)} 项硬性检查失败: {'、'.join(hard_fail)}", "err")
        log("这几项不修好，任何命令都跑不起来", "err")
        return 1
    if soft_fail:
        log(f"环境正常，但 {'、'.join(soft_fail)} 未就绪", "warn")
        log("查询功能可用；要下单先跑: python grab.py login", "warn")
        return 0
    log("自检通过，可以用了", "ok")
    return 0


def cmd_stations(args):
    stations = StationDB()
    kw = args.keyword.strip()
    if not kw:
        log(f"站名库共 {len(stations.by_code)} 个站，给个关键词过滤")
        return 0
    hits = [(code, nm) for nm, code in stations.by_name.items()
            if kw in nm or kw.lower() == nm.lower()]
    hits.sort(key=lambda x: (len(x[1]), x[1]))
    log(f"匹配 \"{kw}\" 的站名 {len(hits)} 个")
    for code, nm in hits[:40]:
        print(f"  {nm:<12} {code}")
    if len(hits) > 40:
        print(f"  ... 还有 {len(hits) - 40} 个，换个更具体的关键词")
    return 0


# ---------------------------------------------------------------- 交互菜单

def _ask(prompt, default=""):
    """读一行输入；返回 None 表示用户想退回菜单（空行或 EOF）。

    中文输入靠 input() 直接读控制台，**不能**经过 cmd 的 set /p ——
    bat 里 set /p 拿到的中文再拼进命令行，Python 收到的 argv 会变成
    \\ufffd\\u03fa\\ufffd 这种乱码（已实测）。所以菜单只能放在这里。
    """
    hint = f" [{default}]" if default else ""
    try:
        raw = input(f"  {prompt}{hint}: ")
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    raw = raw.strip()
    if not raw:
        return default if default else None
    return raw


def cmd_menu(args):
    """交互菜单：双击 run.bat 或直接 python grab.py 都进这里。"""
    while True:
        print()
        print("=" * 44)
        print("            12306 抢票脚本")
        print("=" * 44)
        print()
        print("  [1] 自检（第一次先跑这个）")
        print("  [2] 扫码登录")
        print("  [3] 查余票")
        print("  [4] 抢票")
        print("  [5] 搜索站名")
        print("  [0] 退出")
        print()
        c = _ask("请输入编号")
        if c is None or c == "0":
            print("  再见")
            return 0
        if c == "1":
            cmd_doctor(args)
        elif c == "2":
            cmd_login(argparse.Namespace(timeout=180))
        elif c == "3":
            _menu_query()
        elif c == "4":
            _menu_grab()
        elif c == "5":
            kw = _ask("站名关键词（如 上海）")
            if kw:
                cmd_stations(argparse.Namespace(keyword=kw))
        else:
            print("  没有这个编号")


def _menu_query():
    frm = _ask("出发站（如 上海）")
    if not frm:
        return
    to = _ask("到达站（如 北京）")
    if not to:
        return
    dt = _ask("日期 YYYY-MM-DD", date.today().strftime("%Y-%m-%d"))
    if not dt:
        return
    st = _ask("席别（如 二等座，留空查全部）", "")
    cmd_query(argparse.Namespace(frm=frm, to=to, date=dt,
                                 seats=st or "", trains="", limit=30))


def _menu_grab():
    frm = _ask("出发站")
    if not frm:
        return
    to = _ask("到达站")
    if not to:
        return
    dt = _ask("日期 YYYY-MM-DD", date.today().strftime("%Y-%m-%d"))
    if not dt:
        return
    st = _ask("席别优先级（如 二等座,一等座）")
    if not st:
        return
    tr = _ask("车次白名单（留空=任意车次，如 G1,G3）", "")
    pax = _ask("乘车人姓名（留空=第一个）", "")

    # 没登录就跑正式抢票是白等：cmd_grab 会在下单前直接 return 1。
    # 这里提前拦一下，省得用户 dry-run 完回车才发现没登录。
    probe = TicketSession()
    probe.bootstrap()
    ok, who = probe.check_login()
    if not ok:
        log("当前未登录，没法下单", "warn")
        ans = _ask("现在就扫码登录？(y/n)", "y")
        if ans and ans.lower().startswith("y"):
            cmd_login(argparse.Namespace(timeout=180))
            probe = TicketSession()
            probe.bootstrap()
            ok, who = probe.check_login()
        if not ok:
            log("仍未登录，取消抢票；可以先跑 dry-run 看余票", "err")
            return

    ns = argparse.Namespace(
        frm=frm, to=to, date=dt, seats=st,
        trains=tr or "", passengers=pax or "",
        interval=2.0, jitter=0.5, duration=15,
        dry_run=True, no_check_order=False, choose_seats="")

    print("\n  先 dry-run 15 秒，确认能命中车次：\n")
    cmd_grab(ns)
    print("\n  确认无误后回车开始正式抢票（Ctrl+C 中断）")
    try:
        input("  > ")
    except (EOFError, KeyboardInterrupt):
        print()
        return
    ns.dry_run = False
    ns.duration = 900
    cmd_grab(ns)


# ---------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser(description="12306 抢票脚本")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_login = sub.add_parser("login", help="扫码登录")
    p_login.add_argument("--timeout", type=int, default=180, help="等待扫码秒数")
    p_login.add_argument("--rotate", type=float, default=QR_ROTATE,
                         help="二维码每隔多少秒换一张（服务端只给 20 秒寿命，"
                              "默认 10 秒滚动续码）")
    p_login.set_defaults(func=cmd_login)

    p_q = sub.add_parser("query", help="查余票")
    p_q.add_argument("--from", dest="frm", required=True)
    p_q.add_argument("--to", dest="to", required=True)
    p_q.add_argument("--date", required=True, help="YYYY-MM-DD")
    p_q.add_argument("--seats", default="", help="如 二等座,一等座")
    p_q.add_argument("--trains", default="", help="车次白名单，逗号分隔")
    p_q.add_argument("--limit", type=int, default=30)
    p_q.set_defaults(func=cmd_query)

    p_g = sub.add_parser("grab", help="抢票")
    p_g.add_argument("--from", dest="frm", required=True)
    p_g.add_argument("--to", dest="to", required=True)
    p_g.add_argument("--date", required=True, help="YYYY-MM-DD")
    p_g.add_argument("--seats", required=True, help="席别优先级，如 二等座,一等座")
    p_g.add_argument("--trains", default="", help="车次白名单，逗号分隔")
    p_g.add_argument("--passengers", default="", help="乘车人姓名，逗号分隔")
    p_g.add_argument("--interval", type=float, default=2.0, help="轮询间隔秒")
    p_g.add_argument("--jitter", type=float, default=0.5, help="间隔随机抖动秒")
    p_g.add_argument("--duration", type=int, default=600, help="总时长秒")
    p_g.add_argument("--dry-run", action="store_true", help="只查不买")
    p_g.add_argument("--no-check-order", action="store_true",
                     help="跳过 checkOrderInfo，改从 initDc 页面抠四要素（老页面兜底）")
    p_g.add_argument("--choose-seats", default="",
                     help="选座偏好，原样透传给 choose_seats（如 A,F；不做校验）")
    p_g.set_defaults(func=cmd_grab)

    p_doc = sub.add_parser("doctor", help="自检：环境/网络/登录态")
    p_doc.set_defaults(func=cmd_doctor)

    p_ls = sub.add_parser("stations", help="搜索站名（拿不准站名时用）")
    p_ls.add_argument("keyword", nargs="?", default="", help="关键词，如 上海")
    p_ls.set_defaults(func=cmd_stations)

    p_menu = sub.add_parser("menu", help="交互菜单（不知道写什么参数就用这个）")
    p_menu.set_defaults(func=cmd_menu)

    if len(sys.argv) == 1:
        # 不带参数 = 小白双击场景，直接进交互菜单，别甩 help 让人一脸懵
        return cmd_menu(argparse.Namespace())

    args = ap.parse_args()
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\n已中断")
        return 130
    except SystemExit:
        raise
    except requests.RequestException as e:
        log(f"网络请求失败: {e.__class__.__name__}: {e}", "err")
        log("检查网络/代理，或稍后重试；12306 偶发 5xx 属正常", "warn")
        return 1
    except Exception as e:                      # noqa: BLE001
        log(f"未预期的错误: {e.__class__.__name__}: {e}", "err")
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
