"""
材料→默认表面处理工艺推断模块

设计目标
--------
在工程图纸缺失表面处理字段(surface_treatment is None / "无")
但材料字段已知时,根据公开航空材料工艺标准推断"推荐工艺值",
并通过 source = "inferred" 字段进行溯源,前端高亮提示工程师确认。

设计原则
--------
1. 默认表均来源于公开行业标准(SAE/AMS、MIL、ASTM)
2. 推断结果**永远**标记 source="inferred",不与"extracted"混淆
3. 不修改已抽取(extracted)或用户已确认(user_set)的字段
4. 推断器可通过开关关闭,便于消融实验
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


# ─── 推断知识库 ──────────────────────────────────────────────
# 每条规则:正则匹配的材料牌号片段 → 默认工艺 + 行业依据标准号

MATERIAL_DEFAULT_RULES: list[tuple[list[str], str, str]] = [
    # 不锈钢:钝化
    (["17-4 PH", "17-4PH", "17-4 ph", "17-4ph",
      "304", "316", "316L", "PH 13-8 Mo",
      "Custom 455", "15-5 PH"],
     "PASSIVATE",
     "AMS2700"),

    # 铝合金:阳极氧化(默认硫酸阳极)
    (["6061", "7075", "2024", "2014", "5052", "5083",
      "7050", "7475", "AL ALLOY"],
     "ANODIZE",
     "MIL-A-8625 Type II / AMS2470"),

    # 钛合金:不做表面处理(默认无)
    (["Ti-6Al-4V", "TC4", "Ti 6Al 4V", "Grade 5"],
     "",
     "客户指定,默认不处理"),

    # 碳钢:镀锌或黑色氧化(此处按航空件较常见的黑色氧化)
    (["4130", "4140", "4340", "Q235", "Q345", "AISI 1018"],
     "BLACK OXIDE",
     "MIL-DTL-13924"),

    # 铜合金:无统一默认
    (["C36000", "C36000铜", "黄铜"],
     "",
     "客户指定,默认不处理"),
]


@dataclass
class InferenceResult:
    """推断结果"""
    treatment: Optional[str]   # 推断的工艺名(可能为空字符串表示"默认不处理")
    source: str                # "extracted" | "inferred" | "user_set" | "none"
    standard: Optional[str]    # 行业依据标准号
    rationale: Optional[str]   # 人类可读说明


def infer_treatment_from_material(
    material: Optional[str],
    current_treatment: Optional[str] = None,
    is_user_set: bool = False,
) -> InferenceResult:
    """
    根据材料字段推断默认表面处理。

    参数
    ----
    material : 已识别的材料牌号字符串
    current_treatment : 当前已抽取的表面处理字段(可能为 None / "无" / 空串)
    is_user_set : 当前字段是否已被用户手动确认

    返回
    ----
    InferenceResult
        - 若 current_treatment 已是用户确认值 → 不覆盖,source="user_set"
        - 若 current_treatment 有有效抽取值      → 不覆盖,source="extracted"
        - 若 current_treatment 缺失且材料命中规则 → 推断,source="inferred"
        - 若 current_treatment 缺失且材料未命中规则 → source="none"
    """
    # 1) 用户已确认 → 锁定
    if is_user_set and current_treatment is not None:
        return InferenceResult(
            treatment=current_treatment, source="user_set",
            standard=None, rationale="用户手动确认",
        )

    # 2) 图纸明确标注"无"等价表达 → 锁定为"无表面处理"
    if current_treatment is not None and current_treatment.strip() in (
        "无", "NONE", "None", "none", "N/A", "NA", "/", "--"
    ):
        return InferenceResult(
            treatment="", source="extracted",
            standard=None, rationale='图纸明确标注"无表面处理"',
        )

    # 3) 已有非空抽取值 → 锁定
    if current_treatment and current_treatment.strip() not in ("", "null", "NULL"):
        return InferenceResult(
            treatment=current_treatment, source="extracted",
            standard=None, rationale="从图纸直接抽取",
        )

    # 4) 材料未知 → 无法推断
    if not material:
        return InferenceResult(
            treatment=None, source="none",
            standard=None, rationale="材料未知,无法推断",
        )

    # 5) 按材料规则匹配
    mat_upper = material.upper()
    for keywords, default_treatment, standard in MATERIAL_DEFAULT_RULES:
        for kw in keywords:
            if kw.upper() in mat_upper:
                if default_treatment == "":
                    return InferenceResult(
                        treatment="", source="inferred",
                        standard=standard,
                        rationale=f"材料 {material} 默认不做表面处理({standard})",
                    )
                return InferenceResult(
                    treatment=default_treatment, source="inferred",
                    standard=standard,
                    rationale=f"材料 {material} 在 {standard} 中默认采用 {default_treatment} 工艺,需工程师复核",
                )

    # 6) 命中失败
    return InferenceResult(
        treatment=None, source="none",
        standard=None,
        rationale=f"材料 {material} 未匹配到默认工艺规则",
    )


def lookup_standard_for_material(material: str) -> Optional[str]:
    """便捷查询:返回某材料对应的行业标准号"""
    if not material:
        return None
    mat_upper = material.upper()
    for keywords, _, standard in MATERIAL_DEFAULT_RULES:
        for kw in keywords:
            if kw.upper() in mat_upper:
                return standard
    return None
