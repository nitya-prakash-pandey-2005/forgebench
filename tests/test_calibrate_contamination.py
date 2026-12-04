"""Near-duplicate screen tests. No benchmark text is used: a private corpus is built from original code."""
from __future__ import annotations

import gzip
import json

from conftest import load_golden

from forgebench.calibrate import contamination as cm
from forgebench.models import FileBlob, Task

ORIGINAL = '''def rolling_checksum(blocks, modulus):
    """Combine block weights into a rolling checksum that wraps at modulus."""
    total = 0
    for index, block in enumerate(blocks):
        weight = (index + 1) * len(block)
        total = (total * 31 + weight) % modulus
    return total
'''


def _corpus(tmp_path):
    full = cm.python_tokens(ORIGINAL, True)
    code = cm.python_tokens(ORIGINAL, False)
    entry = dict(cm.signature_entry(full, code), id="PRIVATE/0", src=0)
    data = {"schema": cm.SCHEMA, "notice": "test", "sources": [{"name": "PrivateTest", "license": "MIT"}],
            "params": {"num_perm": cm.NUM_PERM, "seed": cm.SEED, "bits": cm.BITS, "shingle_k": cm.SHINGLE_K,
                       "normalizer": cm.NORMALIZER},
            "entries": [entry]}
    p = tmp_path / "sig.json.gz"
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        json.dump(data, fh)
    return p


def _task_with(code: str) -> Task:
    d = load_golden("bugfix_valid").to_dict()
    d["workspace"] = [{"path": "mod.py", "content": code}]
    d["reference_solution"] = []
    d["title"], d["prompt"] = "x", "Fix it"
    return Task.from_dict(d)


def test_renamed_copy_is_flagged_and_distinct_code_is_not(tmp_path):
    chk = cm.ContaminationChecker(threshold=0.8, corpus_path=str(_corpus(tmp_path)))
    renamed = ORIGINAL.replace("rolling_checksum", "fold_sum").replace("blocks", "chunks").replace("total", "acc")
    hit = chk.nearest(_task_with(renamed))
    assert hit["id"] == "PRIVATE/0" and hit["contaminated"] is True
    assert hit["code_similarity"] >= 0.9 and "code" in hit["flag_channels"]
    miss = chk.nearest(load_golden("bugfix_valid"))
    assert miss["contaminated"] is False and miss["score"] < 0.5
    assert chk.score(_task_with(renamed)) == hit["score"]


def test_bundled_corpus_is_signatures_only_with_attribution():
    chk = cm.ContaminationChecker()
    info = chk.corpus_info()
    assert info["available"] and info["entries"] == 1138
    names = {s["name"]: s for s in info["sources"]}
    assert names["HumanEval"]["license"] == "MIT" and names["HumanEval"]["items"] == 164
    assert names["MBPP"]["license"] == "CC-BY-4.0" and names["MBPP"]["items"] == 974
    raw = gzip.open(cm.DATA_PATH, "rt", encoding="utf-8").read()
    assert "def " not in raw and "return" not in raw            # no benchmark code shipped
    assert "contamination-free" not in raw.lower() or "does not prove" in raw.lower()
    for name in ("bugfix_valid", "feature_valid"):
        r = chk.nearest(load_golden(name))
        assert r["contaminated"] is False and 0.0 <= r["score"] < chk.threshold


def test_javascript_and_missing_corpus_are_reported_not_scored(tmp_path):
    chk = cm.ContaminationChecker()
    js = chk.nearest(load_golden("js_bugfix_valid"))
    assert js["score"] == 0.0 and "not screened" in js["note"]
    broken = cm.ContaminationChecker(corpus_path=str(tmp_path / "nope.json.gz"))
    r = broken.nearest(load_golden("bugfix_valid"))
    assert broken.available is False and r["contaminated"] is False and "unavailable" in r["error"]


def test_annotate_writes_contamination_match():
    cal = {"task_id": "t", "details": {}}
    cm.annotate(cal, {"id": "X/1", "source": "S", "score": 0.4, "contaminated": False, "junk": 1})
    assert cal["details"]["contamination_match"] == {"id": "X/1", "source": "S", "score": 0.4,
                                                     "contaminated": False}
