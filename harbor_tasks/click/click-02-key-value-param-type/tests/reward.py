"""Reward from JUnit XML: 0.0 if any listed regression test fails, else passed/total feature tests."""
import json
import sys
import xml.etree.ElementTree as ET


def outcomes(path):
    try:
        root = ET.parse(path).getroot()
    except Exception:
        return {}
    res = {}
    for tc in root.iter("testcase"):
        name = f"{tc.get('classname', '')}::{tc.get('name', '')}"
        bad = any(child.tag in ("failure", "error") for child in tc)
        skipped = any(child.tag == "skipped" for child in tc)
        res[name] = None if skipped else not bad
    return res


feature, regression, p2p_file = sys.argv[1:4]
f = outcomes(feature)
r = outcomes(regression)
p2p = set(json.load(open(p2p_file)))
if not r or any(r.get(t) is False for t in p2p) or any(v is False for v in r.values()):
    print(0.0)
elif not f:
    print(0.0)
else:
    vals = [v for v in f.values() if v is not None]
    print(round(sum(vals) / len(vals), 4) if vals else 0.0)
