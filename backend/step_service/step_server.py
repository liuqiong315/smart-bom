"""
STEP文件解析微服务
使用conda occ环境运行: conda activate occ && python step_server.py
"""

from flask import Flask, request, jsonify
import os
import tempfile
from pathlib import Path

# pythonOCC导入
from OCC.Core.STEPControl import STEPControl_Reader
from OCC.Core.IFSelect import IFSelect_RetDone
from OCC.Core.GProp import GProp_GProps
from OCC.Core.BRepGProp import brepgprop_VolumeProperties, brepgprop_SurfaceProperties
from OCC.Core.Bnd import Bnd_Box
from OCC.Core.BRepBndLib import brepbndlib_Add

app = Flask(__name__)

# 材料密度表 (g/cm³)
MATERIAL_DENSITY = {
    "6061": 2.70, "6063": 2.69, "7075": 2.81, "铝合金": 2.70,
    "Q235": 7.85, "45钢": 7.85, "钢": 7.85,
    "304": 7.93, "316": 7.98, "不锈钢": 7.93,
    "铜": 8.96, "黄铜": 8.50,
    "塑料": 1.20, "ABS": 1.05, "尼龙": 1.14,
}


def read_step_file(step_path: str):
    """读取STEP文件"""
    reader = STEPControl_Reader()
    status = reader.ReadFile(step_path)
    if status != IFSelect_RetDone:
        return None
    reader.TransferRoots()
    return reader.OneShape()


def extract_geometry(shape) -> dict:
    """提取几何信息"""
    # 包围盒
    bbox = Bnd_Box()
    brepbndlib_Add(shape, bbox)
    xmin, ymin, zmin, xmax, ymax, zmax = bbox.Get()
    dims = sorted([abs(xmax-xmin), abs(ymax-ymin), abs(zmax-zmin)], reverse=True)

    # 体积
    vol_props = GProp_GProps()
    brepgprop_VolumeProperties(shape, vol_props)
    volume = vol_props.Mass()

    # 表面积
    surf_props = GProp_GProps()
    brepgprop_SurfaceProperties(shape, surf_props)
    surface_area = surf_props.Mass()

    return {
        "length": round(dims[0], 2),
        "width": round(dims[1], 2),
        "height": round(dims[2], 2),
        "volume": round(volume, 2),
        "surface_area": round(surface_area, 2)
    }


def calculate_weight(volume_mm3: float, material: str = None) -> tuple:
    """计算重量"""
    density = 2.70  # 默认铝合金
    if material:
        mat_upper = material.upper()
        for key, val in MATERIAL_DENSITY.items():
            if key.upper() in mat_upper or mat_upper in key.upper():
                density = val
                break

    volume_cm3 = volume_mm3 / 1000
    weight_kg = (volume_cm3 * density) / 1000
    return round(weight_kg, 4), density


@app.route('/health', methods=['GET'])
def health():
    return jsonify({"status": "ok", "service": "STEP Parser", "engine": "pythonOCC"})


@app.route('/extract', methods=['POST'])
def extract():
    """从上传的STEP文件提取几何信息"""
    if 'file' not in request.files:
        return jsonify({"error": "没有上传文件"}), 400

    file = request.files['file']
    material = request.form.get('material', None)

    # 保存临时文件
    with tempfile.NamedTemporaryFile(suffix='.step', delete=False) as tmp:
        file.save(tmp.name)
        tmp_path = tmp.name

    try:
        shape = read_step_file(tmp_path)
        if shape is None:
            return jsonify({"error": "STEP文件解析失败"}), 400

        geometry = extract_geometry(shape)
        weight, density = calculate_weight(geometry['volume'], material)

        result = {
            "status": "success",
            "filename": file.filename,
            "part_number": Path(file.filename).stem,
            **geometry,
            "weight": weight,
            "material_density": density
        }

        print(f"✅ 解析成功: {file.filename}")
        print(f"   尺寸: {geometry['length']} × {geometry['width']} × {geometry['height']} mm")
        print(f"   重量: {weight} kg")

        return jsonify(result)

    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        os.unlink(tmp_path)


@app.route('/batch-extract', methods=['POST'])
def batch_extract():
    """批量提取多个STEP文件"""
    if 'files' not in request.files:
        return jsonify({"error": "没有上传文件"}), 400

    files = request.files.getlist('files')
    materials = request.form.to_dict()  # {"filename": "material", ...}

    results = {}
    for file in files:
        material = materials.get(Path(file.filename).stem, None)

        with tempfile.NamedTemporaryFile(suffix='.step', delete=False) as tmp:
            file.save(tmp.name)
            tmp_path = tmp.name

        try:
            shape = read_step_file(tmp_path)
            if shape:
                geometry = extract_geometry(shape)
                weight, density = calculate_weight(geometry['volume'], material)
                results[Path(file.filename).stem] = {
                    "status": "success",
                    **geometry,
                    "weight": weight,
                    "material_density": density
                }
                print(f"✅ {file.filename}: {weight} kg")
            else:
                results[Path(file.filename).stem] = {"status": "error", "error": "解析失败"}
        except Exception as e:
            results[Path(file.filename).stem] = {"status": "error", "error": str(e)}
        finally:
            os.unlink(tmp_path)

    return jsonify(results)


if __name__ == '__main__':
    print("=" * 50)
    print("  STEP文件解析服务 (pythonOCC)")
    print("=" * 50)
    print()
    print("API端点:")
    print("  GET  /health        - 健康检查")
    print("  POST /extract       - 单文件解析")
    print("  POST /batch-extract - 批量解析")
    print()
    app.run(host='0.0.0.0', port=5001, debug=False)
