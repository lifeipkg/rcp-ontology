"""一致性检查：登记（ABox）↔ 概念（TBox）↔ 契约层 ↔ 仓布局 ↔ 依赖图。

只做机械判定：结构完整性、红线约束、枚举逐字一致、DDL 与数据库驱动的落位、上游地址
是否写死、图的连通性、能力归属。诊断码、语义、级别与消息统一由 policy 目录提供；
本文件只按语义 IRI 发射结论，不维护码字面量。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

from . import graph as G
from . import loader
from .diagnostics import (
    Diagnostics,
    default_diagnostics,
    load_diagnostics,
    validate_diagnostic_usage,
)
from .layout import is_worktree, run_declared_scans
from .loader import (
    SCOPE_WORKSPACE,
    Finding,
    load_concepts,
    load_redlines,
    load_registry,
    load_relations,
)
from .namespaces import RCP
from .relations import (
    declared_names,
    iter_edges,
    kind_class,
    reachability_graphs,
)
from .specs import RULE_SPEC_TYPES

REQUIRED_SERVICE_FIELDS = ("name", "repo", "kind", "external", "owner", "capabilities")

# 服务 expected 预期状态声明的合法字段，用于区分有意无下游与漏登记依赖方。
# 声明真值标志必须配审计三要素。
EXPECTED_KEYS = ("no_dependents", "unreachable", "reason", "owner", "review_by")


def _kind_map(concepts: dict[str, list[dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    return {k["name"]: k for k in concepts["kinds"]}


def _load_relations_or_none(ontology_root: Path) -> dict[str, Any] | None:
    """读关系层真源；不可用返回 None，由 check_relations 明示未执行。"""
    try:
        return load_relations(ontology_root)
    except loader.LoadError:  # 声明不可用时降级为"未执行"，不伪装通过
        return None


def _kind_prop(
    concepts: dict[str, list[dict[str, Any]]] | None,
    kind: str | None,
    prop: str,
    default: bool,
) -> bool:
    """读 TBox 上某个 kind 的布尔属性。concepts 缺省时退回 default（兼容旧调用）。"""
    if concepts is None:
        return default
    rule = _kind_map(concepts).get(kind or "")
    if rule is None:
        return default
    return bool(rule.get(prop, default))


def check_registry_shape(
    registry: dict[str, Any], diagnostics: Diagnostics | None = None
) -> list[Finding]:
    """服务必填字段（键存在性）/ 重名、repo 重复、端口冲突。

    port 是否必填已由 SHACL（requires_port 动态 shape）承担；这里只查「键是否存在」——
    这是 SHACL 表达不了的信息（capabilities 空列表合法、键缺失与值为空在图里无法区分）。
    """
    diagnostics = diagnostics or default_diagnostics()
    findings: list[Finding] = []
    names: set[str] = set()
    repos: dict[str, str] = {}
    ports: dict[int, str] = {}
    for service in registry.get("services", []):
        name = service.get("name", "<未命名>")
        required = list(REQUIRED_SERVICE_FIELDS)
        missing = [f for f in required if f not in service]
        if missing:
            findings.append(
                diagnostics.finding(
                    RCP.diagServiceRequiredFields,
                    RCP.msgServiceRequiredFields,
                    name=name,
                    missing=", ".join(missing),
                )
            )

        if name in names:
            findings.append(
                diagnostics.finding(
                    RCP.diagServiceIdentityConflict,
                    RCP.msgServiceNameDuplicate,
                    name=name,
                )
            )
        names.add(name)

        repo = service.get("repo")
        if repo:
            if repo in repos:
                findings.append(
                    diagnostics.finding(
                        RCP.diagServiceIdentityConflict,
                        RCP.msgRepoDuplicate,
                        first=repos[repo],
                        name=name,
                        repo=repo,
                    )
                )
            repos[repo] = name

        port = service.get("port")
        if isinstance(port, int):
            if port in ports:
                findings.append(
                    diagnostics.finding(
                        RCP.diagServiceIdentityConflict,
                        RCP.msgPortConflict,
                        first=ports[port],
                        name=name,
                        port=port,
                    )
                )
            ports[port] = name
    return findings


def check_contracts_exist(
    contracts_root: Path | None,
    registry: dict[str, Any],
    concepts: dict[str, list[dict[str, Any]]] | None = None,
    diagnostics: Diagnostics | None = None,
) -> list[Finding]:
    """契约文件必须存在于磁盘。

    「必须挂契约」由 SHACL 的 requiresContract 动态 shape 承担；这里只判磁盘存在性。
    没给契约仓路径时无法判磁盘，输出跳过说明而不是静默通过。
    """
    diagnostics = diagnostics or default_diagnostics()
    if contracts_root is None:
        return [diagnostics.finding(RCP.diagContractsUnavailable)]
    contract_diagnostic = diagnostics.by_via("kinds.requiresContract")
    findings: list[Finding] = []
    for service in registry.get("services", []):
        name = service.get("name")
        contracts = service.get("contracts") or []
        if not _kind_prop(concepts, service.get("kind"), "requires_contract", True):
            if contracts:
                findings.append(
                    diagnostics.finding(
                        contract_diagnostic.node,
                        RCP.msgServiceContractForbidden,
                        level=contract_diagnostic.warning_severity,
                        name=name,
                        kind=service.get("kind"),
                    )
                )
            continue
        for rel in contracts:
            if not (contracts_root / rel).is_file():
                findings.append(
                    diagnostics.finding(
                        contract_diagnostic.node,
                        RCP.msgContractFileMissing,
                        name=name,
                        path=rel,
                    )
                )
    return findings


def check_rule_specs(
    redlines: dict[str, Any], diagnostics: Diagnostics | None = None
) -> list[Finding]:
    """红线元检查：无 spec 即纸面红线；type、字段或正则不合法即规格错误。"""
    diagnostics = diagnostics or default_diagnostics()
    findings: list[Finding] = []
    for constraint in redlines.get("constraints", []):
        redline_id = constraint.get("id", "?")
        spec = constraint.get("spec")
        if not isinstance(spec, dict):
            findings.append(
                diagnostics.finding(
                    RCP.diagRedlineSpecMissing,
                    redline_id=redline_id,
                )
            )
            continue

        spec_type = str(spec.get("type") or "")
        rule = RULE_SPEC_TYPES.get(spec_type)
        if rule is None:
            findings.append(
                diagnostics.finding(
                    RCP.diagRedlineSpecInvalid,
                    RCP.msgRedlineSpecTypeUnknown,
                    redline_id=redline_id,
                    spec_type=spec_type,
                    known=sorted(RULE_SPEC_TYPES),
                )
            )
            continue

        missing = [f for f in rule["required"] if f not in spec]
        if missing:
            findings.append(
                diagnostics.finding(
                    RCP.diagRedlineSpecInvalid,
                    RCP.msgRedlineSpecFieldsMissing,
                    redline_id=redline_id,
                    spec_type=spec_type,
                    missing=", ".join(missing),
                )
            )

        pattern = spec.get("match")
        if isinstance(pattern, str):
            try:
                re.compile(pattern)
            except re.error as exc:
                findings.append(
                    diagnostics.finding(
                        RCP.diagRedlineSpecInvalid,
                        RCP.msgRedlineSpecPatternInvalid,
                        redline_id=redline_id,
                        detail=exc,
                    )
                )
    return findings


CAPABILITY_NAME_RE = re.compile(r"^[a-z][a-z0-9]*(\.[a-z][a-z0-9]*)+$")


def check_capability_naming(
    concepts: dict[str, list[dict[str, Any]]], diagnostics: Diagnostics | None = None
) -> list[Finding]:
    """能力名必须点分小写；TBox 中能力名是 IRI local name，故留在 Python 轨。"""
    diagnostics = diagnostics or default_diagnostics()
    findings: list[Finding] = []
    for concept in concepts["capabilities"]:
        name = str(concept.get("name") or "")
        if not CAPABILITY_NAME_RE.match(name):
            findings.append(diagnostics.finding(RCP.diagCapabilityNameInvalid, name=name))
    return findings


def check_capability_ownership(
    registry: dict[str, Any],
    concepts: dict[str, list[dict[str, Any]]],
    diagnostics: Diagnostics | None = None,
) -> list[Finding]:
    """能力 owner 必须已登记，且必须真正声明持有该能力。"""
    diagnostics = diagnostics or default_diagnostics()
    findings: list[Finding] = []
    entities = {s.get("name"): s for s in registry.get("services", [])}
    entities.update({lib.get("name"): lib for lib in registry.get("libraries", [])})

    implementers: dict[str, set[str]] = {}
    for name, entity in entities.items():
        for cap in entity.get("capabilities") or []:
            implementers.setdefault(cap, set()).add(name)

    for concept in concepts["capabilities"]:
        cap = str(concept.get("name") or "")
        owner = concept.get("owner")
        if not owner:
            findings.append(
                diagnostics.finding(
                    RCP.diagCapabilityOwnerMissing,
                    RCP.msgCapabilityOwnerMissing,
                    capability=cap,
                )
            )
            continue
        if owner not in entities:
            findings.append(
                diagnostics.finding(
                    RCP.diagCapabilityOwnerMissing,
                    RCP.msgCapabilityOwnerUnregistered,
                    capability=cap,
                    owner=owner,
                )
            )
            continue
        holders = implementers.get(cap, set())
        if owner not in holders:
            findings.append(
                diagnostics.finding(
                    RCP.diagCapabilityOwnerMismatch,
                    capability=cap,
                    owner=owner,
                    holders=sorted(holders) or "无",
                )
            )
    return findings


def _expected_state(service: dict[str, Any]) -> dict[str, Any]:
    """取服务登记的 expected 预期状态声明（缺省空映射）。"""
    exp = service.get("expected")
    return exp if isinstance(exp, dict) else {}


def _expected_expired(expected: dict[str, Any], today: date) -> bool:
    """review_by 过期则声明失效（恢复告警）；无 review_by 或非法日期视为未过期。"""
    raw = expected.get("review_by")
    if not raw:
        return False
    try:
        return date.fromisoformat(str(raw)) < today
    except ValueError:
        return False


def check_expected_state(
    registry: dict[str, Any], diagnostics: Diagnostics | None = None
) -> list[Finding]:
    """expected 预期状态声明的形状与审计字段检查。"""
    diagnostics = diagnostics or default_diagnostics()
    findings: list[Finding] = []
    for service in registry.get("services", []):
        name = service.get("name", "<未命名>")
        if "expected" not in service:
            continue
        expected = service.get("expected")
        if not isinstance(expected, dict):
            findings.append(diagnostics.finding(RCP.diagExpectedStateInvalid, name=name))
            continue
        unknown = [k for k in expected if k not in EXPECTED_KEYS]
        if unknown:
            findings.append(
                diagnostics.finding(
                    RCP.diagExpectedStateInvalid,
                    RCP.msgExpectedUnknownField,
                    name=name,
                    unknown=", ".join(unknown),
                )
            )
        for flag in ("no_dependents", "unreachable"):
            if flag in expected and not isinstance(expected[flag], bool):
                findings.append(
                    diagnostics.finding(
                        RCP.diagExpectedStateInvalid,
                        RCP.msgExpectedFlagNotBoolean,
                        name=name,
                        flag=flag,
                    )
                )
        declares = bool(expected.get("no_dependents")) or bool(expected.get("unreachable"))
        if declares:
            for field in ("reason", "owner", "review_by"):
                if not expected.get(field):
                    findings.append(
                        diagnostics.finding(
                            RCP.diagExpectedStateInvalid,
                            RCP.msgExpectedAuditFieldMissing,
                            name=name,
                            field=field,
                        )
                    )
            if expected.get("review_by"):
                try:
                    date.fromisoformat(str(expected["review_by"]))
                except ValueError:
                    findings.append(
                        diagnostics.finding(
                            RCP.diagExpectedStateInvalid,
                            RCP.msgExpectedReviewDateInvalid,
                            name=name,
                            value=expected["review_by"],
                        )
                    )
    return findings


def check_relations(
    registry: dict[str, Any],
    relations: dict[str, Any] | None,
    concepts: dict[str, list[dict[str, Any]]] | None = None,
    diagnostics: Diagnostics | None = None,
) -> list[Finding]:
    """关系声明、端点种类与分域图检查。

    关系名与图名只能由 relations.ttl 声明。未登记目标与种类不符分开报告，避免同一
    关系边重复命中；非可达性图在这里补判目标登记，可达性图由 SHACL 承担。
    """
    diagnostics = diagnostics or default_diagnostics()
    findings: list[Finding] = []
    if relations is None:
        findings.append(diagnostics.finding(RCP.diagRelationsUnavailable))
        return findings

    declared = declared_names(relations)
    graphs = relations.get("graphs", {})
    reach = set(reachability_graphs(relations))

    for name, spec in sorted(relations.get("relations", {}).items()):
        graph_name = spec.get("graph")
        if not graph_name:
            findings.append(diagnostics.finding(RCP.diagRelationGraphInvalid, name=name))
        elif graph_name not in graphs:
            findings.append(
                diagnostics.finding(
                    RCP.diagRelationGraphInvalid,
                    RCP.msgRelationGraphUnknown,
                    name=name,
                    graph_name=graph_name,
                )
            )

    entities = {s.get("name"): s for s in registry.get("services", []) if s.get("name")}
    entities.update(
        {lib.get("name"): lib for lib in registry.get("libraries", []) if lib.get("name")}
    )

    unknown: dict[str, list[str]] = {}
    counts: Counter[str] = Counter()
    for source, rel, target in iter_edges(registry):
        counts[rel] += 1
        if rel not in declared:
            unknown.setdefault(rel, []).append(f"{source}→{target}")
            continue

        spec = relations["relations"][rel]
        in_reach = spec.get("graph") in reach
        # 只有把目标声明为服务的关系，才要求目标在 registry 里登记。表、契约、workload
        # 这些目标是词汇对象，不在 services/libraries 里，套用依赖登记规则会全是误报。
        requires_registered = "Service" in (spec.get("target_kinds") or [])
        if target not in entities:
            if requires_registered and not in_reach:
                findings.append(
                    diagnostics.finding(
                        RCP.diagDependencyTargetUnregistered,
                        RCP.msgRelationTargetUnregistered,
                        source=source,
                        rel=rel,
                        target=target,
                    )
                )
            continue

        allowed = spec.get("target_kinds") or []
        if allowed:
            # 库没有 kind：构建期依赖不是服务。rcp:Service 语义上只覆盖挂了 kind
            # 且非 meta 的已登记服务，否则"calls 指向库"会被误判为合法。
            target_kind = entities[target].get("kind")
            cls = kind_class(str(target_kind)) if target_kind else "Library"
            is_service = target_kind is not None and cls != "Meta"
            ok = cls in allowed or ("Service" in allowed and is_service)
            if not ok:
                findings.append(
                    diagnostics.finding(
                        RCP.diagRelationTargetKindInvalid,
                        source=source,
                        relation=rel,
                        target=target,
                        kind=target_kind or "库",
                        allowed=", ".join(allowed),
                    )
                )

    for rel, uses in sorted(unknown.items()):
        findings.append(
            diagnostics.finding(
                RCP.diagRelationUndeclared,
                name=rel,
                uses=", ".join(uses),
            )
        )

    for name, spec in sorted(relations.get("relations", {}).items()):
        if spec.get("status") == "enforced" and counts.get(name, 0) == 0:
            findings.append(diagnostics.finding(RCP.diagEnforcedRelationUnused, name=name))
    return findings


def check_dependency_graph(
    registry: dict[str, Any],
    concepts: dict[str, list[dict[str, Any]]],
    relations: dict[str, Any] | None = None,
    diagnostics: Diagnostics | None = None,
) -> list[Finding]:
    """分域图成环、入度与入口可达性检查。"""
    diagnostics = diagnostics or default_diagnostics()
    findings: list[Finding] = []
    graphs = G.build_graphs(registry, relations)
    kinds = _kind_map(concepts)

    for graph_name, adjacency in sorted(graphs.items()):
        if not any(adjacency.values()):
            continue
        for cycle in G.find_cycles(adjacency):
            findings.append(
                diagnostics.finding(
                    RCP.diagDependencyCycle,
                    graph_name=graph_name,
                    cycle=" → ".join(cycle + [cycle[0]]),
                )
            )

    reach = sorted(reachability_graphs(relations) & set(graphs)) if relations else []
    if reach:
        graph = {name: list(adj) for name, adj in graphs[reach[0]].items()}
        for extra in reach[1:]:
            for name, adj in graphs[extra].items():
                merged = graph.setdefault(name, [])
                merged.extend(t for t in adj if t not in merged)
    else:
        graph = G.build_graph(registry, relations, G.CALL_GRAPH)

    degrees = G.in_degrees(graph)
    services = {s.get("name"): s for s in registry.get("services", []) if s.get("name")}
    entries = [n for n, s in services.items() if bool(kinds.get(s.get("kind"), {}).get("is_entry"))]
    unreachable = G.unreachable_from(graph, entries)
    today = date.today()

    for name, service in sorted(services.items()):
        expected = _expected_state(service)
        degree = degrees.get(name, 0)
        kind = service.get("kind")
        is_entry = bool(kinds.get(kind, {}).get("is_entry"))

        # 声明与事实不符即过时（无论是否过期，过时声明都该移除）。
        if expected.get("no_dependents") and degree > 0:
            findings.append(
                diagnostics.finding(
                    RCP.diagExpectedStateStale,
                    RCP.msgExpectedNoDependentsStale,
                    name=name,
                    degree=degree,
                )
            )
        if expected.get("unreachable") and name not in unreachable:
            findings.append(
                diagnostics.finding(
                    RCP.diagExpectedStateStale,
                    RCP.msgExpectedUnreachableStale,
                    name=name,
                )
            )

        # 非入口且入度为 0；有效预期声明静默，否则告警。
        if (
            degree == 0
            and not is_entry
            and not (expected.get("no_dependents") and not _expected_expired(expected, today))
        ):
            findings.append(
                diagnostics.finding(
                    RCP.diagServiceWithoutDependents,
                    name=name,
                    kind=kind,
                )
            )

        # 从任何入口都不可达；有效预期声明静默，否则告警。
        if name in unreachable and not (
            expected.get("unreachable") and not _expected_expired(expected, today)
        ):
            findings.append(
                diagnostics.finding(
                    RCP.diagServiceUnreachable,
                    name=name,
                    entries=", ".join(sorted(entries)) or "无",
                )
            )
    return findings


def workspace_is_complete(workspace_root: Path, registry: dict[str, Any]) -> bool:
    """判断这是不是一个"多仓同时检出"的工作区。

    判据机械：workspace 下存在 >= 2 个已登记 repo 的目录。单仓 CI 里契约仓被
    checkout 到 .deps/ 下，只会命中 1 个，因此不会被误判为完整。
    """
    return _count_repos(workspace_root, registry) >= 2


def _count_repos(workspace_root: Path, registry: dict[str, Any]) -> int:
    if not workspace_root.is_dir():
        return 0
    repos = {s.get("repo") for s in registry.get("services", [])}
    repos |= {lib.get("repo") for lib in registry.get("libraries", [])}
    return sum(
        1 for p in workspace_root.iterdir() if p.is_dir() and p.name in repos and not is_worktree(p)
    )


def check_repo_registration(
    workspace_root: Path,
    registry: dict[str, Any],
    complete: bool,
    diagnostics: Diagnostics | None = None,
) -> list[Finding]:
    """仓目录与登记双向核对；缺失方向只在完整工作区判定。"""
    diagnostics = diagnostics or default_diagnostics()
    findings: list[Finding] = []
    if not workspace_root.is_dir():
        return findings

    repos = {s.get("repo") for s in registry.get("services", [])}
    repos |= {lib.get("repo") for lib in registry.get("libraries", [])}

    on_disk = {
        p.name
        for p in workspace_root.iterdir()
        if p.is_dir() and p.name.startswith("rcp-") and not is_worktree(p)
    }
    for name in sorted(on_disk - repos):
        findings.append(
            diagnostics.finding(
                RCP.diagRepositoryRegistrationMismatch,
                RCP.msgRepositoryUnregistered,
                name=name,
                scope=SCOPE_WORKSPACE,
            )
        )
    if complete:
        for name in sorted(repos - on_disk):
            findings.append(
                diagnostics.finding(
                    RCP.diagRepositoryRegistrationMismatch,
                    RCP.msgRepositoryMissing,
                    name=name,
                    scope=SCOPE_WORKSPACE,
                )
            )
    return findings


def check_shacl(
    registry: dict[str, Any],
    concepts: dict[str, list[dict[str, Any]]],
    relations: dict[str, Any] | None = None,
    diagnostics: Diagnostics | None = None,
    ontology_root: Path | None = None,
) -> list[Finding]:
    """用目标本体静态与动态 SHACL 验证导出图，并按 policy 目录映射诊断。"""
    from .exporter import build_rdf
    from .validator import validate_all

    source_root = (
        Path(ontology_root) if ontology_root is not None else Path(__file__).resolve().parent.parent
    )
    if diagnostics is None:
        diagnostics = (
            load_diagnostics(source_root) if ontology_root is not None else default_diagnostics()
        )
    validate_diagnostic_usage(diagnostics)
    shapes_path = loader.ontology_root(source_root) / loader.SHAPES_DIR / "core.ttl"
    graph = build_rdf(registry, concepts, relations)
    _, findings = validate_all(graph, shapes_path, concepts, diagnostics)
    return [
        Finding(f.severity, f.code, f"{f.focus}: {f.message}" if f.focus else f.message)
        for f in findings
    ]


def check_ontology_header(
    ontology_root: Path, diagnostics: Diagnostics | None = None
) -> list[Finding]:
    """本体头身份、版本与 hasPart 清单和磁盘事实的机械比对。"""
    diagnostics = diagnostics or default_diagnostics()
    try:
        header = loader.load_header(ontology_root)
    except loader.LoadError as exc:
        return [
            diagnostics.finding(
                RCP.diagOntologyHeaderInvalid,
                RCP.msgOntologyHeaderUnavailable,
                detail=exc,
            )
        ]

    if not header.get("iri"):
        return [diagnostics.finding(RCP.diagOntologyHeaderInvalid, RCP.msgOntologyHeaderMissing)]

    findings: list[Finding] = []
    version = header.get("version_info")

    if not version:
        findings.append(
            diagnostics.finding(
                RCP.diagOntologyHeaderInvalid,
                RCP.msgOntologyVersionMissing,
            )
        )
    elif version != loader.__version__:
        findings.append(
            diagnostics.finding(
                RCP.diagOntologyHeaderInvalid,
                RCP.msgOntologyVersionDrift,
                version=version,
                checker_version=loader.__version__,
            )
        )

    if not header.get("version_iri"):
        findings.append(
            diagnostics.finding(
                RCP.diagOntologyHeaderInvalid,
                RCP.msgOntologyVersionIriMissing,
            )
        )

    declared = set(header.get("parts") or [])
    if not declared:
        findings.append(
            diagnostics.finding(
                RCP.diagOntologyHeaderInvalid,
                RCP.msgOntologyPartsMissing,
            )
        )
        return findings

    base = loader.ontology_root(ontology_root)
    for part in sorted(declared):
        if not (base / part).is_file():
            findings.append(
                diagnostics.finding(
                    RCP.diagOntologyHeaderInvalid,
                    RCP.msgOntologyPartAbsent,
                    part=part,
                )
            )

    for layer in (loader.TBOX_DIR, loader.ABOX_DIR, loader.POLICY_DIR, loader.SHAPES_DIR):
        directory = base / layer
        if not directory.is_dir():
            continue  # 缺层目录由 load_* 抛 LoadError，不在此重复报
        for path in sorted(directory.glob("*.ttl")):
            relative = f"{layer}/{path.name}"
            if relative not in declared:
                findings.append(
                    diagnostics.finding(
                        RCP.diagOntologyHeaderInvalid,
                        RCP.msgOntologyPartOmitted,
                        part=relative,
                    )
                )
    return findings


def check_declarations(
    ontology_root: Path,
    contracts_root: Path | None = None,
    workspace_root: Path | None = None,
    diagnostics: Diagnostics | None = None,
) -> list[Finding]:
    """只跑声明层检查：登记/契约/红线/图/归属/SHACL，不碰工作区文件布局。"""
    diagnostics = diagnostics or load_diagnostics(ontology_root)
    validate_diagnostic_usage(diagnostics)
    registry = load_registry(ontology_root)
    concepts = load_concepts(ontology_root)
    redlines = load_redlines(ontology_root)
    relations = _load_relations_or_none(ontology_root)

    findings: list[Finding] = []
    findings += check_ontology_header(ontology_root, diagnostics)
    findings += check_rule_specs(redlines, diagnostics)
    findings += check_relations(registry, relations, concepts, diagnostics)
    findings += check_registry_shape(registry, diagnostics)
    findings += check_expected_state(registry, diagnostics)
    findings += check_contracts_exist(contracts_root, registry, concepts, diagnostics)
    findings += check_capability_naming(concepts, diagnostics)
    findings += check_capability_ownership(registry, concepts, diagnostics)
    findings += check_dependency_graph(registry, concepts, relations, diagnostics)
    findings += check_shacl(registry, concepts, relations, diagnostics, ontology_root)
    return findings


def finding_key(finding: Finding) -> tuple[str, str, str]:
    """Finding 的稳定标识，用于跨版本结论差集。"""
    return (finding.level, finding.code, finding.message)


def diff_findings(
    before: list[Finding],
    after: list[Finding],
) -> dict[str, list[tuple[str, str, str]]]:
    """两个 Finding 列表的结构化差集（架构熵）。

    返回 {"added": [...], "removed": [...]}，元素为 (level, code, message) 三元组，
    按字典序排序；重复结论按多重集计数（同一条结论新增两处 = 两次漂移）。
    """
    before_counts = Counter(finding_key(f) for f in before)
    after_counts = Counter(finding_key(f) for f in after)
    return {
        "added": sorted((after_counts - before_counts).elements()),
        "removed": sorted((before_counts - after_counts).elements()),
    }


def check_all(
    ontology_root: Path,
    contracts_root: Path | None = None,
    workspace_root: Path | None = None,
) -> list[Finding]:
    """跑全部检查（声明层 + 工作区文件布局层）。

    ontology_root: 本体仓根；contracts_root: 契约仓根（OpenAPI 与生成物）；
    workspace_root: 多仓工作区根（缺省取本体仓的父目录）。
    """
    workspace_root = Path(workspace_root or Path(ontology_root).resolve().parent)
    registry = load_registry(ontology_root)
    diagnostics = load_diagnostics(ontology_root)
    validate_diagnostic_usage(diagnostics)

    findings = check_declarations(ontology_root, contracts_root, workspace_root, diagnostics)
    spec_error_codes = {
        diagnostics[RCP.diagRedlineSpecMissing].code,
        diagnostics[RCP.diagRedlineSpecInvalid].code,
    }
    spec_is_executable = not any(f.code in spec_error_codes for f in findings)

    complete = workspace_is_complete(workspace_root, registry)

    workspace_findings: list[Finding] = []
    if spec_is_executable:
        workspace_findings += [
            replace(f, scope=SCOPE_WORKSPACE)
            for f in run_declared_scans(
                load_redlines(ontology_root), workspace_root, registry, diagnostics
            )
        ]
    workspace_findings += check_repo_registration(workspace_root, registry, complete, diagnostics)
    findings += workspace_findings

    if not complete:
        emitted = [f for f in workspace_findings if f.level in {"error", "warn"}]
        findings.append(
            diagnostics.finding(
                RCP.diagWorkspaceIncomplete,
                workspace=workspace_root,
                count=_count_repos(workspace_root, registry),
                emitted=len(emitted),
                scope=SCOPE_WORKSPACE,
            )
        )
    return findings
