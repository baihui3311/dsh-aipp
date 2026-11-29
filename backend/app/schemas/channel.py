"""模型通道 schema（迭代 10 / T09，契约 §7.11，R10-23，D10-20）。

红线（共享约定 62/N11 顺延）：
- 请求侧 api_key 只进不出（→ DPAPI 信封落库），响应侧永不含 api_key /
  key_encrypted，仅 has_key 布尔（密钥零回显）；
- base_url 仅允许 http:// / https://（schema 层即拦截，防 file:// 等协议面）；
- code 保存后不可改（契约未开放 code 编辑，PUT 无 code 字段）。
"""
from __future__ import annotations

import re
from typing import Optional

from pydantic import BaseModel, Field, field_validator

# code 规则（与全平台 code 传统一致：小写字母/数字/连字符，2~50 位）
CHANNEL_CODE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,49}$")

# 管理面可设状态（error 为连通测试回写的系统态，不开放直设）
ADMIN_STATUSES = ("active", "disabled")

# R-codex-fix B-2 调优参数钳制：流式空闲超时 1s..600s（ms 计）；同模型重试 0..4
STREAM_IDLE_TIMEOUT_MS_MIN = 1000
STREAM_IDLE_TIMEOUT_MS_MAX = 600000
REQUEST_MAX_RETRIES_MAX = 4


def _validate_base_url(value: str) -> str:
    if not (value.startswith("http://") or value.startswith("https://")):
        raise ValueError("base_url 必须以 http:// 或 https:// 开头")
    return value


class ChannelCreateIn(BaseModel):
    """新建模型通道请求（POST /model-channels）。api_key 必填 → DPAPI 信封落库。

    调优参数（B-2）可缺省：缺省/null=平台口径（NULL，网关/回退链走默认）。
    """

    code: str = Field(min_length=2, max_length=50)
    name: str = Field(min_length=1, max_length=100)
    provider: str = Field(min_length=1, max_length=50)
    base_url: str = Field(min_length=1, max_length=300)
    model_name: str = Field(min_length=1, max_length=100)
    api_key: str = Field(min_length=1, max_length=512)
    stream_idle_timeout_ms: Optional[int] = Field(default=None, ge=STREAM_IDLE_TIMEOUT_MS_MIN,
                                                  le=STREAM_IDLE_TIMEOUT_MS_MAX)
    request_max_retries: Optional[int] = Field(default=None, ge=0, le=REQUEST_MAX_RETRIES_MAX)

    @field_validator("code")
    @classmethod
    def _code_format(cls, value: str) -> str:
        if not CHANNEL_CODE_PATTERN.match(value):
            raise ValueError("code 仅允许小写字母/数字/连字符，且以字母或数字开头")
        return value

    _base_url_check = field_validator("base_url")(_validate_base_url)


class ChannelUpdateIn(BaseModel):
    """编辑模型通道请求（PUT /model-channels/{id}；code 不可改）。

    api_key 缺省或显式 null/空串=保持不变（key_encrypted 列 NOT NULL，不支持
    清除密钥——只能重置）；status 仅开放 active/disabled（error 为系统回写态）；
    调优参数（B-2）缺省=保持，显式 null=重置回平台口径（NULL），数值=设定。
    """

    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    base_url: Optional[str] = Field(default=None, min_length=1, max_length=300)
    model_name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    api_key: Optional[str] = Field(default=None, max_length=512)
    status: Optional[str] = Field(default=None)
    stream_idle_timeout_ms: Optional[int] = Field(default=None, ge=STREAM_IDLE_TIMEOUT_MS_MIN,
                                                  le=STREAM_IDLE_TIMEOUT_MS_MAX)
    request_max_retries: Optional[int] = Field(default=None, ge=0, le=REQUEST_MAX_RETRIES_MAX)

    _base_url_check = field_validator("base_url")(_validate_base_url)

    @field_validator("status")
    @classmethod
    def _status_domain(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and value not in ADMIN_STATUSES:
            raise ValueError(f"status 必须为 {'/'.join(ADMIN_STATUSES)} 之一")
        return value
