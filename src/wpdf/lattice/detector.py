from __future__ import annotations

from typing import List, Dict, Any, Tuple, Set, Callable
import numpy as np
from collections import defaultdict

GEOMETRY_EPSILON = 0.05
MAX_ENDPOINT_SEAM_GAP = 0.30
MAX_COLLINEAR_SEAM_GAP = 0.75
TABLE_FRAME_JOIN_TOLERANCE = 1.50


def geometry_record(line: Dict[str, Any]) -> Dict[str, Any]:
    """Keep source stroke facts when geometry enters a table candidate."""
    geometry = {
        "x0": line["x0"],
        "top": line["top"],
        "x1": line["x1"],
        "bottom": line.get("bottom", line["top"]),
        "geom_type": line.get("geom_type", "line"),
    }
    for key in (
        "linewidth",
        "stroke",
        "fill",
        "non_stroking_color",
        "stroking_color",
        "pts",
        "is_virtual",
    ):
        if key in line:
            geometry[key] = line[key]
    return geometry


def stroke_width(line: Dict[str, Any]) -> float:
    """Return the observed stroke width without inventing a missing value."""
    try:
        return max(0.0, float(line.get("linewidth") or 0.0))
    except (TypeError, ValueError):
        return 0.0


def horizontal_axis(line: Dict[str, Any]) -> float:
    top = float(line.get("top", 0.0))
    bottom = float(line.get("bottom", top))
    return (top + bottom) / 2.0


def vertical_axis(line: Dict[str, Any]) -> float:
    x0 = float(line.get("x0", 0.0))
    x1 = float(line.get("x1", x0))
    return (x0 + x1) / 2.0


def horizontal_paint_bounds(line: Dict[str, Any]) -> Tuple[float, float, float, float]:
    x0 = float(line.get("x0", 0.0))
    x1 = float(line.get("x1", x0))
    top = float(line.get("top", 0.0))
    bottom = float(line.get("bottom", top))
    half_stroke = stroke_width(line) / 2.0
    return (
        min(x0, x1),
        min(top, bottom) - half_stroke,
        max(x0, x1),
        max(top, bottom) + half_stroke,
    )


def vertical_paint_bounds(line: Dict[str, Any]) -> Tuple[float, float, float, float]:
    x0 = float(line.get("x0", 0.0))
    x1 = float(line.get("x1", x0))
    top = float(line.get("top", 0.0))
    bottom = float(line.get("bottom", top))
    half_stroke = stroke_width(line) / 2.0
    return (
        min(x0, x1) - half_stroke,
        min(top, bottom),
        max(x0, x1) + half_stroke,
        max(top, bottom),
    )


def strokes_intersect(
    h_line: Dict[str, Any],
    v_line: Dict[str, Any],
    epsilon: float = GEOMETRY_EPSILON,
) -> bool:
    """Test painted overlap, including only a local half-stroke endpoint seam."""
    h_left, h_top, h_right, h_bottom = horizontal_paint_bounds(h_line)
    v_left, v_top, v_right, v_bottom = vertical_paint_bounds(v_line)
    vertical_thickness = max(0.0, v_right - v_left)
    horizontal_thickness = max(0.0, h_bottom - h_top)
    x_tolerance = epsilon + min(MAX_ENDPOINT_SEAM_GAP, vertical_thickness / 2.0)
    y_tolerance = epsilon + min(MAX_ENDPOINT_SEAM_GAP, horizontal_thickness / 2.0)
    return (
        h_left - x_tolerance <= v_right
        and v_left <= h_right + x_tolerance
        and h_top - y_tolerance <= v_bottom
        and v_top <= h_bottom + y_tolerance
    )


def edges_intersect(
    h_line: Dict[str, Any],
    v_line: Dict[str, Any],
    epsilon: float = GEOMETRY_EPSILON,
) -> bool:
    """Dispatch observed strokes and inferred topology through separate rules."""
    if not h_line.get("is_virtual") and not v_line.get("is_virtual"):
        return strokes_intersect(h_line, v_line, epsilon)
    h_left, _, h_right, _ = horizontal_paint_bounds(h_line)
    v_left, v_top, v_right, v_bottom = vertical_paint_bounds(v_line)
    x = (v_left + v_right) / 2.0
    y = horizontal_axis(h_line)
    return (
        h_left - epsilon <= x <= h_right + epsilon
        and v_top - epsilon <= y <= v_bottom + epsilon
    )


def virtual_vertical_edge(x: float, top: float, bottom: float) -> Dict[str, Any]:
    return {
        "type": "line",
        "geom_type": "line_vertical",
        "x0": x,
        "x1": x,
        "top": top,
        "bottom": bottom,
        "linewidth": 0.0,
        "is_virtual": True,
    }


def supports_open_two_column_table(
    h_lines: List[Dict[str, Any]],
    v_lines: List[Dict[str, Any]],
    page_elements: List[Dict[str, Any]],
    span_left: float,
    separator_x: float,
    span_right: float,
) -> bool:
    """Require repeated rules and bilateral text before inferring two outer edges."""
    width = span_right - span_left
    min_column_width = max(24.0, width * 0.08)
    if (
        width < 100.0
        or separator_x - span_left < min_column_width
        or span_right - separator_x < min_column_width
    ):
        return False

    separator_lines = [
        line
        for line in v_lines
        if abs(vertical_axis(line) - separator_x) <= 1.0
    ]
    compatible_horizontals = []
    for line in h_lines:
        left, _, right, _ = horizontal_paint_bounds(line)
        if (
            abs(left - span_left) <= 3.0
            and abs(right - span_right) <= 3.0
            and any(edges_intersect(line, separator) for separator in separator_lines)
        ):
            compatible_horizontals.append(line)

    row_edges = sorted({
        horizontal_axis(line)
        for line in compatible_horizontals
    })
    if len(row_edges) < 3:
        return False

    word_centers = []
    for element in page_elements:
        if element.get("type") != "text_block":
            continue
        for word in element.get("words") or []:
            try:
                center_x = (float(word["x0"]) + float(word["x1"])) / 2.0
                center_y = (float(word["top"]) + float(word["bottom"])) / 2.0
            except (KeyError, TypeError, ValueError):
                continue
            if span_left < center_x < span_right and row_edges[0] < center_y < row_edges[-1]:
                word_centers.append((center_x, center_y))

    populated_rows = 0
    for top, bottom in zip(row_edges, row_edges[1:]):
        has_left_text = any(
            span_left < x < separator_x and top < y < bottom
            for x, y in word_centers
        )
        has_right_text = any(
            separator_x < x < span_right and top < y < bottom
            for x, y in word_centers
        )
        if has_left_text and has_right_text:
            populated_rows += 1
    return populated_rows >= 2


def find_lattice_tables(page_elements: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    基于线条封闭空间检测lattice表格
    
    算法步骤:
    1. 提取所有水平线和垂直线
    2. 找出所有线条交叉点
    3. 识别封闭单元格
    4. 将相邻的封闭单元格组合成表格
    
    Args:
        page_elements: 页面元素列表，包含线条、文本块等
        
    Returns:
        检测到的lattice表格列表
    """
    # 1. 提取所有水平线和垂直线
    h_lines = [line for line in page_elements if 
               (line.get('type') == 'line' and 
                (line.get('geom_type') == 'line_horizontal' or 
                 (line.get('top') == line.get('bottom', line.get('top'))))) or
               (line.get('type') == 'rect' and 
                line.get('geom_type') == 'line_horizontal')]
    
    v_lines = [line for line in page_elements if 
               (line.get('type') == 'line' and 
                (line.get('geom_type') == 'line_vertical' or 
                 (line.get('x0') == line.get('x1')))) or
               (line.get('type') == 'rect' and 
                line.get('geom_type') == 'line_vertical')]
    
    if len(h_lines) < 2 or len(v_lines) < 1:
        return []
    
    # 计算页面中所有线条的边界
    all_lines = h_lines + v_lines
    if all_lines:
        page_min_x = min(line['x0'] for line in all_lines)
        page_max_x = max(line['x1'] for line in all_lines)
        page_min_y = min(line['top'] for line in all_lines)
        page_max_y = max(line.get('bottom', line['top']) for line in all_lines)
    # 2. 找出所有线条交叉点
    intersections = find_line_intersections(h_lines, v_lines)
    
    # 如果交叉点太少，可能不是表格
    if len(intersections) < 3:
        return []
    
    # 3. 识别封闭单元格
    cells = find_closed_cells(h_lines, v_lines, intersections, page_elements)
    
    if not cells:
        return []
    
    # 4. 将相邻的封闭单元格组合成表格
    tables = group_cells_into_tables(cells)
    
    # 5. 构建最终的表格数据
    final_tables = []
    
    # 记录已处理的区域，避免重复检测
    processed_areas = []
    
    for i, table_cells in enumerate(tables):
        # 过滤掉太小的表格（少于2个单元格）
        if len(table_cells) < 2:
            continue
            
        # 计算表格边界 - 首先基于单元格
        min_x = min(cell[0][0] for cell in table_cells)
        min_y = min(cell[0][1] for cell in table_cells)
        max_x = max(cell[1][0] for cell in table_cells)
        max_y = max(cell[1][1] for cell in table_cells)
        
        # 检查是否与已处理的区域重叠
        is_overlapping = False
        for area in processed_areas:
            area_min_x, area_min_y, area_max_x, area_max_y = area
            # 如果两个矩形有重叠
            if (max(min_x, area_min_x) < min(max_x, area_max_x) and 
                max(min_y, area_min_y) < min(max_y, area_max_y)):
                overlap_area = (min(max_x, area_max_x) - max(min_x, area_min_x)) * (min(max_y, area_max_y) - max(min_y, area_min_y))
                table_area = (max_x - min_x) * (max_y - min_y)
                area_area = (area_max_x - area_min_x) * (area_max_y - area_min_y)
                
                # 如果重叠面积超过任一区域的50%，则认为是重复表格
                if overlap_area > 0.5 * min(table_area, area_area):
                    is_overlapping = True
                    break
        
        if is_overlapping:
            continue
            
        # 找出与表格相关的所有线条（包括水平线和垂直线）
        h_lines_in_table = []
        v_lines_in_table = []
        
        # 检查水平线
        for line in h_lines:
            # 水平线与表格区域有交集
            if (min_x <= line['x1'] and line['x0'] <= max_x and 
                min_y <= line['top'] <= max_y):
                h_lines_in_table.append(line)
        
        # 检查垂直线
        for line in v_lines:
            # 垂直线与表格区域有交集
            if (min_y <= line.get('bottom', line['top']) and line['top'] <= max_y and 
                min_x <= line['x0'] <= max_x):
                v_lines_in_table.append(line)
        
        # 扩展表格边界，确保包含所有相关线条
        if h_lines_in_table:
            min_x = min(min_x, min(line['x0'] for line in h_lines_in_table))
            max_x = max(max_x, max(line['x1'] for line in h_lines_in_table))
        
        if v_lines_in_table:
            min_y = min(min_y, min(line['top'] for line in v_lines_in_table))
            max_y = max(max_y, max(line.get('bottom', line['top']) for line in v_lines_in_table))
        
        # 收集表格内的几何元素
        table_bbox = (min_x, min_y, max_x, max_y)
        geoms_inside = []
        
        # 收集所有与表格有交集的线条
        for line in all_lines:
            # 水平线与表格有交集
            if line in h_lines and min_x <= line['x1'] and line['x0'] <= max_x and min_y <= line['top'] <= max_y:
                geoms_inside.append(geometry_record(line))
            # 垂直线与表格有交集
            elif line in v_lines and min_y <= line.get('bottom', line['top']) and line['top'] <= max_y and min_x <= line['x0'] <= max_x:
                geoms_inside.append(geometry_record(line))
        
        # 检查表格内是否有文本元素
        text_blocks_inside = [
            elem for elem in page_elements 
            if elem.get('type') == 'text_block' and
            max(table_bbox[0], elem['bbox'][0]) < min(table_bbox[2], elem['bbox'][2]) and
            max(table_bbox[1], elem['bbox'][1]) < min(table_bbox[3], elem['bbox'][3])
        ]
        
        # 只有当表格内有文本元素时，或单元格数量足够多时，才认为是有效表格
        if text_blocks_inside or len(table_cells) >= 4:
            # 构建表格数据
            final_tables.append({
                "type": "table",
                "bbox": table_bbox,
                "parsing_strategy": "lattice",
                "reason": f"Found by lattice analysis ({len(table_cells)} cells)",
                "geometries": geoms_inside
            })
            
            # 记录已处理的区域
            processed_areas.append(table_bbox)
    
    return final_tables

def find_line_intersections(h_lines: List[Dict[str, Any]], v_lines: List[Dict[str, Any]]) -> List[Tuple[float, float]]:
    """
    找出所有水平线和垂直线的交叉点
    
    Args:
        h_lines: 水平线列表
        v_lines: 垂直线列表
        
    Returns:
        交叉点列表，每个交叉点为 (x, y) 坐标
    """
    intersections = []
    
    for h_line in h_lines:
        h_y = horizontal_axis(h_line)
        
        for v_line in v_lines:
            if edges_intersect(h_line, v_line):
                intersections.append((vertical_axis(v_line), h_y))
    
    # 去除完全重复的交叉点
    unique_intersections = []
    for point in intersections:
        if point not in unique_intersections:
            unique_intersections.append(point)
    
    return unique_intersections


def cluster_lines_by_axis(
    lines: List[Dict[str, Any]],
    axis_getter: Callable[[Dict[str, Any]], float],
    tolerance: float = 0.10,
) -> List[Tuple[float, List[Dict[str, Any]]]]:
    groups: List[List[Dict[str, Any]]] = []
    for line in sorted(lines, key=axis_getter):
        if not groups:
            groups.append([line])
            continue
        group_axis = sum(axis_getter(item) for item in groups[-1]) / len(groups[-1])
        if abs(axis_getter(line) - group_axis) <= tolerance:
            groups[-1].append(line)
        else:
            groups.append([line])
    return [
        (
            sum(axis_getter(item) for item in group) / len(group),
            group,
        )
        for group in groups
    ]


def merge_intervals(
    intervals: List[Tuple[float, float]],
    gap_tolerance: float = MAX_COLLINEAR_SEAM_GAP,
) -> List[Tuple[float, float]]:
    if not intervals:
        return []
    ordered = sorted((min(start, end), max(start, end)) for start, end in intervals)
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        previous_start, previous_end = merged[-1]
        if start <= previous_end + gap_tolerance:
            merged[-1] = (previous_start, max(previous_end, end))
        else:
            merged.append((start, end))
    return merged


def intervals_cover(
    intervals: List[Tuple[float, float]],
    start: float,
    end: float,
    tolerance: float = GEOMETRY_EPSILON,
) -> bool:
    left, right = min(start, end), max(start, end)
    cursor = left
    for interval_start, interval_end in intervals:
        if interval_end < cursor - tolerance:
            continue
        if interval_start > cursor + tolerance:
            return False
        cursor = max(cursor, interval_end)
        if cursor >= right - tolerance:
            return True
    return cursor >= right - tolerance


def point_is_covered(
    intervals: List[Tuple[float, float]],
    point: float,
    tolerance: float = GEOMETRY_EPSILON,
) -> bool:
    return any(
        start - tolerance <= point <= end + tolerance
        for start, end in intervals
    )


def find_grid_merged_cells(
    h_lines: List[Dict[str, Any]],
    v_lines: List[Dict[str, Any]],
) -> List[Tuple[Tuple[float, float], Tuple[float, float]]]:
    """Build cells from column-local row boundaries before encoding spans."""
    join_tolerance = (
        TABLE_FRAME_JOIN_TOLERANCE
        if any(line.get("is_virtual") for line in v_lines)
        else MAX_COLLINEAR_SEAM_GAP
    )
    horizontal_tracks = []
    for y, lines in cluster_lines_by_axis(h_lines, horizontal_axis):
        horizontal_tracks.append((
            y,
            merge_intervals([
                (horizontal_paint_bounds(line)[0], horizontal_paint_bounds(line)[2])
                for line in lines
            ]),
        ))

    vertical_tracks = []
    for x, lines in cluster_lines_by_axis(v_lines, vertical_axis):
        vertical_tracks.append((
            x,
            merge_intervals([
                (vertical_paint_bounds(line)[1], vertical_paint_bounds(line)[3])
                for line in lines
            ]),
        ))

    candidate_columns: Set[Tuple[float, float]] = set()
    for y, horizontal_intervals in horizontal_tracks:
        active_axes = [
            x
            for x, vertical_intervals in vertical_tracks
            if point_is_covered(vertical_intervals, y, join_tolerance)
        ]
        for left, right in zip(active_axes, active_axes[1:]):
            if (
                right - left >= 1.0
                and intervals_cover(
                    horizontal_intervals,
                    left,
                    right,
                    join_tolerance,
                )
            ):
                candidate_columns.add((left, right))

    cells = []
    for left, right in sorted(candidate_columns):
        row_boundaries = [
            y
            for y, horizontal_intervals in horizontal_tracks
            if intervals_cover(
                horizontal_intervals,
                left,
                right,
                join_tolerance,
            )
        ]
        left_track = next(
            (intervals for x, intervals in vertical_tracks if abs(x - left) <= 0.10),
            [],
        )
        right_track = next(
            (intervals for x, intervals in vertical_tracks if abs(x - right) <= 0.10),
            [],
        )
        for top, bottom in zip(row_boundaries, row_boundaries[1:]):
            if bottom - top < 1.0:
                continue
            has_internal_vertical_boundary = any(
                left + 0.10 < x < right - 0.10
                and intervals_cover(
                    vertical_intervals,
                    top,
                    bottom,
                    join_tolerance,
                )
                for x, vertical_intervals in vertical_tracks
            )
            if (
                not has_internal_vertical_boundary
                and intervals_cover(
                    left_track,
                    top,
                    bottom,
                    join_tolerance,
                )
                and intervals_cover(
                    right_track,
                    top,
                    bottom,
                    join_tolerance,
                )
            ):
                cells.append(((left, top), (right, bottom)))
    return cells


def infer_double_open_table_edges(
    h_lines: List[Dict[str, Any]],
    v_lines: List[Dict[str, Any]],
    page_elements: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Infer table-wide outer edges from matching caps and internal tracks."""
    horizontal_tracks = [
        (
            y,
            merge_intervals(
                [
                    (horizontal_paint_bounds(line)[0], horizontal_paint_bounds(line)[2])
                    for line in lines
                ],
                gap_tolerance=TABLE_FRAME_JOIN_TOLERANCE,
            ),
        )
        for y, lines in cluster_lines_by_axis(h_lines, horizontal_axis)
    ]
    vertical_tracks = [
        (
            x,
            merge_intervals([
                (vertical_paint_bounds(line)[1], vertical_paint_bounds(line)[3])
                for line in lines
            ]),
        )
        for x, lines in cluster_lines_by_axis(v_lines, vertical_axis)
    ]
    word_centers = []
    for element in page_elements:
        for word in element.get("words") or []:
            try:
                word_centers.append((
                    (float(word["x0"]) + float(word["x1"])) / 2.0,
                    (float(word["top"]) + float(word["bottom"])) / 2.0,
                ))
            except (KeyError, TypeError, ValueError):
                continue

    frame_candidates: List[Tuple[float, float, float, float]] = []
    for top_index, (top, top_intervals) in enumerate(horizontal_tracks):
        for bottom, bottom_intervals in horizontal_tracks[top_index + 1:]:
            if bottom - top < 20.0:
                continue
            for top_left, top_right in top_intervals:
                if top_right - top_left < 100.0:
                    continue
                matching_bottom = next(
                    (
                        (bottom_left, bottom_right)
                        for bottom_left, bottom_right in bottom_intervals
                        if (
                            abs(bottom_left - top_left) <= 1.5
                            and abs(bottom_right - top_right) <= 1.5
                        )
                    ),
                    None,
                )
                if matching_bottom is None:
                    continue
                bottom_left, bottom_right = matching_bottom
                left = (top_left + bottom_left) / 2.0
                right = (top_right + bottom_right) / 2.0
                internal_axes = [
                    x
                    for x, intervals in vertical_tracks
                    if (
                        left + 1.0 < x < right - 1.0
                        and intervals_cover(
                            intervals,
                            top,
                            bottom,
                            TABLE_FRAME_JOIN_TOLERANCE,
                        )
                    )
                ]
                if len(internal_axes) < 2:
                    continue
                boundaries = [left, *internal_axes, right]
                if any(
                    next_boundary - boundary < 24.0
                    for boundary, next_boundary in zip(boundaries, boundaries[1:])
                ):
                    continue
                if any(
                    abs(x - left) <= 1.0 or abs(x - right) <= 1.0
                    for x, _ in vertical_tracks
                ):
                    continue
                repeated_row_edges = sum(
                    top - GEOMETRY_EPSILON <= y <= bottom + GEOMETRY_EPSILON
                    and intervals_cover(
                        intervals,
                        internal_axes[0],
                        internal_axes[-1],
                        MAX_COLLINEAR_SEAM_GAP,
                    )
                    for y, intervals in horizontal_tracks
                )
                if repeated_row_edges < 3:
                    continue
                populated_columns = sum(
                    any(
                        column_left < x < column_right and top < y < bottom
                        for x, y in word_centers
                    )
                    for column_left, column_right in zip(boundaries, boundaries[1:])
                )
                if populated_columns < 2:
                    continue
                frame_candidates.append((left, top, right, bottom))

    selected_frames: List[Tuple[float, float, float, float]] = []
    for frame in sorted(
        frame_candidates,
        key=lambda item: item[3] - item[1],
        reverse=True,
    ):
        left, top, right, bottom = frame
        if any(
            abs(left - selected_left) <= 1.5
            and abs(right - selected_right) <= 1.5
            and selected_top <= top + GEOMETRY_EPSILON
            and bottom <= selected_bottom + GEOMETRY_EPSILON
            for selected_left, selected_top, selected_right, selected_bottom in selected_frames
        ):
            continue
        selected_frames.append(frame)

    return [
        virtual_vertical_edge(x, top, bottom)
        for left, top, right, bottom in selected_frames
        for x in (left, right)
    ]


def find_closed_cells(
    h_lines: List[Dict[str, Any]],
    v_lines: List[Dict[str, Any]],
    intersections: List[Tuple[float, float]],
    page_elements: List[Dict[str, Any]] | None = None,
) -> List[Tuple[Tuple[float, float], Tuple[float, float]]]:
    """
    识别封闭单元格
    
    Args:
        h_lines: 水平线列表
        v_lines: 垂直线列表
        intersections: 交叉点列表
        
    Returns:
        封闭单元格列表，每个单元格由左上角和右下角坐标表示
    """
    # 将交叉点按坐标排序
    sorted_y = sorted(set(y for _, y in intersections))
    
    # 每个水平行带独立建立横坐标轴，避免同页其他表格的列坐标插入。
    cells: list[Tuple[Tuple[float, float], Tuple[float, float]]] = []
    seen_cells: Set[Tuple[Tuple[float, float], Tuple[float, float]]] = set()
    open_two_column_evidence: Dict[Tuple[float, float, float], bool] = {}

    table_wide_virtuals = infer_double_open_table_edges(
        h_lines,
        v_lines,
        page_elements or [],
    )
    for cell in find_grid_merged_cells(h_lines, v_lines + table_wide_virtuals):
        if cell not in seen_cells:
            seen_cells.add(cell)
            cells.append(cell)
    
    for j in range(len(sorted_y) - 1):
        y1, y2 = sorted_y[j], sorted_y[j + 1]
        horizontal_top_lines = [
            h for h in h_lines
            if abs(horizontal_axis(h) - y1) <= GEOMETRY_EPSILON
        ]
        horizontal_bottom_lines = [
            h for h in h_lines
            if abs(horizontal_axis(h) - y2) <= GEOMETRY_EPSILON
        ]

        for top_line in horizontal_top_lines:
            top_left, _, top_right, _ = horizontal_paint_bounds(top_line)
            for bottom_line in horizontal_bottom_lines:
                bottom_left, _, bottom_right, _ = horizontal_paint_bounds(bottom_line)
                span_left = max(top_left, bottom_left)
                span_right = min(top_right, bottom_right)
                if span_right - span_left < 1.0:
                    continue

                local_verticals = [
                    v for v in v_lines
                    if edges_intersect(top_line, v)
                    and edges_intersect(bottom_line, v)
                ]
                real_axes = sorted({
                    vertical_axis(v)
                    for v in local_verticals
                    if not v.get("is_virtual")
                })
                if not real_axes:
                    continue
                if len(real_axes) == 1:
                    evidence_key = (
                        round(span_left, 2),
                        round(real_axes[0], 2),
                        round(span_right, 2),
                    )
                    if evidence_key not in open_two_column_evidence:
                        open_two_column_evidence[evidence_key] = supports_open_two_column_table(
                            h_lines,
                            v_lines,
                            page_elements or [],
                            span_left,
                            real_axes[0],
                            span_right,
                        )
                    if not open_two_column_evidence[evidence_key]:
                        continue

                # 开放式表格：由内部竖线、重复横线和必要的文字证据支持虚拟外边界。
                if span_right - span_left >= 100.0:
                    if all(abs(axis - span_left) > 1.0 for axis in real_axes):
                        local_verticals.append(virtual_vertical_edge(span_left, y1, y2))
                    if all(abs(axis - span_right) > 1.0 for axis in real_axes):
                        local_verticals.append(virtual_vertical_edge(span_right, y1, y2))

                sorted_x = sorted({vertical_axis(v) for v in local_verticals})
                for i in range(len(sorted_x) - 1):
                    x1, x2 = sorted_x[i], sorted_x[i + 1]
            
                    # 计算单元格大小
                    cell_width = x2 - x1
                    cell_height = y2 - y1
            
                    # 忽略过小的单元格
                    if cell_width < 1 or cell_height < 1:
                        continue
            
                    vertical_left_lines = [
                        v for v in local_verticals
                        if abs(vertical_axis(v) - x1) <= GEOMETRY_EPSILON
                    ]
                    vertical_right_lines = [
                        v for v in local_verticals
                        if abs(vertical_axis(v) - x2) <= GEOMETRY_EPSILON
                    ]

                    # 观测边使用笔画覆盖，虚拟边使用轴线与跨度的拓扑连接。
                    top_edge = (
                        any(edges_intersect(top_line, v) for v in vertical_left_lines)
                        and any(edges_intersect(top_line, v) for v in vertical_right_lines)
                    )
            
                    bottom_edge = (
                        any(edges_intersect(bottom_line, v) for v in vertical_left_lines)
                        and any(edges_intersect(bottom_line, v) for v in vertical_right_lines)
                    )
            
                    left_edge = any(
                        edges_intersect(top_line, v)
                        and edges_intersect(bottom_line, v)
                        for v in vertical_left_lines
                    )
            
                    right_edge = any(
                        edges_intersect(top_line, v)
                        and edges_intersect(bottom_line, v)
                        for v in vertical_right_lines
                    )
            
                    # 允许一定的宽容度：如果至少有3条边，也认为是封闭单元格
                    edges_count = sum([top_edge, bottom_edge, left_edge, right_edge])
                    cell = ((x1, y1), (x2, y2))
                    if edges_count >= 3 and cell not in seen_cells:
                        seen_cells.add(cell)
                        cells.append(cell)
    
    return cells

def group_cells_into_tables(cells: List[Tuple[Tuple[float, float], Tuple[float, float]]]) -> List[List[Tuple[Tuple[float, float], Tuple[float, float]]]]:
    """
    将相邻的封闭单元格组合成表格
    
    Args:
        cells: 封闭单元格列表
        
    Returns:
        表格列表，每个表格是一组单元格
    """
    if not cells:
        return []
    
    # 使用并查集算法将相邻单元格分组
    parent = {}
    
    def find(cell):
        if cell not in parent:
            parent[cell] = cell
        if parent[cell] != cell:
            parent[cell] = find(parent[cell])
        return parent[cell]
    
    def union(cell1, cell2):
        parent[find(cell1)] = find(cell2)
    
    # 初始化并查集
    for cell in cells:
        parent[cell] = cell
    
    # 合并相邻单元格
    for i, cell1 in enumerate(cells):
        for cell2 in cells[i+1:]:
            # 检查两个单元格是否相邻
            if are_cells_adjacent(cell1, cell2):
                union(cell1, cell2)
    
    # 将单元格分组
    groups = defaultdict(list)
    for cell in cells:
        groups[find(cell)].append(cell)
    
    # 过滤掉太小的组（少于2个单元格）
    return [group for group in groups.values() if len(group) >= 2]

def are_cells_adjacent(cell1: Tuple[Tuple[float, float], Tuple[float, float]], 
                      cell2: Tuple[Tuple[float, float], Tuple[float, float]]) -> bool:
    """
    检查两个单元格是否相邻
    
    Args:
        cell1: 第一个单元格
        cell2: 第二个单元格
        
    Returns:
        如果单元格相邻则返回True，否则返回False
    """
    # 提取单元格坐标
    (x1_1, y1_1), (x2_1, y2_1) = cell1
    (x1_2, y1_2), (x2_2, y2_2) = cell2
    
    # 检查单元格是否共享一条边（严格检查，无容差）
    
    # 水平相邻（左右相邻）
    if (x2_1 == x1_2 or x2_2 == x1_1) and max(y1_1, y1_2) < min(y2_1, y2_2):
        return True
    
    # 垂直相邻（上下相邻）
    if (y2_1 == y1_2 or y2_2 == y1_1) and max(x1_1, x1_2) < min(x2_1, x2_2):
        return True
    
    # 检查单元格是否共享一个角点
    corners1 = [(x1_1, y1_1), (x2_1, y1_1), (x1_1, y2_1), (x2_1, y2_1)]
    corners2 = [(x1_2, y1_2), (x2_2, y1_2), (x1_2, y2_2), (x2_2, y2_2)]
    
    for c1 in corners1:
        for c2 in corners2:
            if c1[0] == c2[0] and c1[1] == c2[1]:
                return True
    
    return False

def visualize_table_detection(page_elements, cells, output_path=None):
    """
    可视化表格检测结果（用于调试）
    
    Args:
        page_elements: 页面元素列表
        cells: 检测到的单元格列表
        output_path: 输出文件路径
    """
    try:
        import matplotlib.pyplot as plt
        from matplotlib.patches import Rectangle
        
        # 创建图形
        fig, ax = plt.subplots(figsize=(10, 14))
        
        # 绘制所有线条
        for elem in page_elements:
            if elem.get('type') == 'line' or (elem.get('type') == 'rect' and elem.get('geom_type', '').startswith('line_')):
                x0, top = elem['x0'], elem['top']
                x1, bottom = elem['x1'], elem.get('bottom', elem['top'])
                
                if elem.get('geom_type') == 'line_horizontal' or (elem.get('top') == elem.get('bottom', elem.get('top'))):
                    ax.plot([x0, x1], [top, top], 'b-', linewidth=0.5)
                elif elem.get('geom_type') == 'line_vertical' or (elem.get('x0') == elem.get('x1')):
                    ax.plot([x0, x0], [top, bottom], 'g-', linewidth=0.5)
        
        # 绘制检测到的单元格
        for cell in cells:
            (x1, y1), (x2, y2) = cell
            width, height = x2 - x1, y2 - y1
            ax.add_patch(Rectangle((x1, y1), width, height, fill=False, edgecolor='r', linewidth=0.8))
        
        # 设置坐标轴
        ax.set_xlim(0, 1000)  # 根据实际PDF尺寸调整
        ax.set_ylim(1000, 0)  # 注意y轴反转，使得坐标系与PDF一致
        ax.set_aspect('equal')
        ax.set_title('Table Detection Visualization')
        
        # 保存或显示图像
        if output_path:
            plt.savefig(output_path, dpi=300, bbox_inches='tight')
            print(f"可视化结果已保存到: {output_path}")
        else:
            plt.show()
        
        plt.close()
    
    except ImportError:
        print("无法导入matplotlib，跳过可视化")
    except Exception as e:
        print(f"可视化过程中出错: {str(e)}") 