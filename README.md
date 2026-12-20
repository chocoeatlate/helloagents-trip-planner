# 智能旅行助手

基于 [Datawhale Hello-Agents 第 13 章旅行助手](https://github.com/datawhalechina/hello-agents/tree/main/code/chapter13/helloagents-trip-planner) 改编。前端使用 Vue 3、TypeScript 和高德 JS API，后端使用 FastAPI、HelloAgents 和高德 Web 服务。接入学校开放平台时统一使用 `ecnu-max`。

## 使用流程

1. 在首页选择城市、起止日期、只有半天的日期、人均预算、交通和住宿偏好。同行人可多选亲子、朋友、情侣和有老人。补充要求可以写“必须去南京博物院，不去中山陵，不能吃辣”。
2. 在每日行程中查看出发与返回时间、景点开放信息、每段路线和费用。全天按 10 小时、半天按 5 小时安排。全天三餐分别预留 30、60、60 分钟，半天预留一顿正餐 60 分钟。等待开门和用餐前的自由时间计入上限，景点数量由时间决定。
3. 选择“编辑行程”手动调序、删点或改时长，系统按新顺序重算路段、价格、到离时刻和就餐区域。超时、超预算或违反明确条件时，先调整再保存。
4. 选择“重新规划”，在现有行程上追加意见或改变预算。比如“只保留外滩和南京路步行街两个景点”。新版生成前保留原行程，结果页可恢复上一版。行程保存在当前浏览器标签页的会话中。

## 规划与核实

- 需求提取 Agent 解析必去、排除、忌口和数量限制。所有偏好与同行人参与高德候选检索和排序，同行人也会影响酒店、餐厅与距离权重。自由文本由模型理解，重要条件建议写成明确的地点、数量和限制。
- 规划 Agent 接收候选地点、对应日期的预报、全部表单输入和追加要求。程序核对同城 POI、经纬度、配图与重复项，按真实路段比较顺序，再由酒店 Agent 估价。在预算不足时比较低价住宿与删减方案。每天从同一酒店出发并返回。
- 雷暴、大雨、暴雪等严重天气优先执行室内限制，一般雨雪天气最多安排一处户外。按高德常规周历、季节、停止入场和闭馆时间检查可行性。博物馆、纪念馆等缺少可核实开放时段时退回重排。其他地点无法确认的开放信息或没有匹配日期的预报会标明。临时闭馆、预约和节假日安排需以场馆公告为准。
- 最终复核 Agent 检查原始要求、追加意见、行程、天气和费用。硬性校验失败或 Agent 提出具体冲突会触发重排，最多生成三轮，仍不可行会返回原因。手动编辑直接调用规则复算，避免模型改变手动顺序。

## 本地启动

在 Windows 上使用 Python 3.13 与 Node.js 24 测试。以下两组 PowerShell 命令均从仓库根目录开始，分别在两个终端执行。已有 `.env` 时请保留原文件。

### 后端

```powershell
Set-Location backend
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

填写 `backend/.env` 后运行 `.\.venv\Scripts\python.exe run.py`，打开 [接口文档](http://127.0.0.1:8000/docs)。直接调用虚拟环境的 Python 即可，无需运行激活脚本。

| 变量 | 用途 |
| --- | --- |
| `LLM_BASE_URL`、`LLM_MODEL_ID`、`LLM_API_KEY` | 模板预设学校接口和模型，填写自己的学校 API Key |
| `AMAP_API_KEY` | 高德「Web 服务」Key，用于 POI、天气、开放时间与导航 |
| `UNSPLASH_ACCESS_KEY` | 可选，Unsplash 搜图备用。公开图片搜索只使用 Access Key |

### 前端

```powershell
Set-Location frontend
npm.cmd ci
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

在 `frontend/.env` 填入高德「Web 端 JS API」的 `VITE_AMAP_WEB_JS_KEY` 和同一条记录的 `VITE_AMAP_SECURITY_JS_CODE`，确认 `VITE_API_BASE_URL` 与后端地址一致。执行 `npm.cmd run dev` 后访问 [本地页面](http://localhost:5173)。两个终端分别按 Ctrl+C 停止服务。

Vite 会将 `VITE_` 变量发送到浏览器。前端安全密钥直配只供本地开发，部署时应改用安全代理。后端凭据仅放在后端本地环境中，不能提交到 Git。

## 费用和数据边界

- 所有金额均为人均人民币估算。住宿按一间房或一个床位计算，一日游留一晚，多日游按天数减一晚。酒店来自高德，房价和房型档次是模型估算，无法查询实时库存。
- 门票优先匹配附有来源的公开参考价，其他价格标明预估。交通按高德返回的公交路线和票价计算，步行免费，自驾按每公里 0.8 元加过路费估算。预算不含往返目的地的大交通、购物及停车。
- 每餐按预留金额计费，附近餐厅按高德评分、距离、预计营业时间等筛选，参考人均来自高德。用餐可自由选择，餐厅绕行不计入路线。店名和分类无法证明菜品不含过敏原。
- 照片从高德或 Unsplash 候选中筛选。图库覆盖、模型识别、步行时长、排队时间和临时调整都可能影响结果。无法核实的地点或无可用配图的景点会触发重新规划。

## 测试

在 `backend` 目录运行 `.\.venv\Scripts\python.exe -m unittest discover -s tests` 进行离线回归，测试数据不代表真实门店或价格。在 `frontend` 目录运行 `npm.cmd run build` 检查类型和生产构建。真实规划需配置可用的外部服务，并会消耗相应额度。

## 来源与许可

原作者为 Datawhale Hello-Agents 项目贡献者。本版本修改了行程规划、地图与配图、预算、天气、用餐、校验及编辑流程。沿用[原项目许可](https://github.com/datawhalechina/hello-agents/blob/main/LICENSE.txt)与 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans)。第三方服务和图片各自适用其使用条款。
