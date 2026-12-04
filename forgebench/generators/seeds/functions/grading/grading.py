"""Grade-book calculations for a course-management system.

Part of the ForgeBench seed library (MIT licence, ForgeBench contributors).
"""


def letter_grade(score):
    """Letter for a 0-100 score: A >= 90, B >= 80, C >= 70, D >= 60, otherwise F.

    Scores outside 0..100 raise ValueError.
    """
    if score < 0 or score > 100:
        raise ValueError("score must be within 0..100")
    if score >= 90:
        return "A"
    if score >= 80:
        return "B"
    if score >= 70:
        return "C"
    if score >= 60:
        return "D"
    return "F"


def weighted_average(scores, weights):
    """Weighted mean of ``scores`` (parallel lists), rounded to 2 decimals.

    Lists of different length, an empty list, a negative weight or weights that
    sum to 0 raise ValueError.
    """
    if len(scores) != len(weights):
        raise ValueError("scores and weights differ in length")
    if not scores:
        raise ValueError("no scores")
    if any(w < 0 for w in weights):
        raise ValueError("weights cannot be negative")
    total_weight = sum(weights)
    if total_weight == 0:
        raise ValueError("weights sum to zero")
    weighted = sum(s * w for s, w in zip(scores, weights))
    return round(weighted / total_weight, 2)


def competition_ranks(scores):
    """Rank students by score, highest first, using competition ranking ("1224").

    ``scores`` maps name -> score. Returns ``[(name, rank), ...]`` ordered by rank,
    ties ordered by name; tied students share a rank and the next rank skips.
    """
    ordered = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    ranks = []
    for i, (name, score) in enumerate(ordered):
        if i > 0 and score == ordered[i - 1][1]:
            rank = ranks[-1][1]
        else:
            rank = i + 1
        ranks.append((name, rank))
    return ranks
