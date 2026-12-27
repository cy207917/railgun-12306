"""扫码登录端到端测试。

分两步：
  阶段 1（自动，无需扫码）：验证 passport 会话建立、二维码创建、
         checkqr 轮询、uamtk 路径可达且能给出真实业务响应。
  阶段 2（需人工扫码）：把二维码显示出来并轮询，扫成功后验证
         apptk -> uamauthclient -> checkLogin 全链路。

用法：
    python _ref/logintest.py          # 只跑阶段 1
    python _ref/logintest.py --full   # 跑完整流程（会弹出二维码窗口）
"""
import base64
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import grab  # noqa: E402

LOGIN = grab.BASE + "/otn/resources/login.html"
QR_PATH = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "qr_login.png")


def hr(t):
    print("\n" + "=" * 74)
    print(t)
    print("=" * 74)


def stage1():
    """不需要扫码的部分。"""
    hr("阶段 1：passport 会话 + 二维码 + uamtk 可达性")
    sess = grab.TicketSession()
    sess.bootstrap()

    print("\n[1.1] prime_passport()")
    ok, why = sess.prime_passport()
    jar = sorted(sess.s.cookies.get_dict())
    print(f"      -> ok={ok}  why={why}")
    print(f"      -> cookie jar: {jar}")
    assert "_passport_session" in jar, "没拿到 _passport_session，passport 会话没建起来"
    print("      OK")

    print("\n[1.2] create-qr64")
    r = sess.post("/passport/web/create-qr64", data={"appid": "otn"},
                  referer=LOGIN)
    j = sess.json(r)
    print(f"      -> result_code={j.get('result_code')} "
          f"{j.get('result_message')}")
    assert str(j.get("result_code")) == "0", "二维码创建失败"
    uuid = j["uuid"]
    png = base64.b64decode(j["image"])
    with open(QR_PATH, "wb") as f:
        f.write(png)
    print(f"      -> uuid={uuid[:24]}...  image={len(j['image'])} b64")
    print(f"      -> 二维码已保存: {QR_PATH}")
    print("      OK")

    print("\n[1.3] checkqr（未扫码，期望 result_code=0 等待扫码）")
    r = sess.post("/passport/web/checkqr",
                  data={"RAIL_EXPIRATION": "", "RAIL_DEVICEID": "",
                        "uuid": uuid, "appid": "otn"})
    j = sess.json(r)
    print(f"      -> {j}")
    assert str(j.get("result_code")) == "0", f"checkqr 异常: {j}"
    print("      OK")

    print("\n[1.4] fetch_apptk()（未登录，期望给出真实业务原因而不是崩溃）")
    tk, why = sess.fetch_apptk()
    print(f"      -> tk={tk!r}")
    print(f"      -> why={why}")
    assert tk is None, "未登录却拿到票据？"
    assert "result_code=" in why, f"说明里没有真实原因: {why}"
    assert "/passport/web/auth/uamtk" in why, f"没打对路径: {why}"
    print("      OK")

    print("\n[1.5] 老路径确认已死（这是原 bug 的根源）")
    r = sess.post("/passport/web/uamtk", data={"appid": "otn"},
                  referer=LOGIN, allow_redirects=False)
    print(f"      -> HTTP {r.status_code} loc={r.headers.get('Location')}")
    assert r.status_code in (301, 302, 303, 307, 308), \
        "老路径居然还活着？再查一遍"
    print("      OK（老路径 302 到错误页，印证原 bug）")

    print("\n阶段 1 全部通过 ✓")
    return sess, uuid


def stage2(sess, uuid):
    """需要人工扫码。

    服务端给扫码码只有 20 秒寿命，所以这里用 QrKeeper 滚动续码：
    每 10 秒换一张新的，旧码同时继续轮询 —— 用户扫到哪张都能成。
    """
    hr("阶段 2：人工扫码 -> apptk -> uamauthclient -> checkLogin")

    def on_new(slot):
        with open(QR_PATH, "wb") as f:
            f.write(slot["png"])
        print(f"      [{time.strftime('%H:%M:%S')}] 换了新码（第 "
              f"{keeper.created} 张，还剩约 {int(grab.QR_TTL)} 秒）")

    def on_event(code, slot):
        msg = {"0": "等待扫码", "1": "已扫码，等待手机确认",
               "2": "登录成功", "3": "二维码失效", "5": "系统异常"}.get(code, code)
        print(f"      [{time.strftime('%H:%M:%S')}] {msg}")

    keeper = grab.QrKeeper(sess, rotate=grab.QR_ROTATE,
                           on_new=on_new, on_event=on_event)
    grab._open_qr_viewer()
    print("\n请用手机 12306 App 扫描二维码并确认登录。")
    print(f"（二维码会自动每 {grab.QR_ROTATE:.0f} 秒换一张，扫哪张都算数）")
    print("等待中，最长 180 秒…\n")

    deadline = time.time() + 180
    code, detail = keeper.run(deadline=deadline)

    if code != "2":
        print(f"\n  扫码失败（code={code} {detail}），阶段 2 跳过")
        return False

    print("\n[2.1] 原始 uamtk 响应（看 newapptk 的真实类型）")
    raw = sess.post("/passport/web/auth/uamtk", data={"appid": "otn"},
                     referer=LOGIN, allow_redirects=False)
    print(f"      -> 原始响应 HTTP {raw.status_code} "
          f"ctype={raw.headers.get('Content-Type')}")
    print(f"      -> body={(raw.text or '')[:400]!r}")
    j = sess.json(raw)
    print(f"      -> 解析后: {j}")
    for key in ("newapptk", "apptk"):
        v = j.get(key)
        print(f"      -> {key}: type={type(v).__name__} "
              f"值={str(v)[:80]!r}")
    print(f"      -> _extract_tk 提取: "
          f"{grab._extract_tk(j)[:60]!r}")

    print("\n[2.2] exchange_ticket()（生产用的换票函数，含重试）")
    ok, why = grab.exchange_ticket(sess, log=lambda m, lv="info":
                                   print(f"      · {m}"))
    print(f"      -> ok={ok}  why={why}")
    if not ok:
        print("      -> 换票失败，阶段 2 停止")
        return False
    print(f"      -> cookie jar: {sorted(sess.s.cookies.get_dict())}")
    print("      OK")

    print("\n[2.3] check_login 再确认一次")
    ok2, j2 = sess.check_login()
    print(f"      -> flag={ok2}")
    print(f"      -> {j2}")
    if not ok2:
        print("      -> 登录校验失败")
        return False
    print("      OK")

    print("\n[2.4] 常用乘车人")
    try:
        ps = sess.passengers()
        print(f"      -> {len(ps)} 位")
        for p in ps[:5]:
            print(f"         {p.get('passenger_name')} / {p.get('passenger_id_type_mask')} / {p.get('mobile')}")
    except SystemExit as e:
        print(f"      -> 取乘车人失败: {e}")
        return False

    sess.save_cookies()
    print("\n阶段 2 全部通过 ✓ 登录态已保存")
    return True


def main():
    full = "--full" in sys.argv
    sess, uuid = stage1()
    if full:
        return 0 if stage2(sess, uuid) else 1
    print("\n（加 --full 跑需要扫码的阶段 2）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
