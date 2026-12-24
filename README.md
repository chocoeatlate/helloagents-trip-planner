# 智能旅行助手

输入目的地、抵离时间、同行人、预算和偏好，系统会规划在当地的每日活动。可选填车站或机场，计算市内接驳和进出站时间。跨城交通由用户自行安排。

## 主要功能

- 四个智能体分别负责需求提取、行程规划、酒店推荐和最终复核。程序结合地点、开放时段、天气与路程校验安排，遇到冲突会尝试调整。
- 提供全程时间线、景点照片、地图、附近餐厅和逐段交通方案。过夜行程按景点分布推荐住宿。
- 分列人均和全团费用。房价、餐费等为规划估算，未知票价单列待核实。
- 支持手动编辑、追加要求重新规划、恢复上一版、查看当前标签页最近的行程，以及导出 PNG 和 PDF。

## 目录结构

```text
backend/
  app/agents/     智能体与任务调度
  app/api/        行程、地点和地图接口
  app/models/     输入和结果的数据结构
  app/services/   地图、天气、排程、费用与配图
  tests/          后端测试
  run.py          后端启动入口
frontend/
  src/views/      首页、结果页和表单
  src/services/   后端接口调用
  tests/          前端测试
```

## 本地运行

准备 Python 3.13、Node.js 22 或 24 和 npm。以下以 Windows PowerShell 为例，两个终端均从仓库根目录开始。首次运行先安装依赖并创建配置文件。

### 1. 启动后端

```powershell
Set-Location backend
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

编辑 `backend/.env`，填写高德 **Web 服务** 的 `AMAP_API_KEY`。如需 Unsplash 搜图和换图，再填写 `UNSPLASH_ACCESS_KEY`。

四个智能体和照片核验共用一套模型配置。选择一行，将对应的模型名、接口地址和自己的 `LLM_API_KEY` 写入文件。切换后停止并重新启动后端即可。

| 服务 | `LLM_MODEL_ID` | `LLM_BASE_URL` |
| --- | --- | --- |
| 学校开放平台（默认） | `ecnu-max` | `https://chat.ecnu.edu.cn/open/api/v1` |
| [DeepSeek](https://api-docs.deepseek.com/zh-cn/) | `deepseek-flash` | `https://api.deepseek.com` |

其他模型须兼容 OpenAI Chat Completions 和 JSON 输出。景点配图及换图还需支持图片输入。无法核验时保留景点，留空照片。

```powershell
.\.venv\Scripts\python.exe run.py
```

后端默认监听 `http://127.0.0.1:8000`，可打开 [API 文档](http://127.0.0.1:8000/docs)。

### 2. 启动前端

```powershell
Set-Location frontend
npm.cmd ci
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

编辑 `frontend/.env`，将高德 **Web 端（JS API）** 的 Key 和配套安全密钥分别填入 `VITE_AMAP_WEB_JS_KEY` 和 `VITE_AMAP_SECURITY_JS_CODE`。确认 `VITE_API_BASE_URL` 与后端地址一致。

```powershell
npm.cmd run dev
```

打开终端显示的地址，默认为 [http://localhost:5173](http://localhost:5173)。以后启动只需在对应目录运行各自的启动命令。按 Ctrl+C 停止服务。两份 `.env` 仅在本地保存，前端直配安全密钥仅用于本地开发。

## 来源与许可

本项目基于 Datawhale [Hello-Agents 第 13 章](https://github.com/datawhalechina/hello-agents/tree/main/docs/chapter13)的[智能旅行助手](https://github.com/datawhalechina/hello-agents/tree/main/code/chapter13/helloagents-trip-planner)改编，扩展了抵离排程、预算约束、地点核验和行程复核等功能。原作者为 Hello-Agents 项目贡献者，沿用[原项目许可](https://github.com/datawhalechina/hello-agents/blob/main/LICENSE.txt)和 [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans)。天气数据来自高德和 [Open-Meteo](https://open-meteo.com/)，第三方接口及图片适用各自的使用条款。
