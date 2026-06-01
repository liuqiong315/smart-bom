"""
CATIA属性提取服务 - 直接集成版
在Windows上直接调用CATIA，无需单独服务
"""

from pathlib import Path

# Windows上才能使用pycatia
try:
    from pycatia import catia
    HAS_PYCATIA = True
except ImportError:
    HAS_PYCATIA = False


def check_catia_available() -> dict:
    """检查CATIA是否可用"""
    if not HAS_PYCATIA:
        return {"available": False, "reason": "pycatia未安装"}

    try:
        caa = catia()
        if caa:
            return {"available": True, "reason": "CATIA已连接"}
        else:
            return {"available": False, "reason": "CATIA未启动"}
    except Exception as e:
        return {"available": False, "reason": str(e)}


def extract_part_properties(filepath: str) -> dict:
    """从SLDPRT/CATPart文件提取属性"""
    if not HAS_PYCATIA:
        return {"error": "pycatia未安装，请运行: pip install pycatia"}

    try:
        # 连接CATIA
        caa = catia()
        if not caa:
            return {"error": "无法连接CATIA，请确保CATIA V5已启动"}

        # 打开文件
        doc = caa.documents.open(filepath)

        try:
            part = doc.part

            # 获取质量属性
            inertia = part.get_inertia()
            mass = inertia.mass  # kg

            # 获取体积
            volume = 0
            try:
                volume = inertia.get_volume()  # mm³
            except:
                pass

            # 获取包围盒
            spa = doc.get_workbench("SPAWorkbench")
            main_body = part.bodies.item(1)
            measurable = spa.get_measurable(main_body)

            bbox = [0, 0, 0, 0, 0, 0]
            try:
                bbox = measurable.get_bounding_box()
            except:
                pass

            length = abs(bbox[1] - bbox[0]) if len(bbox) >= 2 else 0
            width = abs(bbox[3] - bbox[2]) if len(bbox) >= 4 else 0
            height = abs(bbox[5] - bbox[4]) if len(bbox) >= 6 else 0

            # 获取表面积
            area = 0
            try:
                area = measurable.area  # mm²
            except:
                pass

            return {
                "part_number": Path(filepath).stem,
                "weight": round(mass, 4),
                "volume": round(volume, 2),
                "area": round(area / 1e6, 6),  # 转换为m²
                "length": round(length, 2),
                "width": round(width, 2),
                "height": round(height, 2),
                "status": "success"
            }

        finally:
            # 关闭文件（不保存）
            doc.close()

    except Exception as e:
        return {"error": str(e)}


def batch_extract(file_paths: list) -> dict:
    """批量提取多个文件"""
    results = {}

    for fp in file_paths:
        fp = Path(fp)
        part_number = fp.stem
        result = extract_part_properties(str(fp))
        results[part_number] = result

    return results
