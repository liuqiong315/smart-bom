"""
BOM清单管理系统 - SQLite数据库模块
"""

import os
import sqlite3
from pathlib import Path
from typing import Optional
from contextlib import contextmanager

# 数据库文件路径
DB_PATH = Path(__file__).parent.parent / "data" / "bom.db"


def get_db_path() -> Path:
    """获取数据库路径"""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return DB_PATH


@contextmanager
def get_connection():
    """获取数据库连接（上下文管理器）"""
    conn = sqlite3.connect(get_db_path())
    conn.row_factory = sqlite3.Row  # 支持字典式访问
    try:
        yield conn
    finally:
        conn.close()


def init_db():
    """初始化数据库表结构"""
    with get_connection() as conn:
        cursor = conn.cursor()

        # 材料价格表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS materials (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,                    -- 材料名称/牌号
                spec TEXT,                             -- 规格/状态（如 T651, H1075）
                standard TEXT,                         -- 标准（如 AMS4027, EN485）
                shape TEXT,                            -- 形状（板材、圆棒、方棒）
                price REAL NOT NULL,                   -- 单价（元/公斤）
                currency TEXT DEFAULT 'CNY',           -- 货币（CNY/EUR）
                supplier TEXT,                         -- 供应商
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(name, spec, standard, shape)    -- 联合唯一约束
            )
        """)

        # 表面处理价格表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS surface_treatments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,             -- 处理名称（如 阳极氧化、镀锌）
                price_per_area REAL,                   -- 按面积计价（元/平方米）
                price_per_weight REAL,                 -- 按重量计价（元/公斤）
                min_price REAL,                        -- 最低价格
                description TEXT,                      -- 描述
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # 加工费用表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS machining_costs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,                -- 分类（如 CNC铣削、车削）
                complexity TEXT,                       -- 复杂度（简单、中等、复杂）
                price_per_hour REAL,                   -- 每小时加工费
                price_per_weight REAL,                 -- 按重量计价（元/公斤）
                description TEXT,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(category, complexity)
            )
        """)

        # BOM项目表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                assembly_id TEXT,
                total_cost REAL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # 零件表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS parts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_id TEXT NOT NULL,
                part_number TEXT NOT NULL,
                quantity INTEGER DEFAULT 1,
                material TEXT,
                surface_treatment TEXT,
                weight REAL,
                area REAL,
                length REAL,
                width REAL,
                height REAL,
                unit_price REAL,
                is_assembly BOOLEAN DEFAULT FALSE,
                material_cost REAL,
                surface_cost REAL,
                machining_cost REAL,
                total_cost REAL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            )
        """)

        # 创建索引
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_materials_name ON materials(name)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_parts_project ON parts(project_id)")

        conn.commit()
        print("✅ 数据库表结构初始化完成")


# ============================================================
# 材料价格 CRUD
# ============================================================

def add_material(name: str, price: float, spec: str = None, standard: str = None,
                 shape: str = None, currency: str = 'CNY', supplier: str = None) -> int:
    """添加材料价格"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT OR REPLACE INTO materials (name, spec, standard, shape, price, currency, supplier, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """, (name, spec, standard, shape, price, currency, supplier))
        conn.commit()
        return cursor.lastrowid


def get_material_price(name: str, spec: str = None, standard: str = None) -> Optional[dict]:
    """查询材料价格（支持模糊匹配）"""
    with get_connection() as conn:
        cursor = conn.cursor()

        # 精确匹配
        if spec and standard:
            cursor.execute("""
                SELECT * FROM materials
                WHERE name = ? AND spec = ? AND standard = ?
            """, (name, spec, standard))
        elif spec:
            cursor.execute("""
                SELECT * FROM materials
                WHERE name = ? AND spec = ?
            """, (name, spec))
        elif standard:
            cursor.execute("""
                SELECT * FROM materials
                WHERE name = ? AND standard = ?
            """, (name, standard))
        else:
            # 模糊匹配材料名称
            cursor.execute("""
                SELECT * FROM materials
                WHERE name LIKE ? OR name LIKE ?
                ORDER BY updated_at DESC
                LIMIT 1
            """, (f"%{name}%", name))

        row = cursor.fetchone()
        return dict(row) if row else None


def search_materials(keyword: str) -> list[dict]:
    """搜索材料"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT * FROM materials
            WHERE name LIKE ? OR spec LIKE ? OR standard LIKE ?
            ORDER BY name
        """, (f"%{keyword}%", f"%{keyword}%", f"%{keyword}%"))
        return [dict(row) for row in cursor.fetchall()]


def list_materials() -> list[dict]:
    """列出所有材料"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM materials ORDER BY name")
        return [dict(row) for row in cursor.fetchall()]


# ============================================================
# 表面处理价格 CRUD
# ============================================================

def add_surface_treatment(name: str, price_per_area: float = None,
                          price_per_weight: float = None, min_price: float = None,
                          description: str = None) -> int:
    """添加表面处理价格"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT OR REPLACE INTO surface_treatments
            (name, price_per_area, price_per_weight, min_price, description, updated_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """, (name, price_per_area, price_per_weight, min_price, description))
        conn.commit()
        return cursor.lastrowid


def get_surface_treatment_price(name: str) -> Optional[dict]:
    """查询表面处理价格"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT * FROM surface_treatments
            WHERE name LIKE ?
        """, (f"%{name}%",))
        row = cursor.fetchone()
        return dict(row) if row else None


def list_surface_treatments() -> list[dict]:
    """列出所有表面处理"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM surface_treatments ORDER BY name")
        return [dict(row) for row in cursor.fetchall()]


# ============================================================
# 加工费用 CRUD
# ============================================================

def add_machining_cost(category: str, complexity: str = None,
                       price_per_hour: float = None, price_per_weight: float = None,
                       description: str = None) -> int:
    """添加加工费用"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT OR REPLACE INTO machining_costs
            (category, complexity, price_per_hour, price_per_weight, description, updated_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """, (category, complexity, price_per_hour, price_per_weight, description))
        conn.commit()
        return cursor.lastrowid


def get_machining_cost(category: str, complexity: str = None) -> Optional[dict]:
    """查询加工费用"""
    with get_connection() as conn:
        cursor = conn.cursor()
        if complexity:
            cursor.execute("""
                SELECT * FROM machining_costs
                WHERE category LIKE ? AND complexity = ?
            """, (f"%{category}%", complexity))
        else:
            cursor.execute("""
                SELECT * FROM machining_costs
                WHERE category LIKE ?
            """, (f"%{category}%",))
        row = cursor.fetchone()
        return dict(row) if row else None


def list_machining_costs() -> list[dict]:
    """列出所有加工费用"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM machining_costs ORDER BY category")
        return [dict(row) for row in cursor.fetchall()]


# ============================================================
# 数据导入
# ============================================================

def import_materials_from_excel(excel_path: str):
    """从Excel导入材料价格"""
    import pandas as pd

    xlsx = pd.ExcelFile(excel_path)
    df = pd.read_excel(xlsx, sheet_name='Sheet1')

    count = 0

    # 解析旧格式数据（行0-66）：材料名称在第一列，价格在第二列
    for idx in range(67):
        if idx >= len(df):
            break
        row = df.iloc[idx]
        material_name = str(row.iloc[0]).strip() if pd.notna(row.iloc[0]) else None
        price_str = row.iloc[1] if len(row) > 1 else None

        if not material_name or material_name == 'nan':
            continue

        # 跳过非数字价格
        try:
            if pd.isna(price_str):
                continue
            price = float(price_str)
            if price <= 0:
                continue
        except (ValueError, TypeError):
            continue

        # 解析材料名称（格式：牌号 标准）
        parts = material_name.split()
        if len(parts) >= 2:
            name = parts[0]
            standard = ' '.join(parts[1:])
            # 提取规格（如 T651, H1075）
            spec = None
            for p in parts:
                if p.startswith('T') or p.startswith('H') or p.startswith('N'):
                    if any(c.isdigit() for c in p):
                        spec = p
                        break
            add_material(name, price, spec=spec, standard=standard, currency='CNY')
        else:
            add_material(material_name, price, currency='CNY')
        count += 1

    # 解析新格式数据（行73-111）
    for idx in range(73, 112):
        if idx >= len(df):
            break
        row = df.iloc[idx]

        shape = str(row.iloc[0]).strip() if pd.notna(row.iloc[0]) else None
        name = str(row.iloc[1]).strip() if pd.notna(row.iloc[1]) and len(row) > 1 else None
        spec = str(row.iloc[2]).strip() if pd.notna(row.iloc[2]) and len(row) > 2 else None
        standard = str(row.iloc[3]).strip() if pd.notna(row.iloc[3]) and len(row) > 3 else None

        # 尝试获取报价价格（第7列）或现价（第6列）
        price = None
        for col_idx in [6, 5]:  # 优先报价价格，其次现价
            if len(row) > col_idx and pd.notna(row.iloc[col_idx]):
                price_str = str(row.iloc[col_idx]).replace('€', '').replace(' ', '').strip()
                try:
                    price = float(price_str)
                    if price > 0:
                        break
                except (ValueError, TypeError):
                    continue

        if not name or name == 'nan' or name == '牌号' or not price:
            continue

        if spec == 'nan':
            spec = None
        if standard == 'nan':
            standard = None
        if shape == 'nan':
            shape = None

        add_material(name, price, spec=spec, standard=standard, shape=shape, currency='EUR')
        count += 1

    # 导入供应商报价（行119-122）
    for idx in range(119, 123):
        if idx >= len(df):
            break
        row = df.iloc[idx]

        material_full = str(row.iloc[1]).strip() if pd.notna(row.iloc[1]) and len(row) > 1 else None
        price_str = row.iloc[2] if len(row) > 2 else None
        supplier = str(row.iloc[3]).strip() if pd.notna(row.iloc[3]) and len(row) > 3 else None

        if not material_full or material_full == 'nan' or material_full == '材质':
            continue

        try:
            price_str = str(price_str).replace('€', '').replace(' ', '').strip()
            price = float(price_str)
        except (ValueError, TypeError):
            continue

        # 解析材料名称
        parts = material_full.split()
        name = parts[0] if parts else material_full
        spec = None
        standard = None
        for p in parts:
            if p.startswith('T') or p.startswith('H'):
                spec = p
            elif p.startswith('AMS') or p.startswith('QQ') or p.startswith('EN'):
                standard = ' '.join(parts[parts.index(p):])
                break

        add_material(name, price, spec=spec, standard=standard, supplier=supplier, currency='CNY')
        count += 1

    print(f"✅ 成功导入 {count} 条材料价格记录")
    return count


def init_default_surface_treatments():
    """初始化默认表面处理价格"""
    treatments = [
        ("阳极氧化", 50.0, None, 20.0, "铝合金阳极氧化处理"),
        ("硬质阳极氧化", 80.0, None, 30.0, "铝合金硬质阳极氧化"),
        ("化学镀镍", 60.0, None, 25.0, "化学镀镍处理"),
        ("镀锌", 40.0, None, 15.0, "电镀锌"),
        ("镀铬", 70.0, None, 25.0, "电镀铬"),
        ("发黑", 30.0, None, 10.0, "钢铁发黑处理"),
        ("喷漆", 35.0, None, 15.0, "普通喷漆"),
        ("喷粉", 40.0, None, 18.0, "静电喷粉"),
        ("钝化", 25.0, None, 10.0, "不锈钢钝化"),
        ("抛光", 45.0, None, 20.0, "机械抛光"),
        ("电抛光", 55.0, None, 25.0, "电化学抛光"),
        ("磷化", 30.0, None, 12.0, "磷化处理"),
        ("氧化", 35.0, None, 15.0, "普通氧化"),
        ("ANODIZE", 50.0, None, 20.0, "Anodizing (阳极氧化)"),
        ("HARD ANODIZE", 80.0, None, 30.0, "Hard Anodizing (硬质阳极氧化)"),
        ("PASSIVATE", 25.0, None, 10.0, "Passivation (钝化)"),
        ("PAINT", 35.0, None, 15.0, "Painting (喷漆)"),
        ("ZINC PLATE", 40.0, None, 15.0, "Zinc Plating (镀锌)"),
        ("NICKEL PLATE", 60.0, None, 25.0, "Nickel Plating (镀镍)"),
        ("CHROME PLATE", 70.0, None, 25.0, "Chrome Plating (镀铬)"),
    ]

    for name, price_area, price_weight, min_price, desc in treatments:
        add_surface_treatment(name, price_area, price_weight, min_price, desc)

    print(f"✅ 成功初始化 {len(treatments)} 条表面处理价格")


def init_default_machining_costs():
    """初始化默认加工费用"""
    costs = [
        ("CNC铣削", "简单", 80.0, 15.0, "3轴CNC简单零件"),
        ("CNC铣削", "中等", 120.0, 25.0, "3轴CNC中等复杂零件"),
        ("CNC铣削", "复杂", 180.0, 40.0, "多轴CNC复杂零件"),
        ("CNC车削", "简单", 60.0, 12.0, "简单车削零件"),
        ("CNC车削", "中等", 100.0, 20.0, "中等复杂车削"),
        ("CNC车削", "复杂", 150.0, 35.0, "复杂车削"),
        ("线切割", "简单", 50.0, 10.0, "简单线切割"),
        ("线切割", "复杂", 80.0, 18.0, "复杂线切割"),
        ("磨削", "简单", 70.0, 15.0, "平面磨削"),
        ("磨削", "复杂", 120.0, 28.0, "精密磨削"),
        ("钻孔", "简单", 40.0, 8.0, "普通钻孔"),
        ("钻孔", "复杂", 60.0, 12.0, "深孔或斜孔"),
        ("折弯", "简单", 30.0, 6.0, "简单折弯"),
        ("折弯", "复杂", 50.0, 10.0, "复杂折弯"),
        ("焊接", "简单", 60.0, 12.0, "普通焊接"),
        ("焊接", "复杂", 100.0, 22.0, "精密焊接"),
    ]

    for category, complexity, price_hour, price_weight, desc in costs:
        add_machining_cost(category, complexity, price_hour, price_weight, desc)

    print(f"✅ 成功初始化 {len(costs)} 条加工费用")


if __name__ == "__main__":
    # 初始化数据库
    init_db()

    # 导入材料价格
    excel_path = os.path.join(os.path.dirname(__file__), "..", "data", "材料价格表.xlsx")
    import_materials_from_excel(excel_path)

    # 初始化默认数据
    init_default_surface_treatments()
    init_default_machining_costs()

    # 显示统计
    print("\n📊 数据库统计:")
    print(f"  材料价格: {len(list_materials())} 条")
    print(f"  表面处理: {len(list_surface_treatments())} 条")
    print(f"  加工费用: {len(list_machining_costs())} 条")
