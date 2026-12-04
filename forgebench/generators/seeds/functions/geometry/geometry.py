"""2-D geometry helpers for a floor-plan / map editor.

Points are ``(x, y)`` tuples of numbers. Part of the ForgeBench seed library
(MIT licence, ForgeBench contributors).
"""


def polygon_area(points):
    """Area of a simple polygon given its vertices in order (shoelace formula).

    The result is always non-negative, whatever the winding direction. Fewer
    than three vertices raise ValueError.
    """
    if len(points) < 3:
        raise ValueError("a polygon needs at least three vertices")
    twice = 0
    for i in range(len(points)):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % len(points)]
        twice += x1 * y2 - x2 * y1
    return abs(twice) / 2


def bounding_box(points):
    """Smallest axis-aligned box ``(min_x, min_y, max_x, max_y)`` containing all points.

    An empty point list raises ValueError.
    """
    if not points:
        raise ValueError("no points")
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def point_in_rect(point, rect):
    """True if ``point`` lies inside or on the border of ``rect``.

    ``rect`` is ``(x1, y1, x2, y2)`` with two opposite corners in any order.
    """
    x, y = point
    x1, y1, x2, y2 = rect
    left, right = min(x1, x2), max(x1, x2)
    bottom, top = min(y1, y2), max(y1, y2)
    return left <= x <= right and bottom <= y <= top


def path_length(points):
    """Total length of the open polyline through ``points`` (Euclidean).

    Zero or one point gives 0.0.
    """
    total = 0.0
    for i in range(1, len(points)):
        dx = points[i][0] - points[i - 1][0]
        dy = points[i][1] - points[i - 1][1]
        total += (dx * dx + dy * dy) ** 0.5
    return total
