"""
CAD属性提取服务 - 双引擎独立版
支持两种提取引擎：
1. CATIA 引擎 - 需要安装 CATIA V5，精度最高
2. pythonOCC 引擎 - 开源免费，支持 STEP/IGES 等中性格式

使用方式：
    from catia_extractor import extract_part_properties

    # 默认自动选择（优先CATIA）
    result = extract_part_properties("零件.STEP", "6061")

    # 指定引擎
    result = extract_part_properties("零件.STEP", "6061", engine="catia")
    result = extract_part_properties("零件.STEP", "6061", engine="pythonocc")
"""

import subprocess
import json
import sys
from pathlib import Path
import os

# Windows控制台编码修复
if sys.platform == 'win32':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

# ═══════════════════════════════════════════════════════════════════
# 引擎检测
# ═══════════════════════════════════════════════════════════════════

# CATIA (pycatia)
try:
    from pycatia import catia
    HAS_PYCATIA = True
except ImportError:
    HAS_PYCATIA = False

# pythonOCC (occ-step 环境) - 自动检测路径
HAS_OCC = False

def _find_occ_python() -> str:
    """自动查找 occ-step 环境的 python.exe"""
    import shutil
    # 1. 常见 conda 安装路径
    candidates = []
    # 当前用户的 conda
    home = os.path.expanduser("~")
    for conda_dir in [os.path.join(home, "miniconda3"), os.path.join(home, "anaconda3")]:
        candidates.append(os.path.join(conda_dir, "envs", "occ-step", "python.exe"))
    # 全局 conda
    for p in os.environ.get("PATH", "").split(os.pathsep):
        conda_root = os.path.normpath(os.path.join(p, "..", ".."))
        candidates.append(os.path.join(conda_root, "envs", "occ-step", "python.exe"))
    # 2. 通过 conda 命令查找
    try:
        result = subprocess.run(
            ["conda", "run", "-n", "occ-step", "python", "-c", "import sys; print(sys.executable)"],
            capture_output=True, text=True, timeout=10
        )
        if result.returncode == 0:
            candidates.insert(0, result.stdout.strip())
    except Exception:
        pass
    # 3. shutil 查找
    found = shutil.which("python", path=os.pathsep.join(
        [os.path.join(os.path.dirname(c), "..") for c in candidates if os.path.exists(c)]
    ))
    if found:
        candidates.insert(0, found)
    # 返回第一个存在的
    for c in candidates:
        c = os.path.normpath(c)
        if os.path.exists(c):
            return c
    return ""

OCC_PYTHON = _find_occ_python()
OCC_DLL_PATH = os.path.join(os.path.dirname(OCC_PYTHON), "Library", "bin") if OCC_PYTHON else ""


def _check_occ() -> bool:
    """检查 occ-step 环境是否可用"""
    global HAS_OCC
    if HAS_OCC:
        return True
    if os.path.exists(OCC_PYTHON):
        HAS_OCC = True
        return True
    return False


def get_available_engines() -> dict:
    """获取当前可用的引擎"""
    return {
        "catia": HAS_PYCATIA,
        "pythonocc": _check_occ()
    }


# ═══════════════════════════════════════════════════════════════════
# pythonOCC 引擎 - 纯 Python 实现，开源免费
# ═══════════════════════════════════════════════════════════════════

def _occ_subprocess_extract(filepath: str) -> dict:
    """通过 occ-step 子进程提取 STEP/IGES 文件的几何信息"""
    if not _check_occ():
        return None

    script = f"""
import os
os.environ['PATH'] = r'{OCC_DLL_PATH}' + ';' + os.environ.get('PATH', '')
from OCC.Core.STEPControl import STEPControl_Reader
from OCC.Core.IFSelect import IFSelect_RetDone
from OCC.Core.BRepBndLib import brepbndlib_Add
from OCC.Core.BRepGProp import brepgprop_VolumeProperties, brepgprop_SurfaceProperties
from OCC.Core.GProp import GProp_GProps
from OCC.Core.Bnd import Bnd_Box
import json

reader = STEPControl_Reader()
status = reader.ReadFile(r'{filepath}')
if status != IFSelect_RetDone:
    print(json.dumps({{"error": "read_failed"}}))
else:
    reader.TransferRoots()
    shape = reader.OneShape()
    bbox = Bnd_Box()
    brepbndlib_Add(shape, bbox)
    xmin, ymin, zmin, xmax, ymax, zmax = bbox.Get()
    dims = sorted([abs(xmax - xmin), abs(ymax - ymin), abs(zmax - zmin)], reverse=True)
    props = GProp_GProps()
    brepgprop_VolumeProperties(shape, props)
    volume = props.Mass()
    # 计算表面积
    surf_props = GProp_GProps()
    brepgprop_SurfaceProperties(shape, surf_props)
    area = surf_props.Mass()
    print(json.dumps({{"length": dims[0], "width": dims[1], "height": dims[2], "volume": volume, "area": area}}))
"""
    try:
        result = subprocess.run(
            [OCC_PYTHON, "-c", script],
            capture_output=True, text=True, timeout=60
        )
        if result.returncode == 0 and result.stdout.strip():
            for line in reversed(result.stdout.strip().splitlines()):
                line = line.strip()
                if line.startswith('{'):
                    data = json.loads(line)
                    if 'error' not in data:
                        return data
    except Exception as e:
        print(f"[pythonOCC] subprocess error: {e}")
    return None


def extract_with_pythonocc(filepath: str, material: str = None) -> dict:
    """
    使用 pythonOCC 提取 CAD 文件尺寸（通过 occ-step 子进程）
    支持格式: STEP, STP, IGES, IGS, X_T, X_B, SAT
    """
    if not _check_occ():
        return {"error": "pythonOCC 环境不可用 (occ-step)", "engine": "pythonOCC", "status": "error"}

    print(f"[pythonOCC] 读取文件: {Path(filepath).name}")
    data = _occ_subprocess_extract(filepath)
    if not data:
        return {"error": "pythonOCC 无法读取文件", "engine": "pythonOCC", "status": "error"}

    dims = sorted([data['length'], data['width'], data['height']], reverse=True)
    volume_mm3 = data.get('volume', 0.0)
    area_mm2 = data.get('area', 0.0)
    density = get_density(material)
    weight = calculate_weight_from_volume(volume_mm3, material)

    print(f"[pythonOCC] 尺寸: {dims[0]:.2f} x {dims[1]:.2f} x {dims[2]:.2f} mm")
    print(f"[pythonOCC] 体积: {volume_mm3:.2f} mm3")
    print(f"[pythonOCC] 表面积: {area_mm2:.2f} mm2 ({area_mm2/1e6:.6f} m2)")
    print(f"[pythonOCC] 重量: {weight:.6f} kg")

    return {
        "part_number": Path(filepath).stem,
        "weight": weight,
        "volume": round(volume_mm3, 2),
        "area": round(area_mm2 / 1e6, 6),  # mm² → m²
        "length": round(dims[0], 2),
        "width": round(dims[1], 2),
        "height": round(dims[2], 2),
        "density_used": density,
        "status": "success",
        "engine": "pythonOCC"
    }


# ═══════════════════════════════════════════════════════════════════
# CATIA 引擎 - 需要安装 CATIA V5
# ═══════════════════════════════════════════════════════════════════

def check_catia_available() -> dict:
    """检查 CATIA 是否可用"""
    if not HAS_PYCATIA:
        return {"available": False, "reason": "pycatia 未安装"}

    try:
        caa = catia()
        if caa:
            return {"available": True, "reason": "CATIA 已连接"}
        else:
            return {"available": False, "reason": "CATIA 未启动"}
    except Exception as e:
        return {"available": False, "reason": str(e)}


def extract_with_catia(filepath: str, material: str = None) -> dict:
    """
    使用 CATIA V5 提取 CAD 文件属性
    支持格式: CATPart, SLDPRT, STEP, STP, IGES, IGS, X_T, X_B, SAT 等
    """
    if not HAS_PYCATIA:
        return {"error": "pycatia 未安装", "engine": "CATIA", "status": "error"}

    abs_filepath = str(Path(filepath).resolve())
    ext = Path(filepath).suffix.lower()

    print(f"[CATIA] 连接 CATIA...")
    caa = catia()
    if not caa:
        return {"error": "无法连接 CATIA，请确保 CATIA V5 已启动", "engine": "CATIA", "status": "error"}
    print(f"[CATIA] 已连接")

    print(f"[CATIA] 打开文件: {Path(filepath).name}")
    doc = caa.documents.open(abs_filepath)

    try:
        neutral_exts = {'.step', '.stp', '.iges', '.igs', '.x_t', '.x_b', '.sat'}

        # ── 中性格式 (STEP/IGES) → ProductDocument ───────────────
        if ext in neutral_exts:
            print(f"[CATIA] 中性格式，使用 product.Analyze...")
            catia_com = caa.com_object
            product = catia_com.ActiveDocument.Product

            volume_mm3 = 0.0
            try:
                analyze = product.Analyze
                volume_mm3 = analyze.Volume
                print(f"[CATIA] 体积: {volume_mm3:.4f} mm3")
            except Exception as e:
                print(f"[CATIA] Analyze 失败: {e}")

            # 包围盒：CATIA 对 STEP 文件无法直接获取，用 pythonOCC 补充
            length = width = height = 0.0
            if _check_occ():
                try:
                    bbox_data = _occ_subprocess_extract(abs_filepath)
                    if bbox_data:
                        dims = sorted([bbox_data['length'], bbox_data['width'], bbox_data['height']], reverse=True)
                        length = round(dims[0], 2)
                        width = round(dims[1], 2)
                        height = round(dims[2], 2)
                        print(f"[CATIA] 包围盒(OCC补充): {length} x {width} x {height} mm")
                except Exception as e:
                    print(f"[CATIA] 包围盒获取失败: {e}")

            weight = calculate_weight_from_volume(volume_mm3, material) if volume_mm3 > 0 else 0.0
            density = get_density(material)

            return {
                "part_number": Path(filepath).stem,
                "weight": weight,
                "volume": round(volume_mm3, 2),
                "area": 0.0,
                "length": length,
                "width": width,
                "height": height,
                "density_used": density,
                "status": "success",
                "engine": "CATIA"
            }

        # ── 原生格式 (CATPart/SLDPRT) → PartDocument ─────────────
        print(f"[CATIA] 原生格式，使用 part.get_inertia()...")
        part = doc.part

        inertia = part.get_inertia()
        catia_mass = inertia.mass  # kg

        volume_mm3 = 0.0
        try:
            volume_mm3 = inertia.get_volume()
            print(f"[CATIA] 体积: {volume_mm3:.2f} mm3")
        except Exception as e:
            print(f"[CATIA] 体积获取失败: {e}")

        # 包围盒
        spa = doc.get_workbench("SPAWorkbench")
        main_body = part.bodies.item(1)
        measurable = spa.get_measurable(main_body)

        bbox = [0, 0, 0, 0, 0, 0]
        try:
            bbox = measurable.get_bounding_box()
        except Exception as e:
            print(f"[CATIA] 包围盒失败: {e}")

        length = round(abs(bbox[1] - bbox[0]), 2) if len(bbox) >= 2 else 0.0
        width = round(abs(bbox[3] - bbox[2]), 2) if len(bbox) >= 4 else 0.0
        height = round(abs(bbox[5] - bbox[4]), 2) if len(bbox) >= 6 else 0.0

        # 表面积
        area_mm2 = 0.0
        try:
            area_mm2 = measurable.area
        except Exception:
            pass

        # 重量
        density = get_density(material)
        if volume_mm3 > 0:
            weight = calculate_weight_from_volume(volume_mm3, material)
        elif length > 0 and width > 0 and height > 0:
            weight = calculate_weight_from_dimensions(length, width, height, material)
        else:
            weight = round(catia_mass, 6)

        return {
            "part_number": Path(filepath).stem,
            "weight": weight,
            "volume": round(volume_mm3, 2),
            "area": round(area_mm2 / 1e6, 6),
            "length": length,
            "width": width,
            "height": height,
            "density_used": density,
            "status": "success",
            "engine": "CATIA"
        }

    except Exception as e:
        print(f"[CATIA] 提取失败: {e}")
        return {"error": str(e), "engine": "CATIA", "status": "error"}

    finally:
        print(f"[CATIA] 关闭文件")
        doc.close()


# ═══════════════════════════════════════════════════════════════════
# 统一接口 - 用户调用这个
# ═══════════════════════════════════════════════════════════════════

def extract_part_properties(filepath: str, material: str = None, engine: str = "auto") -> dict:
    """
    从 CAD 文件提取属性（统一入口）

    Args:
        filepath: CAD 文件路径
        material: 材料代码（如 "6061", "304" 等）
        engine: 引擎选择
            - "auto": 自动选择（优先 CATIA，不可用则 pythonOCC）
            - "catia": 强制使用 CATIA
            - "pythonocc": 强制使用 pythonOCC

    Returns:
        dict: 包含 weight, volume, length, width, height, status, engine
    """
    engines = get_available_engines()

    # 强制指定引擎
    if engine in ("catia", "pythonocc"):
        if engine == "catia":
            if not engines["catia"]:
                return {"error": "CATIA 不可用（pycatia 未安装或 CATIA 未启动）", "engine": "CATIA", "status": "error"}
            return extract_with_catia(filepath, material)
        else:  # pythonocc
            if not engines["pythonocc"]:
                return {"error": "pythonOCC 不可用（occ-step 环境未配置）", "engine": "pythonOCC", "status": "error"}
            return extract_with_pythonocc(filepath, material)

    # 自动模式
    print(f"[extract] engine=auto, 可用引擎: CATIA={engines['catia']}, pythonOCC={engines['pythonocc']}")

    if engines["catia"]:
        print(f"[extract] 优先使用 CATIA...")
        result = extract_with_catia(filepath, material)
        if result.get("status") == "success":
            return result
        print(f"[extract] CATIA 失败，尝试 pythonOCC...")

    if engines["pythonocc"]:
        print(f"[extract] 使用 pythonOCC...")
        return extract_with_pythonocc(filepath, material)

    return {
        "error": "没有可用的提取引擎",
        "details": f"CATIA: {engines['catia']}, pythonOCC: {engines['pythonocc']}",
        "status": "error"
    }


# ═══════════════════════════════════════════════════════════════════
# 辅助函数
# ═══════════════════════════════════════════════════════════════════

MATERIAL_DENSITY = {
    # 铝合金
    "2024": 2.78, "2014": 2.8, "5052": 2.68, "5083": 2.66,
    "5251": 2.69, "6061": 2.7, "6063": 2.69, "6082": 2.7, "7075": 2.81,
    # 不锈钢
    "304": 7.93, "303": 8.0, "316": 8.0, "1.4301": 7.9, "1.4307": 7.9,
    "17-4PH": 7.78, "17-4 PH": 7.78, "15-5PH": 7.78, "440C": 7.7,
    # 碳钢/合金钢
    "Q235": 7.85, "4130": 7.85, "4140": 7.85, "070M20": 7.85,
    # 塑料
    "NYLON": 1.14, "DELRIN": 1.41, "ERTALYTE": 1.4,
    # 铜合金
    "BRASS": 8.5, "CZ121": 8.5,
}


def get_density(material: str = None) -> float:
    """获取材料密度（g/cm³）"""
    if not material:
        return 2.7

    try:
        from app.database import get_material_price
        result = get_material_price(material)
        if result and result.get("density"):
            return float(result["density"])
    except Exception:
        pass

    material_upper = material.upper()
    for key, density in MATERIAL_DENSITY.items():
        if key.upper() in material_upper:
            return density

    if any(s in material_upper for s in ["SS", "STEEL", "STAINLESS", "1.4", "17-4", "15-5", "PH"]):
        return 7.9
    elif any(s in material_upper for s in ["NYLON", "DELRIN", "PLASTIC", "PA"]):
        return 1.2
    elif any(s in material_upper for s in ["BRASS", "COPPER", "CZ", "BRONZE"]):
        return 8.5
    elif any(s in material_upper for s in ["AL", "ALUM", "2024", "6061", "7075", "5052"]):
        return 2.7

    return 2.7


def calculate_weight_from_volume(volume_mm3: float, material: str = None) -> float:
    """根据体积(mm³)和材料密度计算重量(kg)"""
    if not volume_mm3 or volume_mm3 <= 0:
        return 0.0
    density = get_density(material)
    volume_cm3 = volume_mm3 / 1000.0
    weight_g = volume_cm3 * density
    return round(weight_g / 1000.0, 6)


def calculate_weight_from_dimensions(length: float, width: float, height: float, material: str = None) -> float:
    """根据包围盒尺寸(mm)估算重量(kg)"""
    if not length or not width or not height:
        return 0.0
    volume_mm3 = length * width * height
    return calculate_weight_from_volume(volume_mm3, material)


# ═══════════════════════════════════════════════════════════════════
# 批量提取
# ═══════════════════════════════════════════════════════════════════

def batch_extract(file_paths: list, material_mapping: dict = None, engine: str = "auto") -> dict:
    """批量提取多个 CAD 文件"""
    results = {}
    if material_mapping is None:
        material_mapping = {}

    cad_extensions = {'.sldprt', '.sldasm', '.catpart', '.catproduct',
                      '.step', '.stp', '.iges', '.igs', '.x_t', '.x_b',
                      '.prt', '.asm', '.sat', '.iam', '.ipt'}

    print(f"[batch] 开始批量提取 {len(file_paths)} 个文件 (engine={engine})")

    for fp in file_paths:
        fp = Path(fp)

        if fp.name.startswith('~$'):
            print(f"[batch] 跳过临时文件: {fp.name}")
            continue

        if fp.suffix.lower() not in cad_extensions:
            print(f"[batch] 跳过非CAD文件: {fp.name}")
            continue

        import re
        part_number = re.sub(r'_\d+$', '', fp.stem)
        material = material_mapping.get(part_number) or material_mapping.get(fp.stem)

        print(f"[batch] 处理: {fp.name}  材料: {material or '默认'}")
        result = extract_part_properties(str(fp), material=material, engine=engine)

        if result.get("status") == "success":
            results[part_number] = result
            print(f"[batch] ✓ {part_number}: {result['engine']}  {result['length']}x{result['width']}x{result['height']}  {result['weight']}kg")
        else:
            print(f"[batch] ✗ {part_number}: {result.get('error', '未知错误')}")

    print(f"[batch] 完成: 成功 {len(results)}/{len(file_paths)}")
    return results
