# 行值投影归一化回归（bridge _flatten_insert_select_rowvalue，zhang 机器现场补丁上游化）。
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.core.db_bridge2 import translate_sql, _has_top_level_comma


def test_rowvalue_projection_flattened():
    s = translate_sql("INSERT INTO datasource_view (datasource_id, view_name) "
                      "SELECT (@ds_k3_id, N'dbo.v_x', N'名') "
                      "WHERE @ds_k3_id IS NOT NULL AND NOT EXISTS (SELECT 1)")
    assert "SELECT @ds_k3_id, 'dbo.v_x', '名' WHERE" in s
    assert "(" not in s.split("SELECT ")[1].split(" WHERE")[0]


def test_subquery_paren_untouched():
    s = translate_sql("INSERT INTO t (a) SELECT (SELECT COUNT(*) FROM x) WHERE 1")
    assert "(SELECT COUNT(*) FROM x)" in s


def test_scalar_paren_untouched():
    s = translate_sql("INSERT INTO t (a) SELECT (1 + 2) WHERE 1")
    assert "(1 + 2)" in s


def test_non_where_suffix_untouched():
    s = translate_sql("INSERT INTO t (a) SELECT (@a) FROM x")
    assert "SELECT (@a)" in s


def test_idempotent():
    once = translate_sql("INSERT INTO t (a, b) SELECT (@a, 'x') WHERE @a IS NOT NULL")
    twice = translate_sql(once)
    assert once == twice
