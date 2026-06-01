"""
BOM清单管理系统 - SQLite数据库模块
"""

import sqlite3
from pathlib import Path
from typing import Optional, Generator
from contextlib import contextmanager
import asyncio
from concurrent.futures import ThreadPoolExecutor
from app.services.logger import logger, error_handler, async_error_handler

# 数据库文件路径
DB_PATH = Path(__file__).parent.parent / "data" / "bom.db"

# 线程池用于异步操作
executor = ThreadPoolExecutor(max_workers=5)


def get_db_path() -> Path:
    """获取数据库路径"""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return DB_PATH


@contextmanager
def get_connection():
    """获取数据库连接（上下文管理器）"""
    conn = sqlite3.connect(get_db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row  # 支持字典式访问
    conn.execute('PRAGMA foreign_keys = ON')  # 启用外键约束
    conn.execute('PRAGMA journal_mode = WAL')  # 启用WAL模式提高性能
    try:
        yield conn
    finally:
        conn.close()


async def get_connection_async() -> Generator[sqlite3.Connection, None, None]:
    """异步获取数据库连接"""
    def _get_conn():
        conn = sqlite3.connect(get_db_path(), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys = ON')
        conn.execute('PRAGMA journal_mode = WAL')
        return conn
    
    conn = await asyncio.get_event_loop().run_in_executor(executor, _get_conn)
    try:
        yield conn
    finally:
        conn.close()


@error_handler(logger)
def init_db():
    """初始化数据库表结构"""
    logger.info("初始化数据库表结构...")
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
                density REAL,                          -- 密度（g/cm³），如 2.7 / 7.93
                currency TEXT DEFAULT 'CNY',           -- 货币（CNY/EUR）
                supplier TEXT,                         -- 供应商
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(name, spec, standard, shape)    -- 联合唯一约束
            )
        """)
        # 兼容旧库：如果density列不存在则添加
        try:
            cursor.execute("ALTER TABLE materials ADD COLUMN density REAL")
            conn.commit()
        except Exception:
            pass  # 列已存在，忽略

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

        # 配置表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS configs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                key TEXT NOT NULL UNIQUE,
                value TEXT NOT NULL,
                description TEXT,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        conn.commit()
        print("[OK] 数据库表结构初始化完成")


# ============================================================
# 材料价格 CRUD
# ============================================================

def add_material(name: str, price: float, spec: str = None, standard: str = None,
                 shape: str = None, currency: str = 'CNY', supplier: str = None,
                 density: float = None) -> int:
    """添加材料价格"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT OR REPLACE INTO materials (name, spec, standard, shape, price, density, currency, supplier, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """, (name, spec, standard, shape, price, density, currency, supplier))
        conn.commit()
        return cursor.lastrowid


async def add_material_async(name: str, price: float, spec: str = None, standard: str = None,
                             shape: str = None, currency: str = 'CNY', supplier: str = None,
                             density: float = None) -> int:
    """异步添加材料价格"""
    def _add_material():
        return add_material(name, price, spec, standard, shape, currency, supplier, density)
    
    return await asyncio.get_event_loop().run_in_executor(executor, _add_material)


from app.services.cache import material_cache, cache_result

def get_material_price(name: str, spec: str = None, standard: str = None) -> Optional[dict]:
    """查询材料价格（支持智能解析材料名称和规格）"""
    @cache_result(material_cache, key_prefix="material_price")
    def _get_price(name: str, spec: str = None, standard: str = None) -> Optional[dict]:
        import re
        with get_connection() as conn:
            cursor = conn.cursor()

            # 如果没有传入 spec，尝试从 name 中解析
            if not spec and name:
                import re
                # 先去掉末尾的空格和多余字符
                original_name = name.strip()
                # 去掉所有空格（处理 "17-4 PH" -> "17-4PH"）
                name_nospace = re.sub(r'\s+', '', original_name)
                
                # 策略1: 先尝试原名精确匹配和模糊匹配（用 Python 端处理）
                cursor.execute("SELECT * FROM materials ORDER BY updated_at DESC")
                all_rows = cursor.fetchall()
                
                for row in all_rows:
                    row_dict = dict(row)
                    db_name = row_dict['name']
                    # 精确匹配（忽略空格）
                    if re.sub(r'\s+', '', db_name) == name_nospace:
                        return row_dict
                    # 模糊匹配
                    if original_name in db_name or db_name in original_name:
                        return row_dict
                    # 包含匹配
                    if name_nospace in re.sub(r'\s+', '', db_name):
                        return row_dict
                
                # 策略2: 尝试拆分 name-spec（6061-T651, 6061_T6）
                match = re.match(r'^([A-Za-z0-9]+)[-_]([A-Za-z0-9]+)', original_name)
                if match:
                    parsed_name = match.group(1)
                    parsed_spec = match.group(2)
                    # 规格部分必须是字母开头或包含字母，且不能是纯数字
                    if parsed_spec and (parsed_spec[0].isalpha() or not parsed_spec.isdigit()):
                        # 精确匹配 name+spec
                        for row in all_rows:
                            row_dict = dict(row)
                            if row_dict['name'] == parsed_name and row_dict.get('spec') == parsed_spec:
                                return row_dict
                        # 退化为 name 精确匹配
                        for row in all_rows:
                            row_dict = dict(row)
                            if re.sub(r'\s+', '', row_dict['name']) == re.sub(r'\s+', '', parsed_name):
                                return row_dict
            
            # 精确匹配
            if spec and standard:
                cursor.execute("""
                    SELECT * FROM materials
                    WHERE name = ? AND spec = ? AND standard = ?
                """, (name, spec, standard))
            elif spec:
                # 先尝试 name + spec 精确匹配
                cursor.execute("""
                    SELECT * FROM materials
                    WHERE name = ? AND spec = ?
                """, (name, spec))
                row = cursor.fetchone()
                if not row:
                    # 退化为 name 精确匹配
                    cursor.execute("SELECT * FROM materials WHERE name = ?", (name,))
                    row = cursor.fetchone()
                return dict(row) if row else None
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
    
    return _get_price(name, spec, standard)


from app.services.cache import async_cache_result

async def get_material_price_async(name: str, spec: str = None, standard: str = None) -> Optional[dict]:
    """异步查询材料价格（支持智能解析材料名称和规格）"""
    import re
    @async_cache_result(material_cache, key_prefix="material_price_async")
    async def _get_price(name: str, spec: str = None, standard: str = None) -> Optional[dict]:
        def __get_price():
            with get_connection() as conn:
                cursor = conn.cursor()

                # 如果没有传入 spec，尝试从 name 中解析
                if not spec and name:
                    import re
                    # 先去掉末尾的空格和多余字符
                    original_name = name.strip()
                    # 去掉所有空格（处理 "17-4 PH" -> "17-4PH"）
                    name_nospace = re.sub(r'\s+', '', original_name)
                    
                    # 策略1: 先尝试原名精确匹配和模糊匹配
                    cursor.execute("SELECT * FROM materials ORDER BY updated_at DESC")
                    all_rows = cursor.fetchall()
                    
                    for row in all_rows:
                        row_dict = dict(row)
                        db_name = row_dict['name']
                        # 精确匹配（忽略空格）
                        if re.sub(r'\s+', '', db_name) == name_nospace:
                            return row_dict
                        # 模糊匹配
                        if original_name in db_name or db_name in original_name:
                            return row_dict
                        # 包含匹配
                        if name_nospace in re.sub(r'\s+', '', db_name):
                            return row_dict
                    
                    # 策略2: 尝试拆分 name-spec（6061-T651, 6061_T6）
                    match = re.match(r'^([A-Za-z0-9]+)[-_]([A-Za-z0-9]+)', original_name)
                    if match:
                        parsed_name = match.group(1)
                        parsed_spec = match.group(2)
                        # 规格部分必须是字母开头或包含字母，且不能是纯数字
                        if parsed_spec and (parsed_spec[0].isalpha() or not parsed_spec.isdigit()):
                            # 精确匹配 name+spec
                            for row in all_rows:
                                row_dict = dict(row)
                                if row_dict['name'] == parsed_name and row_dict.get('spec') == parsed_spec:
                                    return row_dict
                            # 退化为 name 精确匹配
                            for row in all_rows:
                                row_dict = dict(row)
                                if re.sub(r'\s+', '', row_dict['name']) == re.sub(r'\s+', '', parsed_name):
                                    return row_dict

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
                    row = cursor.fetchone()
                    if not row:
                        cursor.execute("SELECT * FROM materials WHERE name = ?", (name,))
                        row = cursor.fetchone()
                    return dict(row) if row else None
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
        
        return await asyncio.get_event_loop().run_in_executor(executor, __get_price)
    
    return await _get_price(name, spec, standard)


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

@async_error_handler(logger)
async def import_materials_from_excel_async(excel_path: str, clear: bool = False):
    """异步从Excel导入材料价格（支持简单格式：型号、密度、价格）"""
    import pandas as pd
    import shutil
    import tempfile
    import os
    import asyncio
    import re

    temp_path = None
    
    try:
        logger.info(f"开始导入材料价格从文件: {excel_path}")
        
        # 清空旧数据
        if clear:
            with get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM materials")
                conn.commit()
                logger.info("已清空旧材料数据")
            material_cache.clear()
        
        # 使用临时文件复制，避免文件锁定问题
        temp_dir = tempfile.gettempdir()
        temp_path = os.path.join(temp_dir, f"materials_import_{os.path.basename(excel_path)}")
        
        # 异步复制文件
        logger.debug(f"复制文件到临时路径: {temp_path}")
        await asyncio.get_event_loop().run_in_executor(executor, shutil.copy2, excel_path, temp_path)
        
        # 异步读取Excel
        def _read_excel():
            return pd.ExcelFile(temp_path)
        
        logger.debug("读取Excel文件...")
        xlsx = await asyncio.get_event_loop().run_in_executor(executor, _read_excel)
        
        # 尝试多个常见的Sheet名称
        sheet_name = None
        for name in ['Sheet1', '材料', '材料价格', 'Materials']:
            if name in xlsx.sheet_names:
                sheet_name = name
                break
        if not sheet_name:
            sheet_name = xlsx.sheet_names[0] if xlsx.sheet_names else 'Sheet1'
        
        df = pd.read_excel(xlsx, sheet_name=sheet_name, header=None)
        count = 0
        
        # 检测格式：检查第一行是否是表头
        first_row = df.iloc[0] if len(df) > 0 else None
        is_simple_format = False
        
        if first_row is not None:
            first_val = str(first_row.iloc[0]).strip() if pd.notna(first_row.iloc[0]) else ""
            # 简单格式的表头关键词
            if any(kw in first_val for kw in ['型号', '材料', '牌号', 'name', 'material', '密度', '价格', '参考价']):
                is_simple_format = True
                logger.info(f"检测到简单格式Excel，表头: {first_val}")
            elif any(c.isdigit() for c in first_val) and len(first_row) >= 2:
                # 第一列是数字（材料型号开头），说明没有表头
                is_simple_format = True
                logger.info(f"检测到无表头Excel，第一行数据: {first_val}")

        if is_simple_format:
            # 简单格式：材料型号、密度、价格
            for idx, row in df.iterrows():
                material_full = str(row.iloc[0]).strip() if pd.notna(row.iloc[0]) else None
                
                if not material_full or material_full == 'nan' or material_full == '材料型号':
                    continue
                
                # 解析密度
                density = None
                try:
                    density_str = str(row.iloc[1]).strip() if pd.notna(row.iloc[1]) else None
                    if density_str and density_str != 'nan':
                        density = float(density_str)
                except (ValueError, TypeError):
                    density = None
                
                # 解析价格
                price = None
                try:
                    price_str = str(row.iloc[2]).strip() if pd.notna(row.iloc[2]) else None
                    if price_str:
                        # 去掉可能的货币符号
                        price_str = re.sub(r'[¥$€£元/kg]', '', price_str).strip()
                        price = float(price_str)
                        if price <= 0:
                            price = None
                except (ValueError, TypeError):
                    price = None
                
                if not price:
                    continue
                
                # 直接用完整材料型号作为 name，不拆分
                # 用户格式: 材料型号 | 密度(g/cm³) | 市场参考价(元/kg)
                # 如: 6061-T651, 304, NYLON 66, TC4 等
                await add_material_async(material_full, price, density=density, currency='CNY')
                count += 1
                logger.debug(f"导入: {material_full}, 密度={density}, 价格={price}")
        
        else:
            # 旧格式兼容（复杂多区域格式）
            # 解析旧格式数据（行0-66）
            for idx in range(min(67, len(df))):
                row = df.iloc[idx]
                material_name = str(row.iloc[0]).strip() if pd.notna(row.iloc[0]) else None
                price_str = row.iloc[1] if len(row) > 1 else None

                if not material_name or material_name == 'nan':
                    continue

                try:
                    if pd.isna(price_str):
                        continue
                    price = float(price_str)
                    if price <= 0:
                        continue
                except (ValueError, TypeError):
                    continue

                parts = material_name.split()
                if len(parts) >= 2:
                    name = parts[0]
                    standard = ' '.join(parts[1:])
                    spec = None
                    for p in parts:
                        if p.startswith('T') or p.startswith('H') or p.startswith('N'):
                            if any(c.isdigit() for c in p):
                                spec = p
                                break
                    await add_material_async(name, price, spec=spec, standard=standard, currency='CNY')
                else:
                    await add_material_async(material_name, price, currency='CNY')
                count += 1

            # 解析新格式数据（行73-111）
            for idx in range(73, min(112, len(df))):
                row = df.iloc[idx]
                shape = str(row.iloc[0]).strip() if pd.notna(row.iloc[0]) else None
                name = str(row.iloc[1]).strip() if pd.notna(row.iloc[1]) and len(row) > 1 else None
                spec = str(row.iloc[2]).strip() if pd.notna(row.iloc[2]) and len(row) > 2 else None
                standard = str(row.iloc[3]).strip() if pd.notna(row.iloc[3]) and len(row) > 3 else None

                price = None
                for col_idx in [6, 5]:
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

                await add_material_async(name, price, spec=spec, standard=standard, shape=shape, currency='EUR')
                count += 1

        logger.info(f"成功导入 {count} 条材料价格记录")
        
        # 清除材料价格缓存，确保后续查询能读到新数据
        material_cache.clear()
        logger.info("已清除材料价格缓存")
        
        # 清理临时文件
        try:
            if temp_path and os.path.exists(temp_path):
                logger.debug(f"清理临时文件: {temp_path}")
                os.remove(temp_path)
        except Exception as e:
            logger.warning(f"清理临时文件失败: {e}")
        
        return count
    except Exception as e:
        logger.error(f"导入失败: {e}")
        import traceback
        traceback.print_exc()
        
        # 清理临时文件
        try:
            if temp_path and os.path.exists(temp_path):
                os.remove(temp_path)
        except Exception:
            pass
        
        raise


def import_materials_from_excel(excel_path: str):
    """从Excel导入材料价格（同步版本）"""
    import asyncio
    return asyncio.run(import_materials_from_excel_async(excel_path))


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

    print(f"[OK] 成功初始化 {len(treatments)} 条表面处理价格")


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

    print(f"[OK] 成功初始化 {len(costs)} 条加工费用")


if __name__ == "__main__":
    # 初始化数据库
    init_db()

    # 导入材料价格
    excel_path = Path(__file__).resolve().parents[3] / "材料价格表.xlsx"
    if excel_path.exists():
        import_materials_from_excel(str(excel_path))
    else:
        print(f"[WARN] 未找到默认材料价格表: {excel_path}")

    # 初始化默认数据
    init_default_surface_treatments()
    init_default_machining_costs()

    # 显示统计
    print("\n📊 数据库统计:")
    print(f"  材料价格: {len(list_materials())} 条")
    print(f"  表面处理: {len(list_surface_treatments())} 条")
    print(f"  加工费用: {len(list_machining_costs())} 条")


# ============================================================
# 配置管理
# ============================================================

def add_config(key: str, value: str, description: str = None) -> dict:
    """添加或更新配置"""
    with get_connection() as conn:
        cursor = conn.cursor()
        
        # 检查是否已存在
        cursor.execute("SELECT id FROM configs WHERE key = ?", (key,))
        existing = cursor.fetchone()
        
        if existing:
            # 更新现有配置
            cursor.execute("""
                UPDATE configs 
                SET value = ?, description = ?, updated_at = CURRENT_TIMESTAMP
                WHERE key = ?
            """, (value, description, key))
        else:
            # 插入新配置
            cursor.execute("""
                INSERT INTO configs (key, value, description)
                VALUES (?, ?, ?)
            """, (key, value, description))
        
        conn.commit()
        
        # 返回配置信息
        cursor.execute("SELECT * FROM configs WHERE key = ?", (key,))
        row = cursor.fetchone()
        return dict(row) if row else None


def get_config(key: str, default: str = None) -> Optional[str]:
    """获取配置值"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM configs WHERE key = ?", (key,))
        row = cursor.fetchone()
        
        if row:
            return row[0]
        return default


def get_all_configs() -> list[dict]:
    """获取所有配置"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM configs ORDER BY key")
        rows = cursor.fetchall()
        return [dict(row) for row in rows]


def delete_config(key: str) -> bool:
    """删除配置"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM configs WHERE key = ?", (key,))
        conn.commit()
        return cursor.rowcount > 0
