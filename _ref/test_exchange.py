# -*- coding: utf-8 -*-
"""单测：exchange_ticket 的重试行为。

不连真服务器，用假 session 模拟三种情况：
  A. 第一次 uamtk 就拿到票据 -> 只试 1 次，成功
  B. 前 3 次 uamtk 说「用户未登录」，第 4 次成功 -> 重试到成功
  C. 全部失败 -> 返回 False，说明里带上最后一次的真实原因
  D. uamauthclient 失败但票据拿到了 -> 也算失败，原因是 uamauthclient 的

顺便验证 log 是调用时动态取的（gui.py 运行时替换 grab.log 应当生效）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import grab  # noqa: E402

grab.TICKET_RETRY = 6
grab.TICKET_RETRY_WAIT = 0.01      # 测试里不等真时间
grab.TICKET_SETTLE = 0.0


class FakeResp:
    def __init__(self, j):
        self._j = j
        self.status_code = 200
        self.text = str(j)
        self.headers = {"Content-Type": "application/json"}

    def json(self):
        return self._j


class FakeSess:
    """模拟服务端：uamtk 前 fail_n 次失败，之后成功。"""

    def __init__(self, fail_n=0, uamauth_fail=False, check_fail=False):
        self.fail_n = fail_n
        self.uamauth_fail = uamauth_fail
        self.check_fail = check_fail
        self.calls = {"uamtk": 0, "uamauth": 0, "check": 0}

    def fetch_apptk(self):
        self.calls["uamtk"] += 1
        if self.calls["uamtk"] <= self.fail_n:
            return None, "/passport/web/auth/uamtk: result_code=1 用户未登录"
        return "TK_" + str(self.calls["uamtk"]), "拿到票据"

    def post(self, path, data=None, **kw):
        if path == "uamauthclient":
            self.calls["uamauth"] += 1
            if self.uamauth_fail:
                return FakeResp({"result_code": "5", "result_message": "票据无效"})
            return FakeResp({"result_code": "0"})
        raise AssertionError(f"意外路径 {path}")

    def json(self, r):
        return r.json()

    def check_login(self):
        self.calls["check"] += 1
        return (not self.check_fail), {}


def main():
    fails = []

    def check(name, cond, detail=""):
        print(f"  [{'ok' if cond else 'FAIL'}] {name}{(' — ' + detail) if detail else ''}")
        if not cond:
            fails.append(name)

    logs = []

    def cap(msg, level="info"):
        logs.append((level, msg))

    # A. 一次就成功
    s = FakeSess(fail_n=0)
    ok, why = grab.exchange_ticket(s, log=cap)
    check("A 一次成功", ok and s.calls["uamtk"] == 1, why)
    check("A 只调了一次 uamtk", s.calls["uamtk"] == 1, str(s.calls))
    check("A 只调了一次 uamauthclient", s.calls["uamauth"] == 1, str(s.calls))

    # B. 前 3 次失败
    logs.clear()
    s = FakeSess(fail_n=3)
    ok, why = grab.exchange_ticket(s, log=cap)
    check("B 重试后成功", ok, why)
    check("B 调了 4 次 uamtk", s.calls["uamtk"] == 4, str(s.calls))
    check("B 有 warn 日志", any(lv == "warn" for lv, _ in logs),
          f"{len(logs)} 条日志")
    check("B 说明里写了第几次", "第 4 次" in why, why)

    # C. 全失败
    logs.clear()
    s = FakeSess(fail_n=99)
    ok, why = grab.exchange_ticket(s, log=cap)
    check("C 全部失败返回 False", not ok)
    check("C 试满 6 次", s.calls["uamtk"] == 6, str(s.calls))
    check("C 说明带真实原因", "用户未登录" in why, why)
    check("C 每一次都有 warn 日志",
          sum(1 for lv, _ in logs if lv == "warn") == 6, f"{len(logs)} 条")

    # D. uamauthclient 失败
    s = FakeSess(fail_n=0, uamauth_fail=True)
    ok, why = grab.exchange_ticket(s, log=cap)
    check("D uamauthclient 失败 -> False", not ok)
    check("D 说明带 uamauthclient 原因", "uamauthclient" in why, why)
    check("D 没有调 checkUser", s.calls["check"] == 0, str(s.calls))

    # E. checkUser 不通过
    s = FakeSess(fail_n=0, check_fail=True)
    ok, why = grab.exchange_ticket(s, log=cap)
    check("E checkUser 失败 -> False", not ok)
    check("E 说明提到 checkUser", "checkUser" in why, why)

    # F. log 默认动态取 grab.log（gui.py 靠这个接管日志）
    orig = grab.log
    seen = []
    try:
        grab.log = lambda m, lv="info": seen.append(m)
        s = FakeSess(fail_n=0)
        grab.exchange_ticket(s)
        check("F 默认 log 走 grab.log（动态取）", len(seen) > 0, f"{len(seen)} 条")
    finally:
        grab.log = orig

    print(f"\n{'全部通过' if not fails else 'FAILURES: ' + str(fails)}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
