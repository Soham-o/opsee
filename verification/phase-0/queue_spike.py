"""Does a Procrastinate job commit and roll back with our own rows? Does a crashed job survive?"""

import asyncio, procrastinate, psycopg, sys, time

DSN = "dbname=opsee_check"  # created by db_checks.py; connection from PG* variables
app = procrastinate.App(connector=procrastinate.PsycopgConnector(conninfo=DSN))
ok = []
seen = []
tries = {}


@app.task(name="t", queue="q")
async def t(n):
    seen.append((n, time.time()))


@app.task(name="flaky", queue="q", pass_context=True, retry=procrastinate.RetryStrategy(max_attempts=3, wait=1))
async def flaky(ctx):
    tries["n"] = tries.get("n", 0) + 1
    raise RuntimeError("boom")


async def main():
    async with app.open_async():
        await app.schema_manager.apply_schema_async()
        async with await psycopg.AsyncConnection.connect(DSN) as c:
            for commit in (False, True):
                await c.execute("insert into sync_cursors values (%s,'x')", (f"k{commit}",))
                await app.configure_task("t", connection=c).defer_async(n=int(commit))
                await (c.commit() if commit else c.rollback())
            r = await (
                await c.execute("select (select count(*) from sync_cursors),(select count(*) from procrastinate_jobs)")
            ).fetchone()
            print("after one rollback + one commit: rows, jobs =", r, "(expect 1,1)")
            ok.append(r == (1, 1))
            await c.commit()
            for _ in range(2):
                try:
                    await app.configure_task("t", queueing_lock="same", connection=c).defer_async(n=9)
                    await c.commit()
                    print("deferred")
                except procrastinate.exceptions.AlreadyEnqueued:
                    await c.rollback()
                    print("duplicate job refused")
                    ok.append(True)
        w = asyncio.create_task(app.run_worker_async(queues=["q"], install_signal_handlers=False, listen_notify=True))
        await asyncio.sleep(1)
        t0 = time.time()
        await t.defer_async(n=5)
        await flaky.defer_async()
        await asyncio.sleep(9)
        print("pickup latency ms:", [round((s - t0) * 1000) for n, s in seen if n == 5], " flaky attempts:", tries)
        w.cancel()
        try:
            await w
        except BaseException:
            pass


asyncio.run(main())
ok.append(any(n == 5 for n, _ in seen))
print("RESULT passed=%d of 3" % sum(ok))
sys.exit(0 if ok == [True] * 3 else 1)
