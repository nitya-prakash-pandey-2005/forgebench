"""Rebuild ``data/benchmark_signatures.json.gz`` for the near-duplicate screen.

Usage (from the project root)::

    .venv/Scripts/python.exe -m forgebench.calibrate.build_signatures            # download from GitHub
    .venv/Scripts/python.exe -m forgebench.calibrate.build_signatures --humaneval HumanEval.jsonl.gz --mbpp mbpp.jsonl

Benchmark files are read into memory only. The output holds, per benchmark item, its id,
two MinHash signatures (16-bit lanes, base64) and shingle counts, plus licence
attribution for each source. No benchmark text or code is written anywhere, and a
signature cannot be turned back into the text.

Sources and licences:

* HumanEval (Chen et al. 2021, "Evaluating Large Language Models Trained on Code"),
  https://github.com/openai/human-eval, MIT License, Copyright (c) OpenAI.
* MBPP (Austin et al. 2021, "Program Synthesis with Large Language Models"),
  https://github.com/google-research/google-research/tree/master/mbpp,
  CC BY 4.0, Copyright Google LLC.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
import urllib.request
import warnings
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .contamination import (BITS, DATA_PATH, NORMALIZER, NUM_PERM, SCHEMA, SEED, SHINGLE_K, MinHasher,
                            inject_after_def, python_tokens, signature_entry, strip_imports, text_tokens)

HUMANEVAL_URL = "https://raw.githubusercontent.com/openai/human-eval/master/data/HumanEval.jsonl.gz"
MBPP_URL = "https://raw.githubusercontent.com/google-research/google-research/master/mbpp/mbpp.jsonl"

SOURCES = [
    {"name": "HumanEval", "license": "MIT", "copyright": "Copyright (c) OpenAI",
     "citation": "Chen et al. 2021, Evaluating Large Language Models Trained on Code, arXiv:2107.03374",
     "homepage": "https://github.com/openai/human-eval", "url": HUMANEVAL_URL},
    {"name": "MBPP", "license": "CC-BY-4.0", "copyright": "Copyright Google LLC",
     "citation": "Austin et al. 2021, Program Synthesis with Large Language Models, arXiv:2108.07732",
     "homepage": "https://github.com/google-research/google-research/tree/master/mbpp", "url": MBPP_URL},
]
NOTICE = ("Signatures only: MinHash (b-bit) signatures and ids derived from HumanEval (MIT, Copyright (c) OpenAI) "
          "and MBPP (CC BY 4.0, Copyright Google LLC). No benchmark text or code is included. Used for a "
          "near-duplicate screen; a low score does not prove a task is free of contamination.")


def _fetch(src: str) -> bytes:
    if src.startswith(("http://", "https://")):
        req = urllib.request.Request(src, headers={"User-Agent": "forgebench-build-signatures/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - fixed public URLs
            return resp.read()
    return Path(src).read_bytes()


def _jsonl(raw: bytes) -> List[Dict[str, Any]]:
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]


def humaneval_tokens(item: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    code = strip_imports((item.get("prompt") or "") + (item.get("canonical_solution") or ""))
    return python_tokens(code, True), python_tokens(code, False)


def mbpp_tokens(item: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    code = strip_imports((item.get("code") or "").replace("\r\n", "\n"))
    code_toks = python_tokens(code, False)
    # Same shape as the task "<prompt>" unit: problem words injected after the first def header.
    full = inject_after_def(python_tokens(code, True), text_tokens(item.get("text") or ""))
    return full, code_toks


def build(humaneval: str = HUMANEVAL_URL, mbpp: str = MBPP_URL, out: Optional[Path] = None) -> Dict[str, Any]:
    hasher = MinHasher()
    entries: List[Dict[str, Any]] = []
    sources = []
    for idx, (meta, loc, fn, prefix) in enumerate([(SOURCES[0], humaneval, humaneval_tokens, ""),
                                                   (SOURCES[1], mbpp, mbpp_tokens, "MBPP/")]):
        raw = _fetch(loc)
        items = _jsonl(raw)
        for it in items:
            with warnings.catch_warnings():  # benchmark code has invalid escapes (SyntaxWarning)
                warnings.simplefilter("ignore")
                full, code = fn(it)
            rec = {"id": f"{prefix}{it['task_id']}", "src": idx}
            rec.update(signature_entry(full, code, hasher))
            entries.append(rec)
        sources.append(dict(meta, items=len(items), source_sha256=hashlib.sha256(raw).hexdigest()))
    entries.sort(key=lambda e: (e["src"], e["id"]))
    data = {"schema": SCHEMA, "notice": NOTICE, "sources": sources,
            "params": {"num_perm": NUM_PERM, "seed": SEED, "bits": BITS, "shingle_k": SHINGLE_K,
                       "normalizer": NORMALIZER},
            "entries": entries}
    path = Path(out or DATA_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    with open(path, "wb") as fh:  # mtime=0: byte-identical rebuilds
        with gzip.GzipFile(filename="", mode="wb", fileobj=fh, mtime=0) as gz:
            gz.write(payload)
    return {"path": path.as_posix(), "entries": len(entries), "sources": [(s["name"], s["items"]) for s in sources]}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--humaneval", default=HUMANEVAL_URL, help="URL or path of HumanEval.jsonl(.gz)")
    ap.add_argument("--mbpp", default=MBPP_URL, help="URL or path of mbpp.jsonl")
    ap.add_argument("--out", default=None, help=f"output path (default {DATA_PATH})")
    args = ap.parse_args(argv)
    print(json.dumps(build(args.humaneval, args.mbpp, Path(args.out) if args.out else None)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
