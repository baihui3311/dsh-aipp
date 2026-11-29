"""一次性探针：live 审计 CSV 导出首字节核验（B-1 复现/验证用，验证后可删）。"""
import sys

import httpx
import redis

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

# 清登录限流，避免 429 干扰
r = redis.Redis.from_url("redis://localhost:6379/0", decode_responses=True, socket_timeout=3)
for pattern in ("rl:login:*", "rl:api:*"):
    for key in r.scan_iter(pattern):
        r.delete(key)

c = httpx.Client(base_url="http://localhost:8100", timeout=10.0)
resp = c.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@123"})
print("login:", resp.status_code)
tok = resp.json()["data"]["access_token"]
resp = c.get("/api/v1/audit/logs/export?action=tool.invoke",
             headers={"Authorization": f"Bearer {tok}"})
print("export status:", resp.status_code)
print("content-type:", resp.headers.get("content-type"))
print("content-disposition:", resp.headers.get("content-disposition"))
print("first 8 bytes:", resp.content[:8].hex(" "))
print("has BOM:", resp.content[:3] == b"\xef\xbb\xbf")
print("len:", len(resp.content))
with open("logs/_probe_audit_export.csv", "wb") as fh:
    fh.write(resp.content)
print("saved logs/_probe_audit_export.csv")
