"""
成本计算服务 - 使用SQLite数据库中的价格数据
"""

from ..database import get_material_price, get_surface_treatment_price, get_machining_cost

# 材料密度 (g/cm³) - 用于根据尺寸估算重量
MATERIAL_DENSITY = {
    # 铝合金
    "2024": 2.78, "2014": 2.8, "5052": 2.68, "5083": 2.66,
    "5251": 2.69, "6061": 2.7, "6063": 2.69, "6082": 2.7, "7075": 2.81,
    # 不锈钢
    "304": 7.93, "303": 8.0, "316": 8.0, "1.4301": 7.9, "1.4307": 7.9,
    "17-4PH": 7.78, "15-5PH": 7.78, "440C": 7.7,
    # 碳钢/合金钢
    "Q235": 7.85, "4130": 7.85, "4140": 7.85, "070M20": 7.85,
    # 塑料
    "NYLON": 1.14, "DELRIN": 1.41, "ERTALYTE": 1.4,
    # 铜合金
    "BRASS": 8.5, "CZ121": 8.5,
}

# 默认价格 (元/kg) - 当数据库中找不到时使用
DEFAULT_MATERIAL_PRICE = {
    "6061": 40.0, "6063": 35.0, "2024": 55.0, "7075": 55.0,
    "304": 85.0, "316": 100.0, "17-4PH": 180.0,
    "Q235": 8.0, "4130": 75.0,
    "NYLON": 300.0, "DELRIN": 250.0,
}

# 默认表面处理价格 (元/m²)
DEFAULT_SURFACE_PRICE = {
    "阳极氧化": 50.0, "ANODIZE": 50.0, "ANODIZED": 50.0,
    "硬质阳极氧化": 80.0, "HARD ANODIZE": 80.0,
    "镀锌": 40.0, "ZINC PLATE": 40.0, "ZINC PLATED": 40.0,
    "钝化": 25.0, "PASSIVATE": 25.0, "PASSIVATED": 25.0,
    "喷漆": 35.0, "PAINT": 35.0, "PAINTED": 35.0,
    "发黑": 30.0, "BLACK OXIDE": 30.0,
    "镀镍": 60.0, "NICKEL PLATE": 60.0,
    "镀铬": 70.0, "CHROME PLATE": 70.0,
    "本色": 0.0, "无": 0.0, "NONE": 0.0, "N/A": 0.0,
}

# 默认加工费 (元/kg)
DEFAULT_MACHINING_PRICE_PER_KG = 25.0


def normalize_material_name(material: str) -> tuple[str, str, str]:
    """
    标准化材料名称，提取牌号、规格、标准
    例如: "2024-T351 AMS4037" -> ("2024", "T351", "AMS4037")
    """
    if not material:
        return None, None, None

    material = material.upper().strip()
    parts = material.replace("-", " ").replace("_", " ").split()

    name = None
    spec = None
    standard = None

    for i, p in enumerate(parts):
        # 识别牌号
        if not name and (p.isdigit() or p[0].isdigit() or p in ["NYLON", "DELRIN", "BRASS"]):
            name = p
        # 识别规格 (T651, H1075等)
        elif p.startswith("T") or p.startswith("H") or p.startswith("N"):
            if any(c.isdigit() for c in p):
                spec = p
        # 识别标准 (AMS, QQ, EN等)
        elif p.startswith("AMS") or p.startswith("QQ") or p.startswith("EN") or p.startswith("BS"):
            standard = " ".join(parts[i:])
            break

    return name, spec, standard


def get_material_price_from_db(material: str) -> float:
    """从数据库获取材料单价"""
    if not material:
        return 0.0

    name, spec, standard = normalize_material_name(material)

    # 尝试从数据库查询
    result = get_material_price(name or material, spec, standard)
    if result:
        price = result.get("price", 0)
        # 如果是欧元，转换为人民币（假设汇率7.8）
        if result.get("currency") == "EUR":
            price = price * 7.8
        return price

    # 尝试模糊匹配
    for key, default_price in DEFAULT_MATERIAL_PRICE.items():
        if key in material.upper():
            return default_price

    return 0.0  # 找不到材料时返回0，不使用默认价格


def get_surface_price_from_db(surface: str) -> float:
    """从数据库获取表面处理单价"""
    if not surface:
        return 0.0

    surface_upper = surface.upper().strip()

    # 检查是否无需处理
    if surface_upper in ["无", "N/A", "NONE", "-", ""]:
        return 0.0

    # 尝试从数据库查询
    result = get_surface_treatment_price(surface)
    if result:
        return result.get("price_per_area", 0) or 0

    # 默认价格
    for key, default_price in DEFAULT_SURFACE_PRICE.items():
        if key in surface_upper or surface_upper in key:
            return default_price

    return 30.0  # 默认表面处理价格


def get_density(material: str) -> float:
    """获取材料密度：优先查数据库density字段，其次内置表"""
    if not material:
        return 2.7

    # 1. 优先从数据库查density字段
    try:
        result = get_material_price(material)
        if result and result.get("density"):
            return float(result["density"])
    except Exception:
        pass

    # 2. 内置密度表
    material_upper = material.upper()
    for key, density in MATERIAL_DENSITY.items():
        if key.upper() in material_upper:
            return density

    # 3. 类型判断兜底
    if any(s in material_upper for s in ["SS", "STEEL", "STAINLESS", "1.4", "17-4", "15-5", "PH"]):
        return 7.9
    elif any(s in material_upper for s in ["NYLON", "DELRIN", "PLASTIC", "PA"]):
        return 1.2
    elif any(s in material_upper for s in ["BRASS", "COPPER", "CZ", "BRONZE"]):
        return 8.5

    return 2.7


def calculate_costs(parts: list[dict]) -> list[dict]:
    """计算所有零件的成本"""
    results = []

    for part in parts:
        if part.get("is_assembly"):
            results.append(part)
            continue

        p = part.copy()

        # 获取参数
        material = p.get("material") or ""
        surface = p.get("surface_treatment") or ""
        length = p.get("length") or 0
        width = p.get("width") or 0
        height = p.get("height") or 0
        area = p.get("area") or 0
        weight = p.get("weight") or 0
        quantity = p.get("quantity") or 1

        # 获取价格
        unit_price = p.get("unit_price") or get_material_price_from_db(material)
        p["unit_price"] = round(unit_price, 2)

        # 如果没有重量但有尺寸，计算重量
        if weight == 0 and length > 0 and width > 0 and height > 0:
            volume_mm3 = length * width * height
            volume_cm3 = volume_mm3 / 1000
            density = get_density(material)
            weight = volume_cm3 * density / 1000  # g -> kg
            p["weight"] = round(weight, 4)

        # 材料成本
        material_cost = weight * unit_price
        p["material_cost"] = round(material_cost, 2)

        # 表面处理成本
        surface_price = get_surface_price_from_db(surface)
        if area == 0 and length > 0 and width > 0 and height > 0:
            # 估算表面积 (简化为长方体表面积)
            area = 2 * (length*width + length*height + width*height) / 1e6  # mm² -> m²
            p["area"] = round(area, 4)
        surface_cost = area * surface_price
        p["surface_cost"] = round(surface_cost, 2)

        # 加工成本 (基于重量)
        machining_price = DEFAULT_MACHINING_PRICE_PER_KG
        machining_result = get_machining_cost("CNC铣削", "中等")
        if machining_result:
            machining_price = machining_result.get("price_per_weight", DEFAULT_MACHINING_PRICE_PER_KG)
        machining_cost = weight * machining_price
        p["machining_cost"] = round(machining_cost, 2)

        # 单件总成本
        total_cost = material_cost + surface_cost + machining_cost
        p["total_cost"] = round(total_cost, 2)

        results.append(p)

    return results


def estimate_cost(material: str, weight: float, surface_treatment: str = None, area: float = 0) -> dict:
    """
    快速估算成本
    :param material: 材料名称
    :param weight: 重量(kg)
    :param surface_treatment: 表面处理
    :param area: 表面积(m²)
    :return: 成本明细
    """
    unit_price = get_material_price_from_db(material)
    material_cost = weight * unit_price

    surface_cost = 0
    if surface_treatment and area > 0:
        surface_price = get_surface_price_from_db(surface_treatment)
        surface_cost = area * surface_price

    machining_cost = weight * DEFAULT_MACHINING_PRICE_PER_KG

    return {
        "material": material,
        "unit_price": round(unit_price, 2),
        "material_cost": round(material_cost, 2),
        "surface_cost": round(surface_cost, 2),
        "machining_cost": round(machining_cost, 2),
        "total_cost": round(material_cost + surface_cost + machining_cost, 2)
    }
