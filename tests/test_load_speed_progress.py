"""Big tables: values converted once per row, and the page told what the table is doing."""

import asyncio

import src.services.pg_coerce as pg_coerce
from src.services.migration_service import MigrationService, MigrationStats, PhaseClock
from src.services.table_migrator import TableResult


class FakeDb:
    def __init__(self):
        self.batches = []

    async def fetch(self, *a):
        return [{"column_name": c, "data_type": "integer"} for c in ("a", "b", "c", "d")]

    async def executemany(self, sql, batch):
        self.batches.append(batch)


def test_each_row_is_converted_once_not_once_per_column(monkeypatch):
    calls = {"n": 0}
    real = pg_coerce.coerce_row

    def counting(values, types):
        calls["n"] += 1
        return real(values, types)

    monkeypatch.setattr(pg_coerce, "coerce_row", counting)
    rows = [{"values": {"a": i, "b": i, "c": i, "d": i}} for i in range(25)]
    seen = []
    db = FakeDb()
    asyncio.run(MigrationService()._bulk_insert(db, "t", rows, batch_size=10, on_batch=seen.append))
    assert calls["n"] == 25            # was 25 rows x 4 columns = 100
    assert db.batches[0][0] == (0, 0, 0, 0)
    assert seen == [10, 20, 25]        # rows written so far, after each batch


def test_phase_clock_reports_and_times():
    stats, said = MigrationStats(), []
    clock = PhaseClock(stats, said.append)
    clock.phase("reading the source")
    clock.phase("writing", "writing 0 / 10 new rows")
    clock.say("writing 10 / 10 new rows")
    clock.done()
    assert said == ["reading the source", "writing 0 / 10 new rows", "writing 10 / 10 new rows"]
    assert set(stats.timings) == {"reading the source", "writing"}


def test_progress_errors_never_stop_a_table():
    def broken(_):
        raise RuntimeError("page gone")
    PhaseClock(MigrationStats(), broken).phase("writing")  # no exception


def test_slow_table_line_says_where_the_time_went():
    r = TableResult(table="mail_message", elapsed=25.2,
                    timings={"writing": 11.0, "linking": 8.1, "matching": 0.4})
    assert r.slow_note() == " - 25s: writing 11s, linking 8s"
    assert TableResult(table="x", elapsed=0.3, timings={"writing": 0.2}).slow_note() == ""
