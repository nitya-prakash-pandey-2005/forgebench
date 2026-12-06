#!/bin/bash
# Harbor verifier: feature tests (FAIL_TO_PASS) + the repository's own suite (PASS_TO_PASS regression).
# reward = 0.0 if any regression test fails; otherwise the share of feature tests that pass.
cd /app
mkdir -p /logs/verifier
cp /tests/test_feature.py tests/test_forgebench_feature.py
python -m pytest -q -p no:cacheprovider tests/test_forgebench_feature.py --junitxml=/logs/verifier/feature.xml > /logs/verifier/feature.log 2>&1
python -m pytest -q -p no:cacheprovider tests --ignore=tests/test_forgebench_feature.py --junitxml=/logs/verifier/regression.xml > /logs/verifier/regression.log 2>&1
python /tests/reward.py /logs/verifier/feature.xml /logs/verifier/regression.xml /tests/pass_to_pass.json > /logs/verifier/reward.txt
cat /logs/verifier/reward.txt
