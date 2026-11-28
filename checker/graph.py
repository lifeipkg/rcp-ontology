"""分域依赖图算法。

边不再是单一 ``depends_on``：登记可以写 ``relations: {calls: [...], queries: [...]}``，
每条关系所属的图由 ``ontology/tbox/relations.ttl`` 声明（关系层真源）。本模块按图名构造
邻接表，环检测与可达性只在参与可达性的图上计算。

为什么必须分域：把部署、数据血缘混进调用图，E108 会把"合法的双向引用"判成环，E110 会
把"不参与调用的基座"判成不可达。分域不是洁癖，是判据正确性前提。

图算法统一用 networkx（Johnson 找环、BFS 闭包），不手写 DFS：

    nx.descendants / nx.ancestors / nx.simple_cycles / nx.in_degree

libraries 不入图：它们被编译期依赖，不参与运行时探活与降级。

本模块是纯函数集合，不读文件、不做判定、不产生 Finding——判定与措辞留在
checks 层，这里只回答图上的事实问题（谁依赖谁、有没有环、谁不可达）。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import networkx as nx

from .relations import service_relations

# 缺省图名。旧调用 ``build_graph(registry)`` 等价于只看调用图（原语义）。
CALL_GRAPH = "call"


def _graph_of_edge(relations: dict[str, Any] | None, name: str) -> str | None:
    """一条边属于哪张图。未声明的关系返回 None（由 E116 报告，不进任何图）。"""
    if relations is None:
        return CALL_GRAPH if name == "calls" else None
    spec = relations.get("relations", {}).get(name)
    return spec.get("graph") if spec else None


def build_graph(
    registry: dict[str, Any],
    relations: dict[str, Any] | None = None,
    graph_name: str = CALL_GRAPH,
) -> dict[str, list[str]]:
    """构造某一域图的邻接表。

    graph_name 决定收哪些边：只有该图上的关系进邻接表。指向未登记节点的边被丢弃
    （由 E105 单独报），避免图算法对悬空引用做二次判定。
    """
    services = [s for s in registry.get("services", []) if s.get("name")]
    known = {s["name"] for s in services}
    graph = nx.DiGraph()
    graph.add_nodes_from(known)
    for service in services:
        for rel, targets in service_relations(service).items():
            if _graph_of_edge(relations, rel) != graph_name:
                continue
            graph.add_edges_from((service["name"], target) for target in targets if target in known)
    return {name: list(graph.successors(name)) for name in graph.nodes}


def build_graphs(
    registry: dict[str, Any],
    relations: dict[str, Any] | None = None,
) -> dict[str, dict[str, list[str]]]:
    """按声明构造全部图。未在 relations.ttl 声明的关系不产生图。"""
    names = set(relations.get("graphs", {})) if relations else {CALL_GRAPH}
    return {name: build_graph(registry, relations, name) for name in sorted(names)}


def _as_digraph(graph: dict[str, list[str]]) -> nx.DiGraph:
    digraph = nx.DiGraph()
    digraph.add_nodes_from(graph)
    digraph.add_edges_from(
        (source, target) for source, targets in graph.items() for target in targets
    )
    return digraph


def in_degrees(graph: dict[str, list[str]]) -> dict[str, int]:
    """统计入度：有多少个服务依赖它。"""
    return dict(_as_digraph(graph).in_degree())


def reachable_from(graph: dict[str, list[str]], start: str) -> set[str]:
    """从 start 出发可达的所有节点（不含 start 自身，除非成环回到它）。"""
    if start not in graph:
        return set()
    return nx.descendants(_as_digraph(graph), start)


def dependencies_of(graph: dict[str, list[str]], name: str) -> set[str]:
    """正向闭包：它（间接）依赖谁。"""
    return reachable_from(graph, name)


def dependents_of(graph: dict[str, list[str]], name: str) -> set[str]:
    """反向闭包：谁（间接）依赖它。改它的契约会波及这些人。"""
    if name not in graph:
        return set()
    return nx.ancestors(_as_digraph(graph), name)


def find_cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    """返回去重后的简单环列表（Johnson 算法）。

    每个环表示为一串节点，隐含"末节点指回首节点"；旋转到字典序最小的起点后去重，
    保证同一环只报一次。
    """
    cycles = {tuple(_canonical(cycle)) for cycle in nx.simple_cycles(_as_digraph(graph))}
    return sorted(list(cycle) for cycle in cycles)


def _canonical(cycle: list[str]) -> list[str]:
    """把环旋转到最小节点开头，便于去重。"""
    if not cycle:
        return cycle
    pivot = cycle.index(min(cycle))
    return cycle[pivot:] + cycle[:pivot]


def unreachable_from(graph: dict[str, list[str]], entries: Iterable[str]) -> set[str]:
    """从任一入口出发都到不了的节点。"""
    digraph = _as_digraph(graph)
    reachable = {entry for entry in entries if entry in digraph}
    for entry in list(reachable):
        reachable |= nx.descendants(digraph, entry)
    return set(digraph) - reachable
