"""The worker process (app/worker.py): it closes cleanly where there are no POSIX signals."""

import asyncio
import signal

from arq.connections import RedisSettings

from app.jobs import JOBS
from app.worker import WorkerSettings, _Worker


def test_ctrl_c_on_windows_closes_without_sigusr1(monkeypatch) -> None:
    # Windows has no SIGUSR1; arq's close() used it when it doesn't handle signals itself.
    monkeypatch.delattr(signal, "SIGUSR1", raising=False)
    w = _Worker(
        functions=WorkerSettings.functions,
        handle_signals=False,
        redis_settings=RedisSettings(host="localhost", port=1),  # never connected
    )
    seen: list[signal.Signals] = []
    monkeypatch.setattr(w, "handle_sig", lambda sig: seen.append(signal.Signals(sig)))
    asyncio.run(w.close())
    assert seen == [signal.SIGINT]


def test_the_worker_runs_every_job() -> None:
    assert {f.name for f in WorkerSettings.functions} == set(JOBS)
