"""Lineage graph processing. No network calls."""

from typing import Any, Literal

Direction = Literal["upstream", "downstream"]


class LineageGraph:
    """Grows from one start asset in one direction. Cycles are safe: each node is visited once."""

    def __init__(self, start: dict[str, Any], direction: Direction):
        self.start = start["_key"]
        self.direction = direction
        self.nodes: dict[str, dict[str, Any]] = {self.start: start}
        self._next: dict[str, dict[str, None]] = {}  # dicts keep insertion order
        self._count_field = "outs" if direction == "downstream" else "ins"

    def add(self, response: dict[str, Any]) -> None:
        for node in response.get("nodes") or []:
            self.nodes.setdefault(node["_key"], node)
        for edge in response.get("edges") or []:
            source, target = edge["_from"], edge["_to"]
            if self.direction == "upstream":
                source, target = target, source
            if source != target:
                self._next.setdefault(source, {})[target] = None

    def next_of(self, key: str) -> list[str]:
        return [k for k in self._next.get(key, ()) if k in self.nodes]

    def walk(self, depth: int) -> tuple[dict[str, int], dict[str, str]]:
        """Breadth-first distances and parents, nearest first. Unconnected nodes are left out."""
        distance, parent, queue = {self.start: 0}, {}, [self.start]
        for key in queue:
            if distance[key] >= depth:
                continue
            for other in self.next_of(key):
                if other not in distance:
                    distance[other], parent[other] = distance[key] + 1, key
                    queue.append(other)
        return distance, parent

    def has_missing_links(self, key: str) -> bool:
        """Octopai reports more links on this asset than the graph contains."""
        return (self.nodes[key].get(self._count_field) or 0) > len(self._next.get(key, ()))

    def edges_between(self, keys: set[str]) -> list[tuple[str, str]]:
        """Edges in data-flow order (from source to target)."""
        pairs = [(a, b) for a in keys for b in self.next_of(a) if b in keys]
        return pairs if self.direction == "downstream" else [(b, a) for a, b in pairs]


def path_to(key: str, parent: dict[str, str]) -> list[str]:
    path = [key]
    while path[-1] in parent:
        path.append(parent[path[-1]])
    return path[::-1]
