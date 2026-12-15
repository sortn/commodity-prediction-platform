# 大宗商品预测管理平台

商品管理、模型推理、预测记录与对账、行情和影响因子维护，以及 HTTP / 数据库采集。

## 启动

需要 Python 3.11+。在项目根目录运行：

```powershell
python -m pip install --target vendor -r requirements-database.txt
python initialize_demo.py
python app.py
```

打开 http://127.0.0.1:8780/ 。数据库驱动安装仅在使用数据库采集时需要。

`initialize_demo.py` 将已清理连接信息的快照导入新数据库；包含3个商品和7个模型，以及商品行情、因子数据。快照导出于北京时间2026-12-15，行情最新日期按商品各自数据为准。初始化只允许在不存在数据库时执行，防止覆盖数据。直接运行 `app.py` 会使用基础种子数据，无法得到完整模型目录。

运行数据库、连接密码、大模型密钥、采集运行记录及定时任务均不纳入仓库。内置采集接口仍可配置。服务默认仅监听本机；需要内网使用时，显式指定本机内网地址及允许网段，例如 `python app.py --lan-host <本机IP> --lan-network <允许网段/CIDR>`。

## 功能

- 商品列表：新增、编辑、启停商品，维护商品数据和影响因子字段。
- 模型管理与预测：选择商品和模型推理，查看预测记录、实际价格和绝对误差。
- HTTP 采集：自定义 GET / POST JSON 请求、返回路径和字段映射。
- 数据库采集：MySQL、PostgreSQL、SQL Server 可复用连接，读取表或视图，配置日期和商品筛选、字段映射、单位转换及增量水位。
- 采集执行：测试预览、手动采集、定时任务、持久化日志；失败不推进水位，已有非空值冲突保留原值并记录差异。

使用只读数据库账号。真实业务库连接需要配置后测试，自动化测试使用模拟驱动和本地查询夹具。复杂查询使用数据库视图，不接受任意 SQL。

模型为研究版本；历史情景曲线用于展示历史走势情景，预测记录和误差对账以模型输出为准。快照包含现有模型参数，训练研究环境未包含在本运行项目中。

数据库配置详见 [数据库采集使用说明](docs/数据库采集使用说明.md)。

## 开发与验证

`index.html` 是可直接运行的页面；`ui/` 是组装输入，`outputs/` 是构建所需的历史评估资料。

```powershell
python build_ui.py ui
python -m unittest discover -s tests -p "test_*.py"
node tests/check_database_ui.cjs
node tests/check_custom_collection_ui.cjs
node tests/check_collection_logs_ui.cjs
```

后端主要位于 `app.py`，HTTP 和数据库采集分别位于 `custom_collection.py`、`database_collection.py`；页面服务交互与数据库表单分别位于 `service_ui.js`、`database_ui.js`。
