from __future__ import annotations

from typing import List, Dict, Any, TYPE_CHECKING

if TYPE_CHECKING:
    from pdfplumber.page import Page

# 导入新的lattice表格检测算法
from .detector import find_lattice_tables

MIN_RECT_RULE_LENGTH = 5.0
LEGACY_THIN_RECT_LIMIT = 1.0
MAX_FILLED_RECT_RULE_THICKNESS = 2.0
MIN_FILLED_RECT_RULE_ASPECT_RATIO = 8.0


def rect_rule_geom_type(rect: Dict[str, Any]) -> str:
    """Classify elongated rectangles as painted rules while preserving source facts."""
    width = abs(float(rect.get("width", float(rect.get("x1", 0)) - float(rect.get("x0", 0)))))
    height = abs(float(rect.get("height", float(rect.get("bottom", 0)) - float(rect.get("top", 0)))))
    is_filled = bool(rect.get("fill"))
    horizontal_rule = (
        width > MIN_RECT_RULE_LENGTH
        and (
            height <= LEGACY_THIN_RECT_LIMIT
            or (
                is_filled
                and height <= MAX_FILLED_RECT_RULE_THICKNESS
                and width / max(height, 0.01) >= MIN_FILLED_RECT_RULE_ASPECT_RATIO
            )
        )
    )
    if horizontal_rule:
        return "line_horizontal"
    vertical_rule = (
        height > MIN_RECT_RULE_LENGTH
        and (
            width <= LEGACY_THIN_RECT_LIMIT
            or (
                is_filled
                and width <= MAX_FILLED_RECT_RULE_THICKNESS
                and height / max(width, 0.01) >= MIN_FILLED_RECT_RULE_ASPECT_RATIO
            )
        )
    )
    return "line_vertical" if vertical_rule else "rect"


def find_geometric_tables(
    page: "Page" | None,
    page_elements: List[Dict[str, Any]],
    *,
    lines: List[Dict[str, Any]] | None = None,
    rects: List[Dict[str, Any]] | None = None,
    page_bbox: tuple[float, float, float, float] | None = None,
) -> List[Dict[str, Any]]:
    """
    Finds tables using geometric lattice evidence only.
    1. Uses the closed-line lattice detector first.
    2. Falls back to page.find_tables() candidates only when they already contain
       enough vertical geometry to be treated as lattice tables.
    3. Stores the geometric elements that define the table in the final map.
    """
    lines = [dict(line) for line in (lines if lines is not None else (page.lines if page is not None else []))]
    rects = [dict(rect) for rect in (rects if rects is not None else (page.rects if page is not None else []))]
    if page_bbox is None:
        if page is None:
            raise ValueError("OCR 或离线几何输入必须提供 page_bbox")
        page_bbox = tuple(page.bbox)
    
    all_geoms = []
    for l in lines:
        # 判断线条是水平还是垂直
        # 注意：有些线条已经有geom_type属性，但可能是'line'
        width = l['x1'] - l['x0']
        height = l.get('bottom', l['top']) - l['top']
        
        # 修改：处理宽度或高度为0的情况，以及已有geom_type的情况
        if 'geom_type' not in l or l['geom_type'] == 'line':
            if l['x0'] == l['x1']:  # 完全垂直的线
                l['geom_type'] = 'line_vertical'
            elif l['top'] == l.get('bottom', l['top']):  # 完全水平的线
                l['geom_type'] = 'line_horizontal'
            elif width > height:  # 更宽的线条视为水平线
                l['geom_type'] = 'line_horizontal'
            else:  # 更高的线条视为垂直线
                l['geom_type'] = 'line_vertical'
        
        all_geoms.append(l)
    
    for r in rects:
        r['geom_type'] = rect_rule_geom_type(r)
        all_geoms.append(r)

    # 1. 首先尝试使用新的基于线条封闭空间的lattice表格检测算法
    lattice_tables = find_lattice_tables(all_geoms + page_elements)
    if lattice_tables:
        # --- 新增：为 lattice 表格添加虚拟边界线 ---
        # 如果一个 lattice 表格只有内部线条，缺少左右边界线，pdfplumber 的 lines 策略可能会漏掉最外侧的列
        for table in lattice_tables:
            bbox = table['bbox']
            geoms = table.get('geometries', [])
            
            # 检查是否有靠近左右边界的垂直线
            has_left_bound = any(g.get('geom_type') == 'line_vertical' and abs(g['x0'] - bbox[0]) < 5 for g in geoms)
            has_right_bound = any(g.get('geom_type') == 'line_vertical' and abs(g['x0'] - bbox[2]) < 5 for g in geoms)
            
            if not has_left_bound:
                geoms.append({
                    "x0": bbox[0], "top": bbox[1], "x1": bbox[0], "bottom": bbox[3],
                    "geom_type": "line_vertical", "is_virtual": True
                })
            if not has_right_bound:
                geoms.append({
                    "x0": bbox[2], "top": bbox[1], "x1": bbox[2], "bottom": bbox[3],
                    "geom_type": "line_vertical", "is_virtual": True
                })
            table['geometries'] = geoms
            
        return lattice_tables
    
    # 2. 如果新算法没有找到表格，回退到原始算法
    if page is None:
        return []
    table_candidates = page.find_tables()

    expanded_candidates = []
    for cand in table_candidates:
        cand_bbox = list(cand.bbox)
        
        # --- Only keep candidates with real lattice evidence ---
        geoms_inside = [g for g in all_geoms if max(cand_bbox[0], g['x0']) < min(cand_bbox[2], g['x1']) and max(cand_bbox[1], g['top']) < min(cand_bbox[3], g.get('bottom', g['top']))]
        
        # 修改：调整垂直几何元素计数逻辑，包含x0=x1的线条
        v_geoms_count = sum(1 for g in geoms_inside if 
                          g.get('geom_type') == 'line_vertical' or 
                          g['x0'] == g['x1'] or  # 完全垂直的线
                          (g.get('height', 1) > g.get('width', 0) and g.get('width', 0) < 5))
        
        if v_geoms_count < 2:
            continue

        parsing_strategy = "lattice"

        # --- Expand lattice bounding box to nearby geometry ---
        search_bbox = (cand_bbox[0] - 10, cand_bbox[1] - 10, cand_bbox[2] + 10, cand_bbox[3] + 10)
        nearby_geoms = [g for g in all_geoms if max(search_bbox[0], g['x0']) < min(search_bbox[2], g['x1']) and max(search_bbox[1], g['top']) < min(search_bbox[3], g.get('bottom', g['top']))]

        if not nearby_geoms:
            expanded_bbox = tuple(cand_bbox)
        else:
            geom_x0 = min(g['x0'] for g in nearby_geoms)
            geom_top = min(g['top'] for g in nearby_geoms)
            geom_x1 = max(g['x1'] for g in nearby_geoms)
            geom_bottom = max(g.get('bottom', g['top']) for g in nearby_geoms)
            expanded_bbox = (min(cand_bbox[0], geom_x0), min(cand_bbox[1], geom_top), max(cand_bbox[2], geom_x1), max(cand_bbox[3], geom_bottom))
        
        expanded_candidates.append({"bbox": expanded_bbox, "parsing_strategy": parsing_strategy})

    # --- Merge overlapping candidates post-expansion ---
    merged_candidates = []
    if expanded_candidates:
        expanded_candidates.sort(key=lambda t: (t['bbox'][1], t['bbox'][0]))
        current_table = expanded_candidates[0]
        for i in range(1, len(expanded_candidates)):
            next_table = expanded_candidates[i]
            box1, box2 = current_table['bbox'], next_table['bbox']
            if max(box1[0], box2[0]) < min(box1[2], box2[2]) and max(box1[1], box2[1]) < min(box1[3], box2[3]):
                current_table['bbox'] = (min(box1[0], box2[0]), min(box1[1], box2[1]), max(box1[2], box2[2]), max(box1[3], box2[3]))
                if next_table['parsing_strategy'] == 'lattice':
                    current_table['parsing_strategy'] = 'lattice'
            else:
                merged_candidates.append(current_table)
                current_table = next_table
        merged_candidates.append(current_table)

    # --- Final validation and data packaging ---
    final_tables = []
    for table_info in merged_candidates:
        table_bbox = table_info['bbox']
        geoms_inside_final = [g for g in all_geoms if max(table_bbox[0], g['x0']) < min(table_bbox[2], g['x1']) and max(table_bbox[1], g['top']) < min(table_bbox[3], g.get('bottom', g['top']))]

        if not geoms_inside_final or not (table_bbox[0] >= page_bbox[0] and table_bbox[1] >= page_bbox[1] and table_bbox[2] <= page_bbox[2] and table_bbox[3] <= page_bbox[3]):
            continue

        # 修改：调整水平和垂直几何元素的计数逻辑
        h_geoms_count = sum(1 for g in geoms_inside_final if 
                          g.get('geom_type') == 'line_horizontal' or
                          g['top'] == g.get('bottom', g['top']) or  # 完全水平的线
                          (g.get('width', 0) > g.get('height', 1)))
        
        v_geoms_count = sum(1 for g in geoms_inside_final if 
                          g.get('geom_type') == 'line_vertical' or
                          g['x0'] == g['x1'] or  # 完全垂直的线
                          (g.get('height', 1) > g.get('width', 0)))

        packaged_geoms = []
        for g in geoms_inside_final:
            packaged = {
                "x0": g["x0"],
                "top": g["top"],
                "x1": g["x1"],
                "bottom": g.get("bottom", g["top"]),
                "geom_type": g["geom_type"],
            }
            for key in ("fill", "stroke", "non_stroking_color", "stroking_color", "linewidth", "is_virtual"):
                if key in g:
                    packaged[key] = g[key]
            packaged_geoms.append(packaged)

        final_tables.append({
            "type": "table",
            "bbox": table_bbox,
            "parsing_strategy": table_info['parsing_strategy'],
            "reason": f"Found by geometric analysis ({h_geoms_count}h/{v_geoms_count}v geoms)",
            "geometries": packaged_geoms
        })

    return final_tables 