"""Exercise the newly built embedded engine on a disposable local database."""
import os
from pathlib import Path
import subprocess
import tempfile
import time


def exercise(isql, env, work, version):
    database = (work / "check.fdb").as_posix().replace("'", "''")
    marker = work / "ready.txt"
    connect = f"connect '{database}' user 'SYSDBA';\n"

    def start():
        return subprocess.Popen([str(isql), "-b", "-q"], env=env, cwd=work,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, errors="replace")

    def finish(p, sql, total):
        proof = """
            set heading off;
            select 'CHECK|' || rdb$get_context('SYSTEM', 'ENGINE_VERSION')
                || '|' || cast(mon$server_pid as varchar(20))
                || '|' || trim(iif(rdb$get_context('SYSTEM', 'NETWORK_PROTOCOL') is null, 'LOCAL', 'REMOTE'))
                || '|' || cast((select sum(k) from t9477) as varchar(20)) || '|OK'
            from mon$attachments where mon$attachment_id = current_connection;
            commit;
            quit;
        """
        try:
            out, _ = p.communicate(sql + "\n" + proof, timeout=60)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            raise
        print(out.strip(), flush=True)
        if p.returncode or f"CHECK|{version}|{p.pid}|LOCAL|{total}|OK" not in out:
            raise RuntimeError("Unexpected embedded version, PID, protocol or committed data")

    first = start()
    finish(first, f"""create database '{database}' user 'SYSDBA';
        create table t9477(k integer not null primary key);
        commit;
        insert into t9477 values (1);
        commit;""", 1)
    reopened = start()
    finish(reopened, connect, 1)
    if first.pid == reopened.pid:
        raise RuntimeError("Expected distinct processes for create and reopen")
    print("PASS create and reopen in a new embedded process")

    holder = start()
    try:
        # Keep this connection open while another process attaches and commits.
        holder.stdin.write(connect + """insert into t9477 values (10);
commit;
output ready.txt;
select 'HOLDING' from rdb$database;
output;
commit;
""")
        holder.stdin.flush()
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if holder.poll() is not None:
                raise RuntimeError(holder.stdout.read())
            try:
                if "HOLDING" in marker.read_text(errors="replace"):
                    break
            except (FileNotFoundError, PermissionError):
                # The writer may still be opening or closing the output file.
                pass
            time.sleep(0.1)
        else:
            raise TimeoutError("First connection did not reach the barrier")
        peer = start()
        finish(peer, connect + "insert into t9477 values (100);\ncommit;\n", 111)
        if holder.pid == peer.pid or holder.poll() is not None:
            raise RuntimeError("Expected two overlapping processes")
        finish(holder, "", 111)
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait()
    print("PASS two concurrent SuperClassic sessions both saw committed total 111")


def main():
    platform = {"AMD64": "x64", "ARM64": "arm64"}[os.environ["FB_PROCESSOR_ARCHITECTURE"]]
    runtime = Path("fb", f"output_{platform}_release").resolve()
    for name in ("plugins/engine14.dll", "fbclient.dll", "isql.exe", "firebird.conf"):
        if not (runtime / name).is_file():
            raise FileNotFoundError(name)
    with (runtime / "firebird.conf").open("a", encoding="ascii") as conf:
        conf.write("\nProviders = Engine14\nServerMode = SuperClassic\n")
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as folder:
        work = Path(folder)
        (work / "locks").mkdir()
        env = os.environ.copy()
        for key in ("ISC_USER", "ISC_PASSWORD", "FIREBIRD_MSG", "FIREBIRD_BOOT_BUILD"):
            env.pop(key, None)
        env.update(FIREBIRD=str(runtime), FIREBIRD_LOCK=str(work / "locks"),
                   FIREBIRD_TMP=str(work), TEMP=str(work), TMP=str(work))
        exercise(runtime / "isql.exe", env, work, "6.0.0")


if __name__ == "__main__":
    main()
