"""
PDF图纸信息提取服务 - 使用Qwen视觉模型
"""

import os
import json
import base64
import re
from pathlib import Path

# 加载环境变量
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BACKEND_DIR / ".env")

DASHSCOPE_API_KEY = os.getenv("DASHSCOPE_API_KEY")

# PDF处理
try:
    import fitz
    HAS_PYMUPDF = True
    print(f"✅ PyMuPDF已加载")
except ImportError as e:
    HAS_PYMUPDF = False
    print(f"❌ PyMuPDF未安装: {e}")

# Qwen客户端
HAS_OPENAI = False
client = None
try:
    from openai import OpenAI
    if DASHSCOPE_API_KEY:
        client = OpenAI(
            api_key=DASHSCOPE_API_KEY,
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1"
        )
        HAS_OPENAI = True
        print(f"✅ Qwen API已配置 (key: {DASHSCOPE_API_KEY[:8]}...)")
    else:
        print(f"❌ DASHSCOPE_API_KEY未设置")
except Exception as e:
    print(f"❌ OpenAI模块加载失败: {e}")


EXTRACT_PROMPT = """请仔细分析这张机械工程图纸，提取关键信息。

## 信息来源位置：
1. **标题栏(Title Block)**: 通常在图纸右下角
2. **NOTES区域**: 通常在图纸左下角，包含材料、重量等重要信息
3. **BOM表/明细表**: 如果有的话，列出子零件

## 需要提取的信息：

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

3. **重量** (weight):
   - 查找 "WEIGHT:", "ESTIMATED WEIGHT:", "重量" 后面的数字
   - 单位通常是kg，只需要数字部分

4. **外形尺寸**: 从图纸尺寸标注中找最大的三个尺寸(mm)
   - length: 最大尺寸
   - width: 次大尺寸
   - height: 第三大尺寸或厚度

5. **图纸类型**:
   - 有BOM表/明细表/PARTS LIST → "装配图"
   - 否则 → "零件图"

6. **BOM清单**: 如果是装配图，提取明细表中的：
   - part_number: 零件号
   - description: 描述
   - quantity: 数量

请返回JSON格式：
```json
{
  "part_number": "图号",
  "material": "完整材料描述，如 AL ALLOY 6061-T651 (AMS 4027)",
  "surface_treatment": "具体处理方式如ANODIZE，找不到填null（不要填FINISH这种零件名称）",
  "weight": 0.409,
  "length": 854.9,
  "width": 48.1,
  "height": 8.5,
  "drawing_type": "装配图或零件图",
  "bom_list": [{"part_number": "xxx", "description": "xxx", "quantity": 1}]
}
```"""


async def extract_from_pdf(pdf_path: str) -> dict:
    """使用Qwen视觉模型从PDF提取信息"""
    filename = Path(pdf_path).name

    if not HAS_OPENAI or not HAS_PYMUPDF or not client:
        print(f"⚠️ 缺少依赖，跳过PDF提取: {filename}")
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
        print(f"   📝 AI返回内容:\n{content[:500]}...")

        # 提取JSON
        json_match = re.search(r'\{[\s\S]*\}', content)
        if json_match:
            result = json.loads(json_match.group())
            # 处理字符串"null"的情况
            for key in ['material', 'surface_treatment']:
                if result.get(key) in ['null', 'NULL', 'None', 'none', '']:
                    result[key] = None
            print(f"   ✅ 提取结果: 材料={result.get('material')}, 重量={result.get('weight')}, 表处={result.get('surface_treatment')}")
            return result
        else:
            print(f"   ⚠️ 未找到JSON格式数据")

    except Exception as e:
        print(f"⚠️ PDF提取失败 {filename}: {e}")

    return {}
