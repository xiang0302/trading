# 交易盈亏比计算与跨行业蓝筹蒙特卡洛推演系统 (完整闭环版)

## 包含模块
1. **前端 PWA 计算器 (`index.html`, `firebase-config.js`, `manifest.json`, `sw.js`)**
   - 保留原有盈亏比、手续费剥离、规则校验、保守/中性/积极仓位推荐、历史交易与 Firebase 云同步。
   - 新增顶部「每日跨行业蓝筹推演」横向卡片栏，点击任意股票自动填入代码、入场价、止损位、止盈位与蒙特卡洛胜率，并实时计算扣费后真实数学期望值（EV）。
   - 补全「记录此开仓计划」与「分批/全额平仓结算」实盘跟踪闭环，自动计算实际实现 R 倍数与净盈亏曲线。
2. **云端自动化扫描引擎 (`update_universe.py`, `scanner.py`, `requirements.txt`, `.github/workflows/`)**
   - **每周一次 (`weekly_universe.yml`)：** 自动抓取最新标普 500 成分股，筛选市值 ≥ 500 亿美元的超级蓝筹，按 GICS 11 大行业分类保存至 `universe.json`。
   - **每日一次 (`daily_scan.yml`)：** 每天美股收盘后自动拉取最新日线，结合财报避雷、跨股 60 日相关性去重与 Cholesky 协方差矩阵 10,000 次联合蒙特卡洛模拟，自动更新 `signals.json`。
