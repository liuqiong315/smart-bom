"""
BOM清单管理系统 - 后端API
"""

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import Optional
import os
import json
import shutil
import uuid
import httpx
from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv

from .services.pdf_extractor import extract_from_pdf
from .services.cost_calculator import calculate_costs, estimate_cost
from .services.excel_exporter import export_to_excel
from .services.step_extractor import extract_from_step, batch_extract_step, HAS_OCC
from .database import (
    init_db, list_materials, search_materials, add_material, get_material_price,
    list_surface_treatments, add_surface_treatment, get_surface_treatment_price,
    list_machining_costs, add_machining_cost, get_machining_cost,
    import_materials_from_excel
)

# 优先加载项目内 backend/.env，其次使用系统环境变量
BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")

# STEP服务配置 (pythonOCC微服务)
STEP_SERVICE_URL = os.getenv("STEP_SERVICE_URL", "http://localhost:5001")

# CATIA服务配置 (Windows机器上运行)
CATIA_SERVICE_URL = os.getenv("CATIA_SERVICE_URL", "http://localhost:5000")

app = FastAPI(title="BOM清单管理系统", version="1.0.0")

# CORS配置
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 数据存储目录
DATA_DIR = BACKEND_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
UPLOAD_DIR = DATA_DIR / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)
HISTORY_FILE = DATA_DIR / "history.json"


# ============================================================
# 数据模型
# ============================================================

class PartInfo(BaseModel):
    part_number: str
    quantity: int = 1
    material: Optional[str] = None
    surface_treatment: Optional[str] = None
    weight: Optional[float] = None
    area: Optional[float] = None
    length: Optional[float] = None
    width: Optional[float] = None
    height: Optional[float] = None
    unit_price: Optional[float] = None
    is_assembly: bool = False
    # 成本计算结果
    material_cost: Optional[float] = None
    surface_cost: Optional[float] = None
    machining_cost: Optional[float] = None
    total_cost: Optional[float] = None


class BomProject(BaseModel):
    id: str
    name: str
    created_at: str
    assembly_id: Optional[str] = None
    parts: list[PartInfo] = []
    total_cost: Optional[float] = None


class UpdatePartRequest(BaseModel):
    parts: list[PartInfo]


# ============================================================
# API路由
# ============================================================

@app.get("/")
def root():
    """重定向到前端页面"""
    return HTMLResponse(content="""
    <html>
    <head>
        <meta http-equiv="refresh" content="0; url=/app">
        <title>BOM清单管理系统</title>
    </head>
    <body>
        <p>正在跳转到 <a href="/app">BOM清单管理系统</a>...</p>
    </body>
    </html>
    """)


@app.get("/app", response_class=HTMLResponse)
def serve_frontend():
    """提供前端页面"""
    frontend_path = Path(__file__).parent.parent.parent / "frontend" / "index.html"
    if frontend_path.exists():
        return HTMLResponse(content=frontend_path.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>前端页面未找到</h1><p>请确保 frontend/index.html 存在</p>", status_code=404)


@app.get("/api")
def api_info():
    return {"message": "BOM清单管理系统 API", "version": "1.0.0"}


@app.post("/api/upload", response_model=BomProject)
async def upload_files(files: list[UploadFile] = File(...)):
    """上传物料文件夹"""
    project_id = str(uuid.uuid4())[:8]
    project_dir = UPLOAD_DIR / project_id
    project_dir.mkdir(exist_ok=True)

    # 保存上传的文件
    uploaded_files = []
    for file in files:
        # 处理文件路径（可能包含子目录）
        filename = Path(file.filename).name
        file_path = project_dir / filename

        with open(file_path, "wb") as f:
            content = await file.read()
            f.write(content)
        uploaded_files.append(filename)

    # 解析BOM
    project = await parse_bom(project_id, project_dir)

    # 自动计算成本
    parts_data = [p.model_dump() for p in project.parts]
    parts_with_costs = calculate_costs(parts_data)
    total_cost = sum(p.get("total_cost", 0) or 0 for p in parts_with_costs if not p.get("is_assembly"))

    # 更新项目数据
    project.parts = [PartInfo(**p) for p in parts_with_costs]
    project.total_cost = round(total_cost, 2)
    print(f"   💰 自动计算成本完成，总成本: ¥{total_cost:.2f}")

    # 保存到历史记录
    save_to_history(project)

    return project


@app.get("/api/projects", response_model=list[BomProject])
def list_projects():
    """获取历史项目列表"""
    if not HISTORY_FILE.exists():
        return []

    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        history = json.load(f)

    return [BomProject(**p) for p in history]


@app.get("/api/projects/{project_id}", response_model=BomProject)
def get_project(project_id: str):
    """获取项目详情"""
    if not HISTORY_FILE.exists():
        raise HTTPException(status_code=404, detail="项目不存在")

    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        history = json.load(f)

    for p in history:
        if p["id"] == project_id:
            return BomProject(**p)

    raise HTTPException(status_code=404, detail="项目不存在")


class UpdateProjectRequest(BaseModel):
    name: Optional[str] = None
    default_surface_treatment: Optional[str] = None  # 批量设置表面处理


@app.put("/api/projects/{project_id}")
def update_project(project_id: str, request: UpdateProjectRequest):
    """更新项目信息（如名称）"""
    if not HISTORY_FILE.exists():
        raise HTTPException(status_code=404, detail="项目不存在")

    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        history = json.load(f)

    for i, p in enumerate(history):
        if p["id"] == project_id:
            if request.name:
                history[i]["name"] = request.name

            # 批量设置表面处理
            updated_count = 0
            if request.default_surface_treatment:
                for part in history[i].get("parts", []):
                    if not part.get("is_assembly") and not part.get("surface_treatment"):
                        part["surface_treatment"] = request.default_surface_treatment
                        updated_count += 1

            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(history, f, ensure_ascii=False, indent=2)

            result = {"message": "更新成功", "name": history[i]["name"]}
            if request.default_surface_treatment:
                result["surface_treatment_updated"] = updated_count
            return result

    raise HTTPException(status_code=404, detail="项目不存在")


@app.put("/api/projects/{project_id}/parts")
def update_parts(project_id: str, request: UpdatePartRequest):
    """更新零件信息"""
    if not HISTORY_FILE.exists():
        raise HTTPException(status_code=404, detail="项目不存在")

    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        history = json.load(f)

    for i, p in enumerate(history):
        if p["id"] == project_id:
            history[i]["parts"] = [part.model_dump() for part in request.parts]

            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(history, f, ensure_ascii=False, indent=2)

            return {"message": "更新成功"}

    raise HTTPException(status_code=404, detail="项目不存在")


@app.post("/api/projects/{project_id}/calculate")
def calculate_project_costs(project_id: str):
    """计算项目成本"""
    project = get_project(project_id)

    # 计算成本
    parts_with_costs = calculate_costs([p.model_dump() for p in project.parts])

    # 更新项目
    total_cost = sum(p.get("total_cost", 0) or 0 for p in parts_with_costs)

    if not HISTORY_FILE.exists():
        raise HTTPException(status_code=404, detail="项目不存在")

    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        history = json.load(f)

    for i, p in enumerate(history):
        if p["id"] == project_id:
            history[i]["parts"] = parts_with_costs
            history[i]["total_cost"] = total_cost

            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(history, f, ensure_ascii=False, indent=2)

            return {"parts": parts_with_costs, "total_cost": total_cost}

    raise HTTPException(status_code=404, detail="项目不存在")


@app.get("/api/projects/{project_id}/export")
def export_project(project_id: str, format: str = "excel"):
    """导出项目"""
    project = get_project(project_id)

    if format == "excel":
        output_path = DATA_DIR / f"{project_id}_BOM清单.xlsx"
        export_to_excel(project.model_dump(), str(output_path))
        return FileResponse(
            output_path,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename=f"{project.name}_BOM清单.xlsx"
        )
    elif format == "json":
        return project.model_dump()
    else:
        raise HTTPException(status_code=400, detail="不支持的导出格式")


@app.delete("/api/projects/{project_id}")
def delete_project(project_id: str):
    """删除项目"""
    if not HISTORY_FILE.exists():
        raise HTTPException(status_code=404, detail="项目不存在")

    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        history = json.load(f)

    history = [p for p in history if p["id"] != project_id]

    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)

    # 删除上传的文件
    project_dir = UPLOAD_DIR / project_id
    if project_dir.exists():
        shutil.rmtree(project_dir)

    return {"message": "删除成功"}


@app.get("/api/step/status")
async def get_step_status():
    """获取STEP解析服务状态"""
    # 优先检查本地pythonOCC
    if HAS_OCC:
        return {
            "available": True,
            "mode": "local",
            "message": "pythonOCC已安装，可以本地解析STEP文件"
        }

    # 检查STEP微服务
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{STEP_SERVICE_URL}/health")
            if resp.status_code == 200:
                data = resp.json()
                return {
                    "available": True,
                    "mode": "service",
                    "service_url": STEP_SERVICE_URL,
                    "message": f"STEP微服务运行中 ({data.get('engine', 'pythonOCC')})"
                }
    except Exception as e:
        pass

    return {
        "available": False,
        "message": "STEP解析不可用。请启动STEP服务: cd backend/step_service && ./启动STEP服务.sh"
    }


@app.get("/api/catia/status")
async def get_catia_status():
    """获取CATIA服务状态"""
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{CATIA_SERVICE_URL}/health")
            if resp.status_code == 200:
                data = resp.json()
                return {
                    "status": "ok",
                    "catia_connected": data.get("catia_connected", False),
                    "service_url": CATIA_SERVICE_URL,
                    "mode": "remote"
                }
    except Exception as e:
        pass

    # 检查本地pycatia
    try:
        from ..services.catia_extractor import check_catia_available
        result = check_catia_available()
        if result.get("available"):
            return {
                "status": "ok",
                "catia_connected": True,
                "mode": "local"
            }
    except:
        pass

    return {
        "status": "offline",
        "catia_connected": False,
        "mode": "local",
        "error": "pycatia未安装"
    }


@app.post("/api/projects/{project_id}/catia-extract")
async def extract_with_catia(project_id: str):
    """使用CATIA从CAD文件提取尺寸"""
    # 加载项目
    project_dir = UPLOAD_DIR / project_id
    if not project_dir.exists():
        raise HTTPException(status_code=404, detail="项目不存在")

    project = load_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")

    # 查找CAD文件 (SLDPRT, SLDASM)
    cad_files = list(project_dir.glob("*.SLDPRT")) + list(project_dir.glob("*.SLDASM"))
    cad_files += list(project_dir.glob("*.sldprt")) + list(project_dir.glob("*.sldasm"))

    if not cad_files:
        raise HTTPException(status_code=400, detail="项目中没有CAD文件")

    # 调用CATIA服务提取
    results = await batch_extract_from_catia(cad_files)

    # 更新零件信息
    updated_count = 0
    for p in project.parts:
        if p.part_number in results:
            info = results[p.part_number]
            if info.get("status") == "success":
                if info.get("weight"):
                    p.weight = info["weight"]
                if info.get("area"):
                    p.area = info["area"]
                if info.get("length"):
                    p.length = info["length"]
                if info.get("width"):
                    p.width = info["width"]
                if info.get("height"):
                    p.height = info["height"]
                updated_count += 1

    save_project(project)

    return {
        "message": f"CATIA提取完成，更新了 {updated_count} 个零件",
        "parts": [p.model_dump() for p in project.parts]
    }


async def check_catia_service() -> dict:
    """检查CATIA服务状态"""
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{CATIA_SERVICE_URL}/health")
            if resp.status_code == 200:
                return resp.json()
    except:
        pass
    return {"status": "offline", "catia_connected": False}


async def batch_extract_from_catia(file_paths: list) -> dict:
    """批量调用CATIA服务提取属性"""
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            # 上传文件到CATIA服务
            files = [
                ("files", (f.name, open(f, "rb")))
                for f in file_paths
            ]
            resp = await client.post(
                f"{CATIA_SERVICE_URL}/batch-extract",
                files=files
            )
            # 关闭文件句柄
            for _, (_, fh) in files:
                fh.close()

            if resp.status_code == 200:
                return resp.json()
    except Exception as e:
        print(f"⚠️ CATIA服务调用失败: {e}")

    return {}


@app.post("/api/projects/{project_id}/step-extract")
async def extract_with_step(project_id: str):
    """使用pythonOCC从STEP文件提取尺寸"""
    if not HAS_OCC:
        raise HTTPException(
            status_code=503,
            detail="pythonOCC未安装，请运行: conda install -c conda-forge pythonocc-core"
        )

    project = get_project(project_id)
    project_dir = UPLOAD_DIR / project_id

    if not project_dir.exists():
        raise HTTPException(status_code=404, detail="项目文件不存在")

    # 查找STEP文件
    step_files = list(project_dir.glob("*.step")) + list(project_dir.glob("*.STEP")) + \
                 list(project_dir.glob("*.stp")) + list(project_dir.glob("*.STP"))

    if not step_files:
        raise HTTPException(status_code=400, detail="没有找到STEP文件")

    # 构建材料映射（从已有零件信息）
    material_mapping = {}
    for p in project.parts:
        for sf in step_files:
            if sf.stem == p.part_number and p.material:
                material_mapping[sf.name] = p.material

    # 批量提取
    results = await batch_extract_step(str(project_dir), material_mapping)

    # 更新零件信息
    updated_count = 0
    for p in project.parts:
        for r in results:
            if r["part_number"] == p.part_number and r["data"]:
                data = r["data"]
                p.weight = data.get("weight", p.weight)
                p.length = data.get("length", p.length)
                p.width = data.get("width", p.width)
                p.height = data.get("height", p.height)
                p.area = data.get("surface_area", p.area)
                updated_count += 1

    # 保存更新
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        history = json.load(f)

    for i, h in enumerate(history):
        if h["id"] == project_id:
            history[i]["parts"] = [p.model_dump() for p in project.parts]
            break

    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)

    return {
        "message": f"STEP提取完成，更新了 {updated_count} 个零件",
        "results": results,
        "parts": [p.model_dump() for p in project.parts]
    }


# ============================================================
# STEP服务调用 (支持本地pythonOCC和远程微服务)
# ============================================================

async def extract_from_step_service(file_path: Path, material: str = None) -> dict:
    """调用STEP微服务解析文件"""
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            with open(file_path, "rb") as f:
                files = {"file": (file_path.name, f)}
                data = {"material": material} if material else {}
                resp = await client.post(
                    f"{STEP_SERVICE_URL}/extract",
                    files=files,
                    data=data
                )
                if resp.status_code == 200:
                    return resp.json()
                else:
                    print(f"⚠️ STEP解析失败 {file_path.name}: {resp.text}")
                    return {}
    except Exception as e:
        print(f"⚠️ STEP服务连接失败: {e}")
        return {}


async def batch_extract_from_step_service(file_paths: list[Path], material_mapping: dict = None) -> dict:
    """批量调用STEP微服务"""
    try:
        async with httpx.AsyncClient(timeout=300.0) as client:
            files = []
            data = {}
            for fp in file_paths:
                files.append(("files", (fp.name, open(fp, "rb"))))
                if material_mapping and fp.stem in material_mapping:
                    data[fp.stem] = material_mapping[fp.stem]

            resp = await client.post(
                f"{STEP_SERVICE_URL}/batch-extract",
                files=files,
                data=data
            )

            # 关闭文件句柄
            for _, (_, f) in files:
                f.close()

            if resp.status_code == 200:
                return resp.json()
            else:
                print(f"⚠️ STEP批量解析失败: {resp.text}")
                return {}
    except Exception as e:
        print(f"⚠️ STEP服务连接失败: {e}")
        return {}


async def check_step_service() -> bool:
    """检查STEP服务是否可用"""
    if HAS_OCC:
        return True
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{STEP_SERVICE_URL}/health")
            return resp.status_code == 200
    except:
        return False


# ============================================================
# 辅助函数
# ============================================================

async def parse_bom(project_id: str, project_dir: Path) -> BomProject:
    """解析BOM"""
    parts = []
    assembly_id = None
    bom_order = []
    sldprt_files = []
    step_files = []

    # 扫描文件
    pdf_files = []
    for f in project_dir.iterdir():
        ext = f.suffix.lower()
        name = f.stem

        if ext == ".sldasm":
            assembly_id = name
            parts.append(PartInfo(part_number=name, is_assembly=True))
        elif ext == ".sldprt":
            parts.append(PartInfo(part_number=name))
            sldprt_files.append(f)
        elif ext in [".step", ".stp"]:
            # 检查是否已经有同名零件
            if not any(p.part_number == name for p in parts):
                parts.append(PartInfo(part_number=name))
            step_files.append(f)
        elif ext == ".pdf":
            # PDF文件也创建零件（如果不存在）
            if not any(p.part_number == name for p in parts):
                parts.append(PartInfo(part_number=name))
            pdf_files.append(f)

    # 优先使用STEP文件提取尺寸（不需要商业软件）
    if step_files:
        step_available = await check_step_service()
        if step_available:
            print(f"✅ STEP服务可用，正在解析 {len(step_files)} 个STEP文件...")

            for sf in step_files:
                # 先从PDF获取材料信息（如果有的话）
                material = None
                for p in parts:
                    if p.part_number == sf.stem and p.material:
                        material = p.material
                        break

                # 优先本地解析，否则调用微服务
                if HAS_OCC:
                    info = await extract_from_step(str(sf), material)
                else:
                    info = await extract_from_step_service(sf, material)

                if info:
                    for p in parts:
                        if p.part_number == sf.stem:
                            p.weight = info.get("weight", p.weight)
                            p.length = info.get("length", p.length)
                            p.width = info.get("width", p.width)
                            p.height = info.get("height", p.height)
                            # STEP服务返回的面积是mm²，需要转换为m²
                            surface_area_mm2 = info.get("surface_area")
                            if surface_area_mm2:
                                p.area = round(surface_area_mm2 / 1_000_000, 6)  # mm² -> m²
                            break
        else:
            print(f"⚠️ STEP服务不可用，请启动: cd backend/step_service && ./启动STEP服务.sh")

    # 如果没有STEP文件，尝试从CATIA提取尺寸信息
    if sldprt_files and not step_files:
        # 检查CATIA服务是否可用
        catia_status = await check_catia_service()
        if catia_status.get("status") == "ok" and catia_status.get("catia_connected"):
            print(f"✅ CATIA服务已连接，正在提取 {len(sldprt_files)} 个零件...")
            catia_results = await batch_extract_from_catia(sldprt_files)

            # 更新零件信息
            for p in parts:
                if p.part_number in catia_results:
                    info = catia_results[p.part_number]
                    if info.get("status") == "success":
                        if info.get("weight"):
                            p.weight = info["weight"]
                        if info.get("area"):
                            p.area = info["area"]
                        if info.get("length"):
                            p.length = info["length"]
                        if info.get("width"):
                            p.width = info["width"]
                        if info.get("height"):
                            p.height = info["height"]
        else:
            print(f"⚠️ CATIA服务不可用: {catia_status}")

    # 从PDF提取信息（材料、表面处理等）
    # 存储装配图的材料信息，用于传递给子零件
    assembly_materials = {}  # {装配图名称: 材料}
    assembly_surface = {}    # {装配图名称: 表面处理}

    # 存储BOM层级关系，用于计算嵌套数量
    # bom_hierarchy[父件号] = [(子件号, 数量), ...]
    bom_hierarchy = {}

    for f in sorted(project_dir.iterdir()):
        if f.suffix.lower() != ".pdf":
            continue

        info = await extract_from_pdf(str(f))
        if not info:
            continue

        name = f.stem
        # 获取标准零件号（去掉_01后缀）
        parent_pn = name.split("_")[0] if "_" in name else name
        is_assembly_pdf = info.get("drawing_type") == "装配图" or info.get("bom_list")

        # 处理BOM清单，并记录装配图的材料信息
        if info.get("bom_list"):
            # 保存装配图的材料和表面处理
            if info.get("material"):
                assembly_materials[name] = info["material"]
            if info.get("surface_treatment"):
                assembly_surface[name] = info["surface_treatment"]

            # 记录BOM层级关系
            bom_hierarchy[parent_pn] = []

            for item in info["bom_list"]:
                pn = item.get("part_number", "")
                qty = item.get("quantity", 1)

                # 记录父子关系
                bom_hierarchy[parent_pn].append((pn, qty))

                for p in parts:
                    # 匹配零件号（可能带_01后缀）
                    if p.part_number == pn or p.part_number.startswith(pn + "_"):
                        p.quantity = qty
                        if pn not in bom_order:
                            bom_order.append(pn)
                        # 如果子零件没有材料信息，从装配图继承
                        if not p.material and info.get("material"):
                            p.material = info["material"]
                            print(f"   📋 {p.part_number} 继承材料: {info['material'][:30]}...")
                        if not p.surface_treatment and info.get("surface_treatment"):
                            p.surface_treatment = info["surface_treatment"]

        # 更新零件信息（PDF提取的材料和表面处理）
        for p in parts:
            if p.part_number == name or p.part_number.startswith(name + "_"):
                if info.get("material"):
                    p.material = info["material"]
                if info.get("surface_treatment"):
                    p.surface_treatment = info["surface_treatment"]
                # 如果STEP没有提取到尺寸，尝试用PDF的
                if not p.weight and info.get("weight"):
                    p.weight = float(info["weight"])
                if not p.length and info.get("length"):
                    p.length = float(info["length"])
                if not p.width and info.get("width"):
                    p.width = float(info["width"])
                if not p.height and info.get("height"):
                    p.height = float(info["height"])

    # 第二遍：为没有材料的子零件尝试从装配图继承
    for p in parts:
        if not p.material and not p.is_assembly:
            # 查找可能的父装配图
            for asm_name, mat in assembly_materials.items():
                # 如果零件号包含装配图号的一部分
                if asm_name.split("_")[0] in p.part_number or p.part_number.split("-")[0] in asm_name:
                    p.material = mat
                    if asm_name in assembly_surface and not p.surface_treatment:
                        p.surface_treatment = assembly_surface[asm_name]
                    print(f"   📋 {p.part_number} 从 {asm_name} 继承材料")
                    break

    # 第四遍：根据材料类型自动设置默认表面处理
    # 如果表面处理为空或是"SEE -007"之类的引用，根据材料设置默认值
    def get_default_surface_treatment(material: str) -> str:
        """根据材料类型返回默认表面处理"""
        if not material:
            return None
        mat_upper = material.upper()
        # 铝合金 -> 阳极氧化
        if any(k in mat_upper for k in ["AL", "ALUMINUM", "ALUMINIUM", "2024", "6061", "7075", "5052"]):
            return "ANODIZE"
        # 不锈钢 -> 钝化
        if any(k in mat_upper for k in ["SS", "STAINLESS", "304", "316", "17-4", "15-5", "1.4"]):
            return "PASSIVATE"
        # 碳钢/合金钢 -> 镀锌或发黑
        if any(k in mat_upper for k in ["STEEL", "4130", "4140", "Q235"]):
            return "ZINC PLATE"
        return None

    for p in parts:
        if p.is_assembly:
            continue
        # 如果表面处理为空，或是引用文档（如 "SEE -007"）
        surface = p.surface_treatment or ""
        if not surface or "SEE" in surface.upper() or "-007" in surface:
            default_surface = get_default_surface_treatment(p.material)
            if default_surface:
                print(f"   🎨 {p.part_number} 自动设置表面处理: {default_surface} (基于材料 {p.material[:20] if p.material else ''}...)")
                p.surface_treatment = default_surface

    # 第三遍：计算嵌套BOM的总数量
    # 递归函数：计算某个零件在整个装配体中的总数量
    def calculate_total_quantity(part_number: str, parent_qty: int = 1, visited: set = None) -> int:
        """
        递归计算零件总数量
        例如：顶层装配体A包含3个子装配B，子装配B包含2个零件C
        则零件C的总数量 = 3 × 2 = 6
        """
        if visited is None:
            visited = set()

        # 防止循环引用
        if part_number in visited:
            return parent_qty
        visited.add(part_number)

        # 如果这个零件号有自己的BOM（它是子装配体）
        pn_base = part_number.split("_")[0] if "_" in part_number else part_number
        if pn_base in bom_hierarchy:
            # 它是个装配体，不需要计算它自己的数量
            return parent_qty
        else:
            # 它是最终零件，返回累积数量
            return parent_qty

    # 找出顶层装配体（没有被任何其他BOM引用的装配体）
    all_children = set()
    for parent, children in bom_hierarchy.items():
        for child_pn, _ in children:
            all_children.add(child_pn)

    top_assemblies = [p for p in bom_hierarchy.keys() if p not in all_children]

    # 递归计算每个零件的最终数量
    def propagate_quantities(parent_pn: str, multiplier: int = 1, visited: set = None):
        """从顶层装配体递归传播数量"""
        if visited is None:
            visited = set()

        if parent_pn in visited:
            return
        visited.add(parent_pn)

        if parent_pn not in bom_hierarchy:
            return

        for child_pn, child_qty in bom_hierarchy[parent_pn]:
            effective_qty = child_qty * multiplier

            # 更新零件数量
            for p in parts:
                pn_base = p.part_number.split("_")[0] if "_" in p.part_number else p.part_number
                if pn_base == child_pn or p.part_number.startswith(child_pn + "_"):
                    # 如果当前数量小于计算的有效数量，更新它
                    if p.quantity < effective_qty:
                        print(f"   🔢 {p.part_number} 数量更新: {p.quantity} → {effective_qty} (父级{parent_pn}×{multiplier})")
                        p.quantity = effective_qty

            # 递归处理子装配体
            propagate_quantities(child_pn, effective_qty, visited.copy())

    # 从顶层装配体开始传播数量
    if top_assemblies:
        print(f"   🏗️ 顶层装配体: {top_assemblies}")
        for top_asm in top_assemblies:
            propagate_quantities(top_asm, 1)

    # 按BOM顺序排序（但保留所有零件）
    if bom_order:
        part_map = {p.part_number: p for p in parts}
        sorted_parts = []
        added_parts = set()

        # 先添加装配体
        for p in parts:
            if p.is_assembly:
                sorted_parts.append(p)
                added_parts.add(p.part_number)

        # 按BOM顺序添加子件（支持带后缀的零件号匹配）
        for pn in bom_order:
            # 精确匹配
            if pn in part_map and pn not in added_parts:
                sorted_parts.append(part_map[pn])
                added_parts.add(pn)
            else:
                # 模糊匹配（零件号可能带_01后缀）
                for part_num, part in part_map.items():
                    if part_num not in added_parts and (part_num.startswith(pn + "_") or pn.startswith(part_num.split("_")[0])):
                        sorted_parts.append(part)
                        added_parts.add(part_num)
                        break

        # 添加未在BOM中但存在的零件
        for p in parts:
            if p.part_number not in added_parts:
                sorted_parts.append(p)

        parts = sorted_parts

    return BomProject(
        id=project_id,
        name=assembly_id or f"项目_{project_id}",
        created_at=datetime.now().isoformat(),
        assembly_id=assembly_id,
        parts=parts
    )


def save_to_history(project: BomProject):
    """保存到历史记录"""
    history = []
    if HISTORY_FILE.exists():
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            history = json.load(f)

    # 检查是否已存在
    history = [p for p in history if p["id"] != project.id]
    history.insert(0, project.model_dump())

    # 只保留最近20个项目
    history = history[:20]

    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)


# ============================================================
# 价格数据库管理 API
# ============================================================

@app.on_event("startup")
async def startup_event():
    """应用启动时初始化数据库"""
    init_db()


@app.get("/api/materials")
def api_list_materials(keyword: str = None):
    """获取材料价格列表"""
    if keyword:
        return search_materials(keyword)
    return list_materials()


@app.post("/api/materials")
def api_add_material(
    name: str,
    price: float,
    spec: str = None,
    standard: str = None,
    shape: str = None,
    currency: str = "CNY",
    supplier: str = None
):
    """添加/更新材料价格"""
    material_id = add_material(name, price, spec, standard, shape, currency, supplier)
    return {"id": material_id, "message": "材料价格已保存"}


@app.get("/api/materials/price")
def api_get_material_price(name: str, spec: str = None, standard: str = None):
    """查询材料价格"""
    result = get_material_price(name, spec, standard)
    if not result:
        raise HTTPException(status_code=404, detail="未找到该材料")
    return result


@app.get("/api/surface-treatments")
def api_list_surface_treatments():
    """获取表面处理价格列表"""
    return list_surface_treatments()


@app.post("/api/surface-treatments")
def api_add_surface_treatment(
    name: str,
    price_per_area: float = None,
    price_per_weight: float = None,
    min_price: float = None,
    description: str = None
):
    """添加/更新表面处理价格"""
    treatment_id = add_surface_treatment(name, price_per_area, price_per_weight, min_price, description)
    return {"id": treatment_id, "message": "表面处理价格已保存"}


@app.get("/api/machining-costs")
def api_list_machining_costs():
    """获取加工费用列表"""
    return list_machining_costs()


@app.post("/api/machining-costs")
def api_add_machining_cost(
    category: str,
    complexity: str = None,
    price_per_hour: float = None,
    price_per_weight: float = None,
    description: str = None
):
    """添加/更新加工费用"""
    cost_id = add_machining_cost(category, complexity, price_per_hour, price_per_weight, description)
    return {"id": cost_id, "message": "加工费用已保存"}


@app.post("/api/estimate-cost")
def api_estimate_cost(
    material: str,
    weight: float,
    surface_treatment: str = None,
    area: float = 0
):
    """快速估算成本"""
    return estimate_cost(material, weight, surface_treatment, area)


@app.post("/api/import-prices")
async def api_import_prices(file: UploadFile = File(...)):
    """从Excel导入价格数据"""
    if not file.filename.endswith(('.xlsx', '.xls')):
        raise HTTPException(status_code=400, detail="请上传Excel文件")

    # 保存临时文件
    temp_path = DATA_DIR / f"temp_{file.filename}"
    with open(temp_path, "wb") as f:
        content = await file.read()
        f.write(content)

    try:
        count = import_materials_from_excel(str(temp_path))
        return {"message": f"成功导入 {count} 条材料价格", "count": count}
    finally:
        temp_path.unlink(missing_ok=True)
