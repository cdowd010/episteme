"""What is particular to keeping the record in PostgreSQL.

What it has in common with SQLite is in ``test_sql_storage.py``.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import threading

import pytest

import episteme as ep
from episteme.adapters.storage import open_storage
from episteme.client import Workspace

from storages import POSTGRES, SESSIONS, keep_in, setting


if not POSTGRES:
    pytest.skip("EPISTEME_TEST_POSTGRES is not set", allow_module_level=True)

psycopg = pytest.importorskip("psycopg")


@pytest.fixture
def workspace(tmp_path):
    keep_in("postgresql", tmp_path)
    ep.connect(workspace=tmp_path).register_hypothesis("H-1", "h")
    return tmp_path


@pytest.fixture
def admin():
    with psycopg.connect(POSTGRES, autocommit=True) as connection:
        yield connection


@pytest.fixture
def connections(workspace):
    """The connections that sessions on the workspace share."""
    return Workspace(workspace).repo.database._connections


def end_sessions(admin):
    """What a restart of the server, or a pooler, does to connections. To this run's only."""
    admin.execute(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name = %s",
        (SESSIONS,),
    )


def test_one_database_can_hold_several_records(tmp_path):
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        keep_in("postgresql", tmp_path / name)
        ep.connect(workspace=tmp_path / name).register_hypothesis("H-1", name)
    assert ep.connect(workspace=tmp_path / "one").get_hypothesis("H-1").data.statement == "one"


@pytest.mark.parametrize("url, message", [
    ("postgresql://localhost/lab?schema=a.b", "cannot be called"),
    ("postgresql://localhost/lab?colour=blue", "colour"),
])
def test_a_setting_that_makes_no_sense_is_refused(tmp_path, url, message):
    with pytest.raises(ValueError, match=message):
        open_storage(url, tmp_path, tmp_path)


def test_a_server_that_cannot_be_reached_is_reported_without_the_password(tmp_path):
    with pytest.raises(OSError) as raised:
        open_storage("postgresql://ana:secret@127.0.0.1:1/lab", tmp_path, tmp_path)
    assert "lab (episteme)" in str(raised.value) and "secret" not in str(raised.value)


def test_tables_that_are_not_ours_are_left_alone(tmp_path, admin):
    url = setting("postgresql", tmp_path)
    schema = url.partition("schema=")[2]
    admin.execute(f"CREATE SCHEMA {schema}")
    admin.execute(f"CREATE TABLE {schema}.records (name TEXT)")
    with pytest.raises(OSError, match="something else"):
        open_storage(url, tmp_path, tmp_path)
    admin.execute(f"DROP TABLE {schema}.records")
    open_storage(url, tmp_path, tmp_path)
    admin.execute(f"UPDATE {schema}.head SET format = 99")
    from episteme.adapters.postgres import _Connections      # which looks once per process
    for connections in _Connections._all.values():
        connections.checked.discard(schema)
    with pytest.raises(OSError, match="newer version"):
        open_storage(url, tmp_path, tmp_path)


def test_sessions_that_start_at_once_create_the_tables_once(tmp_path):
    from episteme.adapters.postgres import _PostgresDatabase
    url, failed = setting("postgresql", tmp_path), []

    def start():
        try:
            _PostgresDatabase(url)._check_tables()
        except Exception as exc:
            failed.append(exc)

    threads = [threading.Thread(target=start) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not failed
    assert open_storage(url, tmp_path, tmp_path).head().version == 0


def test_a_connection_that_was_closed_meanwhile_is_replaced(workspace, admin):
    client = ep.connect(workspace=workspace)
    end_sessions(admin)
    assert client.register_hypothesis("H-2", "h").status == "ok"
    end_sessions(admin)
    assert ep.connect(workspace=workspace).get_hypothesis("H-2").data


def test_a_connection_that_is_not_in_use_is_closed_after_a_while(connections, monkeypatch):
    monkeypatch.setattr("episteme.adapters.postgres._IDLE", 0)
    connections._close_idle()
    assert not connections._idle


def test_a_process_with_many_threads_makes_do_with_a_few_connections(workspace, admin):
    most, done = [0], threading.Event()

    def look():
        while not done.is_set():
            most[0] = max(most[0], admin.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE application_name = %s", (SESSIONS,)
            ).fetchone()[0])

    def register(number):
        ep.connect(workspace=workspace).register_hypothesis(None, "h", depends_on=["H-1"])

    looking = threading.Thread(target=look)
    looking.start()
    with ThreadPoolExecutor(40) as pool:
        list(pool.map(register, range(80)))
    done.set()
    looking.join()
    assert 1 < most[0] <= 16
    assert len(ep.connect(workspace=workspace).gateway.graph.hypotheses) == 81


def test_a_full_server_is_waited_for(workspace, connections, monkeypatch):
    connect, refused = psycopg.connect, []

    def busy(*args, **kwargs):
        if len(refused) < 2:
            refused.append(1)
            raise psycopg.OperationalError("FATAL: sorry, too many clients already")
        return connect(*args, **kwargs)

    with connections._lock:
        connections._idle.clear()
    monkeypatch.setattr(psycopg, "connect", busy)
    assert ep.connect(workspace=workspace).get_hypothesis("H-1").data
    assert len(refused) == 2


def test_a_connection_lost_while_saving_is_reported_and_leaves_nothing_behind(workspace, admin):
    repo = Workspace(workspace).repo
    graph = repo.load()
    changed = graph.update_hypothesis(graph.hypotheses["H-1"])
    changed.hypotheses["H-1"].notes = "lost"
    from episteme.adapters.postgres import _PostgresWriter
    finish = _PostgresWriter.finish

    def cut_off(self, *statements):
        end_sessions(admin)
        finish(self, *statements)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(_PostgresWriter, "finish", cut_off)
        with pytest.raises(OSError, match="lost while saving"):
            with repo.transaction(graph) as transaction:
                transaction.write(changed)
    assert repo.load().hypotheses["H-1"].notes is None
    assert repo.check() == []


def test_a_save_takes_two_trips_with_the_others_waiting(workspace, monkeypatch):
    from episteme.adapters import postgres
    client, trips, run = ep.connect(workspace=workspace), [], postgres._run
    with client:
        client.register_hypothesis("H-2", "h", depends_on=["H-1"])
        monkeypatch.setattr(postgres, "_run", lambda *args: trips.append(args) or run(*args))
    assert len(trips) == 2
