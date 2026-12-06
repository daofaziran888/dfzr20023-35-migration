# 海洋牧场监测管理平台

养殖企业登记养殖区、记录水质检测与投喂数据，追踪鱼苗投放到收获的全周期。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 养殖区登记 | `aquafarm` | 养殖区 | 海域编号、养殖品种、投放密度 |
| 水质检测 | `water_test` | 水质记录 | 监测点位、pH值、溶解氧 |
| 投喂记录 | `feed_log` | 投喂批次 | 饲料类型、投喂量、投喂时间 |
| 鱼苗投放 | `fry_batch` | 鱼苗批次 | 鱼苗品种、投放数量、来源苗场 |
| 收获批次 | `harvest` | 收获批次 | 收获日期、养殖区、出塘规格 |
| 设备维护 | `equip_maint` | 养殖设备 | 设备名称、安装位置、型号 |
| 疫病防治 | `disease_ctrl` | 防治记录 | 养殖区、病症描述、用药名称 |
| 环境观测 | `env_observe` | 环境数据 | 观测日期、气温、海风等级 |
| 人员排班 | `schedule` | 值班记录 | 值班日期、值班人员、负责区域 |
| 旧班表原文 | `schedule_legacy` | 旧班表 | 班表、终端、原始文本（只读） |
| 排班交接 | `handover` | 交接号 | 交接号、交接事项、归属状态、签领人 |
| 旧终端补报 | `handover_report` | 补报 | 交接号、来源终端、处置结果 |
| 销售合同 | `sale_contract` | 销售合同 | 合同编号、收购商、品种 |
| 船只调度 | `ship_schedule` | 作业船只 | 船名、船号、作业类型 |
| 环境评估 | `env_assess` | 评估报告 | 评估日期、评估区域、评估指标 |
| 溯源链 | `trace_link` | 溯源码 | 产品批次、溯源码、养殖区 |
| 巡塘记录 | `patrol` | 巡塘日志 | 巡塘日期、巡塘区域、异常现象 |
| 饲料采购 | `feed_purchase` | 采购记录 | 采购日期、供应商、饲料类型 |
| 质量检测 | `quality` | 质检报告 | 检测日期、检测批次、检测项目 |
| 证照管理 | `certificate` | 资质证照 | 证照名称、发证机关、有效期 |
| 亲本管理 | `parent_fish` | 亲本档案 | 亲本编号、品种、来源 |
| 成本核算 | `cost_calc` | 成本科目 | 科目名称、费用类型、金额 |
| 合规检查 | `audit_check` | 检查记录 | 检查日期、检查部门、检查内容 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 排班交接协议

切换期把旧班表的交接事项从排班文本迁到结构化交接号，旧原文与旧终端继续可用。

- `schedule_legacy` 保存旧终端逐字原文（含区位行号），只读，不经迁移改写；
  `GET /api/schedule_legacy/{id}` 仍可按原文打开，`POST /api/schedule_legacy` 重复导入只累计次数。
- `POST /api/handover/legacy/{id}/migrate` 回填交接号：号码由「班表日期 + 原文行号」确定生成，
  重复迁移/重复导入/重启都只保留一个。区位必须整段匹配已登记海域（或「全部区域」）才算识别，
  `P6`、`待定` 等旧终端内部编号不猜负责区，转入 `待原班核查`。
- `GET /api/handover/legacy/{id}/briefing` 给出接班结论：哪些可签领未完事项、哪些只需核验已完处置、
  哪些待原班核查，以及由谁接续。`GET .../compare` 提供原文逐行对照并校验原文摘要未变。
- 交接号状态：`待签领 → 已签领 → 已办结`；原文已完成或旧终端已补报完成的走 `待核验 → 已核验`，
  不能被重置为未完，也不能重复签领。`原班核查` 只允许原班本人执行。
- 旧终端补报登记为 `handover_report`；迁移、`POST /api/handover/reports/apply` 或重启接回
  （`POST /api/handover/resume`，服务启动时自动执行）会把它应用一次：已完成处置优先，
  若新端已签领则撤回签领转为待核验，避免重复签做。
- 每个交接号的接班结论同步到巡塘记录中一条 `待办来源=排班交接` 的待办，按交接号确认接手。
