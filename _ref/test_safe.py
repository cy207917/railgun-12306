# -*- coding: utf-8 -*-
"""单元测试：_safe() 在 GBK 流下必须降级而不抛异常。"""
import importlib.util

spec = importlib.util.spec_from_file_location("g", "grab.py")
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


class FakeGBK:
    encoding = "gbk"

    def write(self, s):
        pass

    def flush(self):
        pass


orig = g.sys.stdout
g.sys.stdout = FakeGBK()
results = []
try:
    for c in [
        "\u2713 上海\u2192北京 \u00b7 完成",
        "\u2717 失败 \u2026 重试",
        "纯中文没有问题",
    ]:
        results.append(g._safe(c))
finally:
    g.sys.stdout = orig

for r in results:
    print(repr(r))
    r.encode("gbk")   # 必须在 GBK 下可编码，否则控制台会崩
print("all gbk-encodable: OK")
