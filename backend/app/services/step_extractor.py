"""
STEP文件几何信息提取服务 - 使用pythonOCC
开源CAD几何引擎
"""

import os
from pathlib import Path
from typing import Optional, Any

# pythonOCC导入
HAS_OCC = False
TopoDS_Shape = Any  # 默认类型
try:
    from OCC.Core.STEPControl import STEPControl_Reader
    from OCC.Core.IFSelect import IFSelect_RetDone
    from OCC.Core.GProp import GProp_GProps
    from OCC.Core.BRepGProp import brepgprop_VolumeProperties, brepgprop_SurfaceProperties
    from OCC.Core.Bnd import Bnd_Box
    from OCC.Core.BRepBndLib import brepbndlib_Add
    from OCC.Core.TopoDS import TopoDS_Shape
    HAS_OCC = True
    print("[OK] pythonOCC已加载")
except ImportError as e:
    print(f"[ERROR] pythonOCC未安装: {e}")
    print("   安装命令: conda install -c conda-forge pythonocc-core")


# 材料密度表 (g/cm³)
MATERIAL_DENSITY = {
    "6061": 2.70,
    "6063": 2.69,
    "7075": 2.81,
    "铝合金": 2.70,
    "Q235": 7.85,
    "45钢": 7.85,
    "钢": 7.85,
    "304": 7.93,
    "316": 7.98,
    "不锈钢": 7.93,
    "铜": 8.96,
    "黄铜": 8.50,
    "塑料": 1.20,
    "ABS": 1.05,
    "尼龙": 1.14,
}


def read_step_file(step_path: str) -> Optional[TopoDS_Shape]:
    """读取STEP文件并返回形状"""
    if not HAS_OCC:
        return None

    if not os.path.exists(step_path):
        print(f"[ERROR] 文件不存在: {step_path}")
        return None

    reader = STEPControl_Reader()
    status = reader.ReadFile(step_path)

    if status != IFSelect_RetDone:
        print(f"[ERROR] STEP文件读取失败: {step_path}")
        return None

    reader.TransferRoots()
    shape = reader.OneShape()
    return shape


def get_bounding_box(shape: TopoDS_Shape) -> dict:
    """计算包围盒，获取外形尺寸"""
    bbox = Bnd_Box()
    brepbndlib_Add(shape, bbox)
    xmin, ymin, zmin, xmax, ymax, zmax = bbox.Get()

    # 计算三个方向的尺寸
    dims = sorted([
        abs(xmax - xmin),
        abs(ymax - ymin),
        abs(zmax - zmin)
    ], reverse=True)

    return {
        "length": round(dims[0], 2),  # 最大尺寸
        "width": round(dims[1], 2),   # 次大尺寸
        "height": round(dims[2], 2),  # 最小尺寸（厚度）
    }


def get_volume(shape: TopoDS_Shape) -> float:
    """计算体积 (mm³)"""
    props = GProp_GProps()
    brepgprop_VolumeProperties(shape, props)
    return props.Mass()


def get_surface_area(shape: TopoDS_Shape) -> float:
    """计算表面积 (mm²)"""
    props = GProp_GProps()
    brepgprop_SurfaceProperties(shape, props)
    return props.Mass()


def calculate_weight(volume_mm3: float, material: str = None) -> float:
    """根据体积和材料计算重量 (kg)"""
    # 默认使用铝合金密度
    density = 2.70

    if material:
        # 尝试匹配材料
        material_upper = material.upper()
        for key, value in MATERIAL_DENSITY.items():
            if key.upper() in material_upper or material_upper in key.upper():
                density = value
                break

    # 体积 mm³ → cm³，乘以密度得到克，再转kg
    volume_cm3 = volume_mm3 / 1000
    weight_g = volume_cm3 * density
    weight_kg = weight_g / 1000

    return round(weight_kg, 4)


async def extract_from_step(step_path: str, material: str = None) -> dict:
    """
    从STEP文件提取完整几何信息

    返回:
        {
            "length": 最大尺寸(mm),
            "width": 次大尺寸(mm),
            "height": 最小尺寸(mm),
            "volume": 体积(mm³),
            "surface_area": 表面积(mm²),
            "weight": 重量(kg),
            "material_density": 使用的密度(g/cm³)
        }
    """
    filename = Path(step_path).name

    if not HAS_OCC:
        print(f"[WARN] pythonOCC未安装，无法解析: {filename}")
        return {}

    print(f"🔍 开始解析STEP: {filename}")

    try:
        # 读取STEP文件
        shape = read_step_file(step_path)
        if shape is None:
            return {}

        # 提取几何信息
        bbox = get_bounding_box(shape)
        volume = get_volume(shape)
        surface_area = get_surface_area(shape)

        # 计算重量
        weight = calculate_weight(volume, material)

        # 获取使用的密度
        density = 2.70  # 默认
        if material:
            material_upper = material.upper()
            for key, value in MATERIAL_DENSITY.items():
                if key.upper() in material_upper or material_upper in key.upper():
                    density = value
                    break

        result = {
            "length": bbox["length"],
            "width": bbox["width"],
            "height": bbox["height"],
            "volume": round(volume, 2),
            "surface_area": round(surface_area, 2),
            "weight": weight,
            "material_density": density
        }

        print(f"   [OK] 解析完成:")
        print(f"      尺寸: {bbox['length']} × {bbox['width']} × {bbox['height']} mm")
        print(f"      体积: {volume:.2f} mm³")
        print(f"      表面积: {surface_area:.2f} mm²")
        print(f"      重量: {weight} kg (密度: {density} g/cm³)")

        return result

    except Exception as e:
        print(f"[ERROR] STEP解析失败 {filename}: {e}")
        return {}


async def batch_extract_step(folder_path: str, material_mapping: dict = None) -> list:
    """
    批量解析文件夹中的STEP文件

    Args:
        folder_path: 文件夹路径
        material_mapping: 文件名到材料的映射 {"MH001.step": "6061", ...}

    Returns:
        [{"filename": "xxx.step", "data": {...}}, ...]
    """
    results = []
    folder = Path(folder_path)

    # 查找所有STEP文件
    step_files = list(folder.glob("*.step")) + list(folder.glob("*.STEP")) + \
                 list(folder.glob("*.stp")) + list(folder.glob("*.STP"))

    print(f"📂 找到 {len(step_files)} 个STEP文件")

    for step_file in step_files:
        material = None
        if material_mapping and step_file.name in material_mapping:
            material = material_mapping[step_file.name]

        data = await extract_from_step(str(step_file), material)

        results.append({
            "filename": step_file.name,
            "part_number": step_file.stem,  # 不含扩展名
            "data": data
        })

    return results


# 测试函数
if __name__ == "__main__":
    import asyncio

    async def test():
        # 测试单个文件
        test_file = "/path/to/test.step"
        if os.path.exists(test_file):
            result = await extract_from_step(test_file, "6061")
            print(f"\n测试结果: {result}")
        else:
            print("请提供测试STEP文件路径")
            print(f"pythonOCC状态: {'已安装' if HAS_OCC else '未安装'}")

    asyncio.run(test())
