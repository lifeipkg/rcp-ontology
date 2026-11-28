"""诊断目录装载与消费。

码、语义、严重级别、执行器和消息模板都来自 ``ontology/policy/``。本模块只提供
按语义 IRI 查找、格式化与发射 Finding 的机械能力，不认识任何具体诊断码。
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from rdflib import Graph, URIRef
from rdflib.namespace import RDF, RDFS, SH
from rdflib.term import Node

from . import loader
from .loader import Finding, LoadError, parse_layer
from .namespaces import RCP

__all__ = [
    "Diagnostic",
    "DiagnosticError",
    "DiagnosticMessage",
    "Diagnostics",
    "default_diagnostics",
    "load_diagnostics",
    "render_diagnostics_markdown",
    "validate_diagnostic_usage",
]


class DiagnosticError(LoadError):
    """诊断目录不可用、引用悬空或消息模板无法格式化。"""


@dataclass(frozen=True)
class DiagnosticMessage:
    node: URIRef
    diagnostic: URIRef
    template: str


@dataclass(frozen=True)
class Diagnostic:
    node: URIRef
    code: str
    slug: str
    label: str
    severity: str
    enforced_by: str
    default_message: URIRef | None
    severity_on_exception: str | None
    warning_severity: str | None
    rationale: str
    rule: str
    via: str | None
    redline: bool


class Diagnostics:
    """一份只读诊断目录快照。"""

    def __init__(
        self,
        diagnostics: dict[URIRef, Diagnostic],
        messages: dict[URIRef, DiagnosticMessage],
        *,
        source_root: Path,
    ) -> None:
        self._diagnostics = diagnostics
        self._messages = messages
        self.source_root = source_root
        self._by_code = {item.code: item for item in diagnostics.values()}
        self._by_slug = {item.slug: item for item in diagnostics.values()}
        self._by_via = {item.via: item for item in diagnostics.values() if item.via}

    def __iter__(self):
        return iter(sorted(self._diagnostics.values(), key=lambda item: item.code))

    def __getitem__(self, reference: URIRef | str) -> Diagnostic:
        item = self._diagnostics.get(reference) if isinstance(reference, URIRef) else None
        if item is None and isinstance(reference, str):
            item = self._by_code.get(reference) or self._by_slug.get(reference)
        if item is None:
            raise DiagnosticError(f"诊断引用未在 policy 中登记: {reference}")
        return item

    def message(self, reference: URIRef) -> DiagnosticMessage:
        try:
            return self._messages[reference]
        except KeyError as exc:
            raise DiagnosticError(f"诊断消息引用未在 policy 中登记: {reference}") from exc

    def by_via(self, via: str) -> Diagnostic:
        try:
            return self._by_via[via]
        except KeyError as exc:
            raise DiagnosticError(f"没有诊断声明 spec.via={via!r}") from exc

    def format_message(self, message: URIRef, **values: Any) -> str:
        template = self.message(message).template
        try:
            return template.format_map(values)
        except (KeyError, ValueError, IndexError) as exc:
            raise DiagnosticError(
                f"诊断消息 {message} 的占位符与事实值不匹配: {exc}；模板={template!r}"
            ) from exc

    def finding(
        self,
        diagnostic: URIRef | str,
        message: URIRef | None = None,
        *,
        level: str | None = None,
        scope: str = loader.SCOPE_DECLARATION,
        **values: Any,
    ) -> Finding:
        item = self[diagnostic]
        selected = message or item.default_message
        if selected is None:
            raise DiagnosticError(f"诊断 {item.code} 没有默认消息，必须显式选择消息")
        if self.message(selected).diagnostic != item.node:
            raise DiagnosticError(f"诊断 {item.code} 的消息指向了别的诊断: {selected}")
        return Finding(
            level or item.severity,
            item.code,
            self.format_message(selected, **values),
            scope,
        )


def _single(graph: Graph, node: Node, predicate: URIRef, field: str, *, required: bool = True):
    values = list(graph.objects(node, predicate))
    if len(values) > 1:
        raise DiagnosticError(f"{node} 的 {field} 有多个值（功能属性只允许一个）")
    if not values:
        if required:
            raise DiagnosticError(f"{node} 缺 {field}")
        return None
    return values[0]


def _parse_catalog(graph: Graph, source_root: Path) -> Diagnostics:
    messages: dict[URIRef, DiagnosticMessage] = {}
    for node in sorted(graph.subjects(RDF.type, RCP.DiagnosticMessage), key=str):
        if not isinstance(node, URIRef):
            raise DiagnosticError("诊断消息必须使用语义 IRI，不能是空白节点")
        diagnostic = _single(graph, node, RCP.messageFor, "rcp:messageFor")
        template = _single(graph, node, RCP.messageTemplate, "rcp:messageTemplate")
        if not isinstance(diagnostic, URIRef) or not isinstance(template, str):
            raise DiagnosticError(f"诊断消息 {node} 的关联或模板类型不合法")
        if node in messages:
            raise DiagnosticError(f"诊断消息 IRI 重复: {node}")
        messages[node] = DiagnosticMessage(node, diagnostic, str(template))

    redlines = set(graph.subjects(RDF.type, RCP.Redline))
    nodes = set(graph.subjects(RDF.type, RCP.Diagnostic)) | redlines
    diagnostics: dict[URIRef, Diagnostic] = {}
    for node in sorted(nodes, key=str):
        if not isinstance(node, URIRef):
            raise DiagnosticError("诊断必须使用语义 IRI，不能是空白节点")
        code = _single(graph, node, RCP.code, "rcp:code", required=False)
        if code is None:
            code = _single(graph, node, RCP.redlineId, "rcp:redlineId")
        slug = _single(graph, node, RCP.slug, "rcp:slug")
        label = _single(graph, node, RDFS.label, "rdfs:label")
        severity = _single(graph, node, RCP.severity, "rcp:severity")
        enforced_by = _single(graph, node, RCP.enforcedBy, "rcp:enforcedBy")
        default_message = _single(
            graph, node, RCP.defaultMessage, "rcp:defaultMessage", required=False
        )
        degraded = _single(
            graph, node, RCP.severityOnException, "rcp:severityOnException", required=False
        )
        warning = _single(graph, node, RCP.severityWarn, "rcp:severityWarn", required=False)
        if str(severity) not in {"error", "warn", "info"}:
            raise DiagnosticError(f"诊断 {node} 的 severity 不合法: {severity}")
        if degraded is not None and str(degraded) not in {"error", "warn", "info"}:
            raise DiagnosticError(f"诊断 {node} 的 severityOnException 不合法: {degraded}")
        if warning is not None and str(warning) not in {"error", "warn", "info"}:
            raise DiagnosticError(f"诊断 {node} 的 severityWarn 不合法: {warning}")
        if not str(slug) or not str(label) or not str(enforced_by):
            raise DiagnosticError(f"诊断 {node} 的 slug/label/enforcedBy 不能为空")
        is_redline = node in redlines
        if default_message is None and not is_redline:
            raise DiagnosticError(f"诊断 {node} 缺 rcp:defaultMessage")
        if default_message is not None:
            if not isinstance(default_message, URIRef) or default_message not in messages:
                raise DiagnosticError(f"诊断 {node} 的默认消息未登记: {default_message}")
            if messages[default_message].diagnostic != node:
                raise DiagnosticError(f"诊断 {node} 的默认消息指向了别的诊断")
        spec = graph.value(node, RCP.spec)
        via = graph.value(spec, RCP.via) if spec is not None else None
        diagnostics[node] = Diagnostic(
            node=node,
            code=str(code),
            slug=str(slug),
            label=str(label),
            severity=str(severity),
            enforced_by=str(enforced_by),
            default_message=default_message,
            severity_on_exception=str(degraded) if degraded is not None else None,
            warning_severity=str(warning) if warning is not None else None,
            rationale=str(graph.value(node, RCP.rationale) or ""),
            rule=str(graph.value(node, RCP.rule) or ""),
            via=str(via) if via is not None else None,
            redline=is_redline,
        )

    for message in messages.values():
        if message.diagnostic not in diagnostics:
            raise DiagnosticError(f"诊断消息 {message.node} 指向未登记诊断: {message.diagnostic}")

    catalog = Diagnostics(diagnostics, messages, source_root=source_root)
    for field, index in (("code", catalog._by_code), ("slug", catalog._by_slug)):
        if len(index) != len(diagnostics):
            duplicates = sorted(
                item.code if field == "code" else item.slug
                for item in diagnostics.values()
                if sum(
                    1
                    for other in diagnostics.values()
                    if (other.code if field == "code" else other.slug)
                    == (item.code if field == "code" else item.slug)
                )
                > 1
            )
            raise DiagnosticError(f"诊断 {field} 重复: {', '.join(duplicates)}")
    if len(catalog._by_via) != sum(1 for item in diagnostics.values() if item.via):
        raise DiagnosticError("诊断 spec.via 重复，无法唯一关联执行器")
    return catalog


def load_diagnostics(root: Path) -> Diagnostics:
    """从目标本体 policy 层装载；没有显式诊断目录即声明不可用。"""
    ontology_dir = loader.ontology_root(Path(root))
    graph, _ = parse_layer(root, loader.POLICY_DIR)
    if not any(graph.subjects(RDF.type, RCP.Diagnostic)):
        raise DiagnosticError(f"目标 {ontology_dir} 的 policy 层缺少 rcp:Diagnostic 诊断目录")
    return _parse_catalog(graph, ontology_dir.parent)


@lru_cache(maxsize=1)
def default_diagnostics() -> Diagnostics:
    """包内 TTL 的默认目录；供直接调用检查函数的单元测试与外部集成使用。"""
    return load_diagnostics(Path(__file__).resolve().parent.parent)


def _semantic_references() -> tuple[set[URIRef], set[URIRef]]:
    diagnostics: set[URIRef] = set()
    messages: set[URIRef] = set()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Attribute) or not isinstance(node.value, ast.Name):
                continue
            if node.value.id != "RCP":
                continue
            if node.attr.startswith("diag") and len(node.attr) > 4 and node.attr[4].isupper():
                diagnostics.add(RCP[node.attr])
            elif node.attr.startswith("msg") and len(node.attr) > 3 and node.attr[3].isupper():
                messages.add(RCP[node.attr])
    return diagnostics, messages


def validate_diagnostic_usage(catalog: Diagnostics) -> None:
    """机械核对 Python/shape 引用、默认消息与目录双向闭合。"""
    diagnostic_refs, message_refs = _semantic_references()
    try:
        shapes, _ = parse_layer(catalog.source_root, loader.SHAPES_DIR)
    except LoadError:
        shapes = Graph()
    for shape in shapes.objects(None, SH.property):
        if len(list(shapes.objects(shape, RCP.diagnostic))) != 1:
            raise DiagnosticError(f"property shape {shape} 必须且只能关联一个 rcp:diagnostic")
        if len(list(shapes.objects(shape, RCP.diagnosticMessage))) > 1:
            raise DiagnosticError(f"property shape {shape} 只能关联一个 rcp:diagnosticMessage")
    for shape, diagnostic in shapes.subject_objects(RCP.diagnostic):
        if not isinstance(diagnostic, URIRef) or diagnostic not in catalog._diagnostics:
            raise DiagnosticError(f"shape {shape} 引用未登记诊断: {diagnostic}")
        diagnostic_refs.add(diagnostic)
        for message in shapes.objects(shape, RCP.diagnosticMessage):
            if not isinstance(message, URIRef) or message not in catalog._messages:
                raise DiagnosticError(f"shape {shape} 引用未登记消息: {message}")
            if catalog._messages[message].diagnostic != diagnostic:
                raise DiagnosticError(f"shape {shape} 的消息与诊断不属于同一个码")
            message_refs.add(message)

    for reference in sorted(diagnostic_refs, key=str):
        if reference not in catalog._diagnostics:
            raise DiagnosticError(f"Python/shape 引用了未登记诊断: {reference}")
    for reference in sorted(message_refs, key=str):
        if reference not in catalog._messages:
            raise DiagnosticError(f"Python/shape 引用了未登记消息: {reference}")

    used_diagnostics = diagnostic_refs | {
        item.node for item in catalog._diagnostics.values() if item.redline
    }
    unused = [item for item in catalog if item.node not in used_diagnostics]
    if unused:
        raise DiagnosticError(
            "诊断目录存在无消费者的死码: "
            + ", ".join(f"{item.code}({item.slug})" for item in unused)
        )

    used_messages = message_refs | {
        item.default_message for item in catalog._diagnostics.values() if item.default_message
    }
    unused_messages = sorted(set(catalog._messages) - used_messages, key=str)
    if unused_messages:
        raise DiagnosticError(
            "诊断目录存在无消费者的死消息: " + ", ".join(map(str, unused_messages))
        )


def render_diagnostics_markdown(catalog: Diagnostics) -> str:
    """从诊断目录渲染唯一可读码表。"""
    lines = [
        "# 诊断目录（由 rcp-ontology 渲染，勿手改）",
        "",
        "真源：`ontology/policy/diagnostics.ttl` 与 `ontology/policy/redlines.ttl`。",
        "改码、语义、级别、执行器或消息后重跑 `python -m checker docs`。",
        "",
        "| 码 | 语义键 | 判据 | 执行器 | 级别 |",
        "|---|---|---|---|---|",
    ]
    for item in catalog:
        severity = item.severity
        if item.severity_on_exception:
            severity += f"（例外 {item.severity_on_exception}）"
        elif item.warning_severity:
            severity += f"（告警变体 {item.warning_severity}）"
        lines.append(
            f"| `{item.code}` | `{item.slug}` | {item.label} | {item.enforced_by} | {severity} |"
        )
    return "\n".join(lines) + "\n"
