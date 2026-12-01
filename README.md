# 供需匹配复核接口（S3-MATCH-029 / 订单 2051）

面向「供需匹配」环节的复核接口：列出一次匹配运行（match run）的候选企业及其分项得分、
惩罚与理由，并支持对单条候选执行 **采纳（adopt）**、**不合适（reject）**、**稍后（later）**。
采纳后生成商机并推动需求条目进入「员工跟进」，不触发任何对外联系；驳回原因落库后，
同一需求再次运行匹配时该组合被硬过滤排除。

技术栈：Python 3.11+、FastAPI、SQLAlchemy 2.0、Alembic、Pydantic 2。
默认测试跑进程内 SQLite，不需要任何外部服务；同一套用例可在 PostgreSQL 16 上复跑（见第 7 节）。

## 1. 端点一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/match/runs/{run_id}/candidates` | 候选列表：分项得分、惩罚、理由、复核状态 |
| POST | `/api/match/{match_id}/review` | 复核动作：adopt / reject / later |
| POST | `/api/match/runs` | 辅助端点：为需求重跑匹配，成功返回 201（AC3 的复现入口，同时供调度侧调用） |
| GET | `/healthz` | 存活检查 |

## 2. 目录结构

```text
app/
  main.py                 应用工厂、统一错误封装、请求号中间件
  config.py               环境变量配置（前缀 MATCH_）
  db.py                   engine / session / get_db 依赖
  models.py               9 张业务表（统一台账字段）
  schemas.py              请求与响应模型（时间序列化为 UTC）
  errors.py               AppError 与统一错误信封
  deps.py                 S5-GW / S2-AUDIT 客户端工厂（替换点）
  routers/match.py        三个业务端点
  services/matching.py    确定性打分与驳回硬过滤
  services/review.py      复核状态机、权限与事务
  integrations/gw_queue.py  S5-GW AI 复核队列接口桩
  integrations/audit.py     S2-AUDIT 审计日志接口桩
alembic/                  迁移脚本（0001_match_review）
tests/                    36 条用例，覆盖 4 条 AC 与边界
scripts/check_pg16.py     可选：PostgreSQL 16 上的迁移与全量用例验证
docs/openapi-match-review.yaml  两个端点的 OpenAPI 3.1 片段
docs/checks/              实跑日志与 AC 状态表
```

## 3. 安装

```bash
python -m pip install -r requirements.txt
```

运行期依赖：FastAPI、Uvicorn、SQLAlchemy、Alembic、Pydantic、pydantic-settings；
`psycopg` 只在连接 PostgreSQL 时需要。测试依赖：pytest、httpx。

## 4. 配置（全部来自环境变量，仓库不含任何密钥）

| 变量 | 必填 | 默认值 | 用途 |
| --- | --- | --- | --- |
| `MATCH_DATABASE_URL` | 否 | `sqlite+pysqlite:///./match_review.db` | 应用与 Alembic 共用的数据库连接串 |
| `MATCH_ALGORITHM_VERSION` | 否 | `match-mvp-1` | 写入每次匹配运行的算法版本号 |
| `MATCH_TEST_DB_URL` | 否 | 空（用进程内 SQLite） | 测试专用：指向真实 PostgreSQL 时改跑该类库 |
| `MATCH_TEST_SCHEMA` | 否 | `match_review_2051` | 测试专用：PostgreSQL 上使用的隔离 schema |

配置只在进程启动时读取一次；连接串、账号与口令不写入仓库、日志或测试夹具。

## 5. 初始化数据库与启动

```bash
python -m alembic upgrade head
python -m uvicorn app.main:app --port 8080
```

第一条命令按 `MATCH_DATABASE_URL` 建表（9 张业务表 + `alembic_version`），
第二条命令启动 HTTP 服务。服务本身不负责建表，表结构一律由迁移管理。

## 6. 鉴权约定

平台正式环境由网关完成登录并注入员工身份；本仓库用请求头 `X-Employee-Id`（员工 UUID）模拟该身份，
便于在无网关的环境复现权限规则：

- 复核人必须是**该需求负责的会员经理**，或**同组织、同站点的商机经理 / 主管**；
- 员工不存在、已停用、跨组织或跨站点 → `403 reviewer_not_authorized`（停用员工同样按 403 处理）；
- 为该需求触发重跑但不在同一组织站点 → `403 employee_not_authorized`；
- 请求头缺失、格式不是 UUID、员工未登记 → `401`；
- 未授权员工收到 403 时不会产生任何写操作（无商机、无审计、无队列回写）。

角色取值：`member_manager`（会员经理）、`business_manager`（商机经理）、`supervisor`（主管）。

## 7. 运行测试

默认路径（进程内 SQLite，一条命令，无需外部服务）：

```bash
python -m pytest -q
```

预期输出末行：`37 passed`。按文件分布：AC1 四条、AC2 七条、AC3 五条、AC4 七条、
候选列表六条、later 两条、请求契约五条、迁移一条。

可选：在真实 PostgreSQL 16 上复核迁移与全量用例（连接串只从环境变量读取，脚本不打印地址与口令）：

```bash
python scripts/check_pg16.py
```

脚本依次执行：建隔离 schema → `alembic upgrade head` → 校验 9 张表 → `pytest -q`。
默认测试路径不依赖该步骤，也不连接任何外部数据库。

## 8. 接口说明

### 8.1 候选列表

`GET /api/match/runs/{run_id}/candidates?status=pending&limit=50&offset=0`

- `status` 可选：`pending` / `adopted` / `rejected`；省略时返回该运行的全部候选；
- `limit` 1–200，默认 50；`offset` 默认 0；按 `total_score` 降序。

响应要点（完整结构见 OpenAPI 片段）：

```json
{
  "run_id": "…",
  "demand_id": "…",
  "demand_title": "示例需求：产线设备采购与现场安装",
  "demand_status": "matching",
  "total": 4,
  "returned": 4,
  "items": [
    {
      "match_id": "…",
      "enterprise": {"name": "示例丁公司", "industry": "装备制造", "scale_band": "大型", "region": "华北"},
      "breakdown": {"industry": 28, "scale": 19, "region": 9, "capability": 13, "timing": 8, "subtotal": 77},
      "penalty": {"points": 0, "reason": null},
      "total_score": 77,
      "reasons": ["行业方向一致，主营同为装备制造", "规模档位匹配（大型）", "服务区域覆盖华北", "能力标签命中 2 项", "近 90 天有可对接档期"],
      "review_status": "pending",
      "deferred_count": 0,
      "last_review": null
    }
  ]
}
```

分项权重固定为 industry 30、scale 20、region 15、capability 25、timing 10（合计 100）；
`total_score = subtotal - penalty.points`，惩罚命中时 `penalty.reason` 必有值。

### 8.2 复核动作

`POST /api/match/{match_id}/review`，请求头需带 `X-Employee-Id`。

```json
{"action": "reject", "reject_reason": "off_topic", "note": "行业方向不匹配"}
```

| action | 必填 | 效果 | 响应状态 |
| --- | --- | --- | --- |
| `adopt` | 无 | 生成商机：`origin=ai_match`、`party_a=需求方企业`、`party_b=候选企业`、`stage=staff_follow_up`；需求条目改为 `connecting`；候选状态 `adopted` | 200 |
| `reject` | `reject_reason`；`other` 时 `note` 必填 | 候选状态 `rejected`；该组合在后续重跑中被硬过滤；需求状态不变 | 200 |
| `later` | 无 | 候选保持 `pending`，`deferred_count` 加一，仍出现在待复核列表 | 200 |

`reject_reason` 取值：`off_topic`（不对口）、`bad_timing`（时机不对）、`already_cooperating`（已有合作）、`other`（其他）。

响应包含 `review_id`、`match_status`、`demand_status`、`opportunity`（仅 adopt 非空）、
`queue_record`（S5-GW 回写记录）、`audit_log`（S2-AUDIT 审计记录）与 `reviewed_at`（UTC）。

### 8.3 重跑匹配

`POST /api/match/runs`，请求体 `{"demand_id": "…"}`，同样要求 `X-Employee-Id`（同组织同站点的在职员工），成功返回 201。

返回新运行的 `run_id`、`candidate_count`、`excluded_count` 与被排除组合清单：

```json
{"run_id": "…", "demand_id": "…", "candidate_count": 3, "excluded_count": 1,
 "excluded_combinations": [{"demand_id": "…", "candidate_enterprise_id": "…", "reason": "rejected_previously"}]}
```

### 8.4 错误格式

所有错误统一为：

```json
{"error": {"code": "review_reject_reason_required", "message": "驳回必须选择原因…", "details": {"field": "reject_reason"}}}
```

| 状态 | code | 触发条件 |
| --- | --- | --- |
| 401 | `reviewer_identity_missing` / `reviewer_not_found` | 请求头缺失或非法；员工未登记或已删除 |
| 403 | `reviewer_not_authorized` / `employee_not_authorized` | 角色或组织站点不满足复核条件；员工停用；为该需求触发重跑但不在同一组织站点 |
| 404 | `match_run_not_found` / `match_candidate_not_found` / `demand_not_found` | 资源不存在或已软删除 |
| 409 | `match_already_reviewed` / `opportunity_exists` / `demand_closed` | 已采纳或已驳回后再次复核；重复生成商机；需求已关闭 |
| 422 | `review_reject_reason_required` / `review_note_required` / `reject_reason_not_allowed` / `request_validation_failed` | 驳回未选原因；other 未填 note；非驳回动作携带原因；枚举或字段不合法 |

## 9. 评分与硬过滤口径

- 打分是 `(demand_id, enterprise_id, 分项)` 的确定性哈希，同一组合重复运行结果一致；
  加权系数使分项落在权重区间内，合计不超过 100。
- 惩罚：哈希落入 0.78–0.93 记 8 分（近 6 个月 1 次报价超时），大于 0.93 记 12 分（近 12 个月 2 次接洽未响应），并写入 `penalty.reason`。
- 硬过滤：按**需求维度**汇总所有 `reject` 记录，重跑时排除这些企业；`adopt` 不参与过滤，
  `later` 不影响候选池。不同需求互不影响。
- 过滤**双锚定**：既看该需求下 `action=reject` 的复核记录，也看历史候选自身的 `review_status=rejected`，
  两者取并集；因此复核记录被改写或软删后，已驳回的组合不会重新出现在重跑结果里。
- 候选列表保留历史运行的驳回记录（`review_status=rejected`）以便追溯，只有**重跑**才体现过滤。

## 10. 与平台其他工单的对接点

两个外部依赖都以 Protocol + 本地接口桩实现，桩写入数据库表，因此测试无需网络；上线时只替换工厂函数。

| 依赖 | 接口 | 方法签名 | 替换位置 |
| --- | --- | --- | --- |
| S5-GW AI 复核队列 | `app.integrations.gw_queue.AiReviewQueuePort` | `write_back(request: QueueWriteRequest) -> QueueWriteResult` | `app.deps.get_ai_review_queue` |
| S2-AUDIT 审计日志 | `app.integrations.audit.AuditPort` | `record(event: AuditEvent) -> AuditRecordResult` | `app.deps.get_audit_recorder` |

`QueueWriteRequest` 字段：`candidate_id`、`review_id`、`event`（adopt / reject / later）、`org_id`、`site_id`、
`actor_id`、`payload`（含需求、运行、候选企业与原因）。`AuditEvent` 字段：`action`、`target_type`、
`target_id`、`org_id`、`site_id`、`actor_id`、`request_id`、`detail`。

接口桩与复核动作处于同一数据库事务：业务写入、队列回写、审计留痕要么全部提交，要么全部回滚。
接入真实 HTTP 客户端时，建议改为本地出站表 + 投递重试，以保持该一致性。

## 11. 数据模型

9 张业务表：`employees`、`enterprises`、`demands`、`match_runs`、`match_candidates`、`match_reviews`、
`opportunities`、`audit_logs`、`ai_review_queue_records`。每张表均含 `id`(UUID)、`org_id`、`site_id`、
`created_at`、`created_by`、`updated_at`、`deleted_at`（软删除）；金额字段以「分」存整数
（`opportunities.estimated_amount_cents`、`demands.budget_cents`）；所有时间以 UTC 存储，响应序列化为带 `Z` 的 ISO-8601。

## 12. 证据文件

| 文件 | 内容 |
| --- | --- |
| `docs/checks/ac-states.log` | 逐条 AC 的状态项、期望值、实测值与证据文件（含复核记录软删场景） |
| `docs/checks/pytest-sqlite.log` | 默认路径 `python -m pytest -q` 的原始输出 |
| `docs/checks/pg16-verify.log` | PostgreSQL 16 上的迁移输出与全量用例原始输出 |
| `docs/openapi-match-review.yaml` | 两个端点的 OpenAPI 3.1 片段 |

## 13. 验收标准对照

| AC | 要求 | 用例 |
| --- | --- | --- |
| AC1 | adopt 后生成商机且需求条目变为 connecting | `tests/test_ac1_adopt.py` 4 条 |
| AC2 | reject 未选原因，或选 other 未填 note，返回 422 | `tests/test_ac2_reject_validation.py` 7 条 |
| AC3 | 被 reject 的候选在重跑匹配时不再出现 | `tests/test_ac3_rerun_excludes_rejected.py` 5 条 |
| AC4 | 非授权员工复核返回 403 | `tests/test_ac4_permissions.py` 7 条 |

## 14. 已知边界与未做项

- 同一需求可以采纳多个候选，各自生成一条商机；已采纳或已驳回的候选再次复核返回 409。
- 需求状态为 `closed` 时任何复核动作返回 409。
- 未实现真实 S5-GW / S2-AUDIT 客户端（接口桩即对接点，见第 10 节），也未接入消息重试。
- 本单功能不涉及缓存与异步任务，未接入 Redis。
- 评分公式为可复现的规则打分，不包含向量召回；如需接入需在 `app/services/matching.py` 替换候选生成部分。
- 鉴权由请求头模拟平台网关；正式部署应移除该头并由网关注入可信号段。

## 15. 数据说明

仓库内所有企业、人员、需求与得分均为虚构示例数据（示例甲公司、示例乙公司、张示例、李示例等），
不含任何真实企业、个人信息与客户名称。
