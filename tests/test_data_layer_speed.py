from ctr_a2a.state_store import StateStore
from ctr_ui import alert_workflow, data_access


def test_state_store_initialises_once_per_process_and_database(tmp_path, monkeypatch):
    calls = []
    original = StateStore.initialize
    monkeypatch.setattr(StateStore, "initialize", lambda self: (calls.append(self.schema), original(self))[1])
    path = tmp_path / "speed.sqlite"
    for _ in range(5):
        StateStore(path)
    assert len(calls) == 1
    StateStore(tmp_path / "other.sqlite")
    assert len(calls) == 2


def test_queue_view_can_skip_the_per_alert_hold_refresh(monkeypatch):
    ledger = data_access.find_ledger()
    if ledger is None:
        return
    seen = []
    monkeypatch.setattr(alert_workflow, "refresh_alert_holds", lambda *a, **k: seen.append(1))
    data_access.load_operations_view(ledger, refresh_holds=False)
    assert seen == []
    data_access.load_operations_view(ledger)
    assert seen == [1]


def test_queue_view_can_skip_typed_alert_sync(monkeypatch):
    ledger = data_access.find_ledger()
    if ledger is None:
        return
    seen = []
    monkeypatch.setattr("ctr_mvp.guide_ops.sync_typed_alerts", lambda *a, **k: seen.append(1) or {})
    data_access.load_operations_view(ledger, refresh_holds=False, sync_typed=False)
    assert seen == []
