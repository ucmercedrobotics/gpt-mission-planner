"""Dividing an orchard between robots: whole tree lines, never a shared aisle.

The allocation LLM decides, but it is not asked to do arithmetic:
`suggest_partition` precomputes a balanced contiguous split and hands it over
as a starting point, because "divide 100 trees over 3 robots" is exactly the
kind of thing models get subtly wrong.
"""

from typing import Any, Optional


def orchard_summary(tree_points: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Compact geometry description for the allocation prompt.

    Deliberately excludes the per-tree coordinates -- the allocator session's
    system prompt already carries the site context files, and repeating ~30KB
    of the map in a user turn would only add cost.
    """
    if not tree_points:
        return None
    trees = tree_points.get("trees") or []
    if not trees:
        return None

    rows = max((int(t.get("row", 0)) for t in trees), default=0)
    cols = max((int(t.get("col", 0)) for t in trees), default=0)
    axis = str(tree_points.get("traversal_axis", "row"))
    # Aisles are the driving lanes *between* tree lines, 1-indexed, so there is
    # one fewer of them than there are lines along the traversal axis.
    lanes = tree_points.get("aisle_to_entrance_indices") or {}

    return {
        "rows": rows,
        "cols": cols,
        "tree_count": len(trees),
        "traversal_axis": axis,
        "line_key": _line_key(axis),
        "line_count": rows if _line_key(axis) == "row" else cols,
        "aisle_count": len(lanes),
        "tree_index_min": min(int(t.get("tree_index", 0)) for t in trees),
        "tree_index_max": max(int(t.get("tree_index", 0)) for t in trees),
    }


def index_runs(indices: list[int]) -> str:
    """ "1-3, 9-11" for [1, 2, 3, 9, 10, 11]: a block's trees as the LLM should
    read them. Trees are numbered row by row, so a block of columns is not one
    range."""
    runs: list[list[int]] = []
    for i in sorted(indices):
        if runs and i == runs[-1][1] + 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def _line_key(traversal_axis: str) -> str:
    """Which tree coordinate the driving lanes run alongside.

    Mirrors `_generate_lane_waypoints`: ROW traversal makes lanes between rows,
    COLUMN traversal makes lanes between columns.
    """
    return "row" if str(traversal_axis).strip().lower() == "row" else "col"


def suggest_partition(
    tree_points: Optional[dict[str, Any]], robot_count: int
) -> list[dict[str, Any]]:
    """Balanced contiguous blocks of whole tree lines, one per robot.

    Whole lines only: splitting a line between two robots would put both of
    them in the same aisle. The aisles reported per block are the block's
    interior lanes, so blocks never claim a shared boundary lane.
    """
    if robot_count <= 0:
        return []
    if not tree_points or not tree_points.get("trees"):
        return []

    trees = tree_points["trees"]
    key = _line_key(str(tree_points.get("traversal_axis", "row")))

    by_line: dict[int, list[int]] = {}
    for tree in trees:
        line = int(tree.get(key, 0))
        by_line.setdefault(line, []).append(int(tree.get("tree_index", 0)))
    lines = sorted(by_line)
    if not lines:
        return []

    total = sum(len(by_line[line]) for line in lines)
    blocks: list[list[int]] = []
    remaining_robots = robot_count
    remaining_trees = total
    current: list[int] = []
    current_count = 0

    for index, line in enumerate(lines):
        current.append(line)
        current_count += len(by_line[line])
        lines_left = len(lines) - index - 1
        # Close the block once it has its fair share, but never leave a later
        # robot with no lines at all.
        if remaining_robots > 1:
            target = remaining_trees / remaining_robots
            if current_count >= target or lines_left < remaining_robots - 1:
                blocks.append(current)
                remaining_trees -= current_count
                remaining_robots -= 1
                current, current_count = [], 0
    if current:
        blocks.append(current)

    partition = []
    for lines_group in blocks:
        tree_indices = sorted(i for line in lines_group for i in by_line[line])
        # Interior lanes only: lane k runs between line k and line k+1.
        aisles = [line for line in lines_group[:-1]] if len(lines_group) > 1 else []
        partition.append(
            {
                "line_key": key,
                "line_range": [lines_group[0], lines_group[-1]],
                "lines": lines_group,
                "aisles": aisles,
                "tree_count": len(tree_indices),
                "tree_index_range": (
                    [tree_indices[0], tree_indices[-1]] if tree_indices else []
                ),
                "tree_indices": tree_indices,
            }
        )
    return partition
