# -*- coding: utf-8 -*-
"""遗留收口：注册 v_agent_receive_tracking 视图到 erp-main 数据源并预览验证（一次性脚本）。"""
import sys

import httpx

BASE = "http://localhost:8100"

login = httpx.post(
    f"{BASE}/api/v1/auth/login", json={"username": "admin", "password": "Admin@123"}, timeout=15
)
login.raise_for_status()
token = login.json()["data"]["access_token"]
headers = {"Authorization": f"Bearer {token}"}

resp = httpx.post(
    f"{BASE}/api/v1/datasources/1/views",
    json={
        "view_name": "v_agent_receive_tracking",
        "display_name": "收料跟踪",
        "description": "收料单跟踪（收料单号/供应商/物料/仓库/收货与创建日期），适合最近收料情况类问题",
    },
    headers=headers,
    timeout=30,
)
print("register:", resp.status_code, resp.text[:500])
if resp.status_code != 200:
    sys.exit(1)
view_id = resp.json()["data"]["id"]

preview = httpx.get(
    f"{BASE}/api/v1/datasources/1/views/{view_id}/preview",
    headers=headers,
    params={"limit": 5},
    timeout=30,
)
print("preview:", preview.status_code, preview.text[:800])
