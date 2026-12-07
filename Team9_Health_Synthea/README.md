# Team 9 · Synthea 已导入的健康数据库

本机 MySQL 8.4.9，数据库 health_synthea_4e56caca，端口 33539。完整快照为 health_synthea.sql.gz。包中含原始官方 ZIP、建表与触发器、导入程序、六条查询、实测结果及 SQL 备份。

## 打开当前本地实例

```powershell
& 'C:\Program Files\MySQL\MySQL Server 8.4\bin\mysql.exe' "--defaults-file=$env:LOCALAPPDATA\MPCS53001-Team9-MySQL\client.ini" health_synthea_4e56caca
```

## 重建或恢复

在解压目录使用 MySQL 8.4 客户端，新建并选中一个空库。以下两种方法任选其一。

1. 恢复快照：用 gzip 解开 health_synthea.sql.gz，在空库的 MySQL 客户端执行 `SOURCE health_synthea.sql`。快照来自 Windows，服务器表名不区分大小写；为确保同一行为，在相同设置的 MySQL 实例恢复。
2. 从原始 CSV 重建：在空库按顺序 SOURCE 01_schema.sql、02_integrity.sql、03_sample.sql、04_volume_demo.sql、05_exceptions.sql。安装 Python 的 mysql-connector-python，在解压目录执行 `python import_synthea.py 库名 --defaults-file 客户端配置路径`。程序校验源 ZIP 的 SHA-256，整批导入在同一事务内完成，重复运行会在写入前停止。
3. 在任一方法完成后，执行 `python audit.py 库名 --defaults-file 客户端配置路径` 重新统计所有表、核查 CSV 行号和全部外键，并执行 06_queries.sql。audit.json 保存结果。verify.py 使用相同参数，并可用 --mysql 指定客户端完整路径。

## 导入映射

7 份 CSV 的每个业务行都保存源行号 SyntheaRow（从 1 起算，跳过表头）。所有患者、就诊、照护计划、医生保留源 UUID。疾病、用药、操作和照护计划均保留与原就诊的连接。每次关联核对源患者。源文件中能追溯到就诊医生；在项目角色字段中用该医生代作作者、指派者或执行者。主治医生按就诊次数最多的提供者推定，并列按 UUID 排序；PrimarySince 取该提供者首次相关就诊日期。

药物和操作 CSV 均无明确的治疗计划键。它们保留就诊关系，计划键允许 NULL。源中缺失的处方剂量、频次、协调员和计划目标指标也允许 NULL。Claim 与保险继续使用项目演示数据。既有的小样本和 500,000 行规模数据为独立的演示队列。两部分合计 500,004 条 Reading，均为生成数据。此次导入范围限于 Step 2 选取的七个文件，跑通的是 MySQL 路径。

[官方源文件](https://raw.githubusercontent.com/synthetichealth/synthea-sample-data/88f0535658d12b64c49ae52c9831b1104c0f48bd/downloads/latest/synthea_sample_data_csv_latest.zip) · [Synthea CSV 字段字典](https://github.com/synthetichealth/synthea/wiki/CSV-File-Data-Dictionary)

## 实测核对

| CSV | 源行数 | 业务行数 | 异常行数 |
|---|---:|---:|---:|
| providers.csv | 280 | 280 | 0 |
| patients.csv | 112 | 112 | 0 |
| encounters.csv | 7,548 | 7,548 | 0 |
| conditions.csv | 4,017 | 4,017 | 0 |
| careplans.csv | 406 | 406 | 0 |
| medications.csv | 6,468 | 6,465 | 3 |
| procedures.csv | 19,245 | 19,245 | 0 |

medications.csv 的数据行 5135–5137 均于 2021-11-07 开始，源结束日期为 2021-11-05。三条原始记录及原因完整存入 ImportException。

| 表或视图 | 行数 |
|---|---:|
| alert | 1 |
| careteammember | 2 |
| claim | 1 |
| clinician | 283 |
| contact | 1 |
| device | 2 |
| follows | 116 |
| goal | 2 |
| importexception | 3 |
| insurance | 2 |
| insuranceplan | 1 |
| metric | 2 |
| prescription | 6,466 |
| procedure | 19,246 |
| reading | 500,004 |
| review | 1 |
| treatmentplan | 407 |
| user | 114 |
| userhistory | 4,018 |
| visit | 7,549 |

40 个外键逐个按所有组成列执行反连接，孤立记录合计 0。verify.py 的 29 项回归检查全部通过。六条试跑查询的 SQL 在 06_queries.sql，每条的结果及列名在 audit.json。前三条查询 Synthea 队列，后三条复核 Step 1 的目标区间、随访缺口、预警到账单路径。后三条的返回记录来自演示队列。

## 与提交稿的对应

| John 指出的问题 | 本版处理 |
|---|---|
| ER 图的基数和可读性 | 下方按业务流程画图，一条线表示一个外键关系。双竖线端表示必须有一个，圆圈端允许零个，分叉端允许多个。 |
| 设备多次读同一指标 | Reading 用 (DeviceID, MetricCode, ObservedAt) 去重。精度为微秒，同一时刻可有不同指标。 |
| Goal 的指标引用 | Metric.MetricCode 是主键，Reading、Goal 和 TreatmentPlan 均引用它。 |
| 用户共享保险计划 | InsurancePlan 定义计划，Insurance 记录每个人的参保期，同一计划能覆盖多人。 |
| UserHistory 缺少用户 | 每条历史记录必须引用一位 User。 |
| TreatmentPlan 的指派与内容 | AssignedByClinicianID 指向指派人。Prescription、Procedure 关联计划时，由复合外键校验患者一致性。 |
| Claim 的保险关系 | Claim.InsuranceID 指向具体参保记录，复合外键保证投保人与处方患者一致。触发器检查账单日期。 |

16 张原稿关系中的 Follows 以视图提供。User 保存一位必填的主治医生及起始日期，CareTeamMember 保存其他团队成员。增加 Metric 和 InsurancePlan 后共 18 张实体及关联表、1 张导入异常表、1 个视图。少量重复的用户、指标和角色字段参与复合外键，让数据库可直接拒绝跨患者、跨指标和角色不符的引用。

### 监测与预警

```mermaid
erDiagram
    User ||--o{ Device : owns
    Device ||--o{ Reading : records
    Metric ||--o{ Reading : identifies
    User ||--o{ Goal : has
    Clinician ||--o{ Goal : sets
    Metric ||--o{ Goal : measures
    Reading ||--o| Alert : triggers
    Goal ||--o{ Alert : evaluates
    User ||--o{ UserHistory : has
```

### 照护与随访

```mermaid
erDiagram
    Clinician ||--o{ User : primary_for
    User ||--o{ CareTeamMember : has
    Clinician ||--o{ CareTeamMember : participates
    User ||--o{ Contact : has
    Clinician ||--o{ Contact : handles
    Alert o|--o{ Contact : prompts
    Contact o|--o| Review : precedes
    User ||--o{ Review : receives
    Clinician ||--o{ Review : writes
    User ||--o{ Visit : attends
    Clinician ||--o{ Visit : conducts
```

### 治疗与理赔

```mermaid
erDiagram
    Clinician ||--o{ TreatmentPlan : assigns
    User ||--o{ TreatmentPlan : receives
    Metric ||--o{ TreatmentPlan : targets
    TreatmentPlan ||--o{ Prescription : includes
    TreatmentPlan ||--o{ Procedure : includes
    Visit o|--o{ Procedure : hosts
    Clinician ||--o{ Procedure : performs
    Clinician ||--o{ Prescription : prescribes
    Clinician ||--o{ Prescription : coordinates
    Alert o|--o{ Prescription : prompts
    User ||--o{ Insurance : enrolls
    InsurancePlan ||--o{ Insurance : covers
    Insurance ||--o{ Claim : pays
    Prescription ||--o{ Claim : incurs
    Clinician ||--o{ Claim : coordinates
```

## 数据与接口约定

- 所有日期时间字段按 UTC 写入。TimeBasis 保留源时间基准。真实数据导入端需先明确源时区，再转换时间。MongoDB 交接时应保留设备、用户、指标、原始观测时刻和值；单次读数及昼夜汇总属于不同粒度。
- Goal 采用左闭右开时间段，正常范围包含上下界。Insurance 的起止日均有效。两类时间段分别按患者和指标、患者和计划检查重叠。并发时先锁患者行，再读取已有区间。调用端遇到 InnoDB 死锁时应重试整个事务。
- 设备转交给其他患者时新建设备记录。读数或目标一旦被预警引用，其数值、判断阈值和生效时间作为当时的依据保留。计划以日期为粒度；源文件提供可核实的关联时才填写治疗计划。
