from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.infrastructure.shared_state import MemoryStateBackend
from core.realtime.self_watch import SelfWatchRuntime, SelfWatchStore, assess_watch
from core.realtime.trading_session import shanghai_now
from web.self_watch_router import self_watch_router


NOW = shanghai_now(datetime(2026, 12, 1, 10, 0))


def evidence():
    watch = dict(code="600000", name="test", enabled=True, notify=True,
                 added_at=(NOW-timedelta(minutes=2)).isoformat())
    ticks = []
    for i, price in enumerate([10, 10, 10.01, 10.02, 10.03, 10.04, 10.05]):
        at = NOW-timedelta(seconds=36-i*6)
        ticks.append(dict(code=watch["code"], date="20261201", time=at.strftime("%H:%M:%S"),
            received_at=at.isoformat(), last_price=price, pre_close=9.9,
            vol_hand=1000+i*10, amount_yuan=(1000+i*10)*100*9.99, quality_ok=True))
    return watch, deepcopy(ticks[-1]), ticks


def test_strong_is_warning_only():
    watch, quote, ticks = evidence()
    result = assess_watch(watch, quote, ticks, NOW)
    assert result["status"] == "strong"
    assert result["execution_allowed"] is False and result["source"] == "self_watch"
    assert "confirm_status" not in result and "order" not in result
    assert result["vwap"] == pytest.approx(9.99)


@pytest.mark.parametrize("case", ["stale", "duplicate_source", "gap", "future", "quality", "volume", "new", "vwap", "paused", "old_day"])
def test_incomplete_evidence_cannot_warn(case):
    watch, quote, ticks = evidence()
    if case == "stale":
        quote["received_at"] = (NOW-timedelta(seconds=30)).isoformat()
    elif case == "duplicate_source":
        for t in ticks:
            t["time"] = quote["time"]
    elif case == "gap":
        ticks = ticks[:2]+ticks[5:]
    elif case == "future":
        quote["time"] = "10:01:00"
    elif case == "quality":
        for t in ticks:
            t["quality_ok"] = False
    elif case == "volume":
        ticks[-1]["vol_hand"] = 1
    elif case == "new":
        watch["added_at"] = NOW.isoformat()
    elif case == "vwap":
        for t in ticks:
            t["amount_yuan"] *= 100
    elif case == "paused":
        watch["enabled"] = False
    else:
        quote["date"] = "20261130"
    assert assess_watch(watch, quote, ticks, NOW)["status"] != "strong"


def test_store_limits_and_reactivation(tmp_path):
    store = SelfWatchStore(tmp_path/"watch.sqlite")
    assert store.rows() == [] and store.alerts() == []
    for i in range(20):
        store.put(f"600{i:03}")
    with pytest.raises(ValueError, match="20"):
        store.put("600999")
    with pytest.raises(ValueError):
        store.put("bad")
    store.put("600000", "updated", enabled=False)
    assert store.rows()[0]["code"] != "bad"
    store.remove("600000")
    store.put("600999")
    assert len(store.rows()) == 20


def runtime(tmp_path, monkeypatch, *, notifications=True):
    watch, quote, ticks = evidence()
    store = SelfWatchStore(tmp_path/"watch.sqlite")
    store.put(watch["code"], watch["name"])
    with closing(store.connect()) as c, c:
        c.execute("UPDATE watches SET added_at=?", (watch["added_at"],))
    backend = MemoryStateBackend()
    worker = SelfWatchRuntime(backend=backend, store=store, clock=lambda: NOW, notifications=notifications)
    worker.quotes = SimpleNamespace(backend=backend, read_batch=lambda _: {quote["code"]: quote}, read_ticks=lambda *_: ticks)
    calls = []
    worker.notifier = SimpleNamespace(send=lambda *a, **kw: calls.append((a, kw)) or {"all_delivered": True})
    monkeypatch.setattr("core.realtime.self_watch.realtime_session_status", lambda _: {"is_open": True})
    return worker, store, calls, quote


def test_runtime_deduplicates_and_never_uses_formal_execution(tmp_path, monkeypatch):
    worker, store, calls, quote = runtime(tmp_path, monkeypatch)
    worker.run_once()
    worker.run_once()
    assert len(calls) == 1
    assert calls[0][1]["event_key"] == "self-watch:20261201:600000"
    assert "非正式买点" in calls[0][0][0]
    assert store.alerts()[0]["state"] == "sent"
    with closing(store.connect()) as c:
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {"watches", "watch_state", "watch_alerts"}
    quote["received_at"] = (NOW-timedelta(seconds=60)).isoformat()
    worker.run_once()
    assert store.state("600000")["status"] == "stale"


def test_disabled_notifications_and_expired_queue(tmp_path, monkeypatch):
    worker, store, calls, quote = runtime(tmp_path, monkeypatch, notifications=False)
    worker.run_once()
    assert calls == [] and store.alerts()[0]["state"] == "pending"
    store.put("600000", enabled=False)
    worker.notifications = True
    worker.run_once()
    assert calls == [] and store.alerts()[0]["state"] == "expired"


def test_owner_loss_and_closed_session_never_send(tmp_path, monkeypatch):
    worker, store, calls, _ = runtime(tmp_path, monkeypatch)
    worker.owner = lambda: False
    worker.run_once()
    assert store.alerts() == []
    worker.owner = lambda: True
    monkeypatch.setattr("core.realtime.self_watch.realtime_session_status", lambda _: {"is_open": False})
    worker.run_once()
    assert calls == [] and store.alerts() == []


def test_unsent_warning_expires_even_outside_session(tmp_path, monkeypatch):
    worker, store, calls, _ = runtime(tmp_path, monkeypatch, notifications=False)
    worker.run_once()
    worker.clock = lambda: NOW+timedelta(minutes=2)
    monkeypatch.setattr("core.realtime.self_watch.realtime_session_status", lambda _: {"is_open": False})
    worker.run_once()
    assert store.alerts()[0]["state"] == "expired" and not calls


def test_retries_and_restart_share_daily_dedup(tmp_path, monkeypatch):
    worker, store, calls, _ = runtime(tmp_path, monkeypatch)
    worker.notifier = SimpleNamespace(send=lambda *a, **kw: calls.append(kw["event_key"]) or {"all_delivered": False})
    worker.run_once()
    assert store.alerts()[0]["state"] == "pending"
    worker.notifier = SimpleNamespace(send=lambda *a, **kw: calls.append(kw["event_key"]) or {"all_delivered": True})
    worker.run_once()
    store.save("600000", {})
    worker.run_once()
    assert calls == ["self-watch:20261201:600000"]*2
    assert len(store.alerts()) == 1 and store.alerts()[0]["state"] == "sent"


def test_dynamic_subscription_dedup_and_frozen_plan_unchanged(tmp_path):
    from core.realtime.eltdx_collector import EltdxQuoteCollector
    collector = EltdxQuoteCollector.__new__(EltdxQuoteCollector)
    collector.clock = lambda: NOW
    collector.fixed_codes = []
    collector.self_watches = SelfWatchStore(tmp_path/"watch.sqlite")
    collector.self_watches.put("600000")
    collector.self_watches.put("600001")
    collector.self_watches.put("600002", enabled=False)
    plan = {"rows": [{"code": "600000"}], "sectors": [], "sector_confirmation_mode": "trend_score"}
    original = deepcopy(plan)
    collector.plans = SimpleNamespace(load=lambda _: plan)
    assert set(collector.targets(minutes_only=True)) == {"600000", "600001"}
    assert plan == original
    collector.plans = SimpleNamespace(load=lambda _: None)
    assert set(collector.targets()) == {"600000", "600001"}


def test_router_auth_roles_and_csrf(tmp_path):
    app = FastAPI()
    @app.middleware("http")
    async def identity(request, call_next):
        role = request.headers.get("test-role")
        request.state.user = {"role": role} if role else None
        return await call_next(request)
    app.include_router(self_watch_router(None, SelfWatchStore(tmp_path/"watch.sqlite")))
    client = TestClient(app)
    url = "/api/realtime/watchlist"
    assert client.get(url).status_code == 401
    assert client.put(url, json={"code":"600000"}, headers={"test-role":"viewer"}).status_code == 403
    admin = {"test-role":"admin", "X-Requested-With":"XMLHttpRequest"}
    assert client.put(url, json={"code":"600000"}, headers={"test-role":"admin"}).status_code == 403
    assert client.put(url, json={"code":"600000"}, headers={**admin,"origin":"https://evil.test"}).status_code == 403
    assert client.put(url, json={"code":"600000","notify":"false"}, headers=admin).status_code == 422
    assert client.put(url, json={"code":"600000","name":"stock"}, headers=admin).status_code == 200
    data = client.get(url, headers={"test-role":"viewer"}).json()
    assert data["rows"][0]["code"] == "600000" and data["execution_allowed"] is False
    assert client.delete(url+"/600000",headers=admin).status_code == 200


def test_local_name_index_refreshes_and_missing_file_is_safe(tmp_path):
    from core.realtime.stock_names import stock_name
    assert stock_name("600000", tmp_path) == ""
    folder = tmp_path / "market"
    folder.mkdir()
    basic = folder / "stock_basic.csv"
    basic.write_text("ts_code,symbol,name\n600000.SH,600000,浦发银行\n", encoding="utf-8-sig")
    assert stock_name("600000", tmp_path) == "浦发银行"
    basic.write_text("ts_code,name\n600000.SH,更新名称\n002242.SZ,九阳股份\n", encoding="utf-8")
    assert stock_name("600000", tmp_path) == "更新名称"
    assert stock_name("002242", tmp_path) == "九阳股份"
    assert stock_name("600001", tmp_path) == ""


def test_existing_code_only_names_and_new_subscriptions_resolve(tmp_path, monkeypatch):
    store = SelfWatchStore(tmp_path/"watch.sqlite")
    monkeypatch.setattr("core.realtime.self_watch.stock_name", lambda code: "")
    store.put("002242")
    monkeypatch.setattr("core.realtime.self_watch.stock_name", lambda code: {"002242":"九阳股份", "600410":"华胜天成"}.get(code, ""))
    assert store.rows()[0]["name"] == "九阳股份"
    store.put("600410")
    assert next(r for r in store.rows() if r["code"] == "600410")["name"] == "华胜天成"
    store.put("600410", "自定义名称")
    store.put("600410", "", notify=False)
    row = next(r for r in store.rows() if r["code"] == "600410")
    assert row["name"] == "自定义名称" and not row["notify"]
