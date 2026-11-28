# 诊断目录（由 rcp-ontology 渲染，勿手改）

真源：`ontology/policy/diagnostics.ttl` 与 `ontology/policy/redlines.ttl`。
改码、语义、级别、执行器或消息后重跑 `python -m checker docs`。

| 码 | 语义键 | 判据 | 执行器 | 级别 |
|---|---|---|---|---|
| `E001` | `service-required-fields` | 服务缺必填字段 | python shacl | error |
| `E002` | `service-identity-conflict` | 服务名、repo 或端口冲突 | python | error |
| `E105` | `dependency-target-unregistered` | 依赖了未登记的服务 | python shacl | error |
| `E106` | `dependency-kind-not-allowed` | 依赖了种类规则不允许的种类 | shacl | error |
| `E107` | `repository-registration-mismatch` | 仓目录与登记不一致 | python | error |
| `E108` | `dependency-cycle` | 依赖成环 | python | error |
| `E109` | `service-without-dependents` | 非入口服务入度为 0 | python | warn |
| `E110` | `service-unreachable` | 服务从任何对外入口均不可达 | python | warn |
| `E111` | `capability-owner-missing` | 能力 owner 缺失或未登记 | python | error |
| `E112` | `capability-owner-mismatch` | 能力 owner 并未声明持有该能力 | python | error |
| `E113` | `kind-integrity` | TBox 内部悬空或缺少显式布尔属性 | shacl | error |
| `E114` | `capability-name-invalid` | 能力名不符合点分小写规范 | python | error |
| `E115` | `expected-state-invalid` | expected 预期状态声明不合法 | python | error |
| `E116` | `relation-undeclared` | 登记里的边使用了未声明的关系名 | python | error |
| `E117` | `relation-target-kind-invalid` | 边的目标种类不符合关系声明 | python | error |
| `E118` | `relation-graph-invalid` | 关系未声明所属图或引用了未声明的图 | python | error |
| `E119` | `ontology-header-invalid` | 本体头与事实脱节 | python | error |
| `E201` | `kind-undeclared` | 服务种类未在 TBox 声明 | shacl | error |
| `E202` | `capability-undeclared` | 能力未在 TBox 立名 | shacl | error |
| `E210` | `architecture-owner-missing` | 架构资产缺 owner | shacl | error |
| `E211` | `contract-asset-incomplete` | 契约资产缺 path 或 version | shacl | error |
| `E212` | `workload-environment-missing` | 工作负载未声明所属环境 | shacl | error |
| `E301` | `redline-spec-missing` | 红线声明但无 spec 规格 | python | error |
| `E302` | `redline-spec-invalid` | 红线的 spec 不合法 | python | error |
| `RL-002` | `external-entry-is-gateway` | 对外入口唯一 | shacl | error |
| `RL-004` | `ddl-only-via-dbops` | DDL 只能经 db-ops | python | error |
| `RL-005` | `business-data-only-via-dataway` | 业务读写只能经 dataway | python | error |
| `RL-006` | `service-must-register` | 服务必须登记并挂契约 | shacl python | error（告警变体 warn） |
| `RL-007` | `no-hardcoded-upstream` | 上游地址不得写死 | python | error（例外 warn） |
| `S001` | `workspace-incomplete` | 跨仓检查未完整执行 | python | info |
| `S002` | `relations-unavailable` | 关系层不可用，关系级判定未执行 | python | info |
| `S004` | `contracts-unavailable` | 未指定契约仓，契约文件存在性判定未执行 | python | info |
| `W306` | `expected-state-stale` | expected 声明与事实不符 | python | warn |
| `W307` | `enforced-relation-unused` | 关系标 enforced 但登记里零实例 | python | warn |
