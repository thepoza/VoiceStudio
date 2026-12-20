"""Sort the Phase 1 baseline failures into causes. Usage: classify.py DATA_DIR OUT_CSV

Evidence: py-failures.txt (full run) plus two reruns of the failing files, one as-is
(plain.xml) and one with Git Bash in place of the WSL stub (gitbash.xml).
"""
import collections
import csv
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

data, out = Path(sys.argv[1]), Path(sys.argv[2])


def failing(path):
    found = {}
    for case in ET.parse(path).iter("testcase"):
        texts = [x.get("message", "") + "\n" + (x.text or "") for x in case if x.tag in ("failure", "error")]
        if texts:
            found[f"{case.get('classname')}.{case.get('name')}"] = "\n".join(texts)
    return found


plain, gitbash = failing(data / "rerun/plain.xml"), failing(data / "rerun/gitbash.xml")
RULES = [  # first match wins; (label, test-name pattern, message pattern)
    ("smart-fit", r"test_smart_fit_export", ""),
    ("python3-store-stub", "", r"Python was not found|WindowsApps\\+python3"),
    ("check-upstream", r"test_bundled_code_policy", ""),
    ("windows-assumption", "", ""),
]
rows = []
for line in (data / "logs/py-failures.txt").read_text(encoding="utf-8").splitlines():
    m = re.match(r"(?:FAILED|ERROR) (\S+?)\.py::(.*?)(?: - .*)?$", line)
    test = f"{m[1].replace('/', '.')}.{m[2].replace('::', '.')}"
    if test not in plain:
        label = "slow-app-start" if ".probe." in test else "test-interference"
        why = ("app start-up ran past the test's time limit" if ".probe." in test
               else "fails only in the full run (WinError 193); passes alone")
    elif test not in gitbash:
        label, why = "bash-stub", "passes with Git Bash"
    else:
        text = gitbash[test]
        label = next(n for n, t, msg in RULES if re.search(t, test) and re.search(msg, text))
        why = next((x for x in text.splitlines() if x.strip()), "").strip()[:160]
        why = re.sub(r"C:\\+Users\\+[^\\]+", "~", why).replace(os.environ.get("USERNAME", "\0"), "user")
    rows.append((label, test, why))
rows.sort()
with out.open("w", newline="", encoding="utf-8") as f:
    w = csv.writer(f, lineterminator="\n")
    w.writerow(("class", "test", "evidence"))
    w.writerows(rows)
print(len(rows), dict(collections.Counter(r[0] for r in rows)))
