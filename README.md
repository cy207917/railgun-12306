# 12306 抢票脚本

单文件、只依赖 `requests`。接口参数全部按 12306 官方前端 JS 逆向还原，不是靠试出来的。

```
railgun/
├─ run.bat            # 双击启动图形界面（纯 ASCII，别用记事本改中文进去）
├─ run_console.bat    # 双击启动控制台菜单（不想用界面时）
├─ gui.py             # 图形界面（tkinter，零新依赖）
├─ grab.py            # 全部逻辑（界面和命令行共用这一份）
├─ LICENSE            # GPL-3.0 许可证
├─ stations.json       # 站名库（首次运行自动下载，不入库）
├─ cookies.json       # 登录态（login 后生成，含敏感信息，不入库）
└─ _ref/              # 自测/探针脚本（官方前端 JS/HTML 为本地逆向材料，不分发）
```

## 安装

```bash
pip install requests
```

Python 3.8+（图形界面需要自带 tkinter，官方安装包默认带）。

## 最省事的用法：双击 `run.bat`

弹出图形界面，**没有控制台窗口**。界面上从左到右、从上到下就是完整流程：

1. **自检** —— 第一次先点，检查依赖、编码、网络、站名库、登录态。
2. **扫码登录** —— 界面里直接弹二维码，手机扫，不用去找 `qr_login.png`。
3. **查余票** —— 填站名（有自动补全，`上海` 会列出 `上海虹桥` 等候选）、日期、席别，点一下就出表格。
4. **开始抢票** —— 进度条走满就是抢完了；中途随时点 **停止**。

界面比命令行多出来的东西：

| 功能 | 说明 |
|---|---|
| 站名自动补全 | 输两个字弹出候选站名，选中即填准确站名，避开 `上海 ≠ 上海虹桥` 的坑 |
| 日历选日期 | 点「📅 日历」弹月历，‹ › 翻月，点一天回填；今天/明天/预售期末三个快捷键；过去的日期置灰不可点，预售期外的日期标灰但仍可选（12306 预售期会临时调整，脚本不替你拦） |
| 席别优先级列表 | 上下移动调整顺序，抢票按列表从上到下试 |
| 余票表格 | 列出车次/时刻/历时/**起售时间**/余票，**双击某一行就把车次加进白名单** |
| 起售时间列 | 还没放票的车次显示 `14:45 起售`，整行变灰；停售的显示原文；已经开售的留空。余票位置显示「未开售」而不是一个星号。放票那刻星号变成数字，下一轮就命中 |
| 进度条 + 状态栏 | 显示「第 N 轮 · 命中 X 趟 · 剩余 M:SS」，不用盯日志 |
| 彩色日志 | 成功绿、警告黄、失败红，带时间戳 |
| 停止按钮 | 当前这一轮跑完就停，不会把 12306 请求切断在半截 |
| dry-run 勾选框 | 勾上只查不下单，15 秒跑完，状态栏直接告诉你命中几趟 |

界面和命令行共用 `grab.py` 里同一套接口逻辑，不是两套代码。

### 不想用界面

双击 `run_console.bat`，或者命令行跑 `python grab.py`（不带任何参数），进交互菜单：

```
============================================
            12306 抢票脚本
============================================

  [1] 自检（第一次先跑这个）
  [2] 扫码登录
  [3] 查余票
  [4] 抢票
  [5] 搜索站名
  [0] 退出
```

按编号进去，中文直接敲（`上海`、`二等座`），不用管编码。菜单在 Python 里而不是在 .bat 里，原因见下面「为什么菜单不在 run.bat 里」。

## 跑不起来？先自检

```bash
python grab.py doctor
```

它会逐层检查：Python 版本、`requests`、输出编码、工作目录、12306 连通性、站名库、cookie 是否存在且未过期。哪一层挂了就标 ✗，直接照着修。

正常输出长这样：

```
=== 1. 运行环境 ===
✓ Python: 3.13.17 (C:\...\python.exe)
✓ requests: 2.34.2
✓ 输出编码: utf-8 (errors=replace)
✓ 工作目录: D:\BAN\工作区\railgun
=== 2. 网络连通 ===
✓ 12306 首页: HTTP 200, 24978 字节
✓ 站名库: 3423 站
=== 3. 登录态 ===
✗ cookie 文件: 没有 cookies.json，先跑 python grab.py login

! 环境正常，但 cookie 文件 未就绪
! 查询功能可用；要下单先跑: python grab.py login
```

## 常见报错

| 现象 | 原因 | 怎么办 |
|---|---|---|
| `缺少依赖: pip install requests` | 没装 requests | `pip install requests` |
| 一堆 `╗`、`��` 乱码，或 `UnicodeEncodeError` | 控制台代码页是 GBK，编不出 `✓ → ·` 这类符号 | 已内置修复：tty 下 `errors="replace"`，非 tty 强制 utf-8；符号编不出时自动降级成 `+ -> -`（`_safe()`）。仍乱码就 `chcp 65001` |
| `未知车站: xxx` | 站名不对（`上海` ≠ `上海虹桥`） | `python grab.py stations 上海` 查准确写法 |
| `日期格式不对` / `日期已过` | 写成 `2026/12/28` 或过去日期 | 用 `YYYY-MM-DD` |
| 查询返回 `共 0 趟` | 日期超出预售期（当前 15 天），12306 还没放出来 | 换成今天+14 天以内的日期；`check_date` 只拦格式和过去日期，不拦这个 |
| `网络请求失败: ProxyError` | 代理挂了 | 检查 `HTTPS_PROXY`，或 `set HTTPS_PROXY=` 清掉 |
| `当前未登录，只做查询不做下单` | 没登录 / cookie 过期 | `python grab.py login` |
| `login` 卡住不动 | 二维码在等你扫（默认 180 秒） | 打开 `qr_login.png` 扫；或 `--timeout 30` 缩短 |
| `python grab.py` 无参数只打印 usage | 没给子命令 | 现在无参数直接进交互菜单；要看参数用 `--help` |
| `run.bat` 报 `'锟斤拷...' is not recognized` | 旧版 bat 里写了中文，cmd 按 GBK 读 UTF-8 字节 | 已改成纯 ASCII 启动器；bat 里永远别放中文 |
| 菜单里输中文变成 `\ufffd\u03fa\ufffd` | 旧版用 bat 的 `set /p` 拼命令行 | 已修复：菜单迁到 Python 内部，用 `input()` 直读 |
| 双击 `run.bat` 没反应、窗口一闪就没 | tkinter 缺失，或 `pythonw.exe` 不在 PATH | `python gui.py` 从命令行启动看报错；缺 tkinter 就重装 Python 勾上 tcl/tk |
| 界面日志区一片空白 | 任务还在跑，日志要等这一轮结束才出 | 看进度条和状态栏；真卡住点「停止」 |
| 日历里某些日期是灰的 | 过去的日期不可点；预售期外的日期标灰但**仍可点**，12306 预售期会临时调整 | 灰的日期照样能选，选了查不到再换 |
| 日历点不开 / 闪一下就没 | 老版本把日历做成独立窗口，被 Windows 压在主窗口底下 | 已改成画在主窗口内部的浮层，没有跨窗口 z 序问题 |

## 为什么菜单不在 run.bat 里

踩过的坑，写下来免得以后又改回去：

1. **UTF-8 的 .bat 必炸**。cmd.exe 按控制台代码页（中文 Windows 是 cp936）读 `.bat` 的字节。文件存成 UTF-8，里面的中文就被拆成 `锟斤拷鐮佸浘鐗囷紝鐢ㄦ墜鏈?` 这类垃圾，每一行都变成"不是内部或外部命令"。
2. **GBK 的 .bat 也不行**。文件编码改成 cp936 后 cmd 能跑、菜单能显示，但 `set /p choice=` 读到的中文，拼进 `python grab.py query --from %frm%` 这种命令行再交给 Python，argv 里就变成 `\ufffd\u03fa\ufffd`（实测：`_ref/dbg.py` 打印 `argv: ['3', '\\ufffd\\u03fa\\ufffd']`，而 stdin 编码明明是 utf-8）。这是 cmd 的变量展开 + 控制台代码页转换的老问题，绕不过去。

所以现在的分工是：**run.bat / run_console.bat 只负责 cd + 检查 python + 启动，一个中文字都没有；所有中文提示和输入都在 gui.py / grab.py 里处理。** 图形界面完全绕开了控制台代码页——文字走 Tk 控件，不经过 cmd。命令行版靠真控制台下 Python 的 stdin 走 PEP 528 的 UTF-8 模式，中文原样进得来。

两个 .bat 现在都是纯 ASCII + CRLF。改它们之前先想清楚这一点。

## 三步走

下面这三步在图形界面里是四个按钮，在菜单里是四个编号，命令行版本也一并给出（脚本化、定时跑用这个）。

### 1. 登录（扫码，一次性）

界面点「扫码登录」，二维码直接弹在窗口里；命令行：

```bash
python grab.py login
```

用手机 12306 App 扫码确认。成功后 cookie 落盘到 `cookies.json`，之后所有命令自动复用，有效期一般几天到几周。

登录流程用的是 passport 那一套：`create-qr64` → 轮询 `checkqr` → `/passport/web/auth/uamtk` 换 `newapptk` → `uamauthclient` 认证 → `login/checkUser` 校验。

> **票据接口的路径是 `/passport/web/auth/uamtk`，不是 `/passport/web/uamtk`。**
> 少一个 `auth/` 的那个路径在 12306 上不存在，服务器会 302 到
> `www.12306.cn/mormhweb/logFiles/error.html`，返回一张错误页 HTML 而不是 JSON。
> 官方 JS 里的定义是 `popup_passport_uamtk = popup_passport_baseUrl + 'web/auth/uamtk'`。
> 本项目用 `TicketSession.fetch_apptk()` 统一处理，会自动剥 JSONP 包装
> （官方用 `dataType:'jsonp'`，响应体形如 `/**/callback({...});`），
> 失败时会把服务端的真实原因打出来，而不是笼统的「拿不到登录票据」。
>
> 另一个容易漏的步骤：官方 `login.html` 加载时会先 POST
> `/passport/web/auth/uamtk-static` 来种下 `_passport_session` cookie，
> 不做这一步 passport 会话是空的。本项目由 `prime_passport()` 负责。

#### 二维码只有 20 秒寿命 —— 滚动续码

**这是扫码登录最容易踩的坑，官方网页自己也没解决。**

实测（Edge 真浏览器抓包，官方网页的 `/otn/passportNewQr/` 与 `/otn/checkqr/` 两个请求）：

| 事实 | 数值 |
|---|---|
| 服务端给的二维码寿命 | **20.3 ~ 20.7 秒**（之后 `checkqr` 回 `result_code=3`「已失效」） |
| 官方网页页面建的码寿命 | **20.1 秒**——一样短 |
| 官方页面过期后 | 停在「二维码已失效 / 刷新」，**不会自动续码**，得人点一下刷新 |
| 建新码会不会顶掉旧码 | **不会**。服务端按 uuid 独立计时，连续建 10 个码，前 4 个照常在 20 秒后过期，后面的照常有效 |

所以「扫一次码等 20 秒」的做法，只要人稍微慢一点就必然失败——**码在手机扫到之前就死了**。

本项目的做法（`grab.QrKeeper`，`grab.py:684-889`）是**滚动续码**：

```
每 10 秒建一个新码 → 屏幕显示最新的那个（它至少还剩 10 秒寿命，够扫完再点确认）
旧码不摘 → 同时轮询所有活码 → 用户扫的是上一张旧图也一样能捕捉到 code=1 → code=2
任何一个码返回 1（手机已识别、待授权）→ 冻结续码，专注盯那一个
```

关键参数（`grab.py:673-680`，都是实测值，**别拍脑袋改小**）：

```python
QR_TTL = 20.5        # 码的服务端寿命，实测 20.3~20.7s
QR_ROTATE = 10.0     # 每隔多久换一个新码（屏幕上的码至少还剩 10s 可扫）
QR_POLL_GAP = 0.7    # 轮询两个码之间的间隔
QR_PIN_GAP = 0.4     # 已经识别（code=1）之后盯紧那个码
QR_MAX_LIVE = 4      # 最多同时保留几个活码
QR_GRACE = 4.0       # 过了 TTL 再宽限一会儿，别把「刚好卡边界」的码误杀
```

命令行可以用 `--rotate` 调换码节奏（默认 10 秒）。界面版把二维码画在窗口里并显示
「本张码还剩约 N 秒（会自动换新）」的倒计时——因为服务端会作废旧码，**必须让人
知道扫的是哪张、还剩多久**。

> **票据字段可能是对象，不一定是字符串。**
> 官方 JS 写的是 `tk: typeof apptk == 'object' ? apptk.tk : apptk`——
> 官方自己判断了 `typeof == 'object'`，说明 `newapptk` 有时是 `{"tk": "..."}` 这种形状。
> 直接把 dict 塞进 `requests` 的 `data` 会被 urlencode 成 `tk=%7B%27tk%27...%7D`，
> 服务端认不出这张票据，症状是「**扫码明明成功了，却报 uamtk 失败 / 登录校验失败**」。
> 本项目由 `grab._extract_tk()` 统一处理（`grab.py:355-388`），单测见 `_ref/test_tk.py`。


### 2. 查余票

```bash
python grab.py query --from 上海 --to 北京 --date 2026-12-28 --seats 二等座
```

不登录也能查。加 `--trains G1,G3` 过滤车次，`--limit 20` 限制条数。界面版直接出表格，双击某行就把它加进车次白名单。

**未开售的车次查得到**，只是余票位置显示「未开售」、整行变灰，`want_seats()` 判 0 票所以不会误下单。放票那刻「未开售」变成数字，下一轮就命中。所以放票前先查一遍把车次双击进白名单，再看「起售」列决定几点开始跑。

**起售状态看的是「这一趟车自己的开售时刻」，不是放票批次**：`[55] sale_time`（`'202612231800'`）指向未来就是还没放票，已经过去就是开售了（包括余票为「无」的 `N` 行，它们同样开售了，只是没票，不会变灰）。**同一区间同一日期的起售时间不统一**，实测上海虹桥→北京南 2027-01-06 的 54 趟分成 13:45 和 14:45 两组。`sale_time` 缺失时按 `[1] btn` 兜底：含「停售/调整」算停售，含「起售」算未开售。判断统一收敛在 `grab.sale_status(row)`（返回 `'not_yet'` / `'suspended'` / `'on'`），界面和 CLI 都用它，不会再写歪。

超出预售期（当前 15 天，即今天+15 天起）查询返回 0 趟，`check_date` 不拦这个，看着像脚本坏了其实是还没放出来。

### 3. 抢

```bash
python grab.py grab \
  --from 上海 --to 北京 \
  --date 2026-12-28 \
  --seats 二等座,一等座 \
  --trains G1054,G22 \
  --passengers 张三,李四 \
  --duration 600
```

`--passengers` 支持逗号分隔多个姓名，一次下单会把全部乘车人带进 `passengerTicketStr`（官方下单就支持多人同单）。界面版里乘车人框改成可编辑，输入姓名用逗号分隔；留空则默认用第一个常用乘车人。

先小成本验证一遍，确认目标车次和席别真的能命中：

```bash
python grab.py grab --from 上海 --to 北京 --date 2026-12-28 \
  --seats 二等座 --trains G1054 --dry-run --duration 10
```

菜单里的 `[4] 抢票` 就是这套流程的自动化版：问完站名/日期/席别后，先自动 dry-run 15 秒把命中的车次打出来给你看，回车确认后才进入正式抢票（900 秒）。它还会提前探一次登录态——没登录就问你要不要现在扫码，不登录就直接取消，省得你回车完才发现下不了单。

界面版没有这道"问"的手续，取而代之的是：**先勾上 dry-run 点一次**，进度条走完状态栏直接告诉你命中几趟；确认没问题再取消勾选正式抢。界面上没登录时「开始抢票」会被直接拦下并提示先登录，不会让你白跑一趟。

## 参数

| 参数 | 说明 |
|---|---|
| `--seats` | 席别优先级，逗号分隔。命中第一个可买的就下单 |
| `--trains` | 车次白名单。不填则任何车次命中就抢 |
| `--passengers` | 乘车人姓名，逗号分隔可抢多人；不填默认第一个常用乘车人 |
| `--interval` / `--jitter` | 轮询间隔（默认 2s）+ 随机抖动（默认 0.5s） |
| `--duration` | 总时长秒（默认 600） |
| `--dry-run` | 只查到票就退出，不下单 |
| `--choose-seats` | 选座偏好，原样透传给 `choose_seats`（如 `A,F`），不做校验 |
| `--no-check-order` | 跳过 `checkOrderInfo`，改从 initDc 页面抠下单四要素（老页面兜底） |
| `--timeout`（login） | 等待扫码秒数，默认 180 |
| `--rotate`（login） | 二维码每隔多少秒换一张，默认 10（滚动续码，见上文） |

席别写法：`商务座 特等座 一等座 二等座 优选一等座 硬座 软座 硬卧 软卧 高级软卧 动卧 高级动卧 无座`，也可以直接给单字符码 `9 M O P D 1 2 3 4 6 F A W`。

`--seats 无座` 有个官方降级行为：无座没票但有硬座/二等座时，会自动拿后者下单（照抄官方 JS 逻辑）。

## 下单链路

顺序严格对齐官方 `queryLeftTicket` 前端：

```
login/checkUser                     登录态 + 刷新 _json_att
  ↓
leftTicket/submitOrderRequest       锁定车次（secretStr + 站名 + bed_level + discount）
  ↓
confirmPassenger/initDc?N|Y         拿到 purpose_codes，N/Y 取决于是否港澳台站组
  ↓
confirmPassenger/checkOrderInfo     ★ 下单四要素的真正来源
  ↓
confirmPassenger/getQueueCountAsync 余票/排队人数（仅提示，不阻断）
  ↓
confirmSingleForQueueAsys           队列版（isAsync=1）
  或 confirmSingle                  直连版（isAsync≠1），互相兜底
  ↓
queryOrderWaitTime 轮询             按官方公式算下次间隔
  ↓
resultOrderForDcQueue               确认出票，拿到 orderId
```

### 关键：四要素从哪来

`train_location` / `key_check_isChange` / `leftTicketStr` / `isAsync` 这四个字段**不是**从 `checkOrderInfo` 响应里抠的——**新版响应里根本没有 `result` 字段**，官方老代码那套 `result.split("#")` 已经失效了。

它们在 **initDc 页面**里的两个 JS 变量中：

| 变量 | 提供字段 |
|---|---|
| `var ticketInfoForPassengerForm = {...}` | `key_check_isChange` / `leftTicketStr` / `isAsync` / `purpose_codes` / `tour_flag` / `queryLeftTicketRequestDTO.ypInfoDetail` |
| `var orderRequestDTO = {...}` | `train_location` / `train_no` / `station_train_code` / `train_date.time` / `from_station_telecode` / `to_station_telecode` |

`ticketInfoForPassengerForm.train_location` 是 `null`，真正的值在 `orderRequestDTO` 里（实测 `'P2'`）。`grab.parse_init_dc()`（`grab.py:1219`）负责抠这两坨。

**这两个变量是 JavaScript 对象字面量，不是 JSON**：键和值用**单引号**，空值写 `null`，布尔写 `true`/`false`。所以 `json.loads` 直接失败，`ast.literal_eval` 也会在 `null` 上失败。早先的代码 catch 掉异常返回 `{}`，于是四要素全是 `None`，链路在「未取到 key_check_isChange」处断掉，**而且不报错**——看起来像服务端拒绝，其实是自己解析失败。`grab._js_literal_to_py()`（`grab.py:1137`）把裸 `null/true/false` 转成 `None/True/False`，字符串内部的 `'null'` 原样保留。

initDc 页面里 `globalRepeatSubmitToken` **新版是个真实 token**（实测 `'dbb34a41…'`），老版是 `null`。真 token 由 `checkOrderInfo` 响应的 `repeatSubmitToken` 字段回填——所以代码里 `_order_tokens()`（`grab.py:1307`）把 `_json_att`（来自响应 `attributes`）和 `REPEAT_SUBMIT_TOKEN`（来自 `repeatSubmitToken`）分开维护，这俩来源不同，混用是常见 bug。两处都过滤 `null/undefined/false`。

### 下单链路踩过的坑（全部已修）

1. **四要素来源搞错了**：老代码从 `checkOrderInfo` 的 `data.result` 切 `#`，新版没这字段 → 改从 initDc 页面两个变量读（见上）。
2. **initDc 页面解析静默失败**：`json.loads` / `ast.literal_eval` 双双失败后 catch 返回 `{}`，不报错 → 加 `_js_literal_to_py()`。
3. **`resultOrderForDcQueue` 的键名拼错**：官方 `U()` 里是 **`orderSequence_no`**（小写 o 开头），写成 `order_sequence_no` 服务端收不到单号。官方全文只有 `orderSequence_no` 一处，`order_sequence_no` 出现 0 次。
4. **排队判定写反了**：官方 `E()` 成功回调读的是**响应里**的 `data.isAsync`，`if("1"==af)` 才排队；字段缺失（`undefined`）也走「不排队」分支。老代码写成 `if resp_async and resp_async != "1"` 会把「缺字段」误判成要排队 → 已改成 `if resp_async != "1"`。
5. **队列结束态只认了两种**：官方 `P()` 分三种——`waitTime == -1` 调 `resultOrderForDcQueue` 确认订单；`== -100`（服务端不给排队信息）和 `== 0`（倒计时走完）都直接跳「未完成订单」列表，**不调** `resultOrderForDcQueue`。老代码 `-1/-100` 一视同仁 → 已按官方拆开。
6. **`confirmSingle` 的参数不是队列版的子集**（官方 `E()` vs `O()`）：直连版少 `leftTicketStr`、少 `encryptedData`、多 `tour_flag`，`roomType` 只在动卧（`isDw`）时才带，`train_location`/`choose_seats`/`seatDetailType` 两边都要带。
7. **`is_cj` 不是页面变量**：页面里的 `var is_cj='N'` 只决定**要不要弹**「是否接受系统自动分配席位」这个窗，不是要发给服务端的值。发给服务端的 `is_cj` 是弹窗的返回值（`M(Z)` 的参数）。我们不选座 → 语义就是「接受自动分配」→ 传 `"Y"`；用户显式指定席位 → 传 `"N"`。
8. **`is_jy` 取值**：官方 `is_jy: $("input[name='quitecar']:checked").val() || "0"`，两个静音车厢复选框默认都没勾，JS 里还有 `$(".seat-jy").prop("checked",false)`，所以实际发出去的是 **`"0"`**。`isShowMute=="N"` 时官方改用 `$(".seat-jy").is(":checked")?"Y":"N"` —— 实测 `isShowMute='Y'`，走前一条分支。
9. **`purpose_codes` 不是写死的 `ADULT`**：官方 `c3()` 的规则是——勾了学生票（`#sf2`）：`login_isDisable == "Y"` → `0X1C`，否则 `0X00`；没勾学生票：`login_isDisable == "Y"` → `1C`，否则 **`ADULT`**。本项目不支持学生票（`#sf2` 勾不上），所以固定 `ADULT` 是对的；`submitOrderRequest` 也用同一个 `c3()`。

### 排队轮询间隔

照抄官方 `OrderQueueWaitTime.prototype.getWaitTime`：

```
waitTime == -1    → 队列完成，调 resultOrderForDcQueue 确认订单，再跳支付页
waitTime == -100  → 服务端不给排队信息，跳「未完成订单」列表
waitTime == 0     → 倒计时走完，跳「未完成订单」列表
否则 d = parseInt(waitTime / 1.5)，再 min(d, 60)
```

脚本里为了反应快，封顶到 5 秒而不是 60 秒。`queryOrderWaitTimeStatus` 为假说明登录态失效。`orderId` 是在 `queryOrderWaitTime` 的响应 `data` 里带回来的（官方 `waitObj.orderId`），不是 `resultOrderForDcQueue` 返回的。

## 界面是怎么搭的

给以后改 `gui.py` 的人留几句，改错了很难查：

- **线程模型**：所有网络请求在 worker 线程里跑，主线程每 60ms 排空一次 `self.q`。worker 绝不碰任何 Tk 控件，只往队列里塞消息元组；Tk 不是线程安全的，跨线程改控件会随机崩。
- **日志接管**：把模块级的 `grab.log` 整个替换成往队列塞消息的函数，就截获了 `grab.py` 全部内部日志，一行都不用改它。`sys.stdout` / `sys.stderr` 另接一个 sink 兜住零星 `print()`——`pythonw` 下 stdout 可能是 `None`，直接 print 会出事。
- **停止语义**：`stop_event` 置位后 worker 跑完当前这一轮再退出，不把 12306 的请求切断在半截。`run_bg` 每次启动前会 `clear()`，否则上一轮留下的停止信号会让新任务一启动就退。
- **关窗**：`WM_DELETE_WINDOW` 先置 `stop_event` 再 `destroy()`；worker 都是 daemon，进程会一起退。
- **二维码**：`tk.PhotoImage` 直接吃 PNG，`zoom(2)` 把 199px 原图放大到 398px，扫码更稳，不需要 PIL。图片对象必须挂在 `self._qr_img` 上，被局部变量回收就白屏。
- **日历浮层**：画成主窗口内部的一个 `Frame`（`place` 到日期框下面），**不是 `Toplevel`**。Windows 上 `overrideredirect` + `transient` + `topmost` 这套组合会把日历压到主窗口底下——窗口确实创建了（`viewable=1`、`ismapped=1`），但鼠标点过去命中的还是主窗口的控件，用户看到的就是「打不开」或者「闪一下就没」。原生层验证过：格子的屏幕坐标处 `WindowFromPoint` 的祖先是**主窗口** HWND，不是日历 HWND。改成窗口内浮层后坐标全在客户区，没有跨窗口 z 序问题。
- **浮层不用 grab**：`grab_set()` 会把 Esc 和输入焦点搞乱。收起靠 `bind_all("<Button-1>")` + `contains_point()` 判断点击是否落在浮层矩形内，回调顺序有坑——`bind_all` 晚于控件自己的 class 绑定，所以点「📅 日历」按钮时 `_open_picker` 已经先跑完，必须把 `self.btn_picker` 排除掉，否则刚开的浮层会被立刻关掉。Esc 单独 `bind_all("<Escape>")`。
- **日期格子用 `tk.Button` 而不是 `ttk.Button`**：ttk 的 style 配色在 Windows 上会被主题盖掉，底色设不上。
- **未开售的车次**：`can_buy == 'IS_TIME_NOT_BUY'` 时 59 字段里的余票列全是 `'*'`，`left_num('*')` 返回 0，所以 `want_seats()` 判 0 票、不会误下单——**车次列表是完整的，只是没票**。起售时间在 `[55] sale_time`（`'202612231800'`，**这一趟车自己的开售时刻**）和 `[1] btn`（`'18点起售'` / `'列车运行图调整,暂停发售'`）两个字段里。**别拿 `can_buy` 判起售**：它是结果不是状态，`N`（余票为无）同样代表已开售，而且放票那一刻服务端会把这一行从 `IS_TIME_NOT_BUY` 直接翻成 `Y`、同时把 `sale_time` 改写成真实开售日（实测 G1057 北京南→上海 12-29，17:57 还是「18点起售 + `O='*'`」，18:03 变成「预订 + `O='有'`」）。所以起售判定统一走 `grab.sale_status(row)`：`sale_time` 指向未来 → `not_yet`；指向过去或 `can_buy == 'Y'` → `on`；`sale_time` 缺失时按 `btn` 兜底，含「停售/调整」→ `suspended`，含「起售」→ `not_yet`。**同一区间同一日期的起售时间不统一**（实测上海虹桥→北京南 2027-01-06 的 54 趟分成 13:45 和 14:45 两组）。
- **零新依赖**：只用标准库 tkinter + 已有的 requests。

`_ref/smoke.py` 是界面冒烟测试：不进 mainloop，手动 pump 事件，把站名库、补全、参数校验、查余票、dry-run、停止、二维码窗口逐个走一遍，报告写 `_ref/smoke_report.txt`。改了 `gui.py` 就跑一遍 `python _ref/smoke.py`。

`_ref/picker_test.py` 专测日历和起售列：开关浮层、翻月、点格子回填、点别处收起、点按钮不收起、Esc 收起、`_sale_text`/`_seat_text` 各分支，再真查一个未开售日（今天+14 天）和一个已开售日验证表格行标签，报告写 `_ref/picker_report.txt`。起售分支的用例含「`sale_time` 指向未来 → `HH:MM 起售`」「`sale_time` 已过去 → 留空」「`sale_time` 空 + 停售文案 → 显示原文」。

`_ref/realclick_test.py` 用 **ctypes 真鼠标**（`user32.mouse_event`）点一遍：点日历按钮 → 点日期格子 → 验日期框真的变了、浮层自动关了、点日志区能收起。**合成事件测不出这个 bug**——`event_generate` 不带指针位置，而且上一个 bug 恰恰是「窗口被压在主窗口底下」，真实鼠标才能暴露。报告写 `_ref/realclick_report.txt`。

这个脚本有两个必须处理的现实问题（都在脚本注释里写明了）：

1. **前台窗口不一定是我们的**。Windows 不允许后台进程直接 `SetForegroundWindow`，得用 `AttachThreadInput` 把自己的线程临时挂到前台线程的输入队列上再抢。
2. **`WindowFromPoint` 只做几何命中，不看遮挡**。它返回我们的 `TkChild` 并不代表那一点上真的有我们的窗口——真点会落到最上面的那个程序上。所以每次点击前都要先确认「前台是我们」且「该点最上层的窗口属于我们的进程」，否则这次点击毫无意义。

（顺便一个教训：`gui.App` 构造时会把 `sys.stdout` / `sys.stderr` 换成往队列塞消息的 sink，**任何想 print 的诊断脚本都不能直接用 `gui.App`**，日志得写文件。）

`_ref/logintest.py` 专测扫码登录，两段式：

- **阶段 1**（不需要扫码，跑 `python _ref/logintest.py` 就跑）：`prime_passport()` 拿到 `_passport_session` → `create-qr64` 返回 `result_code=0` → `checkqr` 返回 `result_code=0` → `fetch_apptk()` 必须给出**真实业务原因**（`result_code=1 用户未登录`）而不是崩溃 → 顺带确认老路径 `/passport/web/uamtk` 确实 302 到 error.html。**这一段能自动跑，每次改登录相关代码都该跑一遍。**
- **阶段 2**（需要人工扫码，`python _ref/logintest.py --full`）：用 `QrKeeper` 滚动续码并显示二维码，扫成功后逐段打印 `uamtk` 原始响应体（含 `newapptk` 的实际类型）、`apptk` 长度、`uamauthclient` 响应、cookie jar、`checkLogin` 结果、常用乘车人，最后落盘 cookie。**每一步都打原始响应，失败时能直接看出断在哪一段。**

`_ref/test_qrkeeper.py` 专测滚动续码：对着真服务器跑 `QrKeeper`，断言退出码 0、建码 ≥ 3 个、活码 ≤ `QR_MAX_LIVE`。默认跑 45 秒。

`_ref/test_tk.py` 单测 `grab._extract_tk()`：14 个正例覆盖「`newapptk` 是字符串 / 是对象 / 是空 / 是数字 / 对象里字段叫 `tk`/`token`/其他名」等形状，外加一条类型守卫（返回值必须是 str，绝不能把整个 dict 交出去）。

`_ref/test_exchange.py` 单测 `grab.exchange_ticket()` 的重试行为，用假 session 不连服务器：一次成功只调一次接口；前 3 次失败第 4 次成功；全失败返回 False 且说明里带服务端的真实原因；`uamauthclient` 失败不会被误报成成功；`checkUser` 不通过能识别；默认 `log` 是**调用时动态取** `grab.log` 的（gui.py 运行时替换 `grab.log` 靠的就是这一点）。

`_ref/probe_order3.py` 探针：手抄官方的下单流程（`checkUser` → `submitOrderRequest` → `initDc` → `checkOrderInfo` → `getQueueCount`），**在 `confirmSingle` 之前就停住**，绝不真的提交订单。打印 `ticketInfoForPassengerForm` / `orderRequestDTO` / `queryLeftTicketRequestDTO` 的关键字段和 `checkOrderInfo` 的完整响应，用来核对四要素取对了没。改了下单相关代码就拿它跑一遍（需要有效登录态）。

`_ref/jsonp_test.py` 离线单测三处容易静默出错的解析：`_strip_jsonp`（JSONP 剥壳，6 个正例 + 4 个反例）、`_extract_tk`（票据可能是字符串也可能是对象，9 个形状）、`_js_literal_to_py`（JS 对象字面量不是 JSON，`null/true/false` 的替换，以及**字符串里的 `'null'` 不能被改**）、`_extract_js_object`（从 initDc 页面抠变量）。报告写 `_ref/jsonp_report.txt`。不连网络，随时能跑。

`_ref/test_safe.py` 静态安全检查：确认脚本里没有硬编码的个人信息、没有把 cookie 明文打到日志里。

## 验证状态

老实说清楚哪些验过、哪些没验过：

| 环节 | 状态 |
|---|---|
| 站名库下载、站名→电报码 | ✅ 实测通过（全新目录自动下载 3423 站） |
| `leftTicket/queryG` 查询、59 字段解析、席别映射 | ✅ 实测通过（上海→北京 2026-12-28 返回 50 趟，字段正确） |
| `doctor` 自检 | ✅ 实测通过 |
| `stations` 站名搜索 | ✅ 实测通过 |
| 控制台 GBK / cp936 / 管道 / cmd.exe / 其他工作目录 | ✅ 实测通过 |
| 交互菜单（`menu` 子命令 + 无参数直接进菜单） | ✅ 实测通过（站名搜索、查余票各走通一遍，含 cp936 控制台） |
| `run.bat` 双击启动 | ✅ 实测通过（纯 ASCII + CRLF，cp936 下无乱码） |
| 图形界面启动（`pythonw gui.py`） | ✅ 实测通过（进程起来、窗口标题 `12306 抢票`、无控制台窗口） |
| 界面站名库异步加载 + 自动补全 | ✅ 实测通过（3423 站；输 `上海` 弹出 5 条候选） |
| 界面参数校验 | ✅ 实测通过（非法日期、未知站名都被拦在界面里，不崩） |
| 界面查余票 + 表格填充 | ✅ 实测通过（上海虹桥→北京南 2026-12-28 返回 50 趟） |
| 界面 dry-run 抢票 + 进度条 | ✅ 实测通过（命中 47 趟，状态栏给出结论） |
| 界面停止按钮 | ✅ 实测通过（长任务中途打断，正常退出） |
| 界面二维码窗口 | ✅ 实测通过（窗口建起、图 398px、阶段文字刷新、关闭正常） |
| 界面日历选日期 | ✅ 实测通过（浮层 282x222、星期表头 7 列、翻月跨年、点格子回填并自动关闭、今天/明天/预售期末快捷键、点别处收起、点日历按钮不收起、Esc 收起、**ctypes 真鼠标点击回填验过**） |
| 余票表「起售」列 | ✅ 实测通过（2027-01-06 BJP→SHH 56 趟里 9 趟未开售、47 趟已开售：未开售行该列有内容且 `want_seats()` 全空不会误下单，已开售行该列留空；2026-12-24 53 趟全部留空） |
| 未开售日查询 | ✅ 实测通过（预售期 15 天：今天+14 天返回 56 趟，未开售行余票列全为 `'*'`，`want_seats()` 全空不会误下单；今天+15 天起返回 0 趟） |
| 扫码登录：passport 会话 + 二维码 + uamtk 路径 | ✅ 实测通过（`_ref/logintest.py` 阶段 1：`prime_passport()` 拿到 `_passport_session`；`create-qr64` 返回 `result_code=0`；`checkqr` 返回 `result_code=0`；`fetch_apptk()` 报出真实原因 `result_code=1 用户未登录`；老路径 `/passport/web/uamtk` 确认 302 到 error.html） |
| uamtk 接口的请求形态 | ✅ 实测通过（POST 无 callback 回纯 JSON `{"result_message":"用户未登录","result_code":1}`；带 `callback=cb` 回 JSONP `/**/cb({...});`；**GET 一律 302**，必须 POST；老路径 POST 也 302） |
| 二维码 20 秒寿命 / 滚动续码 | ✅ 实测通过（Edge 真浏览器抓包：官方网页的码寿命同样只有 20.1 秒、过期后不自动续码；建新码不顶掉旧码。`_ref/test_qrkeeper.py`：45 秒内连建 5 个码、活码 ≤ 4、退出码 0） |
| 票据字段可能是对象 | ✅ 单测通过（`_ref/test_tk.py`：14 个正例 + 类型守卫，`newapptk` 是 `{"tk":...}` 时正确取内层） |
| 换票重试与错误定位 | ✅ 单测通过（`_ref/test_exchange.py`：16 条断言 —— 一次成功只调一次、前 3 次失败后第 4 次成功、全失败返回 False 且说明带真实原因、`uamauthclient` 失败不误报成功、`checkUser` 不通过能识别、默认 log 动态取 `grab.log`） |
| JSONP 剥壳 / 票据解析 / JS 字面量 | ✅ 离线单测通过（`_ref/jsonp_test.py`：JSONP 剥壳 6 正例 + 4 反例、票据 9 种形状、JS 字面量 null/true/false 替换且不动字符串里的 `'null'`、`_extract_js_object` 抽 initDc 变量全过） |
| 扫码登录：换票 + `checkUser` 校验 | ⚠️ 路径已核对官方 JS 与 `initDc.html`（均为 `web/auth/uamtk`），但未在真登录态下实测（需要人工扫码） |
| `submitOrderRequest` → `initDc` | ⚠️ 按官方 JS 还原，未在登录态下实测 |
| `checkOrderInfo` 四要素切分 | ⚠️ 切分逻辑从官方 JS 抄的，字段顺序未在真实响应上比对 |
| 提交 + 排队 + 出票 | ⚠️ 未端到端实测（需要真票真钱） |

**「uamtk 失败，拿不到登录票据」有三个独立的根因**（2026-12-23 全部定位并修复）：

1. **路径错**。老代码 POST `/passport/web/uamtk`，这个路径在 12306 上不存在，
   服务器 302 到错误页 HTML；`sess.json()` 吞掉 JSON 解析异常返回 `{}`，
   于是 `newapptk` 取不到，只剩一句笼统的报错。正确路径是 `/passport/web/auth/uamtk`。
   现在 `fetch_apptk()` 会自动尝试正确路径、剥 JSONP 包装、并把服务端真实原因
   （`result_code` + `result_message`）带进错误信息。
2. **票据字段可能是对象**。官方 JS 写的是 `tk: typeof apptk == 'object' ? apptk.tk : apptk`，
   说明 `newapptk` 有时是 `{"tk": "..."}` 而不是裸字符串。直接塞 dict 会被 urlencode
   成 `tk=%7B%27tk%27...`，服务端认不出。已由 `_extract_tk()` 处理。
3. **扫码成功后立刻换票会扑空**。服务端把登录态从「passport 已授权」同步到
   「otn 已登录」有几百毫秒到几秒延迟，立刻去换票据偶尔会拿到「用户未登录」。
   已由 `exchange_ticket()` 加了 **6 次重试**（每次间隔 ~1.2s + 随机抖动）处理，
   并且每次失败都把服务端原话打出来，失败时能直接看出断在哪一段。

> 「登录成功」这行日志指的是**二维码状态变成 2**（手机上点确认了），
> 不等于登录态已经建立。真正的登录态以 `login/checkUser` 返回 `flag=true` 为准 ——
> 换票成功之后才会打这行。


**下单链路没有经过真实登录态的端到端验证。** 逻辑是按官方 JS 逐字段还原的，但真实响应可能有出入。建议第一次用 `--dry-run` 跑到「命中车次」那一步确认查询正常，再考虑真下单；下单失败时脚本会把每个端点的 `errMsg` 打出来，按那个错误去调。

## 已知限制

- **二维码只有 20 秒寿命**。服务端作废旧码，官方网页也不自动续码。本项目用滚动续码
  （`QrKeeper`）解决了，但**别把 `QR_TTL` / `QR_ROTATE` 改小**——改小只会让码更早失效。
- **不处理验证码**。官方现在的下单流程里 `randCode` 传空、`isNeedPassCode=="N"` 时不需要打码，这是代码依赖的前提。如果哪天官方对这个账号要求打码，`checkOrderInfo` 会返回失败。
- **一等卧/二等卧（I/J）查不到**。这两个码在 `seatTypeCodeForName` 里有，但 59 字段的 12 个余票列（`da[20..33]`）没有对应项，要另外调 `queryTicketPrice` 才有，脚本不做假映射。
- **不处理候补**。候补是另一套 `houbu` 接口，没做。
- **单账号**。没有多账号轮换、没有代理池。
- **不做滑块/风控绕过**。被风控了就是被风控了，脚本只会打印 429 并退避 10 秒。
- **选座只是透传**。`--choose-seats` 原样塞进 `choose_seats`，官方对 `choose_seats` 有自己的格式（`1A` 这种带车厢的），传错会被忽略，脚本不校验。

## 提醒

- 12306 有频率限制。默认 2 秒轮询已经够快，别调到 0.5 秒以下，`--jitter` 是用来打散请求形态的。
- 抢到了记得 30 分钟内去支付，脚本不会替你付款。
- `cookies.json` 里有完整登录态，等于账号密码，别提交到 git、别发给别人。

## 法律与免责声明

- 本项目仅供**学习、研究与技术交流**使用，使用本工具产生的一切后果由使用者自行承担，作者不承担任何责任。
- 请遵守《铁路旅客运输规程》及 12306 相关规定，**不得**利用本项目进行囤票、倒票、扰乱购票秩序等违规行为；由此造成的账号封禁、法律责任由使用者自负。
- 项目中的接口参数系对照官方前端公开页面逆向分析所得，未包含 12306 官方前端源码；如官方认为有侵权内容，请联系移除。

## 许可证

本项目基于 **GNU General Public License v3.0 (GPL-3.0)** 开源，详见 [LICENSE](LICENSE)。
你可以自由使用、修改与分发，但衍生作品必须同样以 GPL-3.0 开源并保留版权声明。
