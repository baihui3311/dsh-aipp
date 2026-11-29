-- 075 发布台（DSH 伴侣版）DDL：统一发布条目扩列 + 发布日志 + 工具调用计量
-- 功能设计报告（最终版）§六：app_entry 扩 4 列（kind/webapp_id/source/description）；
-- 新表 publish_log（发布审计一条一行）/ tool_call_log（MCP·HTTP 工具轻量计量）。
-- 幂等性：ALTER ADD 由桥接层容错重跑（列已存在则跳过）；CREATE TABLE 前置守卫。

ALTER TABLE app_entry ADD kind NVARCHAR(20) NOT NULL DEFAULT 'agent';
ALTER TABLE app_entry ADD webapp_id BIGINT NULL;
ALTER TABLE app_entry ADD source NVARCHAR(20) NULL;
ALTER TABLE app_entry ADD description NVARCHAR(500) NULL;
GO

IF NOT EXISTS (SELECT 1 FROM sysobjects WHERE name = 'publish_log' AND xtype = 'U')
BEGIN
    CREATE TABLE publish_log (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        entry_id BIGINT NULL,
        action NVARCHAR(20) NOT NULL,
        actor NVARCHAR(20) NOT NULL,
        detail_json NVARCHAR(MAX) NULL,
        created_at DATETIME2(3) NOT NULL CONSTRAINT DF_publish_log_created DEFAULT (GETDATE())
    );
END
GO

IF NOT EXISTS (SELECT 1 FROM sysobjects WHERE name = 'tool_call_log' AND xtype = 'U')
BEGIN
    CREATE TABLE tool_call_log (
        id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        tool NVARCHAR(64) NOT NULL,
        ok BIT NOT NULL CONSTRAINT DF_tool_call_log_ok DEFAULT (1),
        ms INT NULL,
        source NVARCHAR(10) NOT NULL CONSTRAINT DF_tool_call_log_src DEFAULT ('mcp'),
        created_at DATETIME2(3) NOT NULL CONSTRAINT DF_tool_call_log_created DEFAULT (GETDATE())
    );
END
GO
