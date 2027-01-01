"""SQL translation for the Oracle backend. Pure string tests: no database needed."""
import ctr_oracle as o


def _t(sql, schema="public"):
    return " ".join(o.translate_dml(sql, schema).split())


def test_placeholders_become_numbered_binds():
    assert _t("SELECT * FROM ctr_alert WHERE batch_id=? AND status=?") == "SELECT * FROM ctr_alert WHERE batch_id=:1 AND status=:2"
    assert ":1" in _t("SELECT '?' , x FROM ctr_alert WHERE a=?") and _t("SELECT '?' FROM ctr_alert WHERE a=?").count(":") == 1


def test_limit_becomes_fetch_first():
    assert _t("SELECT * FROM audit_event ORDER BY event_id DESC LIMIT 200").endswith("FETCH FIRST 200 ROWS ONLY")


def test_upsert_becomes_merge_without_updating_key_columns():
    sql = _t("INSERT INTO agent_health(agent_name,status) VALUES(?,?) ON CONFLICT(agent_name) DO UPDATE SET status=excluded.status, agent_name=excluded.agent_name")
    assert sql.startswith("MERGE INTO agent_health t USING (SELECT :1 AS s_agent_name, :2 AS s_status FROM dual) s ON (t.agent_name = s.s_agent_name)")
    assert "UPDATE SET t.status = s.s_status" in sql and "t.agent_name = s.s_agent_name," not in sql
    assert "WHEN NOT MATCHED THEN INSERT (agent_name, status) VALUES (s.s_agent_name, s.s_status)" in sql


def test_do_nothing_uses_the_tables_primary_key_and_table_references_become_the_alias():
    sql = _t("INSERT INTO filing_activity_role(alert_id, activity_id, customer_id, involvement_role) VALUES(?,?,?,?) ON CONFLICT DO NOTHING")
    assert "WHEN MATCHED" not in sql and "t.alert_id = s.s_alert_id" in sql
    upd = _t("INSERT INTO doep_filing(doep_id,filing_status) VALUES(?,?) ON CONFLICT(doep_id) DO UPDATE SET filing_status=CASE WHEN doep_filing.filing_status='Filed' THEN doep_filing.filing_status ELSE excluded.filing_status END")
    assert "doep_filing.filing_status" not in upd and "t.filing_status" in upd


def test_ledgers_are_separated_by_table_prefix():
    assert "t_abc__ctr_alert" in _t("SELECT * FROM ctr_alert a JOIN ctr_candidate c ON c.candidate_id=a.candidate_id", "t_abc")
    assert "t_abc__ctr_candidate c" in _t("SELECT * FROM ctr_alert a JOIN ctr_candidate c ON 1=1", "t_abc")


def test_ddl_types_defaults_and_keys():
    ddl = o.translate_ddl("CREATE TABLE IF NOT EXISTS agent_health (agent_name TEXT PRIMARY KEY, status TEXT NOT NULL, details_json TEXT NOT NULL DEFAULT '{}', n INTEGER NOT NULL DEFAULT 0)", "public")
    flat = " ".join(ddl.split())
    assert "agent_name VARCHAR2(400) PRIMARY KEY" in flat and "status VARCHAR2(4000)," in flat
    assert "details_json CLOB DEFAULT '{}'" in flat and "NOT NULL" not in flat.split("details_json")[1].split(",")[0]
    assert "n NUMBER(19) DEFAULT 0 NOT NULL" in flat


def test_add_column_keeps_long_workpaper_text_as_clob():
    assert _t("ALTER TABLE alert_rfi_message ADD COLUMN send_status TEXT") == "ALTER TABLE alert_rfi_message ADD (send_status VARCHAR2(4000))"
    assert _t("ALTER TABLE alert_rfi_message ADD COLUMN send_error TEXT") == "ALTER TABLE alert_rfi_message ADD (send_error CLOB)"
    assert _t("ALTER TABLE alert_note ADD COLUMN note_text TEXT") == "ALTER TABLE alert_note ADD (note_text CLOB)"
