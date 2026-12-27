# -*- coding: utf-8 -*-
"""JSONP / 票据解析的离线单元测试（不碰网络）。

这三段代码在真实链路里出过错，而且症状都很隐蔽——返回 None 之后
上层只会说「uamtk 失败」，看不出是哪一步坏的：

  1. _strip_jsonp  —— 官方 passport 的响应是 JSONP
                       `/**/jQuery123({...});`
  2. _extract_tk   —— newapptk 有时是裸字符串，有时是 {"tk": "..."}
  3. _js_literal_to_py —— initDc 页面里的 JS 对象字面量不是 JSON
                       （单引号键、null/true/false）

用法：python _ref/jsonp_test.py
"""
import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import grab  # noqa: E402

FAIL = []
REPORT = os.path.join(HERE, "jsonp_report.txt")


def check(cond, label, detail=""):
    if not cond:
        FAIL.append(label)
    return bool(cond)


def main():
    out = open(REPORT, "w", encoding="utf-8")

    def say(*a):
        print(*a, file=out)
        out.flush()

    # ---------------------------------------------------------- JSONP
    say("=== 1. _strip_jsonp ===")
    cases = [
        ('/**/jQuery3110({"result_code":1,"result_message":"用户未登录"});',
         {"result_code": 1, "result_message": "用户未登录"}),
        ('callback({"a":1})', {"a": 1}),
        ('({"a":2})', {"a": 2}),
        ('{"a":3}', {"a": 3}),
        ('{"a":4};', {"a": 4}),
        ('jQuery123_4567({"b":[1,2]});', {"b": [1, 2]}),
    ]
    for raw, want in cases:
        got = grab._strip_jsonp(raw)
        check(got == want, f"_strip_jsonp({raw[:36]!r})",
              f"got={got!r} want={want!r}")
        say(f"  [{'ok' if got == want else 'FAIL'}] {raw[:48]!r} -> {got!r}")

    for bad in ("", None, "<html>error</html>", "not json at all"):
        got = grab._strip_jsonp(bad)
        check(got is None, f"_strip_jsonp({bad!r}) 应返回 None", f"got={got!r}")
        say(f"  [{'ok' if got is None else 'FAIL'}] {bad!r} -> {got!r}")

    # ---------------------------------------------------------- 票据
    say("\n=== 2. _extract_tk ===")
    tk_cases = [
        ({"newapptk": "abc123"}, "abc123"),
        ({"apptk": "xyz"}, "xyz"),
        ({"newapptk": {"tk": "nested1"}}, "nested1"),
        ({"newapptk": {"token": "nested2"}}, "nested2"),
        ({"newapptk": {"whatever": "nested3"}}, "nested3"),
        ({"newapptk": "  spaced  "}, "spaced"),
        ({"newapptk": None, "apptk": "fallback"}, "fallback"),
        ({}, ""),
        ({"newapptk": {"tk": ""}}, ""),
    ]
    for j, want in tk_cases:
        got = grab._extract_tk(j)
        check(got == want, f"_extract_tk({j!r})", f"got={got!r} want={want!r}")
        say(f"  [{'ok' if got == want else 'FAIL'}] {j!r} -> {got!r}")

    # ---------------------------------------------------------- JS 字面量
    say("\n=== 3. _js_literal_to_py ===")
    samples = [
        "{'a': null, 'b': true, 'c': false}",
        "{'a': 'null', 'b': 'true'}",
        "{'x': 1, 'y': 2.5, 'z': 's'}",
    ]
    for s in samples:
        # 它返回的是**字符串**（供 ast.literal_eval 消费），不是 dict
        got = grab._js_literal_to_py(s)
        check(isinstance(got, str), f"_js_literal_to_py({s!r}) 应返回 str",
              f"got={got!r}")
        say(f"  [{'ok' if isinstance(got, str) else 'FAIL'}] {s!r} -> {got!r}")

    lit = ast.literal_eval(grab._js_literal_to_py(
        "{'a': null, 'b': true, 'c': false}"))
    check(lit.get("a") is None, "null -> None", f"{lit!r}")
    check(lit.get("b") is True, "true -> True", f"{lit!r}")
    check(lit.get("c") is False, "false -> False", f"{lit!r}")
    say(f"  [{'ok' if lit == {'a': None, 'b': True, 'c': False} else 'FAIL'}] "
        f"null/true/false -> {lit!r}")

    # 字符串内部的 'null' 不能被替换
    s2 = ast.literal_eval(grab._js_literal_to_py("{'k': 'null value'}"))
    check(s2.get("k") == "null value", "字符串里的 null 不能被改",
          f"{s2!r}")
    say(f"  [{'ok' if s2.get('k') == 'null value' else 'FAIL'}] "
        f"字符串里的 null 保持原样 -> {s2!r}")

    # ---------------------------------------------------------- initDc 抽取
    say("\n=== 4. _extract_js_object ===")
    html = """
    <script>
      var ticketInfoForPassengerForm = {'key_check_isChange':'M3','leftTicketStr':'LTS','isAsync':'1','purpose_codes':'ADULT'};
      var orderRequestDTO = {'train_location':'P2','train_no':'240000G10101'};
    </script>
    """
    a = grab._extract_js_object(html, "ticketInfoForPassengerForm")
    b = grab._extract_js_object(html, "orderRequestDTO")
    check(a.get("key_check_isChange") == "M3", "抽出 ticketInfoForPassengerForm",
          f"{a!r}")
    check(b.get("train_location") == "P2", "抽出 orderRequestDTO", f"{b!r}")
    say(f"  [{'ok' if a.get('key_check_isChange') == 'M3' else 'FAIL'}] "
        f"ticketInfoForPassengerForm={a!r}")
    say(f"  [{'ok' if b.get('train_location') == 'P2' else 'FAIL'}] "
        f"orderRequestDTO={b!r}")

    missing = grab._extract_js_object(html, "noSuchVar")
    check(missing == {}, "不存在的变量返回 {}", f"{missing!r}")
    say(f"  [{'ok' if missing == {} else 'FAIL'}] 缺失变量 -> {missing!r}")

    say(f"\n== FAILS: {FAIL if FAIL else 'none'}")
    out.close()
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
