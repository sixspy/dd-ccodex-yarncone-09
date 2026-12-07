# 络筒染色纱批台（yarncone）

**所属领域**：应用开发 · 全栈  
**行业**：络筒染色纱批台  
**默认端口**：13611

## 架构要点

- **UI**：主从分栏（左侧纱批列表，右侧批详情 + **垂直染程时间线**），奶油色 + 青绿纺织主题。
- **后端包**：`backend/cones/`、`backend/vats/`、`backend/tension/`、`backend/outbound/`、`backend/finish_basket/`，各含 `service.py`。
- **核心 API**：`/api/cones`、`/api/cones/{id}`、`/api/cones/{id}/timeline`、`/api/vats/{vat}/start`、`/api/outbound/sign`、`/api/finish-basket/*`。
- **登录**：`yarn01` / `yarn01`（操作员）；`yarn-ro` / `yarn-ro`（只读巡检，不得盖戳）。
- **成品篮单写路径**：入成品只走 `backend/finish_basket/`。染色戳与络筒戳须同流程卡、同纱批号齐套，经同一事务入篮；缺戳时正式入篮失败、资格仅落影子成品匣，齐套后原子升正。影子匣不进成品栏、班次成品数、出库交接与时间线。

## 本地开发

```bash
cd projects/34-yarncone
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn backend.main:app --reload --port 13611
```

浏览器打开 http://127.0.0.1:13819/

## Docker 一键起

```bash
docker compose up -d --build
```

访问 http://127.0.0.1:13819/

## 测试

```bash
pytest -q
.venv/bin/python race_yc_f09_dual_stamp.py   # 并发双请求抢入篮
```

## 种子数据

`fixtures/seed.json` 在库空时自动导入（冷启动可见多条纱批与染程事件）。

## 裁切口

见根目录 `CUTS.md` 与 `backend/pending_cuts/`（15 条空桩规则）。