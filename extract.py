"""Extract the Windows checks from the exact parent and PR commits."""
from pathlib import Path
import subprocess
import sys

parent = "ab8ca77377471d52be65c2ee6e98ada644faafae"
head = "d682bd83948c39c8dac0ef76ff979d0c79191051"
filename = "src/common/isc_sync.cpp"
src = Path(sys.argv[1])


def git(*args):
    return subprocess.check_output(["git", "-C", str(src), *args]).decode("utf-8").strip()


def function(source, name):
    pos = source.index("static bool " + name + "(")
    return source[pos:source.index("\n}", pos) + 2] + "\n"


def condition(source):
    start = source.index("if (", source.index("PathName mappedName;"))
    return source[start:source.index("\n\t{", start)] + "\n"


if git("rev-parse", "HEAD") != head or git("rev-parse", "HEAD^") != parent:
    raise RuntimeError("Unexpected Firebird revision")
if git("diff", "--name-only", parent, head) != filename or git("status", "--porcelain"):
    raise RuntimeError("Unexpected changes")
print("Confirmed parent", parent, "and PR #9477", head)
subprocess.run(["git", "-C", str(src), "diff", "--check", parent, head], check=True)

old = git("show", parent + ":" + filename)
new = git("show", head + ":" + filename)
dos = function(new, "getMappedFileName")
if dos != function(old, "getMappedFileName"):
    raise RuntimeError("The DOS check differs")
for name, text in {
    "dos.inc": dos,
    "nt.inc": function(new, "mappedFileMatchesHandle"),
    "baseline.inc": condition(old),
    "candidate.inc": condition(new),
}.items():
    Path(name).write_text(text, encoding="utf-8")
    print(name, text.strip())
