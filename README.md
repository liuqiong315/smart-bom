# Smart BOM — 智能 BOM 清单管理系统

面向机械制造与工程设计场景的智能化 BOM（物料清单）管理系统。系统对工程图纸（PDF）与三维模型（STEP）进行结构化解析，自动提取零件信息并完成成本核算，最终导出标准 Excel 报表。

## 主要功能

- **工程文件上传与项目管理**：支持 PDF 图纸、STEP 文件及 ZIP 压缩包上传，按项目维度归档管理
- **图纸信息识别**：基于视觉大模型识别图纸标题栏与 Notes 区域，提取材料牌号、表面处理工艺等字段
- **CAD 几何解析**：通过 pythonOCC 解析 STEP 三维模型，计算包围盒尺寸、体积、表面积并估算理论重量
- **表面处理推断**：在图纸字段缺失时，依据材料牌号与零件特征推断合理的表面处理工艺
- **BOM 在线编辑**：表格化展示零件清单，支持逐字段在线校对与修正
- **成本核算**：基于材料、表面处理、加工三维度规则化计算单件成本与项目总成本
- **Excel 导出**：一键导出标准格式的 BOM 与成本报表

## 系统架构

| 模块 | 技术 |
| --- | --- |
| 前端 | Vue 3 + Tailwind CSS（单页应用） |
| 后端 | Python + FastAPI（端口 8000） |
| CAD 解析 | pythonOCC 独立微服务（端口 5001） |
| 图纸识别 | 视觉大模型 API |
| 数据存储 | SQLite |

## 快速开始

### 1. 安装依赖

```bash
cd backend
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 2. 配置环境变量

复制 `backend/.env.example` 为 `backend/.env`，填入图纸识别服务的 API Key：

```
DASHSCOPE_API_KEY=your_api_key_here
STEP_SERVICE_URL=http://127.0.0.1:5001
```

### 3. 启动服务

```bash
# 主服务
cd backend
python -m uvicorn app.main:app --reload --port 8000

# STEP 解析微服务（可选，需独立的 pythonOCC 环境）
cd backend/step_service
python step_server.py
```

### 4. 访问

浏览器打开 `http://localhost:8000`

## 目录结构

```
backend/
  app/
    main.py                 # FastAPI 主程序与路由
    database.py             # SQLite 数据访问
    services/
      pdf_extractor.py      # 图纸信息识别
      step_extractor.py     # STEP 几何解析
      treatment_inference.py # 表面处理推断
      cost_calculator.py    # 成本核算
      excel_exporter.py     # Excel 导出
  step_service/             # STEP 解析微服务
frontend/                   # Vue 3 前端
```

## 分支说明

- `improved`：含表面处理推断模块的完整版本（默认分支）
- `baseline`：不含表面处理推断的基线版本，用于对照

## License

MIT
