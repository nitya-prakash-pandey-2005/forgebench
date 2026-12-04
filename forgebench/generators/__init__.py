"""ForgeBench task generators.

Function-level (owner F2):
    synthetic.SyntheticBugGenerator   issue-style bug-fix tasks from the seed library
    spec.SpecFeatureGenerator         "implement this function from its spec" tasks
    bug_ops                           shared realistic bug-operator library
    seeds/functions/**, seeds/js/**   original MIT seed modules + tests + seed.json

Codebase-level (owner F3): repo_feature, repo_bug, git_miner, repo_utils.

Submodules are imported lazily by :mod:`forgebench.registry`; nothing is imported
here so a broken sibling never breaks ``import forgebench.generators``.
"""
