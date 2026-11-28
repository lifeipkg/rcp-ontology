"""诊断目录单一真源、SHACL 关联与历史行为等价测试。"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from rdflib import Graph
from rdflib.namespace import SH

from checker.checks import check_declarations, check_shacl
from checker.cli import _extract_repo_at, _run_historical_check, main
from checker.diagnostics import (
    DiagnosticError,
    default_diagnostics,
    load_diagnostics,
    render_diagnostics_markdown,
    validate_diagnostic_usage,
)
from checker.loader import load_concepts, load_registry
from checker.namespaces import RCP
from checker.shapes import build_shapes_graph

ROOT = Path(__file__).resolve().parent.parent
CODE_RE = re.compile(r"(?:[EWS][0-9]{3}|RL-[0-9]{3})")


def _copy_ontology_with_warn_x999(root: Path, *, missing_port: bool = False) -> Path:
    shutil.copytree(ROOT / "ontology", root / "ontology")
    path = root / "ontology" / "policy" / "diagnostics.ttl"
    text = path.read_text(encoding="utf-8")
    text = text.replace(
        'rcp:code "E001" ; rcp:slug "service-required-fields" ;',
        'rcp:code "X999" ; rcp:slug "service-required-fields" ;',
        1,
    )
    text = text.replace(
        'rdfs:label "服务缺必填字段" ; rcp:severity "error" ; rcp:enforcedBy "python shacl" ;',
        'rdfs:label "服务缺必填字段" ; rcp:severity "warn" ; rcp:enforcedBy "python shacl" ;',
        1,
    )
    path.write_text(text, encoding="utf-8")
    if missing_port:
        services = root / "ontology" / "abox" / "services.ttl"
        text = services.read_text(encoding="utf-8")
        assert "    rcp:port 8085 ;\n" in text
        services.write_text(text.replace("    rcp:port 8085 ;\n", "", 1), encoding="utf-8")
    return root


def _write_catalog(
    root: Path, *, duplicate: bool = False, dead: bool = False, dead_message: bool = False
) -> Path:
    policy = root / "ontology" / "policy"
    policy.mkdir(parents=True)
    duplicate_block = (
        """
rcp:diagDuplicate a rcp:Diagnostic ;
    rcp:code "E001" ; rcp:slug "duplicate" ; rdfs:label "重复" ;
    rcp:severity "error" ; rcp:enforcedBy "python" ;
    rcp:defaultMessage rcp:msgDuplicate .
rcp:msgDuplicate a rcp:DiagnosticMessage ;
    rcp:messageFor rcp:diagDuplicate ; rcp:messageTemplate "重复" .
"""
        if duplicate
        else ""
    )
    dead_block = (
        """
rcp:diagDead a rcp:Diagnostic ;
    rcp:code "E999" ; rcp:slug "dead" ; rdfs:label "死码" ;
    rcp:severity "error" ; rcp:enforcedBy "python" ;
    rcp:defaultMessage rcp:msgDead .
rcp:msgDead a rcp:DiagnosticMessage ;
    rcp:messageFor rcp:diagDead ; rcp:messageTemplate "死码" .
"""
        if dead
        else ""
    )
    dead_message_block = (
        """
rcp:msgDeadMessage a rcp:DiagnosticMessage ;
    rcp:messageFor rcp:diagOne ; rcp:messageTemplate "死消息" .
"""
        if dead_message
        else ""
    )
    (policy / "diagnostics.ttl").write_text(
        """@prefix rcp: <https://risk-control.platform/ontology#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
rcp:diagOne a rcp:Diagnostic ;
    rcp:code "E001" ; rcp:slug "one" ; rdfs:label "一" ;
    rcp:severity "error" ; rcp:enforcedBy "python" ;
    rcp:defaultMessage rcp:msgOne .
rcp:msgOne a rcp:DiagnosticMessage ;
    rcp:messageFor rcp:diagOne ; rcp:messageTemplate "一" .
"""
        + duplicate_block
        + dead_block
        + dead_message_block,
        encoding="utf-8",
    )
    shapes = root / "ontology" / "shapes"
    shapes.mkdir(parents=True)
    (shapes / "core.ttl").write_text(
        """@prefix rcp: <https://risk-control.platform/ontology#> .
@prefix sh: <http://www.w3.org/ns/shacl#> .
rcp:Shape a sh:NodeShape ; sh:targetClass rcp:Service ;
    sh:property [ sh:path rcp:owner ; rcp:diagnostic rcp:diagOne ] .
""",
        encoding="utf-8",
    )
    return root


def test_catalog_has_all_active_codes_and_unique_semantics():
    catalog = default_diagnostics()
    items = list(catalog)
    assert len(items) == 34
    assert len({item.code for item in items}) == 34
    assert len({item.slug for item in items}) == 34
    assert len({item.node for item in items}) == 34
    assert all(item.label and item.enforced_by and item.severity for item in items)
    validate_diagnostic_usage(catalog)


def test_redlines_are_diagnostics_without_duplicate_catalog_entries():
    catalog = default_diagnostics()
    redlines = [item for item in catalog if item.redline]
    assert len(redlines) == 5
    assert all(item.code.startswith("RL-") for item in redlines)
    assert all(item.rule and item.rationale for item in redlines)
    assert catalog.by_via("kinds.requiresContract").code == "RL-006"


def test_python_contains_no_diagnostic_code_literals():
    codes = {item.code for item in default_diagnostics()}
    for path in sorted((ROOT / "checker").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert node.value not in codes, f"{path}:{node.lineno} 仍含诊断码字面量"
                assert CODE_RE.search(node.value) is None, (
                    f"{path}:{node.lineno} 仍含诊断码形态字符串"
                )


def test_shapes_link_diagnostics_without_message_prefixes():
    concepts = {
        "kinds": [
            {
                "name": "gateway",
                "must_be_external": True,
                "requires_port": True,
                "requires_contract": True,
                "allowed_depends_on_kinds": [],
            }
        ],
        "capabilities": [],
    }
    static = Graph().parse(ROOT / "ontology" / "shapes" / "core.ttl", format="turtle")
    dynamic = build_shapes_graph(concepts)
    assert not list(static.objects(None, SH.message))
    assert not list(dynamic.objects(None, SH.message))
    property_shapes = set(static.objects(None, SH.property)) | set(
        dynamic.objects(None, SH.property)
    )
    assert property_shapes
    assert all(
        (shape, RCP.diagnostic, None) in static or (shape, RCP.diagnostic, None) in dynamic
        for shape in property_shapes
    )
    codes = {item.code for item in default_diagnostics()}
    for message in default_diagnostics()._messages.values():
        assert not any(message.template.startswith(f"{code}:") for code in codes)


def test_docs_are_generated_and_idempotent(tmp_path: Path):
    expected = render_diagnostics_markdown(default_diagnostics())
    assert (ROOT / "DIAGNOSTICS.md").read_text(encoding="utf-8") == expected
    target = tmp_path / "DIAGNOSTICS.md"
    first = subprocess.run(
        [sys.executable, "-m", "checker", "docs", "--out", str(target)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert first.returncode == 0, first.stderr
    before = target.read_bytes()
    second = subprocess.run(
        [sys.executable, "-m", "checker", "docs", "--out", str(target)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert second.returncode == 0, second.stderr
    assert target.read_bytes() == before
    assert target.read_text(encoding="utf-8") == expected


def test_duplicate_code_is_rejected(tmp_path: Path):
    _write_catalog(tmp_path, duplicate=True)
    with pytest.raises(DiagnosticError, match="code 重复"):
        load_diagnostics(tmp_path)


def test_dead_code_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _write_catalog(tmp_path, dead=True)
    catalog = load_diagnostics(tmp_path)
    monkeypatch.setattr("checker.diagnostics._semantic_references", lambda: (set(), set()))
    with pytest.raises(DiagnosticError, match="死码"):
        validate_diagnostic_usage(catalog)


def test_shape_reference_must_resolve(tmp_path: Path):
    _write_catalog(tmp_path)
    path = tmp_path / "ontology" / "shapes" / "core.ttl"
    path.write_text(path.read_text(encoding="utf-8").replace("rcp:diagOne", "rcp:diagGhost"))
    with pytest.raises(DiagnosticError, match="未登记诊断"):
        validate_diagnostic_usage(load_diagnostics(tmp_path))


def test_message_placeholders_are_checked():
    with pytest.raises(DiagnosticError, match="占位符"):
        default_diagnostics().finding(RCP.diagServiceRequiredFields)


def test_missing_catalog_is_rejected_instead_of_using_package_fallback(tmp_path: Path):
    policy = tmp_path / "ontology" / "policy"
    policy.mkdir(parents=True)
    (policy / "redlines.ttl").write_text(
        "@prefix rcp: <https://risk-control.platform/ontology#> .\n"
        "rcp:RL-001 a rcp:Redline ; rcp:redlineId 'RL-001' .\n",
        encoding="utf-8",
    )
    with pytest.raises(DiagnosticError, match="缺少 rcp:Diagnostic"):
        load_diagnostics(tmp_path)
    with pytest.raises(DiagnosticError, match="缺少 rcp:Diagnostic"):
        check_declarations(tmp_path)


def test_dead_message_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _write_catalog(tmp_path, dead_message=True)
    catalog = load_diagnostics(tmp_path)
    monkeypatch.setattr("checker.diagnostics._semantic_references", lambda: (set(), set()))
    with pytest.raises(DiagnosticError, match="死消息"):
        validate_diagnostic_usage(catalog)


def test_explicit_message_must_belong_to_diagnostic():
    with pytest.raises(DiagnosticError, match="指向了别的诊断"):
        default_diagnostics().finding(
            RCP.diagCapabilityOwnerMissing,
            RCP.msgKindUndeclared,
            capability="iam.auth",
        )


def test_shape_message_must_belong_to_diagnostic(tmp_path: Path):
    shutil.copytree(ROOT / "ontology" / "policy", tmp_path / "ontology" / "policy")
    shutil.copytree(ROOT / "ontology" / "shapes", tmp_path / "ontology" / "shapes")
    path = tmp_path / "ontology" / "shapes" / "core.ttl"
    text = path.read_text(encoding="utf-8")
    assert "rcp:diagnosticMessage rcp:msgKindMustBeExternalMissing" in text
    path.write_text(
        text.replace(
            "rcp:diagnosticMessage rcp:msgKindMustBeExternalMissing",
            "rcp:diagnosticMessage rcp:msgKindUndeclared",
            1,
        ),
        encoding="utf-8",
    )
    with pytest.raises(DiagnosticError, match="消息与诊断不属于同一个码"):
        validate_diagnostic_usage(load_diagnostics(tmp_path))


def test_property_shape_without_diagnostic_is_rejected_before_validation(tmp_path: Path):
    ontology = tmp_path / "ontology"
    shutil.copytree(ROOT / "ontology", ontology)
    path = ontology / "shapes" / "core.ttl"
    text = path.read_text(encoding="utf-8")
    assert "        rcp:diagnostic rcp:diagArchitectureOwnerMissing ;\n" in text
    path.write_text(
        text.replace("        rcp:diagnostic rcp:diagArchitectureOwnerMissing ;\n", "", 1),
        encoding="utf-8",
    )
    with pytest.raises(DiagnosticError, match="必须且只能关联一个 rcp:diagnostic"):
        validate_diagnostic_usage(load_diagnostics(tmp_path))
    with pytest.raises(DiagnosticError, match="必须且只能关联一个 rcp:diagnostic"):
        check_shacl(
            load_registry(tmp_path),
            load_concepts(tmp_path),
            None,
            ontology_root=tmp_path,
        )
    assert main(["shacl", "--ontology", str(tmp_path), "--json"]) == 2


def test_property_shape_rejects_multiple_diagnostic_links(tmp_path: Path):
    shutil.copytree(ROOT / "ontology" / "policy", tmp_path / "ontology" / "policy")
    shutil.copytree(ROOT / "ontology" / "shapes", tmp_path / "ontology" / "shapes")
    path = tmp_path / "ontology" / "shapes" / "core.ttl"
    text = path.read_text(encoding="utf-8")
    text = text.replace(
        "        rcp:diagnostic rcp:diagArchitectureOwnerMissing ;\n",
        "        rcp:diagnostic rcp:diagArchitectureOwnerMissing, rcp:diagKindUndeclared ;\n",
        1,
    )
    path.write_text(text, encoding="utf-8")
    with pytest.raises(DiagnosticError, match="必须且只能关联一个 rcp:diagnostic"):
        validate_diagnostic_usage(load_diagnostics(tmp_path))


def test_property_shape_rejects_multiple_message_links(tmp_path: Path):
    shutil.copytree(ROOT / "ontology" / "policy", tmp_path / "ontology" / "policy")
    shutil.copytree(ROOT / "ontology" / "shapes", tmp_path / "ontology" / "shapes")
    path = tmp_path / "ontology" / "shapes" / "core.ttl"
    text = path.read_text(encoding="utf-8")
    text = text.replace(
        "        rcp:diagnosticMessage rcp:msgKindMustBeExternalMissing ;\n",
        "        rcp:diagnosticMessage rcp:msgKindMustBeExternalMissing, "
        "rcp:msgKindIsEntryMissing ;\n",
        1,
    )
    path.write_text(text, encoding="utf-8")
    with pytest.raises(DiagnosticError, match="只能关联一个 rcp:diagnosticMessage"):
        validate_diagnostic_usage(load_diagnostics(tmp_path))


def test_check_reads_target_shapes_not_package_shapes(tmp_path: Path):
    ontology = tmp_path / "ontology"
    shutil.copytree(ROOT / "ontology", ontology)
    services = ontology / "abox" / "services.ttl"
    services.write_text(
        services.read_text(encoding="utf-8")
        + "\nrcp:iam rcp:hasCapability rcp:ghost.capability .\n",
        encoding="utf-8",
    )
    assert "E202" in {f.code for f in check_declarations(tmp_path)}

    core = ontology / "shapes" / "core.ttl"
    text = core.read_text(encoding="utf-8")
    assert text.count("rcp:diagnostic rcp:diagCapabilityUndeclared") == 1
    text = text.replace(
        "rcp:diagnostic rcp:diagCapabilityUndeclared",
        "rcp:diagnostic rcp:diagDependencyTargetUnregistered",
        1,
    )
    # 保留 E202 的静态消费者，避免本测试被死码校验先行拦截；该 shape 不产生违规。
    text += """
rcp:KeepCapabilityDiagnosticShape a sh:NodeShape ;
    sh:targetClass rcp:Service ;
    sh:property [
        sh:path rcp:owner ; sh:minCount 1 ;
        rcp:diagnostic rcp:diagCapabilityUndeclared
    ] .
"""
    core.write_text(text, encoding="utf-8")
    codes = {f.code for f in check_declarations(tmp_path)}
    assert "E105" in codes
    assert "E202" not in codes


def test_check_shacl_direct_api_uses_target_catalog(tmp_path: Path):
    _copy_ontology_with_warn_x999(tmp_path, missing_port=True)
    findings = check_shacl(
        load_registry(tmp_path),
        load_concepts(tmp_path),
        None,
        ontology_root=tmp_path,
    )
    finding = next(f for f in findings if f.message.startswith("iam:"))
    assert (finding.code, finding.level) == ("X999", "warn")


def test_docs_uses_target_catalog(tmp_path: Path):
    _copy_ontology_with_warn_x999(tmp_path)
    target = tmp_path / "DIAGNOSTICS.md"
    assert main(["docs", "--ontology", str(tmp_path), "--out", str(target)]) == 0
    text = target.read_text(encoding="utf-8")
    assert "`X999`" in text
    assert "`E001`" not in text


def test_shacl_text_preserves_catalog_severity(tmp_path: Path, capsys):
    _copy_ontology_with_warn_x999(tmp_path, missing_port=True)
    assert main(["shacl", "--ontology", str(tmp_path)]) == 1
    assert "[WARN ] X999: iam:" in capsys.readouterr().out


def test_shacl_json_preserves_catalog_severity(tmp_path: Path, capsys):
    ontology = tmp_path / "ontology"
    shutil.copytree(ROOT / "ontology", ontology)
    services = ontology / "abox" / "services.ttl"
    text = services.read_text(encoding="utf-8")
    assert "    rcp:port 8085 ;\n" in text
    services.write_text(text.replace("    rcp:port 8085 ;\n", "", 1), encoding="utf-8")

    assert main(["shacl", "--ontology", str(tmp_path), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    finding = next(item for item in payload["findings"] if item["code"] == "E001")
    assert finding["severity"] == "error"
    assert finding["focus"] == "iam"


def test_same_violations_have_identical_historical_and_current_findings(tmp_path: Path):
    """同一缺 owner 与缺 port 违规在改前/改后必须逐字一致（覆盖 Python 与 SHACL）。"""
    mutated = tmp_path / "ontology"
    shutil.copytree(ROOT / "ontology", mutated)
    capabilities = mutated / "tbox" / "capabilities.ttl"
    text = capabilities.read_text(encoding="utf-8")
    old = 'rcp:definition "用户名口令登录、会话签发、令牌内省与吊销；令牌有效性只在 IAM 判定。" ;\n    rcp:implementedBy rcp:iam .'
    new = 'rcp:definition "用户名口令登录、会话签发、令牌内省与吊销；令牌有效性只在 IAM 判定。" .'
    assert old in text
    capabilities.write_text(text.replace(old, new, 1), encoding="utf-8")
    services = mutated / "abox" / "services.ttl"
    text = services.read_text(encoding="utf-8")
    assert "    rcp:port 8085 ;\n" in text
    services.write_text(text.replace("    rcp:port 8085 ;\n", "", 1), encoding="utf-8")

    # PR CI 的浅检出没有 origin/main；显式浅取 base main，本地沿用已有远程跟踪引用。
    baseline_ref = "origin/main"
    if os.getenv("GITHUB_EVENT_NAME") == "pull_request":
        fetched = subprocess.run(
            ["git", "-C", str(ROOT), "fetch", "--depth=1", "origin", "main"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if fetched.returncode != 0:
            raise RuntimeError(f"CI 基线 main 不可读: {fetched.stderr.strip()}")
        baseline_ref = "FETCH_HEAD"
    historical_root = _extract_repo_at(ROOT, baseline_ref)
    try:
        before = {
            f.code: (f.level, f.message)
            for f in _run_historical_check(historical_root, mutated)
            if f.code in {"E111", "E001"}
        }
    finally:
        shutil.rmtree(historical_root, ignore_errors=True)
    after = {
        f.code: (f.level, f.message)
        for f in check_declarations(mutated)
        if f.code in {"E111", "E001"}
    }
    assert (
        before
        == after
        == {
            "E001": ("error", "iam: 该种类服务必须有 port"),
            "E111": ("error", "能力 iam.auth 未声明 owner"),
        }
    )
