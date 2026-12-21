"""Control experiment for PR 9477. Never install or publish the test builds."""
import io
import os
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

from smoke import exercise

pins = {
    "parent": "ab8ca77377471d52be65c2ee6e98ada644faafae",
    "pr": "d682bd83948c39c8dac0ef76ff979d0c79191051",
}
flag = "FB9477_TEST_DENY"
sentinel = "9477 test: QueryDosDevice returned ERROR_ACCESS_DENIED"


def instrument(source, revision):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(source), *args], text=True).strip()

    if git("rev-parse", "HEAD") != pins[revision] or git("status", "--porcelain"):
        raise RuntimeError("Not a clean checkout of the expected revision")
    print("Starting from", revision, pins[revision], flush=True)
    file = source / "src/common/isc_sync.cpp"
    raw = file.read_bytes()
    eol = b"\r\n" if b"\r\n" in raw else b"\n"
    old = b"DWORD ntLen = QueryDosDevice(dosDevice, ntDevice, MAXPATHLEN);"
    if raw.count(old) != 1:
        raise RuntimeError("Unexpected DOS lookup")
    # Change only the return from this lookup in disposable runner checkouts.
    # No flag during compilation or the normal control run.
    new = r'''DWORD ntLen;
            if (GetEnvironmentVariableA("FB9477_TEST_DENY", nullptr, 0) > 0)
            {
                fputs("9477 test: QueryDosDevice returned ERROR_ACCESS_DENIED\n", stderr);
                SetLastError(ERROR_ACCESS_DENIED);
                ntLen = 0;
            }
            else
                ntLen = QueryDosDevice(dosDevice, ntDevice, MAXPATHLEN);'''
    file.write_bytes(raw.replace(old, new.encode("ascii").replace(b"\n", eol)))
    print(git("diff", "--", "src/common/isc_sync.cpp"))


def run_cases(runtime, revision):
    isql = runtime / "isql.exe"
    for filename in ("plugins/engine14.dll", "fbclient.dll", "firebird.conf", "isql.exe"):
        if not (runtime / filename).is_file():
            raise FileNotFoundError(filename)
    with (runtime / "firebird.conf").open("a", encoding="ascii") as conf:
        conf.write("\nProviders = Engine14\nServerMode = SuperClassic\n")

    for denied in [False, True]:
        print("Revision", revision, "simulated access denied =", denied, flush=True)
        with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as folder:
            work = Path(folder)
            (work / "locks").mkdir()
            env = os.environ.copy()
            for key in ("ISC_USER", "ISC_PASSWORD", "FIREBIRD_MSG", "FIREBIRD_BOOT_BUILD", flag):
                env.pop(key, None)
            env.update(FIREBIRD=str(runtime), FIREBIRD_LOCK=str(work / "locks"),
                       FIREBIRD_TMP=str(work), TEMP=str(work), TMP=str(work))
            if denied:
                env[flag] = "1"
            if denied and revision == "parent":
                filename = (work / "control.fdb").as_posix().replace("'", "''")
                sql = f"create database '{filename}' user 'SYSDBA';\nquit;\n"
                p = subprocess.run([str(isql), "-b", "-q"], env=env, cwd=work, input=sql,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   timeout=60, text=True, errors="replace")
                print(p.stdout.strip())
                if (not p.returncode or sentinel not in p.stdout or
                        "Wrong file for memory mapping" not in p.stdout):
                    raise RuntimeError("Did not reproduce the original failure")
                print("PASS parent failed database creation with the expected mapping error")
            else:
                log = io.StringIO()
                try:
                    with redirect_stdout(log):
                        exercise(isql, env, work, "6.0.0")
                finally:
                    print(log.getvalue(), end="")
                hits = log.getvalue().count(sentinel)
                if bool(hits) != denied:
                    raise RuntimeError("Incorrect fault activation")
                if denied:
                    print("PASS patched engine handled the simulated lookup failure", hits, "times")
                else:
                    print("PASS normal engine control with no simulated failures")


if __name__ == "__main__":
    if sys.argv[1] == "prepare":
        instrument(Path("fb"), sys.argv[2])
    elif sys.argv[1] == "run":
        run_cases(Path("fb/output_arm64_release").resolve(), sys.argv[2])
    else:
        raise ValueError("Expected prepare or run")
