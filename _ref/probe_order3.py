"""取 initDc 页面 + checkOrderInfo 响应的全部关键字段，用来核对官方字段。

跑到 checkOrderInfo 之后就停，绝不发 confirmSingle。
"""
import json
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import grab


class Stop(Exception):
    pass


s = grab.TicketSession()
s.bootstrap()
stn = grab.StationDB()
day = (date.today() + timedelta(days=7)).strftime("%Y-%m-%d")

rows = grab.query_once(s, stn, "BJP", "SHH", day)
print("rows =", len(rows))
target = None
for r in rows:
    if r["seats"].get("O", {}).get("left") not in ("无", "", None):
        target = r
        break
print("target =", target["code"], target["from_name"], "->", target["to_name"],
      target["start"], target["seats"].get("O"))

ps = s.passengers()
print("passengers =", [p.get("passenger_name") for p in ps])

# ---- 手抄一遍官方流程，只为看字段
ok, cu = s.check_login()
print("checkUser ok =", ok)

data = {
    "secretStr": target["secret"],
    "train_date": day,
    "back_train_date": day,
    "tour_flag": "dc",
    "purpose_codes": "ADULT",
    "query_from_station_name": stn.cname(target["from_sta"]),
    "query_to_station_name": stn.cname(target["to_sta"]),
    "bed_level_info": target["bed_level"],
    "seat_discount_info": target["discount"],
}
data.update(grab._order_tokens(s))
r = s.post("leftTicket/submitOrderRequest", data=data,
           referer=grab.CTX + "leftTicket/init")
j = s.json(r)
print("submitOrderRequest status =", j.get("status"), "data =", j.get("data"))

r = s.post("confirmPassenger/initDc?N", data=grab._order_tokens(s),
           referer=grab.CTX + "leftTicket/init")
html = r.text or ""
print("initDc len =", len(html))

form = grab.parse_init_dc(html)
qleft = grab._extract_js_object(html, "queryLeftTicketRequestDTO")
odto = grab._extract_js_object(html, "orderRequestDTO")

print("\n==== ticketInfoForPassengerForm (关键字段) ====")
for k in ("purpose_codes", "tour_flag", "isAsync", "key_check_isChange",
          "leftTicketStr", "train_location", "whatsSelect", "roomType"):
    v = form.get(k)
    if isinstance(v, str) and len(v) > 70:
        v = v[:70] + "..."
    print(f"  {k:22} = {v!r}")

print("\n==== orderRequestDTO ====")
for k in ("train_no", "station_train_code", "train_location",
          "from_station_telecode", "to_station_telecode", "tour_flag"):
    print(f"  {k:22} = {odto.get(k)!r}")
print("  train_date.time        =", (odto.get("train_date") or {}).get("time"))

print("\n==== queryLeftTicketRequestDTO ====")
for k in ("ypInfoDetail", "purpose_codes", "train_date"):
    v = qleft.get(k)
    if isinstance(v, str) and len(v) > 70:
        v = v[:70] + "..."
    print(f"  {k:22} = {v!r}")

# ---- checkOrderInfo
ptk, old = grab.build_passenger_strings("O", [ps[0]])
co = {
    "cancel_flag": "2",
    "bed_level_order_num": "000000000000000000000000000000",
    "passengerTicketStr": ptk,
    "oldPassengerStr": old,
    "tour_flag": form.get("tour_flag") or "dc",
    "randCode": "",
    "whatsSelect": "1",
    "sessionId": "",
    "sig": "",
    "scene": "nc_login",
}
co.update(grab._order_tokens(s))
r = s.post("confirmPassenger/checkOrderInfo", data=co,
           referer=grab.CTX + "view/confirmPassenger.html")
j = s.json(r)
print("\n==== checkOrderInfo response ====")
print("  status =", j.get("status"))
d = j.get("data") or {}
for k, v in d.items():
    if isinstance(v, str) and len(v) > 120:
        v = v[:120] + "..."
    print(f"  data.{k:22} = {v!r}")
print("  top-level keys:", list(j.keys()))
for k in ("attributes", "repeatSubmitToken", "result", "messages"):
    if k in j:
        print(f"  {k} = {j[k]!r}")

# ---- getQueueCount
purpose = form.get("purpose_codes") or "00"
is_async = str(form.get("isAsync") or "")
train_location = form.get("train_location") or odto.get("train_location") or ""
print("\n==== getQueueCount 前置 ====")
print("  purpose =", purpose, "| isAsync =", is_async,
      "| train_location =", train_location)
if is_async == "1" and qleft.get("ypInfoDetail"):
    qc = {
        "train_date": grab.js_date_to_string((odto.get("train_date") or {}).get("time")),
        "train_no": odto.get("train_no", ""),
        "stationTrainCode": odto.get("station_train_code", target["code"]),
        "seatType": "O",
        "fromStationTelecode": odto.get("from_station_telecode", target["from_sta"]),
        "toStationTelecode": odto.get("to_station_telecode", target["to_sta"]),
        "leftTicket": qleft.get("ypInfoDetail"),
        "purpose_codes": purpose,
        "train_location": train_location,
        "isCheckOrderInfo": str(d.get("isCheckOrderInfo") or ""),
    }
    qc.update(grab._order_tokens(s))
    r = s.post("confirmPassenger/getQueueCount", data=qc,
               referer=grab.CTX + "view/confirmPassenger.html")
    try:
        j2 = s.json(r)
    except ValueError:
        j2 = {"_raw": (r.text or "")[:300]}
    print("  getQueueCount ->", json.dumps(j2, ensure_ascii=False)[:600])

print("\n==== 到此为止，没发 confirmSingle ====")
