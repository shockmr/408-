"""端到端联调：真实 HTTP 打通同步与附件接口。

不依赖 curl —— Windows 下 shell 的代理变量与通配符展开会把请求搅乱。
直接用 urllib 并在 opener 里显式清掉 proxy handler。
"""

import json
import urllib.request
import urllib.error
import uuid

BASE = "http://127.0.0.1:8001/api/v1"

# 关键：默认 opener 会读 HTTP_PROXY 环境变量，本机请求也会被送到代理
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(path, method="GET", body=None, raw=None, headers=None):
    url = BASE + path
    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    elif raw is not None:
        data = raw
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with opener.open(req) as resp:
            payload = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            return resp.status, payload, ctype, dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type", ""), dict(e.headers)


def show(label, status, payload, ctype=""):
    text = payload.decode("utf-8", "replace")
    print(f"[{label}] HTTP {status} {ctype}")
    print("   ", text[:600].replace("\n", " "))


print("=" * 70)
print("同步接口")
print("=" * 70)

s, p, c, _ = call("/sync")
show("1 首次拉取", s, p, c)
doc = json.loads(p)

s, p, c, _ = call(
    "/sync",
    "PUT",
    {"base_version": 0, "payload": {"dailyLogs": {"2026-10-01": {"reflection": "设备A"}}}, "device": "dev-A"},
)
show("2 推送 v0→v1", s, p, c)

s, p, c, _ = call(
    "/sync",
    "PUT",
    {"base_version": 0, "payload": {"x": 1}, "device": "dev-B"},
)
show("3 过期版本（期望 409）", s, p, c)
conflict = json.loads(p)
d = conflict.get("error", {}).get("details", {})
print("   details.server_version =", d.get("server_version"))
print("   details.updated_by     =", d.get("updated_by"))
print("   服务器保留了 A 的数据  =", d.get("server_payload"))

s, p, c, _ = call(
    "/sync",
    "PUT",
    {"base_version": 0, "payload": {"dailyLogs": {"2026-10-02": {"reflection": "设备B覆盖"}}}, "device": "dev-B", "force": True},
)
show("4 force 覆盖", s, p, c)

s, p, c, _ = call("/sync/version")
show("5 版本号", s, p, c)

print()
print("=" * 70)
print("附件接口")
print("=" * 70)

# 造一个小 PDF（内容够了，只为验 MIME 与 Range）
pdf_bytes = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"

boundary = "----kaoyan" + uuid.uuid4().hex
filename = "错题截图.pdf"
body = (
    f"--{boundary}\r\n"
    f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
    f"Content-Type: application/pdf\r\n\r\n"
).encode() + pdf_bytes + f"\r\n--{boundary}--\r\n".encode()

s, p, c, _ = call(
    "/files",
    "POST",
    raw=body,
    headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
)
show("6 上传 PDF", s, p, c)
up = json.loads(p)
key = up["storage_key"]
print("   storage_key =", key[:16] + "...")
print("   ext         =", up["ext"], " size =", up["size_bytes"])

s, p, c, h = call(f"/files/{key}")
print(f"[7 下载] HTTP {s} {c}")
print("   Content-Disposition =", h.get("Content-Disposition"))
print("   Cache-Control       =", h.get("Cache-Control"))
print("   字节数              =", len(p), " 原文件 =", len(pdf_bytes))

# 同内容再传一次，验证去重
s, p, c, _ = call(
    "/files",
    "POST",
    raw=body,
    headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
)
up2 = json.loads(p)
print(f"[8 去重] HTTP {s}  同一个 key = {up2['storage_key'] == key}")

s, p, c, _ = call("/files/-/stats")
show("9 存储占用", s, p, c)

s, p, c, _ = call("/files/" + "z" * 64)
show("10 非法 key（期望 400/404）", s, p, c)

s, p, c, _ = call(f"/files/{key}", "DELETE")
print(f"[11 删除] HTTP {s}")

s, p, c, _ = call(f"/files/{key}")
show("12 删除后再取（期望 404）", s, p, c)