ALTER TABLE chat_message ADD meta_json TEXT NULL;
CREATE TABLE IF NOT EXISTS kb_base (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id        INT NOT NULL CONSTRAINT DF_kb_base_tenant DEFAULT (1),
  name             NVARCHAR(100) NOT NULL,
  description      NVARCHAR(500) NULL,
  embedding_model  NVARCHAR(100) NOT NULL CONSTRAINT DF_kb_base_em DEFAULT ('bge-m3'), 
  status           NVARCHAR(20)  NOT NULL CONSTRAINT DF_kb_base_status DEFAULT ('active'),
  created_by       INT NULL,
  created_at       DATETIME2(3) NOT NULL CONSTRAINT DF_kb_base_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at       DATETIME2(3) NOT NULL CONSTRAINT DF_kb_base_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_kb_base_tenant_name UNIQUE (tenant_id, name),
  CONSTRAINT CK_kb_base_status CHECK (status IN ('active', 'disabled'))
);
CREATE TABLE IF NOT EXISTS kb_doc (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id        INT NOT NULL CONSTRAINT DF_kb_doc_tenant DEFAULT (1),
  base_id          INT NOT NULL CONSTRAINT FK_kb_doc_base REFERENCES kb_base(id),
  file_name        NVARCHAR(260) NOT NULL,
  file_ext         NVARCHAR(10)  NOT NULL,
  file_size_bytes  BIGINT NOT NULL,
  storage_path     NVARCHAR(500) NOT NULL,               
  sha256           NVARCHAR(64)  NULL,                   
  parse_status     NVARCHAR(20)  NOT NULL CONSTRAINT DF_kb_doc_ps DEFAULT ('pending'),
  error_summary    NVARCHAR(500) NULL,
  chunk_count      INT NOT NULL CONSTRAINT DF_kb_doc_cc DEFAULT (0),
  uploaded_by      INT NULL,
  created_at       DATETIME2(3) NOT NULL CONSTRAINT DF_kb_doc_ca DEFAULT (CURRENT_TIMESTAMP),
  updated_at       DATETIME2(3) NOT NULL CONSTRAINT DF_kb_doc_ua DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT CK_kb_doc_ext CHECK (file_ext IN ('pdf', 'docx', 'xlsx')),
  CONSTRAINT CK_kb_doc_ps CHECK (parse_status IN ('pending', 'parsing', 'done', 'failed', 'blocked_model'))
);
CREATE INDEX IF NOT EXISTS IX_kb_doc_base_status ON kb_doc (base_id, parse_status);
CREATE TABLE IF NOT EXISTS kb_chunk (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id        INT NOT NULL CONSTRAINT DF_kb_chunk_tenant DEFAULT (1),
  base_id          INT NOT NULL,                          
  doc_id           INT NOT NULL CONSTRAINT FK_kb_chunk_doc REFERENCES kb_doc(id),
  seq              INT NOT NULL,                          
  content          TEXT NOT NULL,
  token_count      INT NOT NULL,                          
  embedding        BLOB NULL,                   
  meta_json        TEXT NULL,                    
  created_at       DATETIME2(3) NOT NULL CONSTRAINT DF_kb_chunk_ca DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_kb_chunk_doc_seq UNIQUE (doc_id, seq),
  CONSTRAINT CK_kb_chunk_meta CHECK (meta_json IS NULL OR json_valid(meta_json) = 1)
);
CREATE INDEX IF NOT EXISTS IX_kb_chunk_prefilter ON kb_chunk (base_id, doc_id);
CREATE TABLE IF NOT EXISTS agent_kb_binding (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  tenant_id        INT NOT NULL CONSTRAINT DF_akb_tenant DEFAULT (1),
  agent_id         INT NOT NULL CONSTRAINT FK_akb_agent REFERENCES agent(id),
  base_id          INT NOT NULL CONSTRAINT FK_akb_base REFERENCES kb_base(id),
  created_by       INT NULL,
  created_at       DATETIME2(3) NOT NULL CONSTRAINT DF_akb_ca DEFAULT (CURRENT_TIMESTAMP),
  CONSTRAINT UQ_akb_agent_base UNIQUE (agent_id, base_id)
);
CREATE INDEX IF NOT EXISTS IX_akb_base ON agent_kb_binding (base_id);
CREATE INDEX IF NOT EXISTS IX_akb_agent ON agent_kb_binding (agent_id);
