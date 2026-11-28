# AGENTS.md · rcp-ontology

本仓规则。工作区级流程见 `<工作区根>/AGENTS.md`。

## 本仓是什么

**声明层唯一真源** + 检查器。`ontology/` 下的四层 TTL 是全部事实，本仓不再从任何
别处读登记：契约仓只剩 OpenAPI 与共享 schema。

## 硬约束

1. **只有 TTL。** `ontology/` 下不放 YAML/JSON。真源格式一旦分裂，"唯一"就是口号。

2. **目录即层，别新建第五层。** `tbox/`（概念）→ `abox/`（实例）→ `policy/`（规则）
   → `shapes/`（约束）。新文件放对应层；依赖方向只允许 `abox → tbox`，不允许反向。
   装载顺序由目录与文件名决定，固定下来才能让同一份声明每次产出相同结论。
   新增或删除层内文件，必须同步 `tbox/schema.ttl` 本体头里的 `dcterms:hasPart`；发版时
   `owl:versionInfo` 与 `checker/_version.py` 的 `__version__` 一起改。版本号只有这一个
   来源，构建元数据与 E119 都读它。本体头是图的一部分，不许与磁盘脱节 —— E119 会逐条
   比对。别为它单独建文件：游离在图外的 TTL 没有 TTL 的作用，而且会和 `schema.ttl`
   里的那份重复声明同一身份。

3. **没有实例的词汇不入库。** 新增类或关系前先问：有没有真实实例、有没有执行器消费。
   两者都没有就是占位，不写；需要时随实例一起加回。删除词汇按语义化版本升 major，
   并在 `CHANGELOG.md` 记录。元模型（Service / Library / Kind / Capability / Term /
   RelationKind / Redline / 规格类型）不受此限，检查器语义依赖它们。

4. **概念变更必须先于实例。** 要新增服务种类或能力，先在 `tbox/` 立名并说明语义，
   再允许 `abox/` 登记对应实例；顺序反了就是"先上车后补票"，E201/E202 会红。

5. **检查器只报机械事实。** 不新增"看起来是否合理"的启发式判断；分数、置信度这类
   不可复核的东西不进检查结论。

6. **生成物不入库手改。** `SERVICES.md`、`CODEOWNERS` 都是渲染产物，
   改真源后重跑命令。

7. **关系先立名再使用，且必须落在一张图上。** 新增关系只改 `tbox/relations.ttl`：
   给 `rcp:RelationKind` 加一条、显式写 `rcp:graph`、`rcp:status`，参与可达性才加
   `rdfs:subPropertyOf rcp:dependsOn`。登记里出现未声明的关系名即 E116；关系不落在
   已声明的图上即 E118。**不要在 Python 里硬编码关系名** —— `service_relations` 是
   唯一的规范化入口。

8. **复数参数写 RDF 列表。** `rcp:include ( "*.sql" )` 而不是 `rcp:include "*.sql"`。
   装载器按图结构决定"单值还是列表"，一旦写成单值，消费者遍历时会逐字符匹配 ——
   不报错，但永远不命中。

## 验证

```bash
python -m pip install -e ".[dev]"
python -m ruff check .
python -m mypy checker
python -m pytest -q
python -m checker check --contracts ../rcp-contracts -w ..
```

反向用例必须覆盖每条红线：新增一条 rule 就要配一条反例测试，否则规则等于没验证过。
`tests/test_policy.py` 额外守着一条容易静默失败的路径 —— Turtle 里的正则转义。
