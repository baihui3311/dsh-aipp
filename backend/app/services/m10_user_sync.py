"""本地 M10 CLOUD 用户同步服务（034 内置方案）：业务账套库 T_SEC_USER → sys_user 单向 upsert。

红线（沿用 k3_user_sync）：
- 新建用户密码随机生成（bcrypt 哈希入库），明文零落地；admin（id=1）永不改写；
- 单向同步：平台侧用户不回删，本地编辑不被冲掉（已存在仅联动 status）；
- 内置账号 Administrator（厂商内设管理员）跳过。

取数口径：
- 复用平台现有引擎（与 APP_DB 同 SQL Server 实例）跑固定三段名只读 SELECT，
  字段白名单写死在代码里——T_SEC_USER.FPWD 为 DES 可逆密文（密钥公开已知），
  任何路径都不得读取/透出，FAlter（改密痕迹）同理不取；
- 库定位实证（2026-09-19 用户报数据错误复勘）：真实业务用户表在业务账套库
  M10CloudBH.dbo.T_SEC_USER（63 行含中文名实名用户）；管理中心库
  M10ManageCenterLH.dbo.T_SEC_USER 仅 1 行内设 Administrator，非用户主数据；
- 前提：业务账套库与本平台库同实例（本机部署形态），跨库不可达时如实报 502；
- FStatus：1=停用，0/NULL 按启用容错（实证=近期登录用户全为 0、
  Guest/Demo/Web/MES 终端全为 1，Administrator=0）。
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import BizError, BizCode

_M10_DB = "M10CloudBH"
_SELECT_SQL = (
    f"SELECT FUserID, FNumber, FDesc, FStatus, FCreateDate "
    f"FROM {_M10_DB}.dbo.T_SEC_USER"
)
_STATUS_DISABLED = 1

# 测试注入点：替换 M10 业务账套库拉取函数（生产恒 None）
fetch_users_override: Optional[Callable[[Session], List[Dict[str, Any]]]] = None


def fetch_m10_users(db: Session) -> List[Dict[str, Any]]:
    """拉取业务账套库 T_SEC_USER 全量（固定字段白名单；跨库不可达→502）。"""
    try:
        rows = db.execute(text(_SELECT_SQL)).mappings().all()
    except Exception as exc:  # noqa: BLE001
        raise BizError(
            BizCode.DS_UNREACHABLE,
            "本地 M10 CLOUD 业务账套库不可达（须与本平台同 SQL Server 实例）",
            502,
        ) from exc
    return [dict(r) for r in rows]


def normalize_m10_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """T_SEC_USER 行 → 通用同步行（username/name/status/ext_id；FStatus 1=停用）。"""
    out: List[Dict[str, Any]] = []
    for r in rows:
        username = str(r.get("FNumber") or "").strip()
        out.append(
            {
                "username": username,
                "name": str(r.get("FDesc") or "").strip() or username,
                "status": "disabled" if r.get("FStatus") == _STATUS_DISABLED else "active",
                "ext_id": r.get("FUserID"),
            }
        )
    return out
