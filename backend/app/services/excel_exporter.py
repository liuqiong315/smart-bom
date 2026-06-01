"""
Excel导出服务
"""

from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, Border, Side, PatternFill


def export_to_excel(project: dict, output_path: str):
    """导出BOM到Excel"""
    wb = Workbook()

    # Sheet1: BOM清单
    ws1 = wb.active
    ws1.title = "BOM清单"
    create_bom_sheet(ws1, project)

    # Sheet2: 成本核算
    ws2 = wb.create_sheet("成本核算")
    create_cost_sheet(ws2, project)

    wb.save(output_path)


def create_bom_sheet(ws, project: dict):
    """创建BOM清单sheet"""
    # 样式
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="4472C4")
    border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )
    center = Alignment(horizontal='center', vertical='center')

    # 表头
    headers = ["序号", "图号", "材料", "表面处理", "数量", "重量(kg)", "长(mm)", "宽(mm)", "高(mm)", "面积(m²)"]
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = border
        cell.alignment = center

    # 数据
    row = 2
    seq = 1
    for part in project.get("parts", []):
        if part.get("is_assembly"):
            # 装配体行
            ws.cell(row=row, column=1, value="")
            ws.cell(row=row, column=2, value=part.get("part_number"))
            ws.cell(row=row, column=2).font = Font(bold=True)
            for col in range(1, 11):
                ws.cell(row=row, column=col).fill = PatternFill("solid", fgColor="E2EFDA")
                ws.cell(row=row, column=col).border = border
        else:
            # 零件行
            ws.cell(row=row, column=1, value=seq).alignment = center
            ws.cell(row=row, column=2, value=part.get("part_number"))
            ws.cell(row=row, column=3, value=part.get("material"))
            ws.cell(row=row, column=4, value=part.get("surface_treatment"))
            ws.cell(row=row, column=5, value=part.get("quantity")).alignment = center
            ws.cell(row=row, column=6, value=part.get("weight"))
            ws.cell(row=row, column=7, value=part.get("length"))
            ws.cell(row=row, column=8, value=part.get("width"))
            ws.cell(row=row, column=9, value=part.get("height"))
            ws.cell(row=row, column=10, value=part.get("area"))

            for col in range(1, 11):
                ws.cell(row=row, column=col).border = border

            seq += 1

        row += 1

    # 列宽
    ws.column_dimensions['A'].width = 6
    ws.column_dimensions['B'].width = 18
    ws.column_dimensions['C'].width = 10
    ws.column_dimensions['D'].width = 12
    ws.column_dimensions['E'].width = 8
    ws.column_dimensions['F'].width = 12
    ws.column_dimensions['G'].width = 10
    ws.column_dimensions['H'].width = 10
    ws.column_dimensions['I'].width = 10
    ws.column_dimensions['J'].width = 12


def create_cost_sheet(ws, project: dict):
    """创建成本核算sheet"""
    # 样式
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="70AD47")
    border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )
    center = Alignment(horizontal='center', vertical='center')

    # 表头
    headers = ["序号", "图号", "材料成本", "表面处理", "加工费", "单件成本", "数量", "总成本"]
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.border = border
        cell.alignment = center

    # 数据
    row = 2
    seq = 1
    grand_total = 0

    for part in project.get("parts", []):
        if part.get("is_assembly"):
            continue

        qty = part.get("quantity") or 1
        unit_cost = part.get("total_cost") or 0
        total = unit_cost * qty
        grand_total += total

        ws.cell(row=row, column=1, value=seq).alignment = center
        ws.cell(row=row, column=2, value=part.get("part_number"))
        ws.cell(row=row, column=3, value=f"¥{part.get('material_cost') or 0:.2f}")
        ws.cell(row=row, column=4, value=f"¥{part.get('surface_cost') or 0:.2f}")
        ws.cell(row=row, column=5, value=f"¥{part.get('machining_cost') or 0:.2f}")
        ws.cell(row=row, column=6, value=f"¥{unit_cost:.2f}")
        ws.cell(row=row, column=7, value=qty).alignment = center
        ws.cell(row=row, column=8, value=f"¥{total:.2f}")

        for col in range(1, 9):
            ws.cell(row=row, column=col).border = border

        seq += 1
        row += 1

    # 合计行
    ws.cell(row=row, column=1, value="合计")
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=7)
    ws.cell(row=row, column=8, value=f"¥{grand_total:.2f}")
    for col in range(1, 9):
        ws.cell(row=row, column=col).font = Font(bold=True)
        ws.cell(row=row, column=col).border = border

    # 列宽
    ws.column_dimensions['A'].width = 6
    ws.column_dimensions['B'].width = 18
    ws.column_dimensions['C'].width = 12
    ws.column_dimensions['D'].width = 12
    ws.column_dimensions['E'].width = 12
    ws.column_dimensions['F'].width = 12
    ws.column_dimensions['G'].width = 8
    ws.column_dimensions['H'].width = 12
