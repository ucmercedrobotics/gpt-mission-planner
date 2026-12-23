"""What the web UI draws for an orchard: the trees' outline and the trees a plan visits."""

import re
import xml.etree.ElementTree as ET
from typing import Any


def extract_move_to_tree_ids(xml_text: str) -> list[int]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    ids: list[int] = []
    for elem in root.findall(".//MoveToTreeID"):
        raw_id = elem.get("id")
        if raw_id is None:
            name = elem.get("name") or ""
            match = re.search(r"(\d+)", name)
            raw_id = match.group(1) if match else None
        if raw_id is None:
            continue
        try:
            ids.append(int(raw_id))
        except ValueError:
            continue
    return ids


def _get_tree_entries(tree_points: Any) -> list[dict[str, Any]]:
    if isinstance(tree_points, dict):
        trees = tree_points.get("trees")
        if isinstance(trees, list):
            return [item for item in trees if isinstance(item, dict)]
        return []

    if isinstance(tree_points, list):
        return [item for item in tree_points if isinstance(item, dict)]

    return []


def build_tree_points_payload(tree_points: Any) -> list[dict[str, float]]:
    payload: list[dict[str, float]] = []
    for item in _get_tree_entries(tree_points):
        if "lat" not in item or "lon" not in item:
            continue
        try:
            payload.append({"lat": float(item["lat"]), "lon": float(item["lon"])})
        except (TypeError, ValueError):
            continue
    return payload


def build_visit_points(tree_points: Any, move_ids: list[int]) -> list[dict[str, Any]]:
    index_map = {}
    for item in _get_tree_entries(tree_points):
        try:
            tree_index = int(item.get("tree_index", item.get("treeIndex")))
        except (TypeError, ValueError):
            continue
        if "lat" in item and "lon" in item:
            index_map[tree_index] = {
                "lat": float(item["lat"]),
                "lon": float(item["lon"]),
            }

    visit_points = []
    for order, tree_id in enumerate(move_ids, start=1):
        coords = index_map.get(tree_id)
        if not coords:
            continue
        visit_points.append(
            {
                "lat": coords["lat"],
                "lon": coords["lon"],
                "order": order,
                "treeIndex": tree_id,
                "label": f"tree {tree_id}",
            }
        )
    return visit_points
