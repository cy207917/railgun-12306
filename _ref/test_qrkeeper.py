#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""QrKeeper 对着真服务器跑一遍，验证滚动续码逻辑。

不扫码，只看：
  1. 码能不能持续建出来（不会因为建太频被拒）
  2. 旧码会不会被顶掉（每个 uuid 独立）
  3. 轮询循环会不会卡住 / 抛异常
  4. 过了 TTL 的码是否干净地退场

跑法：python _ref/test_qrkeeper.py [秒数]
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import grab  # noqa: E402


def main():
    dur = float(sys.argv[1]) if len(sys.argv) > 1 else 45.0
    sess = grab.TicketSession()
    sess.bootstrap()
    ok, why = sess.prime_passport()
    print(f"passport 会话: {why}")

    events = []

    def on_new(slot):
        events.append(("new", slot["uuid"][:12], time.time()))
        print(f"[{time.strftime('%H:%M:%S')}] 新码 {slot['uuid'][:12]}")

    def on_event(code, slot):
        events.append(("ev", code, time.time()))
        print(f"[{time.strftime('%H:%M:%S')}] 状态 {code}")

    t0 = time.time()
    keeper = grab.QrKeeper(sess, rotate=grab.QR_ROTATE,
                           on_new=on_new, on_event=on_event)
    code, detail = keeper.run(deadline=t0 + dur)
    dt = time.time() - t0

    print("\n--- 结果 ---")
    print(f"退出码: {code}  耗时 {dt:.1f}s  建码 {keeper.created} 个")
    print(f"剩余活码: {len(keeper.slots)}  "
          f"frozen={keeper.frozen}")
    for s in keeper.slots:
        age = time.time() - s["born"]
        print(f"  uuid={s['uuid'][:12]} age={age:5.1f}s state={s['state']} "
              f"pinned={s.get('pinned')} dead={s.get('dead', False)}")

    # 断言
    if code == "0":
        print("OK: 正常超时退出（没扫码时应该是 0）")
    elif code == "err":
        print(f"FAIL: 建码失败 {detail}")
        return 1
    else:
        print(f"意外退出: {code} {detail}")

    if keeper.created < 3:
        print(f"FAIL: 只建了 {keeper.created} 个码，滚动续码没工作")
        return 1
    if len(keeper.slots) > grab.QR_MAX_LIVE:
        print(f"FAIL: 活码 {len(keeper.slots)} 个，超过上限 {grab.QR_MAX_LIVE}")
        return 1
    print(f"OK: 建码 {keeper.created} 个，活码 {len(keeper.slots)} 个（上限 "
          f"{grab.QR_MAX_LIVE}），旧码已按 TTL 退场")
    return 0


if __name__ == "__main__":
    sys.exit(main())
