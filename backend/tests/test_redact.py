"""redact_secrets 四正则单测（codex 对照 B-1）：命中脱敏 + 误报防线 + 挂点行为。"""
from app.services.redact import redact_secrets


class TestRedactSecrets:
    def test_empty_untouched(self):
        assert redact_secrets("") == ""

    def test_bearer_header(self):
        text = "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig"
        out = redact_secrets(text)
        assert "eyJ" not in out
        assert "Bearer ***" in out

    def test_bearer_keeps_case(self):
        out = redact_secrets("bearer abc123def456ghi789")
        assert out.startswith("bearer ***")

    def test_sk_key_long_matched(self):
        out = redact_secrets("key=sk-abcdefghijklmnopqrstuvwxyz123456")
        assert out == "key=sk-***"

    def test_sk_short_word_not_matched(self):
        # 不足 16 位的 sk- 前缀（如普通标识符 task-sk-3）不误报
        assert redact_secrets("task-sk-3 与 risk-sk-9 均为普通编号") == (
            "task-sk-3 与 risk-sk-9 均为普通编号"
        )

    def test_akia_access_key(self):
        out = redact_secrets("aws=AKIAIOSFODNN7EXAMPLE")
        assert out == "aws=AKIA***"

    def test_akia_wrong_length_not_matched(self):
        assert "AKIA123" in redact_secrets("id AKIA123KEEP")

    def test_keyval_eq(self):
        out = redact_secrets("api_key=wJalrXUtnFEMI")
        assert out == "api_key=***"

    def test_keyval_colon_and_variant(self):
        assert redact_secrets("secretKey: p@ssw0rd-value") == "secretKey=***"
        assert redact_secrets("ACCESS-TOKEN=abcdef123456") == "ACCESS-TOKEN=***"

    def test_keyval_short_value_not_matched(self):
        # 值段 <4 位不命中（防吞正常短赋值）
        assert redact_secrets("api_key=ab") == "api_key=ab"

    def test_normal_text_untouched(self):
        text = "查询视图 v_po_list 返回 33 行，供应商为金蝶美华"
        assert redact_secrets(text) == text

    def test_combined_payload(self):
        text = (
            '{"error":"上游 401","hint":"使用 Bearer sk-abcdefghijklmnopqrstuvwxyz09 '
            '或 api_key=AKIAIOSFODNN7EXAMPLE 重试"}'
        )
        out = redact_secrets(text)
        assert "sk-abcdefghijklmnopqrstuvwxyz09" not in out
        assert "AKIAIOSFODNN7EXAMPLE" not in out
        assert "Bearer ***" in out
        assert "api_key=***" in out
