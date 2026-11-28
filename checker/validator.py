"""L3 SHACL 验证与诊断映射。

约束由静态 shapes 与 TBox 编译的动态 shapes 组成。报告结果通过 ``sh:sourceShape``
回查 shapes 图上的 ``rcp:diagnostic`` / ``rcp:diagnosticMessage``，再从 policy 目录
取码、级别与消息模板；不解析消息前缀，也不维护码正则或兼容回退。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rdflib import Graph, URIRef
from rdflib.namespace import RDF, SH

from .abox import kebab
from .diagnostics import DiagnosticError, Diagnostics, load_diagnostics
from .namespaces import RCP
from .shapes import build_shapes_graph


@dataclass(frozen=True)
class ShaclFinding:
    """一条 SHACL 违规：码、严重级别、违规节点与说明。"""

    code: str
    severity: str
    focus: str
    message: str


def _local(iri: Any) -> str:
    if iri is None:
        return ""
    text = str(iri)
    return text.rsplit("#", 1)[-1] if "#" in text else text


def _message_values(data_graph: Graph, result, source, focus) -> dict[str, Any]:
    values: dict[str, Any] = {"focus": _local(focus)}
    path = data_graph.value(source, SH.path) or data_graph.value(result, SH.resultPath)
    values["path"] = _local(path)
    for cls in data_graph.objects(focus, RDF.type):
        if isinstance(cls, URIRef) and (cls, RDF.type, RCP.Kind) in data_graph:
            values["kind_class"] = _local(cls)
            values["kind_name"] = kebab(_local(cls))
            break
    return values


def _findings_from_report(
    report: Graph,
    shapes_graph: Graph,
    data_graph: Graph,
    diagnostics: Diagnostics,
) -> list[ShaclFinding]:
    out: list[ShaclFinding] = []
    for result in report.subjects(RDF.type, SH.ValidationResult):
        focus = report.value(result, SH.focusNode)
        source = report.value(result, SH.sourceShape)
        if source is None:
            raise DiagnosticError("SHACL 报告缺 sh:sourceShape，无法反查诊断")
        diagnostic = shapes_graph.value(source, RCP.diagnostic)
        if not isinstance(diagnostic, URIRef):
            raise DiagnosticError(f"SHACL sourceShape {source} 的诊断关联不是 IRI")
        item = diagnostics[diagnostic]
        message = shapes_graph.value(source, RCP.diagnosticMessage) or item.default_message
        if not isinstance(message, URIRef):
            raise DiagnosticError(f"诊断 {item.code} 没有可用的消息模板")
        if diagnostics.message(message).diagnostic != item.node:
            raise DiagnosticError(f"诊断 {item.code} 的 shape 消息指向了别的诊断")
        out.append(
            ShaclFinding(
                code=item.code,
                severity=item.severity,
                focus=_local(focus),
                message=diagnostics.format_message(
                    message, **_message_values(data_graph, result, source, focus)
                ),
            )
        )
    return out


def validate_all(
    data_graph: Graph,
    shapes_path: Path,
    concepts: dict[str, Any],
    diagnostics: Diagnostics | None = None,
) -> tuple[bool, list[ShaclFinding]]:
    """静态 shapes + 动态 shapes 合并后的完整验证。"""
    from pyshacl import validate as _validate

    diagnostics = diagnostics or load_diagnostics(shapes_path.parent.parent)
    shapes_graph = Graph()
    shapes_graph.parse(shapes_path, format="turtle")
    shapes_graph += build_shapes_graph(concepts, diagnostics)
    conforms, report, _ = _validate(data_graph, shacl_graph=shapes_graph)
    return bool(conforms), _findings_from_report(report, shapes_graph, data_graph, diagnostics)
