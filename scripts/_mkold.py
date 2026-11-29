# -*- coding: utf-8 -*-
"""构建合成旧库（migrate_v2 端到端验证用）。"""
import sqlite3
import os

for f in ("data/_synthetic_old.db", "data/_synthetic_old.db-wal", "data/_synthetic_old.db-shm"):
    if os.path.exists(f):
        os.remove(f)

old = sqlite3.connect("data/_synthetic_old.db")
c = old.cursor()
c.executescript("""
CREATE TABLE datasource(id INTEGER PRIMARY KEY, tenant_id INT, name TEXT, code TEXT, type TEXT, host TEXT, port INT DEFAULT 1433, database_name TEXT, auth_type TEXT DEFAULT 'sql', username TEXT, conn_json_encrypted TEXT, readonly INT DEFAULT 1, status TEXT DEFAULT 'untested');
CREATE TABLE kb_base(id INTEGER PRIMARY KEY, tenant_id INT, name TEXT, status TEXT DEFAULT 'active');
CREATE TABLE kb_doc(id INTEGER PRIMARY KEY, tenant_id INT, base_id INT, file_name TEXT, file_ext TEXT DEFAULT 'md', storage_path TEXT, file_size_bytes INT DEFAULT 0, parse_status TEXT DEFAULT 'done');
CREATE TABLE kb_chunk(id INTEGER PRIMARY KEY, tenant_id INT, doc_id INT, content TEXT);
CREATE TABLE webapp(id INTEGER PRIMARY KEY, tenant_id INT, title TEXT, description TEXT, html TEXT);
CREATE TABLE agent(id INTEGER PRIMARY KEY, tenant_id INT, code TEXT, name TEXT, status TEXT DEFAULT 'published');
CREATE TABLE agent_version(id INTEGER PRIMARY KEY, tenant_id INT, agent_id INT, definition_json TEXT);
CREATE TABLE app_category(id INTEGER PRIMARY KEY, tenant_id INT, code TEXT, name TEXT);
CREATE TABLE app_entry(id INTEGER PRIMARY KEY, tenant_id INT, category_id INT, agent_code TEXT, publish_status TEXT, visibility_json TEXT DEFAULT '{"mode":"all"}', display_name TEXT, icon_svg TEXT, welcome_prompt TEXT, preset_prompts_json TEXT);
""")
c.execute("INSERT INTO datasource(id,tenant_id,name,code,type,host,port,database_name,auth_type,username,conn_json_encrypted,readonly,status) VALUES(1,1,'ERP','erp','mssql','127.0.0.1',1433,'OldERP','sql','ro','DPAPI-CIPHER',1,'untested')")
c.execute("INSERT INTO datasource(id,tenant_id,name,code,type,host,port,database_name,auth_type,username,conn_json_encrypted,readonly,status) VALUES(2,1,'MES','mes','mysql','127.0.0.1',3306,'OldMES','sql','ro','DPAPI-CIPHER2',1,'untested')")
c.execute("INSERT INTO kb_base(id,tenant_id,name) VALUES(1,1,'ERP Handbook')")
c.execute("INSERT INTO kb_doc(id,tenant_id,base_id,file_name,file_ext,storage_path,file_size_bytes) VALUES(1,1,1,'a.pdf','pdf','kb_files/1/a.pdf',10)")
c.execute("INSERT INTO kb_doc(id,tenant_id,base_id,file_name,file_ext,storage_path,file_size_bytes) VALUES(2,1,1,'b.docx','docx','kb_files/1/b.docx',10)")
c.execute("INSERT INTO kb_chunk(id,tenant_id,doc_id,content) VALUES(1,1,1,'chunk-a')")
c.execute("INSERT INTO kb_chunk(id,tenant_id,doc_id,content) VALUES(2,1,1,'chunk-b')")
c.execute("INSERT INTO webapp(id,tenant_id,title,description,html) VALUES(1,1,'old-weekly','old','<h1>old</h1>')")
c.execute("INSERT INTO agent(id,tenant_id,code,name,status) VALUES(1,1,'poc','old-agent','published')")
c.execute("INSERT INTO agent_version(id,tenant_id,agent_id,definition_json) VALUES(1,1,1,'{}')")
c.execute("INSERT INTO app_category(id,tenant_id,code,name) VALUES(1,1,'buy','Procurement')")
c.execute("INSERT INTO app_category(id,tenant_id,code,name) VALUES(2,1,'plan','Planning')")
c.execute("INSERT INTO app_entry(id,tenant_id,category_id,agent_code,publish_status,visibility_json,display_name) VALUES(1,1,1,'poc','published','{\"mode\":\"all\"}','old-entry')")
c.execute("INSERT INTO app_entry(id,tenant_id,category_id,agent_code,publish_status,visibility_json,display_name) VALUES(2,1,2,'poc','published','{\"mode\":\"roles\",\"role_codes\":[\"r_user\"]}','hidden-entry')")
old.commit()
print("counts:", {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("datasource", "kb_base", "kb_doc", "kb_chunk", "webapp", "agent", "app_category", "app_entry")})
old.close()
