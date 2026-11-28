"""仓布局与部署清单级红线的机械检查。

执行参数（include / match / denyValues / allowPrefixes / scanPrefix / message 模板）
全部来自 policy/redlines.ttl 的 spec 声明，本模块只解释规则，不硬编码红线参数。
诊断码与严重级别由同一 policy 层的诊断目录提供。

边界：只做文本与结构判定，不解析 Java 语义、不连集群、不判断"能否运行"。
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from dataclasses import replace
from datetime import date
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from .diagnostics import Diagnostics
from .loader import Finding, LoadError
from .specs import RULE_SPEC_TYPES

# 遍历时跳过的目录：构建产物、依赖、VCS 元数据、worktree。
# 这是"基础设施"而非"规则参数"，对所有规则一致，故不放入 policy/redlines.ttl。
PRUNED_DIRS = {
    ".git",
    ".agents",
    ".idea",
    "target",
    "node_modules",
    "dist",
    "build",
    "__pycache__",
}

# go.mod 依赖抽取：require 单行与 require ( ... ) 块都覆盖。
# 模块路径须含域名点号与斜杠（github.com/jackc/pgx/v5），避免把 go 版本行、
# replace 指令或注释误当依赖。版本读到行尾，注释符号 // 之后丢弃。
GO_REQUIRE_LINE = re.compile(
    r"^\s*(?:require\s+)?([a-z0-9.\-]+\.[a-z]{2,}/[^\s]+)\s+(v[^\s]+)",
    re.M,
)


def is_worktree(path: Path) -> bool:
    """判断目录是不是某个仓的 worktree（而非独立检出）。

    机械判据：``.git`` 是文件且首行以 ``gitdir:`` 开头——这是 git worktree 与
    submodule 的布局，主仓的 ``.git`` 是目录。

    为什么必须排掉：worktree 目录名形如 ``rcp-ontology-team``，在只看目录名的
    检查里会被当成"未登记的仓"，而且其中的文件会被重复扫一遍，导致同一条红线
    报两次。worktree 的真实归属仓已在主检出里登记，不该单独计一次。
    """
    dot_git = path / ".git"
    if not dot_git.is_file():
        return False
    try:
        head = dot_git.read_text(encoding="utf-8", errors="ignore").lstrip()
    except OSError:
        return False
    return head.startswith("gitdir:")


def _walk(root: Path, suffixes: tuple[str, ...]) -> Iterator[Path]:
    """按后缀遍历，跳过 PRUNED_DIRS 与 worktree 目录。不跟随符号链接。"""
    if not root.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames if d not in PRUNED_DIRS and not is_worktree(Path(dirpath) / d)
        )
        for filename in sorted(filenames):
            if os.path.splitext(filename)[1] in suffixes:
                yield Path(dirpath) / filename


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _suffixes(spec: dict[str, Any]) -> tuple[str, ...]:
    """spec.include 形如 ["*.sql"]，转成 _walk 用的后缀元组 (".sql",)。"""
    return tuple(
        "." + p[2:]
        for p in (spec.get("include") or [])
        if isinstance(p, str) and p.startswith("*.")
    )


def _compile_match(spec: dict[str, Any]) -> re.Pattern[str]:
    flags = re.IGNORECASE if spec.get("case_insensitive") else 0
    return re.compile(spec["match"], flags)


def run_file_scan(
    spec: dict[str, Any],
    workspace: Path,
    redline_id: str,
) -> list[Finding]:
    """file-scan：按后缀遍历工作区，跳过允许前缀，正则命中即报。

    执行参数全部来自 spec：include / allow_prefixes / match / case_insensitive /
    message。message 支持 {rel} {matched} {allowed} 占位。
    """
    findings: list[Finding] = []
    pattern = _compile_match(spec)
    allowed = tuple(spec.get("allow_prefixes") or ())
    template = spec["message"]
    for path in _walk(workspace, _suffixes(spec)):
        rel = _rel(path, workspace)
        if allowed and rel.startswith(allowed):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        hit = pattern.search(text)
        if hit:
            matched = " ".join(hit.group(0).split())
            findings.append(
                Finding(
                    "error",
                    redline_id,
                    template.format(rel=rel, matched=matched, allowed=allowed),
                )
            )
    return findings


def _xml_local(tag: str) -> str:
    """去掉 XML 命名空间，只留元素本地名。"""
    return tag.rsplit("}", 1)[-1]


def _dependencies(pom_text: str) -> Iterator[tuple[str, str]]:
    """用 ElementTree 抽 Maven 依赖，不靠正则切 XML。"""
    try:
        root = ET.fromstring(pom_text)
    except ET.ParseError:
        return
    for dependency in (node for node in root.iter() if _xml_local(node.tag) == "dependency"):
        group, artifact = "", ""
        for child in dependency:
            name = _xml_local(child.tag)
            if name == "groupId":
                group = (child.text or "").strip()
            elif name == "artifactId":
                artifact = (child.text or "").strip()
        if group or artifact:
            yield group, artifact


def _go_requires(gomod_text: str) -> Iterator[tuple[str, str]]:
    """抽取 go.mod 的 require 项，返回 (模块路径, 版本)。

    只按文本结构判定，不调 go 工具链；require 单行与 require ( ... ) 块都覆盖。
    """
    for line in gomod_text.splitlines():
        line = line.split("//", 1)[0]
        hit = GO_REQUIRE_LINE.match(line)
        if hit:
            yield hit.group(1), hit.group(2)


def _registry_entries(filename: str, text: str) -> Iterator[tuple[str, str]]:
    """按清单文件名分派解析器；未知文件名不猜测，直接不产出条目。"""
    if filename == "pom.xml":
        yield from _dependencies(text)
    elif filename == "go.mod":
        yield from _go_requires(text)


def run_registry_scan(
    spec: dict[str, Any],
    workspace: Path,
    registry: dict[str, Any],
    redline_id: str,
) -> list[Finding]:
    """registry-scan：遍历登记的服务/库，读其依赖清单，命中 deny 即报。

    执行参数：include（仓内文件名列表）/ extract / deny_values / allow_kinds / message。
    include 支持多个文件名；pom.xml 走 Maven 依赖解析，go.mod 走 Go require 解析。
    message 支持 {repo} {name} {file} {group} {artifact} 占位。
    """
    findings: list[Finding] = []
    allowed_kinds = set(spec.get("allow_kinds") or [])
    deny = set(spec.get("deny_values") or [])
    filenames = list(spec["include"])
    template = spec["message"]

    allowed_repos = {
        service.get("repo")
        for service in registry.get("services", [])
        if service.get("kind") in allowed_kinds
    }
    targets: list[tuple[str, str]] = [
        (service.get("repo"), service.get("name"))
        for service in registry.get("services", [])
        if service.get("kind") not in allowed_kinds
    ]
    targets += [
        (library.get("repo"), library.get("name")) for library in registry.get("libraries", [])
    ]

    for repo, name in targets:
        if not repo or repo in allowed_repos:
            continue
        for filename in filenames:
            manifest = workspace / repo / filename
            if not manifest.is_file():
                # 清单不存在等于该语言不适用；仓缺失由构建暴露，不在此重复报。
                continue
            text = manifest.read_text(encoding="utf-8", errors="replace")
            for group, artifact in _registry_entries(filename, text):
                if group in deny:
                    findings.append(
                        Finding(
                            "error",
                            redline_id,
                            template.format(
                                repo=repo,
                                name=name,
                                file=filename,
                                group=group,
                                artifact=artifact,
                            ),
                        )
                    )
    return findings


def _match_exception(
    redline_id: str,
    rel: str,
    line: str,
    exceptions: Iterable[dict[str, Any]],
) -> dict[str, Any] | None:
    for exception in exceptions:
        if exception.get("redline") != redline_id:
            continue
        scope = str(exception.get("scope") or "")
        if scope and not (fnmatch(rel, scope) or rel.startswith(scope.rstrip("/") + "/")):
            continue
        pattern = exception.get("match")
        if pattern and not re.search(str(pattern), line):
            continue
        return exception
    return None


def _expired(exception: dict[str, Any], today: date) -> bool:
    raw = exception.get("review_by")
    if not raw:
        return False
    try:
        return date.fromisoformat(str(raw)) < today
    except ValueError:
        return False


def _brief(text: Any, limit: int = 48) -> str:
    flat = " ".join(str(text or "未说明").split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


def run_upstream_scan(
    spec: dict[str, Any],
    workspace: Path,
    registry: dict[str, Any],
    exceptions: Iterable[dict[str, Any]],
    redline_id: str,
    today: date | None = None,
) -> list[Finding]:
    """upstream-scan：扫 scan_prefix 下的清单，匹配 host:port，内部地址写死即报。

    登记例外降级为 warn（按 (文件, 例外) 聚合为一条），review_by 过期恢复为 error。
    执行参数：scan_prefix / include / match / message 模板。内部地址集合取自
    registry 中 ``external`` 为假的服名，规则文本不再重复声明。
    """
    findings: list[Finding] = []
    exceptions = [e for e in exceptions if e.get("redline") == redline_id]
    today = today or date.today()
    pattern = _compile_match(spec)
    internal = {
        service.get("name")
        for service in registry.get("services", [])
        if not service.get("external")
    }
    excepted: dict[tuple[str, int], dict[str, Any]] = {}

    t_unreg = spec["message"]
    t_expired = spec["message_expired"]
    t_excepted = spec["message_excepted"]

    root = workspace / str(spec.get("scan_prefix") or "").rstrip("/")
    for path in _walk(root, _suffixes(spec)):
        rel = _rel(path, workspace)
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            for match in pattern.finditer(line):
                host = match.group(1)
                if host not in internal:
                    continue
                url = match.group(0)
                exception = _match_exception(redline_id, rel, line, exceptions)
                if exception is None:
                    findings.append(
                        Finding(
                            "error",
                            redline_id,
                            t_unreg.format(rel=rel, lineno=lineno, url=url),
                        )
                    )
                elif _expired(exception, today):
                    findings.append(
                        Finding(
                            "error",
                            redline_id,
                            t_expired.format(
                                rel=rel,
                                lineno=lineno,
                                url=url,
                                review_by=exception.get("review_by"),
                            ),
                        )
                    )
                else:
                    key = (rel, id(exception))
                    entry = excepted.setdefault(key, {"exception": exception, "lines": []})
                    entry["lines"].append(lineno)

    for (rel, _), entry in sorted(excepted.items()):
        exception = entry["exception"]
        lines = entry["lines"]
        span = f"第 {lines[0]} 行" if len(lines) == 1 else f"{len(lines)} 处"
        findings.append(
            Finding(
                "warn",
                redline_id,
                t_excepted.format(
                    rel=rel,
                    span=span,
                    reason=_brief(exception.get("reason")),
                    owner=exception.get("owner", "未指定"),
                    review_by=exception.get("review_by", "未定"),
                ),
            )
        )
    return findings


def run_declared_scans(
    redlines: dict[str, Any],
    workspace: Path,
    registry: dict[str, Any],
    diagnostics: Diagnostics | None = None,
) -> list[Finding]:
    """按 policy 的 spec 声明执行三类扫描红线。

    每类 spec.type 对应一个解释器；新增一条已支持类型的红线只需在 redlines.ttl
    加声明。传入诊断目录时，码与严重级别也从目录落地，不在执行器里另写。
    """
    findings: list[Finding] = []
    exceptions = redlines.get("exceptions", [])
    for constraint in redlines.get("constraints", []):
        spec = constraint.get("spec")
        if not isinstance(spec, dict):
            continue
        redline_id = constraint.get("id") or "?"
        spec_type = spec.get("type")
        rule = RULE_SPEC_TYPES.get(str(spec_type))
        if rule is None:
            raise LoadError(f"红线 {redline_id} 的 spec.type 未知: {spec_type}")
        missing = [field for field in rule["required"] if field not in spec]
        if missing:
            raise LoadError(f"红线 {redline_id} 的执行 spec 缺必填字段: {', '.join(missing)}")
        emitted: list[Finding] = []
        if spec_type == "file-scan":
            emitted = run_file_scan(spec, workspace, redline_id)
        elif spec_type == "registry-scan":
            emitted = run_registry_scan(spec, workspace, registry, redline_id)
        elif spec_type == "upstream-scan":
            emitted = run_upstream_scan(spec, workspace, registry, exceptions, redline_id)
        if diagnostics is not None:
            diagnostic = diagnostics[constraint.get("name") or redline_id]
            findings += [
                replace(
                    finding,
                    level=(
                        diagnostic.severity_on_exception
                        or diagnostic.warning_severity
                        or diagnostic.severity
                    )
                    if finding.level == "warn"
                    else diagnostic.severity,
                )
                for finding in emitted
            ]
        else:
            findings += emitted
    return findings
