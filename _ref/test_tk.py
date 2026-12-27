# -*- coding: utf-8 -*-
"""单测：_extract_tk 从 uamtk 响应里挖票据的各种形状。

背景：官方 JS 里 `typeof apptk == 'object' ? apptk.tk : apptk`，
说明 newapptk 有可能是对象而不是裸字符串。直接把 dict 塞进
requests 的 data 会被 urlencode 成 `tk=%7B%27tk%27...`，
服务端认不出来 -> 「扫码成功了却报 uamtk 失败」。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import grab  # noqa: E402

CASES = [
    # (响应 dict, 期望拿到的 tk)
    ({"result_code": "0", "newapptk": "ABC123"}, "ABC123"),
    ({"result_code": "0", "apptk": "LEGACY9"}, "LEGACY9"),
    ({"result_code": "0", "newapptk": {"tk": "OBJ_TK"}}, "OBJ_TK"),
    ({"result_code": "0", "apptk": {"tk": "OBJ_TK2"}}, "OBJ_TK2"),
    ({"result_code": "0", "newapptk": {"tk": "T", "flag": True}}, "T"),
    ({"result_code": "0", "newapptk": {"token": "TOK"}}, "TOK"),
    ({"result_code": "0", "newapptk": {"whatever": "W"}}, "W"),
    ({"result_code": "0", "newapptk": "  SPACE  "}, "SPACE"),
    ({"result_code": "0"}, ""),
    ({"result_code": "0", "newapptk": ""}, ""),
    ({"result_code": "0", "newapptk": None}, ""),
    ({"result_code": "0", "newapptk": {}}, ""),
    ({"result_code": "0", "newapptk": {"tk": ""}}, ""),
    ({"result_code": "0", "newapptk": 12345}, ""),
]


def main():
    fails = []
    for j, want in CASES:
        got = grab._extract_tk(j)
        ok = got == want
        print(f"  [{'ok' if ok else 'FAIL'}] {j} -> {got!r} (want {want!r})")
        if not ok:
            fails.append((j, want, got))

    # 反例：绝对不能把整个 dict 交出去
    obj = {"result_code": "0", "newapptk": {"tk": "X", "flag": True}}
    tk = grab._extract_tk(obj)
    if not isinstance(tk, str):
        fails.append((obj, "str", type(tk)))
        print(f"  [FAIL] 返回值不是字符串: {type(tk)}")
    else:
        print(f"  [ok] 返回类型是 str")

    print(f"\n{'全部通过' if not fails else 'FAILURES: ' + str(fails)}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
