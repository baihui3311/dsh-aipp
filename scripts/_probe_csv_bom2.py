"""B-1 核验：live 审计 CSV 导出首 3 字节精确核验，结果写入 logs/_probe_bom_result.txt。"""
import redis
import httpx

out = []
r = redis.Redis.from_url("redis://localhost:6379/0", decode_responses=True, socket_timeout=3)
for pattern in ("rl:login:*", "rl:api:*"):
    for key in r.scan_iter(pattern):
        r.delete(key)

c = httpx.Client(base_url="http://localhost:8100", timeout=10.0)
tok = c.post("/api/v1/auth/login", json={"username": "admin", "password": "Admin@123"}).json()["data"]["access_token"]
for qs in ("action=tool.invoke", ""):
    resp = c.get(f"/api/v1/audit/logs/export?{qs}", headers={"Authorization": f"Bearer {tok}"})
    first3 = resp.content[:3]
    out.append(
        f"qs={qs or '(none)'} status={resp.status_code} "
        f"ct={resp.headers.get('content-type')} "
        f"first3={first3.hex(' ')} has_bom={first3 == b'\\xef\\xbb\\xbf'} len={len(resp.content)}"
    )

with open("logs/_probe_bom_result.txt", "w", encoding="utf-8") as fh:
    fh.write("\n".join(out) + "\n")
