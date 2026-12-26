"""Directed segment graph. Transitions encode legal turns in the demo subset."""

import json
import math
from dataclasses import dataclass
from pathlib import Path

import networkx as nx


def distance(a, b):
    # Fixed local projection in km, also used for the A* lower bound.
    return math.hypot((a[0] - b[0]) * 111.2, (a[1] - b[1]) * 69.5)


@dataclass(frozen=True)
class Edge:
    start: int
    end: int
    way: int
    km: float
    limit: int
    estimated: bool
    road: str
    shape: list


def allowed(a, b, rules):
    if a.start == b.end:
        return False
    for source, target, rule in rules:
        if source != a.way:
            continue
        if rule.startswith("only_") and target != b.way:
            return False
        if rule.startswith("no_") and target == b.way:
            if rule == "no_u_turn" and source == target:
                continue
            return False
    return True


class Network:
    def __init__(self, path=Path("data/processed/leipzig.json")):
        data = json.loads(path.read_text())
        self.edges = [Edge(*row) for row in data["edges"]]
        self.graph = nx.DiGraph()
        self.coords = {}
        self.out = {}
        for i, e in enumerate(self.edges):
            self.coords[e.start] = e.shape[0]
            self.coords[e.end] = e.shape[-1]
            self.out.setdefault(e.start, []).append(i)
            self.graph.add_node(i)
        for i, e in enumerate(self.edges):
            rules = data["restrictions"].get(str(e.end), [])
            for j in self.out.get(e.end, []):
                if allowed(e, self.edges[j], rules):
                    self.graph.add_edge(i, j)
        # Keep endpoints in the main mutually reachable street network.
        core = max(nx.strongly_connected_components(self.graph), key=len)
        self.nodes = sorted({self.edges[i].start for i in core})
        self.stations = sorted({self.snap(p) for p in data["stations"]})

    def snap(self, point):
        node = min(self.nodes, key=lambda n: distance(point, self.coords[n]))
        if distance(point, self.coords[node]) > 0.5:
            raise ValueError("No accessible demo junction within 500 m")
        return node
