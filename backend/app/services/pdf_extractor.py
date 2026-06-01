"""
PDF图纸信息提取服务 - 使用Qwen视觉模型
"""

import os
import sys
import json
import base64
import re
from pathlib import Path

# Windows控制台编码修复
if sys.platform == 'win32':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

# 加载环境变量
from dotenv import load_dotenv
# 尝试加载.env文件（使用相对路径）
load_dotenv()

DASHSCOPE_API_KEY = os.getenv("DASHSCOPE_API_KEY")

# PDF处理
try:
    import fitz
    HAS_PYMUPDF = True
    print(f"[OK] PyMuPDF已加载")
except ImportError as e:
    HAS_PYMUPDF = False
    print(f"[ERROR] PyMuPDF未安装: {e}")

# Qwen客户端
HAS_OPENAI = False
client = None
try:
    from openai import OpenAI
    
    # 优先使用环境变量，其次从数据库读取
    if not DASHSCOPE_API_KEY:
        try:
            import sys
            from pathlib import Path
            sys.path.insert(0, str(Path(__file__).parent.parent))
            from app.database import get_config
            config = get_config("dashscope_api_key") or get_config("DASHSCOPE_KEY")
            if config:
                DASHSCOPE_API_KEY = config
                print(f"[OK] 从数据库加载DashScope API Key")
        except Exception as e:
            print(f"[WARN] 从数据库读取API Key失败: {e}")
    
    if DASHSCOPE_API_KEY:
        client = OpenAI(
            api_key=DASHSCOPE_API_KEY,
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1"
        )
        HAS_OPENAI = True
        print(f"[OK] Qwen API已配置 (key: {DASHSCOPE_API_KEY[:8]}...)")
    else:
        print(f"[WARN] DASHSCOPE_API_KEY未设置")
except Exception as e:
    print(f"[ERROR] OpenAI模块加载失败: {e}")


EXTRACT_PROMPT = """请仔细分析这张机械工程图纸，**只提取以下信息**：

## 信息来源位置：
1. **NOTES区域**: 通常在图纸左下角，包含材料、重量等重要信息
2. **标题栏(Title Block)**: 通常在图纸右下角

## 需要提取的信息（只提取这四项）：

1. **材料** (material):
   - 在NOTES区域查找 "MATERIAL:" 后面的内容
   - 也可能在标题栏的"材料"或"MATERIAL"字段
   - 常见格式: "AL ALLOY 6061-T651", "2024-T351 AMS4037", "17-4PH AMS5643"
   - **提取完整的材料描述**，包括牌号和标准

2. **表面处理** (surface_treatment):
   - 查找以下关键词后面的具体处理方式：
     * "SURFACE TREATMENT", "FINISH:", "PROTECTION:", "COATING:"
     * "表面处理", "表处", "防护"
   - 也要查找标题栏中的 "PROTECTION" 或 "FINISH" 字段
   - 查找军标/规范号（表示特定表面处理）：
     * MIL-A-8625 或 MIL-PRF-8625 = ANODIZE (阳极氧化)
     * MIL-DTL-5541 或 MIL-C-5541 = CHEM FILM / ALODINE (化学转化膜)
     * MIL-DTL-14072 = PASSIVATE (钝化)
     * AMS2700 = PASSIVATE (钝化)
     * AMS2470 或 AMS2471 = ANODIZE
   - 常见表面处理值: ANODIZE, ANODIZED, HARD ANODIZE, PASSIVATE, PAINT, POWDER COAT, ZINC PLATE, CHROMATE, ALODINE, CHEM FILM, PRIMER
   - 中文: 阳极氧化、有色氧化、本色氧化、硬质阳极、钝化、喷涂、镀锌、化学膜
   - **注意**: BOM表中的零件名称"FINISH"不是表面处理，那是零件描述！
   - **注意**: 如果图纸上写"SEE -007 DOCUMENT"、"PER SPEC"或类似内容，表示表面处理信息在其他文档，此时填null
   - **注意**: 如果找到了具体的军标号（如MIL-A-8625），请提取对应的处理方式

3. **单价** (unit_price):
   - 查找 "PRICE:", "COST:", "单价:" 后面的数值
   - 单位通常是元/kg或USD/kg
   - 如果找不到，填null

4. **密度** (density):
   - 查找 "DENSITY:", "密度:" 后面的数值
   - 单位通常是g/cm³或kg/m³
   - 如果找不到，填null

请只返回以下JSON格式，不要返回其他内容：
```json
{
  "material": "完整材料描述，如 AL ALLOY 6061-T651 (AMS 4027)，找不到填null",
  "surface_treatment": "具体处理方式如ANODIZE，找不到填null（不要填FINISH这种零件名称）",
  "unit_price": "单价数值，找不到填null",
  "density": "密度数值，找不到填null"
}
```"""


def _refresh_client():
    """动态刷新 API Key 和客户端（每次调用时从数据库重新读取）"""
    global DASHSCOPE_API_KEY, client, HAS_OPENAI
    try:
        from app.database import get_config
        db_key = get_config("dashscope_api_key") or get_config("DASHSCOPE_KEY")
        if db_key and db_key != DASHSCOPE_API_KEY:
            DASHSCOPE_API_KEY = db_key
            from openai import OpenAI
            client = OpenAI(
                api_key=DASHSCOPE_API_KEY,
                base_url="https://dashscope.aliyuncs.com/compatible-mode/v1"
            )
            HAS_OPENAI = True
            print(f"[OK] 动态加载DashScope API Key: {DASHSCOPE_API_KEY[:8]}...")
    except Exception as e:
        print(f"[WARN] 动态加载API Key失败: {e}")


async def extract_from_pdf(pdf_path: str) -> dict:
    """使用Qwen视觉模型从PDF提取信息"""
    filename = Path(pdf_path).name

    # 每次调用时尝试从数据库刷新 key
    if not client:
        _refresh_client()

    if not HAS_OPENAI or not HAS_PYMUPDF or not client:
        print(f"[WARN] 缺少依赖，跳过PDF提取: {filename} (openai={HAS_OPENAI}, pymupdf={HAS_PYMUPDF}, client={bool(client)})")
        return {}

    print(f"🔍 开始识别: {filename}")

    try:
        # PDF转图片
        doc = fitz.open(pdf_path)
        page = doc[0]
        mat = fitz.Matrix(2.0, 2.0)
        pix = page.get_pixmap(matrix=mat)
        img_bytes = pix.tobytes("png")
        doc.close()
        img_base64 = base64.b64encode(img_bytes).decode('utf-8')
        print(f"   📄 PDF转图片完成，大小: {len(img_bytes)/1024:.1f}KB")

        # 调用Qwen视觉模型
        print(f"   调用Qwen AI分析中...")
        response = client.chat.completions.create(
            model="qwen-vl-max",
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_base64}"}},
                    {"type": "text", "text": EXTRACT_PROMPT}
                ]
            }],
            max_tokens=1000
        )

        content = response.choices[0].message.content
        print(f"   [INFO] AI返回内容:\n{content[:500]}...")

        # 提取JSON
        json_match = re.search(r'\{[\s\S]*\}', content)
        if json_match:
            result = json.loads(json_match.group())
            # 处理字符串"null"的情况
            for key in ['material', 'surface_treatment', 'unit_price', 'density']:
                if result.get(key) in ['null', 'NULL', 'None', 'none', '']:
                    result[key] = None
            # 转换数值字段
            for key in ['unit_price', 'density']:
                if result.get(key) is not None:
                    try:
                        result[key] = float(result[key])
                    except (ValueError, TypeError):
                        result[key] = None
            print(f"   [OK] 提取结果: 材料={result.get('material')}, 表处={result.get('surface_treatment')}, 单价={result.get('unit_price')}, 密度={result.get('density')}")
            return result
        else:
            print(f"   [WARN] 未找到JSON格式数据")

    except Exception as e:
        print(f"[WARN] PDF提取失败 {filename}: {e}")

    return {}
