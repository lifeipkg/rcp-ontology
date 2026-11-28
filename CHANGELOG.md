# Changelog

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
