# Changelog

## 4.1.0 — 2026-11-28

诊断码与语义彻底收拢到本体，CLI 稳定机器码保持不变。

### Added

- `ontology/policy/diagnostics.ttl`：诊断码、语义键、label、severity、enforcedBy 与消息模板
- `rcp:Diagnostic` / `rcp:DiagnosticMessage` 元模型；红线作为诊断子类，`redlineId` 是 `code` 的子属性
- `python -m checker docs` 与生成的 `DIAGNOSTICS.md`
- 诊断引用、重复码/语义键、默认消息与死码/死消息的启动机械校验

### Changed

- Python 只引用 `rcp:diagXxx` / `rcp:msgXxx` 语义 IRI，不再维护 E/W/S/RL 码字面量
- SHACL 通过 `rcp:diagnostic` / `rcp:diagnosticMessage` 关联诊断；移除消息前缀解析与回退
- 缺失诊断目录直接失败；`check` / `shacl` 均读取目标本体 shapes，不再回退包内约束
- `shacl` 文本与 JSON 输出保留目录 severity；消息关联校验拒绝跨诊断复用
- README 不再人工维护码表，改为链接生成文档
- 版本三元组与 `checker/_version.py` 同步升至 4.1.0

### Fixed

- RL-007 例外消息模板统一使用执行器提供的 `review_by` 占位符
- 非法扫描 spec 先产出 E302 并跳过执行，不再在扫描器中触发未捕获 `KeyError`
- 直接调用 `check_shacl(..., ontology_root=target)` 时装载目标诊断目录
- property shape 缺诊断、多诊断或多消息关联在启动阶段失败；SHACL 命令捕获映射错误

## 4.0.0 — 2026-11-28

按「没有实例的词汇不入库」裁剪本体，并把 Python 侧收敛到标准项目结构。

### Removed

- 零实例类：`Adr`、`QualityAttribute`、`Component`、`Tenant`、`Role`、`Permission`
- 零实例关系：`publishes`、`subscribes`、`migrates`、`exposes`、`consumes`、
  `depends_artifact`、`aligns_stack`、`routes_to`、`enforces`、`governed_by`、
  `waived_by`、`decides_on`、`supersedes`、`promises`
- 随之空掉的分域图：`contract`、`build`
- 未使用的数据属性：`java`、`springBoot`、`springCloud`、`springCloudAlibaba`、
  `mavenSurefire`、`server`、`discoveryGroup`、`decision`、`decidedOn`、`metric`、
  `targetValue`、`source`、`assert`、`sourceKind`、`internalHosts`
- 检查项 E213（ADR 形状）；S003（已无生产者的跳过码）
- `requirements.txt`（依赖改由 `pyproject.toml` 管理）；运行时依赖 PyYAML（已无使用）

### Added

- `pyproject.toml`（setuptools + Ruff + mypy + pytest 配置）与 `rcp-ontology` 控制台命令
- `python -m checker` 入口、`.pre-commit-config.yaml`、本 CHANGELOG
- CI 增加 Ruff 格式检查与 SHACL 验证，依赖缓存指向 `pyproject.toml`

### Changed

- 版本号单一来源：`checker/_version.py`，`pyproject.toml`、E119 与包元数据共用
- 图算法改用 networkx（`descendants` / `ancestors` / `simple_cycles` / `in_degree`）
- `pom.xml` 依赖抽取改用 `xml.etree.ElementTree`，不再用正则切 XML
- `include` / `allowPrefixes` / `allowKinds` / `denyValues` 的 TBox 类型修正为
  `owl:ObjectProperty` + `rdfs:range rdf:List`
- 异常处理收窄：关系层降级只捕获 `LoadError`，不再捕获所有异常
- README / AGENTS / CI 改为 `python -m checker` 与 `pip install -e ".[dev]"`
- 全部 Python 文件按 Ruff formatter 统一格式

### Fixed

- pytest 9 下 `python -m pytest` 无法导入 `checker`：`pyproject.toml` 显式设置
  `pythonpath = ["."]` 并限定 `pytest>=8,<10`
- `relations` 子命令只统计 `services`，导致 `hosted_on` / `deployed_to` /
  `in_namespace` / `includes` 被误报为零实例；改为统计完整 ABox 图
- `StackBaseline` / `ServiceDiscovery` 配置空白节点缺 `rdf:type`，仍表现为零实例类
- Windows（GBK locale）下历史检查器子进程按系统编码解码 UTF-8 输出，读取线程崩溃、
  `--baseline` 漂移对比报 `stdout=None`；子进程改为固定 UTF-8 编解码
