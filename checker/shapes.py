"""L3 动态 shapes：把 TBox 的数据驱动约束编译成 SHACL。

白名单、external 方向、port/contract 是否必填来自每个 kind。生成的 shape 只挂
``rcp:diagnostic`` / ``rcp:diagnosticMessage`` 语义 IRI；码与消息正文仍只在 policy。
"""

from __future__ import annotations

from typing import Any

from rdflib import BNode, Graph, Literal
from rdflib.namespace import RDF, SH, XSD
from rdflib.term import Node

from .diagnostics import Diagnostics, default_diagnostics
from .exporter import kind_class
from .namespaces import RCP


def _rdf_list(g: Graph, items: list[Node]) -> Node:
    if not items:
        return RDF.nil
    head = BNode()
    cur: Node = head
    for i, item in enumerate(items):
        g.add((cur, RDF.first, item))
        rest: Node = BNode() if i < len(items) - 1 else RDF.nil
        g.add((cur, RDF.rest, rest))
        cur = rest
    return head


def _add_class_or(g: Graph, prop: Node, classes: list[Node]) -> None:
    """单个类用 sh:class；多个类用 sh:or，避免 pyshacl 把多个 class 当 AND。"""
    if len(classes) == 1:
        g.add((prop, SH["class"], classes[0]))
        return
    branches: list[Node] = []
    for cls in classes:
        branch = BNode()
        g.add((branch, SH["class"], cls))
        branches.append(branch)
    g.add((prop, SH["or"], _rdf_list(g, branches)))


def _add_depends_on_shapes(g: Graph, concepts: dict[str, Any], diagnostics: Diagnostics) -> None:
    """依赖种类必须在白名单内；未登记目标交给依赖登记约束，避免重复报。"""
    diagnostic = diagnostics[RCP.diagDependencyKindNotAllowed].node
    for kind in concepts["kinds"]:
        name = kind["name"]
        cls = kind_class(name)
        allowed = [kind_class(a) for a in kind.get("allowed_depends_on_kinds") or []]
        shape = RCP[f"Shape_{cls}_DependencyKinds"]
        g.add((shape, RDF.type, SH.NodeShape))
        g.add((shape, SH.targetClass, RCP[cls]))
        prop = BNode()
        g.add((shape, SH.property, prop))
        g.add((prop, SH.path, RCP.dependsOn))
        value_shape = BNode()
        g.add((value_shape, SH["class"], RCP.Service))
        if allowed:
            not_shape = BNode()
            _add_class_or(g, not_shape, [RCP[a] for a in allowed])
            g.add((value_shape, SH["not"], not_shape))
        g.add((prop, SH.qualifiedValueShape, value_shape))
        g.add((prop, SH.qualifiedMaxCount, Literal(0)))
        g.add((prop, RCP.diagnostic, diagnostic))


def _add_external_shapes(g: Graph, concepts: dict[str, Any], diagnostics: Diagnostics) -> None:
    """kind 的 mustBeExternal 决定服务必须/不得对外。"""
    diagnostic = diagnostics.by_via("kinds.mustBeExternal").node
    for kind in concepts["kinds"]:
        name = kind["name"]
        cls = kind_class(name)
        must_external = bool(kind.get("must_be_external"))
        shape = RCP[f"Shape_{cls}_ExternalDirection"]
        g.add((shape, RDF.type, SH.NodeShape))
        g.add((shape, SH.targetClass, RCP[cls]))
        prop = BNode()
        g.add((shape, SH.property, prop))
        g.add((prop, SH.path, RCP.external))
        g.add((prop, SH.hasValue, Literal(must_external, datatype=XSD.boolean)))
        g.add((prop, RCP.diagnostic, diagnostic))
        message = RCP.msgExternalEntryRequired if must_external else RCP.msgExternalEntryForbidden
        g.add((prop, RCP.diagnosticMessage, message))


def _add_port_shapes(g: Graph, concepts: dict[str, Any], diagnostics: Diagnostics) -> None:
    """requiresPort 的种类必须有 port。"""
    diagnostic = diagnostics[RCP.diagServiceRequiredFields].node
    for kind in concepts["kinds"]:
        if not kind.get("requires_port"):
            continue
        cls = kind_class(kind["name"])
        shape = RCP[f"Shape_{cls}_Port"]
        g.add((shape, RDF.type, SH.NodeShape))
        g.add((shape, SH.targetClass, RCP[cls]))
        prop = BNode()
        g.add((shape, SH.property, prop))
        g.add((prop, SH.path, RCP.port))
        g.add((prop, SH.minCount, Literal(1)))
        g.add((prop, RCP.diagnostic, diagnostic))
        g.add((prop, RCP.diagnosticMessage, RCP.msgServicePortRequired))


def _add_contract_shapes(g: Graph, concepts: dict[str, Any], diagnostics: Diagnostics) -> None:
    """requiresContract 的种类必须挂契约。"""
    diagnostic = diagnostics.by_via("kinds.requiresContract").node
    for kind in concepts["kinds"]:
        if not kind.get("requires_contract"):
            continue
        cls = kind_class(kind["name"])
        shape = RCP[f"Shape_{cls}_Contract"]
        g.add((shape, RDF.type, SH.NodeShape))
        g.add((shape, SH.targetClass, RCP[cls]))
        prop = BNode()
        g.add((shape, SH.property, prop))
        g.add((prop, SH.path, RCP.contract))
        g.add((prop, SH.minCount, Literal(1)))
        g.add((prop, RCP.diagnostic, diagnostic))


def build_shapes_graph(concepts: dict[str, Any], diagnostics: Diagnostics | None = None) -> Graph:
    """把 TBox 字典视图编译成数据驱动的 SHACL shapes 图。"""
    diagnostics = diagnostics or default_diagnostics()
    g = Graph()
    g.bind("sh", SH)
    g.bind("rcp", RCP)
    _add_depends_on_shapes(g, concepts, diagnostics)
    _add_external_shapes(g, concepts, diagnostics)
    _add_port_shapes(g, concepts, diagnostics)
    _add_contract_shapes(g, concepts, diagnostics)
    return g
