"""
BOM清单管理系统 - 后端API
"""

from fastapi import FastAPI, UploadFile, File, HTTPException, Body, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import traceback
from typing import Optional
import os
import json
import shutil
import uuid
import httpx
import asyncio
import zipfile
import re
from pathlib import Path
from datetime import datetime
from collections import defaultdict

from .services.pdf_extractor import extract_from_pdf
from .services.cost_calculator import calculate_costs, estimate_cost
from .services.excel_exporter import export_to_excel
from .services.catia_extractor import check_catia_available, get_available_engines
from .database import (
    init_db, list_materials, search_materials, add_material, get_material_price,
    list_surface_treatments, add_surface_treatment, get_surface_treatment_price,
    list_machining_costs, add_machining_cost, get_machining_cost,
    import_materials_from_excel, import_materials_from_excel_async,
    add_config, get_config, get_all_configs, delete_config
)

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

# 全局异常处理
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """捕获所有未处理的异常，返回友好错误信息"""
    error_detail = traceback.format_exc()
    print(f"[ERROR] 全局异常捕获: {exc}")
    print(f"[ERROR] 请求路径: {request.url}")
    print(f"[ERROR] 详细错误:\n{error_detail}")
    
    return JSONResponse(
        status_code=500,
        content={
            "detail": f"服务器处理出错: {str(exc)}",
            "error_type": type(exc).__name__
        }
    )

# 数据存储目录 - 使用绝对路径
BASE_DIR = Path(__file__).resolve().parent.parent

# 前端静态文件目录
FRONTEND_DIR = BASE_DIR.parent / "frontend"
if FRONTEND_DIR.exists():
    # 将静态文件挂载到/static路径，保留根路径给API
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")


@app.get("/", response_class=HTMLResponse)
def serve_root():
    """根路径服务前端页面"""
    frontend_path = FRONTEND_DIR / "index.html"
    if frontend_path.exists():
        return HTMLResponse(
            content=frontend_path.read_text(encoding="utf-8"),
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )
    return HTMLResponse(content="<h1>前端页面未找到</h1><p>请确保 frontend/index.html 存在</p>", status_code=404)


@app.get("/health")
async def health_check():
    """健康检查端点"""
    import sqlite3
    from .services.catia_extractor import check_catia_available
    
    # 检查数据库连接
    db_status = "ok"
    try:
        from .database import get_connection
        with get_connection() as conn:
            conn.execute("SELECT 1")
    except Exception as e:
        db_status = f"error: {str(e)}"
    
    # 检查CATIA状态
    catia_status = "ok" if check_catia_available() else "unavailable"
    
    # 检查文件系统
    fs_status = "ok" if os.path.exists(BASE_DIR) else "error"
    
    return {
        "status": "ok",
        "timestamp": datetime.utcnow().isoformat(),
        "services": {
            "database": db_status,
            "catia": catia_status,
            "filesystem": fs_status
        },
        "version": "1.0.0"
    }

DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
UPLOAD_DIR = DATA_DIR / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)
HISTORY_FILE = DATA_DIR / "history.json"


def sanitize_upload_filename(filename: str, fallback: str) -> str:
    """清理上传文件名，避免非法字符导致保存失败。"""
    clean_name = Path(filename).name
    clean_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', clean_name)
    clean_name = clean_name.strip()
    return clean_name or fallback


def extract_zip_archives(project_dir: Path) -> None:
    """解压项目目录中的 ZIP 压缩包，支持包含子目录结构的压缩包。"""
    zip_files = sorted(project_dir.glob("*.zip"))
    for zip_path in zip_files:
        extract_dir = project_dir / zip_path.stem
        extract_dir.mkdir(exist_ok=True)
        print(f"[ZIP] 解压文件: {zip_path.name} -> {extract_dir}")

        with zipfile.ZipFile(zip_path, "r") as archive:
            for member in archive.infolist():
                member_name = member.filename.replace("\\", "/").strip("/")
                if not member_name:
                    continue

                parts = [part for part in Path(member_name).parts if part not in ("", ".")]
                if not parts:
                    continue
                if any(part.startswith(".") for part in parts) or "__MACOSX" in parts:
                    continue

                target_path = extract_dir.joinpath(*parts).resolve()
                if extract_dir.resolve() not in target_path.parents and target_path != extract_dir.resolve():
                    continue

                if member.is_dir():
                    target_path.mkdir(parents=True, exist_ok=True)
                    continue

                target_path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, open(target_path, "wb") as target:
                    shutil.copyfileobj(source, target)

        print(f"[ZIP] 解压完成: {zip_path.name}")


def save_to_history(project):
    """保存项目历史"""
    history = []
    if HISTORY_FILE.exists():
        try:
            with open(HISTORY_FILE, 'r', encoding='utf-8') as f:
                history = json.load(f)
        except:
            pass
    
    # 移除旧的同名项目
    history = [p for p in history if p['id'] != project.id]
    
    # 添加新项目
    history.append({
        'id': project.id,
        'name': project.name,
        'created_at': project.created_at,
        'parts': [p.model_dump() for p in project.parts],
        'total_cost': project.total_cost
    })
    
    # 保存到文件
    try:
        with open(HISTORY_FILE, 'w', encoding='utf-8') as f:
            json.dump(history, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"保存历史失败: {e}")


# ============================================================
# 数据模型
# ============================================================

class ProjectCreate(BaseModel):
    name: str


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
    # 图纸文件信息
    file_url: Optional[str] = None  # 图纸文件路径
    file_type: Optional[str] = None  # 文件类型 PDF/STEP/CATIA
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


class ProgressEvent(BaseModel):
    step: str
    message: str
    progress: int
    total: int


# 进度管理器
class ProgressManager:
    def __init__(self):
        self.progress = defaultdict(dict)
    
    def set_progress(self, project_id: str, step: str, message: str, progress: int, total: int):
        self.progress[project_id] = {
            "step": step,
            "message": message,
            "progress": progress,
            "total": total
        }
    
    def get_progress(self, project_id: str) -> dict:
        return self.progress.get(project_id, {
            "step": "",
            "message": "",
            "progress": 0,
            "total": 100
        })
    
    def clear_progress(self, project_id: str):
        if project_id in self.progress:
            del self.progress[project_id]


progress_manager = ProgressManager()


# ============================================================
# API路由
# ============================================================

@app.get("/app", response_class=HTMLResponse)
def serve_frontend():
    """提供前端页面"""
    frontend_path = Path(__file__).parent.parent.parent / "frontend" / "index.html"
    if frontend_path.exists():
        return HTMLResponse(
            content=frontend_path.read_text(encoding="utf-8"),
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )
    return HTMLResponse(content="<h1>前端页面未找到</h1><p>请确保 frontend/index.html 存在</p>", status_code=404)


@app.get("/api")
def api_info():
    return {"message": "BOM清单管理系统 API", "version": "1.0.0"}


@app.post("/api/projects", response_model=BomProject)
async def create_project(project: ProjectCreate):
    """创建新项目"""
    project_id = str(uuid.uuid4())[:8]
    project = BomProject(
        id=project_id,
        name=project.name,
        created_at=datetime.utcnow().isoformat(),
        parts=[],
        total_cost=0
    )
    save_to_history(project)
    return project


@app.get("/api/projects/{project_id}/progress")
async def get_upload_progress(project_id: str):
    """获取上传和处理进度"""
    return progress_manager.get_progress(project_id)


@app.post("/api/projects/{project_id}/upload", response_model=BomProject)
async def upload_files(project_id: str, files: list[UploadFile] = File(...)):
    """上传物料文件夹"""
    project_dir = UPLOAD_DIR / project_id
    project_dir.mkdir(exist_ok=True)
    print(f"[DIR] 创建项目目录: {project_dir}")

    # 初始化进度
    progress_manager.set_progress(project_id, "upload", "正在上传文件...", 0, len(files))

    # 保存上传的文件
    uploaded_files = []
    for idx, file in enumerate(files):
        filename = sanitize_upload_filename(file.filename or "", f"file_{idx}")
        file_path = project_dir / filename
        print(f"[FILE] 保存文件: {filename} -> {file_path}")

        # 分块读取文件内容，实现真实的进度反馈
        total_size = 0
        chunk_size = 1024 * 1024  # 1MB chunks
        
        with open(file_path, "wb") as f:
            while True:
                content = await file.read(chunk_size)
                if not content:
                    break
                total_size += len(content)
                f.write(content)
                print(f"   已写入 {total_size} 字节")
        uploaded_files.append(filename)
        print(f"   写入完成，总大小: {total_size} 字节")

        # 更新上传进度
        progress = int((idx + 1) / len(files) * 25)
        progress_manager.set_progress(project_id, "upload", f"正在上传文件 ({idx + 1}/{len(files)})", progress, 100)

    extract_zip_archives(project_dir)

    # 解析BOM
    project = await parse_bom(project_id, project_dir)

    # 自动计算成本
    parts_data = [p.model_dump() for p in project.parts]
    parts_with_costs = calculate_costs(parts_data)
    total_cost = sum(p.get("total_cost", 0) or 0 for p in parts_with_costs if not p.get("is_assembly"))

    # 更新项目数据
    project.parts = [PartInfo(**p) for p in parts_with_costs]
    project.total_cost = round(total_cost, 2)
    print(f"   [COST] 自动计算成本完成，总成本: ¥{total_cost:.2f}")

    # 更新进度：成本计算完成
    progress_manager.set_progress(project_id, "cost", "处理完成！", 100, 100)

    # 保存到历史记录
    save_to_history(project)

    return project


@app.post("/api/upload", response_model=BomProject)
async def upload_files_old(files: list[UploadFile] = File(...)):
    """上传物料文件夹（旧版接口）"""
    project_id = str(uuid.uuid4())[:8]
    project_dir = UPLOAD_DIR / project_id
    project_dir.mkdir(exist_ok=True)
    print(f"[DIR] 创建项目目录: {project_dir}")

    # 保存上传的文件
    uploaded_files = []
    for file in files:
        # 处理文件路径（可能包含子目录）
        filename = Path(file.filename).name
        file_path = project_dir / filename
        print(f"[FILE] 保存文件: {filename} -> {file_path}")

        with open(file_path, "wb") as f:
            content = await file.read()
            f.write(content)
            print(f"   写入 {len(content)} 字节")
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
    print(f"   [COST] 自动计算成本完成，总成本: ¥{total_cost:.2f}")

    # 保存到历史记录
    save_to_history(project)

    return project


def save_project(project: BomProject):
    """保存项目到历史记录"""
    if not HISTORY_FILE.exists():
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump([project.model_dump()], f, ensure_ascii=False, indent=2)
        return

    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        history = json.load(f)

    for i, p in enumerate(history):
        if p["id"] == project.id:
            history[i] = project.model_dump()
            break
    else:
        history.append(project.model_dump())

    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)


def load_project(project_id: str) -> Optional[BomProject]:
    """加载项目（用于CATIA/STEP提取）"""
    if not HISTORY_FILE.exists():
        return None

    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        history = json.load(f)

    for p in history:
        if p["id"] == project_id:
            return BomProject(**p)

    return None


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

    return {"message": "项目已删除"}





@app.get("/api/step/status")
async def get_step_status():
    """获取STEP解析服务状态 - 使用catia_extractor双引擎"""
    engines = get_available_engines()

    if engines["pythonocc"]:
        return {
            "available": True,
            "mode": "pythonocc",
            "message": "pythonOCC engine ready (occ-step env)",
            "engines": {"catia": engines["catia"], "pythonocc": True}
        }
    elif engines["catia"]:
        return {
            "available": True,
            "mode": "catia",
            "message": "CATIA engine available for STEP files",
            "engines": {"catia": True, "pythonocc": False}
        }

    # 本地引擎不可用时，回退检查独立 STEP 微服务
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{STEP_SERVICE_URL}/health")
            if resp.status_code == 200:
                return {
                    "available": True,
                    "mode": "service",
                    "message": "STEP microservice ready",
                    "engines": {"catia": engines["catia"], "pythonocc": False}
                }
    except Exception:
        pass

    return {
        "available": False,
        "mode": "none",
        "message": "No STEP engine available. Install pythonOCC or CATIA V5",
        "engines": {"catia": False, "pythonocc": False}
    }


@app.get("/api/catia/status")
async def get_catia_status():
    """获取CATIA服务状态"""
    # 优先检查本地pycatia
    try:
        result = check_catia_available()
        if result.get("available"):
            return {
                "status": "ok",
                "catia_connected": True,
                "mode": "local"
            }
    except:
        pass

    # 如果本地不可用，尝试连接远程CATIA服务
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

    return {
        "status": "offline",
        "catia_connected": False,
        "mode": "local",
        "error": "CATIA V5 not running - please open CATIA V5 software first"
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

    # 查找CAD文件 (支持所有常见格式)
    cad_extensions = {
        # SolidWorks
        'sldprt', 'sldasm',
        # CATIA
        'catpart', 'catproduct',
        # STEP
        'step', 'stp',
        # IGES
        'iges', 'igs',
        # Parasolid
        'x_t', 'x_b',
        # UG NX
        'prt',
        # Creo/ProE
        'asm',
        # ACIS SAT
        'sat',
        # Inventor
        'iam', 'ipt'
    }
    
    cad_files = []
    for f in project_dir.iterdir():
        if f.is_file() and f.suffix.lower()[1:] in cad_extensions:
            cad_files.append(f)

    if not cad_files:
        raise HTTPException(status_code=400, detail="项目中没有CAD文件，请上传CAD文件（.CATPart, .SLDPRT, .STEP等）")

    # 使用本地pycatia提取（传入材料映射用于精确计算密度）
    try:
        material_mapping = {p.part_number: p.material for p in project.parts if p.material}
        results = batch_extract_from_catia_local(cad_files, material_mapping)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"CATIA提取失败: {str(e)}")

    # 更新零件信息（使用模糊匹配，支持文件名末尾的 _数字 后缀）
    import re
    updated_count = 0
    # 调试：打印results的key
    print(f"[CATIA] DEBUG: results keys = {list(results.keys())[:10]}")
    for p in project.parts:
        matched = False
        for fname, info in results.items():
            if not isinstance(info, dict):
                continue
            # fname 是文件名去扩展名
            fname_stripped = str(fname)
            part_base = re.sub(r'_\d+$', '', p.part_number)
            if fname_stripped == p.part_number or fname_stripped == part_base:
                print(f"[CATIA] DEBUG MATCH: fname='{fname_stripped}' == p.part_number='{p.part_number}' (base='{part_base}')")
                print(f"[CATIA] DEBUG: info.status={info.get('status')}, weight={info.get('weight')}")
                if info.get("status") == "success":
                    if info.get("weight"):
                        p.weight = info["weight"]
                    elif info.get("length") and info.get("width") and info.get("height") and p.material:
                        from .services.catia_extractor import calculate_weight_from_dimensions
                        p.weight = calculate_weight_from_dimensions(
                            info["length"], info["width"], info["height"], p.material
                        )
                    if info.get("area"):
                        p.area = info["area"]
                    if info.get("length"):
                        p.length = info["length"]
                    if info.get("width"):
                        p.width = info["width"]
                    if info.get("height"):
                        p.height = info["height"]
                    updated_count += 1
                matched = True
                break

    save_project(project)

    return {
        "message": f"CATIA提取完成，更新了 {updated_count} 个零件",
        "parts": [p.model_dump() for p in project.parts]
    }


@app.get("/api/debug/batch/{project_id}")
async def debug_batch(project_id: str):
    """调试端点：查看batch_extract的原始返回"""
    import re
    project_dir = UPLOAD_DIR / project_id
    if not project_dir.exists():
        return {"error": "项目不存在"}
    cad_extensions = {'.sldprt', '.sldasm', '.catpart', '.catproduct', '.step', '.stp', '.iges', '.igs', '.x_t', '.x_b', '.prt', '.asm', '.sat', '.iam', '.ipt'}
    cad_files = [f for f in project_dir.iterdir() if f.is_file() and f.suffix.lower() in cad_extensions]
    results = {}
    for fp in cad_files:
        fp = Path(fp)
        stem = fp.stem
        stem_stripped = re.sub(r'_\d+$', '', stem)
        results[fp.name] = {"key": stem_stripped, "stem": stem, "suffix": fp.suffix}
    return {"cad_files_count": len(cad_files), "results_keys": {k: v for k, v in list(results.items())[:5]}}


async def check_catia_service() -> dict:
    """检查CATIA服务状态"""
    # 优先检查本地pycatia
    try:
        from pycatia import catia
        caa = catia()
        if caa:
            return {"status": "ok", "catia_connected": True, "source": "local"}
    except:
        pass
    
    # 如果本地pycatia不可用，尝试远程服务
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{CATIA_SERVICE_URL}/health")
            if resp.status_code == 200:
                return resp.json()
    except:
        pass
    return {"status": "offline", "catia_connected": False, "source": "none"}


# ============================================================
# 配置管理 API
# ============================================================

class ConfigItem(BaseModel):
    key: str
    value: str
    description: Optional[str] = None


class ConfigUpdateRequest(BaseModel):
    key: str
    value: str
    description: Optional[str] = None


@app.get("/api/config")
def get_configs():
    """获取所有配置"""
    try:
        configs = get_all_configs()
        return {"success": True, "data": configs}
    except Exception as e:
        return {"success": False, "error": str(e)}


@app.post("/api/config")
def create_config(config: ConfigItem):
    """创建或更新配置"""
    try:
        add_config(config.key, config.value, config.description)
        return {"success": True, "message": f"配置 {config.key} 已保存"}
    except Exception as e:
        return {"success": False, "error": str(e)}


@app.delete("/api/config/{key}")
def delete_config_endpoint(key: str):
    """删除配置"""
    try:
        success = delete_config(key)
        if success:
            return {"success": True, "message": f"配置 {key} 已删除"}
        return {"success": False, "error": "配置不存在"}
    except Exception as e:
        return {"success": False, "error": str(e)}


@app.post("/api/import-materials")
async def import_materials_from_excel_endpoint(file: UploadFile = File(...), clear: bool = False):
    """从Excel导入材料价格"""
    try:
        # 保存上传的文件
        import tempfile
        with tempfile.NamedTemporaryFile(suffix='.xlsx', delete=False) as tmp:
            content = await file.read()
            tmp.write(content)
            tmp_path = tmp.name
        
        # 导入材料（使用 async 版本，支持清空选项）
        count = await import_materials_from_excel_async(tmp_path, clear=clear)
        
        # 删除临时文件
        import os as os_module
        os_module.unlink(tmp_path)
        
        return {"success": True, "message": f"成功导入 {count} 条材料价格记录"}
    except Exception as e:
        return {"success": False, "error": str(e)}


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
        print(f"[WARN] CATIA服务调用失败: {e}")

    return {}


def batch_extract_from_catia_local(file_paths: list, material_mapping: dict = None) -> dict:
    """使用本地pycatia批量提取属性"""
    from app.services.catia_extractor import batch_extract
    
    results = batch_extract(file_paths, material_mapping=material_mapping or {})
    
    success_count = sum(1 for r in results.values() if r.get("status") == "success")
    print(f"[INFO] 使用本地CATIA提取 {len(file_paths)} 个文件...")
    print(f"[OK] CATIA提取完成，成功: {success_count}/{len(file_paths)}")
    
    return results


@app.post("/api/projects/{project_id}/step-extract")
async def extract_with_step(project_id: str):
    """使用pythonOCC从STEP文件提取尺寸（代理到STEP微服务）"""
    project = get_project(project_id)
    project_dir = UPLOAD_DIR / project_id

    if not project_dir.exists():
        raise HTTPException(status_code=404, detail="项目文件不存在")

    # 查找STEP文件
    step_files = list(project_dir.glob("*.step")) + list(project_dir.glob("*.STEP")) + \
                 list(project_dir.glob("*.stp")) + list(project_dir.glob("*.STP"))

    if not step_files:
        raise HTTPException(
            status_code=400,
            detail="No STEP files found. Please upload STEP files first, and make sure the filename (without extension) matches the part number."
        )

    # 构建材料映射（从已有零件信息）
    material_mapping = {}
    for p in project.parts:
        for sf in step_files:
            if sf.stem == p.part_number and p.material:
                material_mapping[sf.stem] = p.material

    # 调用STEP微服务（代理模式，不再依赖本地pythonOCC）
    results = await batch_extract_from_step_service(step_files, material_mapping)

    if not results or results.get("status") == "error":
        raise HTTPException(
            status_code=502,
            detail=f"STEP microservice call failed: {results.get('message', results.get('error', 'unknown error'))}"
        )

    # 更新零件信息
    # step_server /batch-extract 返回格式: {"filename1": {...data...}, "filename2": {...}}
    updated_count = 0
    for p in project.parts:
        # 尝试匹配文件名（stem = 无扩展名的文件名）
        matched = False
        for fname, data in results.items():
            if not isinstance(data, dict):
                continue
            # fname 是文件名（带扩展名），stem 是去扩展名
            fname_stem = str(Path(fname).stem)
            # 去掉末尾的 _数字 后缀（如 AB-08-003-02_06 -> AB-08-003-02）
            import re
            fname_base = re.sub(r'_\d+$', '', fname_stem)
            if fname_base == p.part_number or fname_stem == p.part_number:
                p.weight = data.get("weight", p.weight)
                p.length = data.get("length", p.length)
                p.width = data.get("width", p.width)
                p.height = data.get("height", p.height)
                surface_area_mm2 = data.get("surface_area")
                if surface_area_mm2:
                    p.area = round(surface_area_mm2 / 1_000_000, 6)  # mm² -> m²
                matched = True
                updated_count += 1
                break

    print(f"[STEP] Updated {updated_count} parts from STEP extraction")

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
        "message": f"STEP extraction done, updated {updated_count} part(s)",
        "results": results,
        "parts": [p.model_dump() for p in project.parts]
    }


@app.post("/api/projects/{project_id}/pdf-extract")
async def extract_with_pdf(project_id: str):
    """使用AI从PDF图纸提取BOM清单"""
    from .services.pdf_extractor import extract_from_pdf
    
    project = get_project(project_id)
    project_dir = UPLOAD_DIR / project_id
    
    if not project_dir.exists():
        raise HTTPException(status_code=404, detail="项目文件不存在")
    
    # 查找PDF文件
    pdf_files = []
    for ext in [".pdf", ".PDF"]:
        pdf_files.extend(list(project_dir.glob(f"*{ext}")))
    
    if not pdf_files:
        raise HTTPException(status_code=400, detail="没有找到PDF文件")
    
    results = {}
    updated_count = 0
    
    for pdf_file in pdf_files:
        try:
            print(f"[PDF] 正在识别: {pdf_file.name}")
            # extract_from_pdf 是同步函数，使用 asyncio.to_thread 在线程中运行
            info = await asyncio.to_thread(extract_from_pdf, str(pdf_file))
            
            if info and (info.get("material") or info.get("surface_treatment")):
                results[pdf_file.name] = {"status": "success", **info}
                updated_count += 1
                print(f"[PDF] 识别成功: {pdf_file.name}, 材料={info.get('material')}, 表处={info.get('surface_treatment')}")
            else:
                results[pdf_file.name] = {"status": "failed", "error": "未能提取到有效信息"}
                print(f"[PDF] 识别失败: {pdf_file.name}")
        except Exception as e:
            results[pdf_file.name] = {"status": "failed", "error": str(e)}
            print(f"[PDF] 识别异常: {pdf_file.name}, {e}")
    
    return {
        "message": f"PDF提取完成，成功处理 {updated_count}/{len(pdf_files)} 个文件",
        "results": results,
        "total": len(pdf_files),
        "success": updated_count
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
                    print(f"[WARN] STEP解析失败 {file_path.name}: {resp.text}")
                    return {}
    except Exception as e:
        print(f"[WARN] STEP服务连接失败: {e}")
        return {}


async def batch_extract_from_step_service(file_paths: list[Path], material_mapping: dict = None) -> dict:
    """
    批量调用STEP微服务，支持本地 OCC subprocess fallback
    优先级: 微服务(5001) > 本地OCC子进程 > 错误
    """
    # 优先尝试微服务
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

            for _, (_, f) in files:
                f.close()

            if resp.status_code == 200:
                print(f"[STEP] 微服务批量解析成功: {len(file_paths)} 个文件")
                return resp.json()
            else:
                print(f"[WARN] STEP微服务返回错误: {resp.status_code}")
    except Exception as e:
        print(f"[WARN] STEP微服务连接失败: {e}，尝试本地OCC fallback...")

    # Fallback: 使用 catia_extractor 的 OCC 子进程
    try:
        from app.services.catia_extractor import extract_with_pythonocc
        results = {}
        for fp in file_paths:
            fp = Path(fp)
            material = (material_mapping or {}).get(fp.stem)
            result = extract_with_pythonocc(str(fp), material)
            if result and result.get("status") == "success":
                results[fp.name] = result
            else:
                results[fp.name] = {"status": "error", "error": result.get("error", "OCC提取失败")}
        print(f"[STEP] 本地OCC fallback完成: {sum(1 for v in results.values() if v.get('status')=='success')}/{len(file_paths)} 个文件")
        return results
    except Exception as e:
        print(f"[ERROR] 本地OCC fallback也失败: {e}")
        return {"status": "error", "error": f"STEP微服务和本地OCC都不可用: {e}"}


async def check_step_service() -> bool:
    """检查STEP服务是否可用"""
    engines = get_available_engines()
    if engines["pythonocc"] or engines["catia"]:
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
    
    # 使用字典管理零件，确保不重复
    parts_dict = {}
    
    # 支持所有常见CAD格式
    cad_extensions = {
        # SolidWorks
        '.sldprt': 'sldprt',
        '.sldasm': 'sldasm',
        # CATIA
        '.catpart': 'catpart',
        '.catproduct': 'catproduct',
        # STEP
        '.step': 'step',
        '.stp': 'step',
        # IGES
        '.iges': 'iges',
        '.igs': 'iges',
        # Parasolid
        '.x_t': 'parasolid',
        '.x_b': 'parasolid',
        # UG NX
        '.prt': 'nx',
        # Creo/ProE
        '.prt': 'proe',
        '.asm': 'proe',
        # ACIS SAT
        '.sat': 'sat',
        # Inventor
        '.iam': 'inventor',
        '.ipt': 'inventor'
    }

    def get_clean_part_number(filename: str) -> str:
        """获取清理后的零件号（去掉_以后的内容）"""
        name = Path(filename).stem
        if '_' in name:
            name = name.split('_')[0]
        return name

    # 扫描文件：优先处理PDF文件，再处理CAD文件补充信息
    pdf_files = []
    cad_files = []
    
    # 1. 先处理PDF文件，提取BOM清单，只有BOM清单中的零件才创建
    # 存储装配图的材料信息，用于传递给子零件
    assembly_materials = {}  # {装配图名称: 材料}
    assembly_surface = {}    # {装配图名称: 表面处理}

    # 存储BOM层级关系，用于计算嵌套数量
    # bom_hierarchy[父件号] = [(子件号, 数量), ...]
    bom_hierarchy = {}

    # 先扫描所有PDF，收集BOM清单信息
    pdf_bom_data = {}  # {pdf文件名: 提取的信息}

    # 更新进度：开始PDF识别
    progress_manager.set_progress(project_id, "pdf", "正在识别PDF文件...", 25, 100)

    all_files = [f for f in sorted(project_dir.rglob("*")) if f.is_file()]

    # 收集所有PDF文件
    pdf_files = [f for f in all_files if f.suffix.lower() == ".pdf"]
    print(f"[PDF] 发现 {len(pdf_files)} 个PDF文件")
    
    for idx, f in enumerate(pdf_files):
        print(f"[PDF] 正在识别: {f.name}")
        info = await extract_from_pdf(str(f))
        if not info:
            print(f"[PDF] 识别失败: {f.name}")
            continue

        name = get_clean_part_number(f.name)
        pdf_bom_data[name] = info
        print(f"[PDF] 识别成功: {name}, 类型: {info.get('drawing_type', '未知')}, BOM清单: {len(info.get('bom_list', []))} 项")
        
        # 更新PDF识别进度
        pdf_progress = 25 + int((idx + 1) / len(pdf_files) * 10)
        progress_manager.set_progress(project_id, "pdf", f"正在识别PDF ({idx + 1}/{len(pdf_files)})", pdf_progress, 100)

    # 根据BOM清单创建零件
    for pdf_name, info in pdf_bom_data.items():
        # 获取标准零件号（去掉_01后缀）
        parent_pn = pdf_name.split("_")[0] if "_" in pdf_name else pdf_name
        is_assembly_pdf = info.get("drawing_type") == "装配图" or info.get("bom_list")

        # 只有装配图且有BOM清单时才处理
        if is_assembly_pdf and info.get("bom_list"):
            assembly_id = pdf_name
            
            # 创建装配体（如果不存在）
            if pdf_name not in parts_dict:
                parts_dict[pdf_name] = PartInfo(part_number=pdf_name, is_assembly=True)
            
            # 保存装配图的材料和表面处理
            if info.get("material"):
                assembly_materials[pdf_name] = info["material"]
                parts_dict[pdf_name].material = info["material"]
            if info.get("surface_treatment"):
                assembly_surface[pdf_name] = info["surface_treatment"]
                parts_dict[pdf_name].surface_treatment = info["surface_treatment"]

            # 记录BOM层级关系
            bom_hierarchy[parent_pn] = []

            # 根据BOM清单创建子零件
            for item in info["bom_list"]:
                pn = item.get("part_number", "")
                qty = item.get("quantity", 1)

                if not pn:
                    continue

                # 清理BOM中的零件号
                clean_pn = get_clean_part_number(pn)

                # 记录父子关系
                bom_hierarchy[parent_pn].append((clean_pn, qty))

                # 只有BOM清单中列出的零件才创建
                if clean_pn not in parts_dict:
                    parts_dict[clean_pn] = PartInfo(part_number=clean_pn)
                
                # 设置数量
                parts_dict[clean_pn].quantity = qty
                if clean_pn not in bom_order:
                    bom_order.append(clean_pn)
        else:
            # 如果不是装配图或没有BOM清单，从PDF文件名创建零件
            if parent_pn not in parts_dict:
                parts_dict[parent_pn] = PartInfo(part_number=parent_pn)
                if info.get("material"):
                    parts_dict[parent_pn].material = info["material"]
                if info.get("surface_treatment"):
                    parts_dict[parent_pn].surface_treatment = info["surface_treatment"]
                if parent_pn not in bom_order:
                    bom_order.append(parent_pn)

    # 2. 收集CAD文件
    for f in all_files:
        ext = f.suffix.lower()
        name = get_clean_part_number(f.name)

        if ext == '.sldasm':
            # 装配体：记录但不创建零件
            cad_files.append(f)
            if name not in parts_dict:
                parts_dict[name] = PartInfo(part_number=name, is_assembly=True)
        elif ext == '.sldprt':
            sldprt_files.append(f)
            cad_files.append(f)
        elif ext in ['.step', '.stp']:
            step_files.append(f)
            cad_files.append(f)
        elif ext in cad_extensions:
            cad_files.append(f)

        # 如果没有PDF（parts_dict为空），从CAD文件名自动创建零件
        if not pdf_files and name and name not in parts_dict and ext not in ['.sldasm']:
            parts_dict[name] = PartInfo(part_number=name)
            if name not in bom_order:
                bom_order.append(name)
            # 如果有PDF提取的材料信息，继承过来
            if name in pdf_bom_data:
                parts_dict[name].material = pdf_bom_data[name].get("material")
                parts_dict[name].surface_treatment = pdf_bom_data[name].get("surface_treatment")

    # 将字典转换为列表
    parts = list(parts_dict.values())
    
    print(f"[BOM] 零件创建统计: PDF文件={len(pdf_files)}, CAD文件={len(cad_files)}, 创建零件={len(parts)}")

    # ─────────────────────────────────────────────────────────
    # ⚠️ 上传时自动提取已禁用，尺寸由用户手动点击按钮提取
    # 如需开启，删除下面的注释
    #
    # # 优先使用STEP文件提取尺寸（不需要商业软件）
    # if step_files:
    #     progress_manager.set_progress(project_id, "step", "正在解析STEP文件...", 50, 100)
    #     step_available = await check_step_service()
    #     if step_available:
    #         for idx, sf in enumerate(step_files):
    #             clean_name = get_clean_part_number(sf.name)
    #             material = parts_dict[clean_name].material if clean_name in parts_dict and parts_dict[clean_name].material else None
    #             if HAS_OCC:
    #                 info = await extract_from_step(str(sf), material)
    #             else:
    #                 info = await extract_from_step_service(sf, material)
    #             if info and clean_name in parts_dict:
    #                 parts_dict[clean_name].weight = info.get("weight")
    #                 parts_dict[clean_name].length = info.get("length")
    #                 parts_dict[clean_name].width = info.get("width")
    #                 parts_dict[clean_name].height = info.get("height")
    #                 if info.get("surface_area"):
    #                     parts_dict[clean_name].area = round(info["surface_area"] / 1_000_000, 6)
    #             step_progress = 50 + int((idx + 1) / len(step_files) * 20)
    #             progress_manager.set_progress(project_id, "step", f"解析STEP ({idx+1}/{len(step_files)})", step_progress, 100)
    #
    # # CATIA自动提取（无STEP文件时）
    # if cad_files_to_extract and not step_files:
    #     catia_status = await check_catia_service()
    #     if catia_status.get("status") == "ok" and catia_status.get("catia_connected"):
    #         catia_results = await batch_extract_from_catia(cad_files_to_extract)
    #         for part_number, info in catia_results.items():
    #             clean_pn = get_clean_part_number(part_number)
    #             if clean_pn in parts_dict and info.get("status") == "success":
    #                 parts_dict[clean_pn].weight = info.get("weight")
    #                 parts_dict[clean_pn].area = info.get("area")
    #                 parts_dict[clean_pn].length = info.get("length")
    #                 parts_dict[clean_pn].width = info.get("width")
    #                 parts_dict[clean_pn].height = info.get("height")
    # ─────────────────────────────────────────────────────────

    # 第二遍：为没有材料的子零件尝试从装配图继承
    for part_number, part in parts_dict.items():
        if not part.material and not part.is_assembly:
            # 查找可能的父装配图
            for asm_name, mat in assembly_materials.items():
                # 如果零件号包含装配图号的一部分
                if asm_name.split("_")[0] in part_number or part_number.split("-")[0] in asm_name:
                    part.material = mat
                    if asm_name in assembly_surface and not part.surface_treatment:
                        part.surface_treatment = assembly_surface[asm_name]
                    print(f"   📋 {part_number} 从 {asm_name} 继承材料")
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

    for part_number, part in parts_dict.items():
        if part.is_assembly:
            continue
        # 如果表面处理为空，或是引用文档（如 "SEE -007"）
        surface = part.surface_treatment or ""
        if not surface or "SEE" in surface.upper() or "-007" in surface:
            default_surface = get_default_surface_treatment(part.material)
            if default_surface:
                print(f"   🎨 {part_number} 自动设置表面处理: {default_surface} (基于材料 {part.material[:20] if part.material else ''}...)")
                part.surface_treatment = default_surface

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
            if child_pn in parts_dict:
                # 如果当前数量小于计算的有效数量，更新它
                if parts_dict[child_pn].quantity < effective_qty:
                    print(f"   🔢 {child_pn} 数量更新: {parts_dict[child_pn].quantity} → {effective_qty} (父级{parent_pn}×{multiplier})")
                    parts_dict[child_pn].quantity = effective_qty

            # 递归处理子装配体
            propagate_quantities(child_pn, effective_qty, visited.copy())

    # 从顶层装配体开始传播数量
    if top_assemblies:
        print(f"   🏗️ 顶层装配体: {top_assemblies}")
        for top_asm in top_assemblies:
            propagate_quantities(top_asm, 1)

    # 按BOM顺序排序（但保留所有零件）
    if bom_order:
        sorted_parts = []
        added_parts = set()

        # 先添加装配体
        for part_number, part in parts_dict.items():
            if part.is_assembly:
                sorted_parts.append(part)
                added_parts.add(part_number)

        # 按BOM顺序添加子件（支持带后缀的零件号匹配）
        for pn in bom_order:
            # 精确匹配
            if pn in parts_dict and pn not in added_parts:
                sorted_parts.append(parts_dict[pn])
                added_parts.add(pn)
            else:
                # 模糊匹配（零件号可能带_01后缀）
                for part_number, part in parts_dict.items():
                    if part_number not in added_parts and (part_number.startswith(pn + "_") or pn.startswith(part_number.split("_")[0])):
                        sorted_parts.append(part)
                        added_parts.add(part_number)
                        break

        # 添加未在BOM中但存在的零件
        for part_number, part in parts_dict.items():
            if part_number not in added_parts:
                sorted_parts.append(part)

        parts = sorted_parts
    else:
        # 如果没有BOM顺序，直接使用字典中的所有零件
        parts = list(parts_dict.values())

    # 更新进度：开始成本计算
    progress_manager.set_progress(project_id, "cost", "正在计算成本...", 75, 100)

    print(f"[BOM] 共识别 {len(parts)} 个零件")
    for p in parts:
        print(f"  - {p.part_number}: 材料={p.material}, 数量={p.quantity}")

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
    
    # 从环境变量加载DASHSCOPE_API_KEY到数据库
    import os
    api_key = os.getenv("DASHSCOPE_API_KEY")
    if api_key:
        existing_key = get_config("DASHSCOPE_KEY")
        if not existing_key:
            add_config("DASHSCOPE_KEY", api_key, "DashScope API密钥 - 用于AI智能识别")
            print(f"[OK] 从环境变量加载DashScope API Key: {api_key[:8]}...")
    
    # 检查STEP服务是否可用（pythonocc在occ-step环境，由独立服务提供）
    try:
        import subprocess
        import os
        
        # 自动查找 occ-step 环境
        occ_python = ""
        # 方法1: 常见 conda 路径
        home = os.path.expanduser("~")
        for conda_dir in [os.path.join(home, "miniconda3"), os.path.join(home, "anaconda3")]:
            candidate = os.path.join(conda_dir, "envs", "occ-step", "python.exe")
            if os.path.exists(candidate):
                occ_python = candidate
                break
        # 方法2: 通过 conda run 查找
        if not occ_python:
            try:
                result = subprocess.run(
                    ["conda", "run", "-n", "occ-step", "python", "-c", "import sys; print(sys.executable)"],
                    capture_output=True, text=True, timeout=10
                )
                if result.returncode == 0:
                    occ_python = result.stdout.strip()
            except Exception:
                pass
        
        if os.path.exists(occ_python):
            # 测试occ-step环境是否有pythonocc-core
            dll_path = os.path.join(os.path.dirname(occ_python), "Library", "bin")
            env = dict(os.environ)
            if dll_path not in env.get("PATH", ""):
                env["PATH"] = dll_path + os.pathsep + env.get("PATH", "")
            
            result = subprocess.run(
                [occ_python, '-c', 'from OCC.Core.STEPControl import STEPControl_Reader; print("OK")'],
                capture_output=True,
                text=True,
                env=env
            )
            if result.returncode == 0:
                print(f"[OK] pythonocc conda环境(occ-step)已验证")
            else:
                print(f"[WARN] pythonocc(occ-step)验证失败: {result.stderr.strip()}")
                print(f"[INFO] STEP提取将通过STEP服务(port 5001)进行")
        else:
            print(f"[WARN] 未找到occ-step环境: {occ_python}")
            print(f"[INFO] STEP提取将通过STEP服务(port 5001)进行")
    except Exception as e:
        print(f"[WARN] 检查pythonocc环境异常: {e}")
        print(f"[INFO] STEP提取将通过STEP服务(port 5001)进行")


@app.get("/api/test-occ")
async def test_occ():
    """测试pythonOCC是否可用"""
    engines = get_available_engines()
    
    return {
        "success": True,
        "message": "pythonOCC engine ready" if engines["pythonocc"] else "pythonOCC not available",
        "available": engines["pythonocc"],
        "mode": "pythonocc" if engines["pythonocc"] else "none",
        "engines": engines
    }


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
    supplier: str = None,
    density: float = None
):
    """添加/更新材料价格（可同时设置密度）"""
    material_id = add_material(name, price, spec, standard, shape, currency, supplier, density)
    return {"id": material_id, "message": "材料价格已保存"}


@app.post("/api/materials/density")
def api_set_material_density(
    name: str = Body(..., description="材料名称，如 6061, 17-4 PH"),
    density: float = Body(..., description="密度 g/cm³，如 2.7, 7.78"),
):
    """设置材料密度（单独接口，不需要填价格）"""
    with __import__('app.database', fromlist=['get_connection']).get_connection() as conn:
        cursor = conn.cursor()
        # 如果材料已存在则只更新密度，不存在则以密度=0价格插入
        cursor.execute("""
            INSERT INTO materials (name, price, density, updated_at)
            VALUES (?, 0, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(name, spec, standard, shape) DO UPDATE SET
                density = excluded.density,
                updated_at = CURRENT_TIMESTAMP
        """, (name, density))
        conn.commit()
    return {"message": f"已设置 {name} 密度 = {density} g/cm³"}


@app.get("/api/materials/density")
def api_get_all_densities():
    """查询所有材料的密度设置"""
    with __import__('app.database', fromlist=['get_connection']).get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT name, spec, density, price, currency
            FROM materials
            WHERE density IS NOT NULL
            ORDER BY name
        """)
        rows = cursor.fetchall()
    return [dict(r) for r in rows]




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


@app.get("/api/configs")
def get_configs():
    """获取配置列表"""
    from .database import get_all_configs
    return get_all_configs()


@app.post("/api/configs")
def update_config(key: str = Body(...), value: str = Body(...), description: str = Body(None)):
    """更新配置"""
    from .database import add_config
    config = add_config(key, value, description)
    return {"id": config.get("id"), "message": "配置已保存"}
