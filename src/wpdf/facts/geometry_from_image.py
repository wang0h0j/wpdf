def extract_lines_from_image(img_bytes, pdf_width, pdf_height):
    """使用 OpenCV 形态学操作从图像中提取水平和垂直线段。"""
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise RuntimeError("图像抽线需要安装可选依赖：pip install 'wpdf[ocr]'") from exc

    # 将图片字节流解码为 OpenCV 图像矩阵
    nparr = np.frombuffer(img_bytes, np.uint8)
    img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    
    if img is None:
        return []

    # 转换为灰度图
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    
    # 自适应二值化 (将文字和线条变为白色，背景变为黑色，方便后续形态学操作)
    binary = cv2.adaptiveThreshold(
        ~gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 15, -2
    )

    # 定义形态学操作的内核大小 (决定了能检测到的最短线段长度)
    # 假设横线至少要占页面宽度的 1/40，竖线至少占高度的 1/40
    horizontal_scale = img.shape[1] // 40
    vertical_scale = img.shape[0] // 40

    # 提取水平线
    horizontal_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (horizontal_scale, 1))
    horizontal_lines_img = cv2.morphologyEx(binary, cv2.MORPH_OPEN, horizontal_kernel, iterations=1)
    
    # 提取垂直线
    vertical_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, vertical_scale))
    vertical_lines_img = cv2.morphologyEx(binary, cv2.MORPH_OPEN, vertical_kernel, iterations=1)

    # 寻找轮廓
    contours_h, _ = cv2.findContours(horizontal_lines_img, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours_v, _ = cv2.findContours(vertical_lines_img, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    extracted_lines = []

    # 坐标映射函数：将高分辨率图片的坐标映射回 PDF 的原始尺寸
    def map_coords(x, y, w, h):
        x0 = (x / img.shape[1]) * pdf_width
        top = (y / img.shape[0]) * pdf_height
        x1 = ((x + w) / img.shape[1]) * pdf_width
        bottom = ((y + h) / img.shape[0]) * pdf_height
        return round(x0, 2), round(top, 2), round(x1, 2), round(bottom, 2)

    # 处理水平线
    for contour in contours_h:
        x, y, w, h = cv2.boundingRect(contour)
        # 过滤掉太短的噪点
        if w > horizontal_scale * 0.5:
            x0, top, x1, bottom = map_coords(x, y, w, h)
            # 对于水平线，我们将高度压缩为一条细线 (取中点)，模拟 pdfplumber 的输出
            mid_y = round((top + bottom) / 2, 2)
            extracted_lines.append({
                "x0": x0,
                "top": mid_y,
                "x1": x1,
                "bottom": mid_y,
                "width": round(x1 - x0, 2),
                "height": 0.0,
                "orientation": "horizontal"
            })

    # 处理垂直线
    for contour in contours_v:
        x, y, w, h = cv2.boundingRect(contour)
        if h > vertical_scale * 0.5:
            x0, top, x1, bottom = map_coords(x, y, w, h)
            # 对于垂直线，将宽度压缩为一条细线
            mid_x = round((x0 + x1) / 2, 2)
            extracted_lines.append({
                "x0": mid_x,
                "top": top,
                "x1": mid_x,
                "bottom": bottom,
                "width": 0.0,
                "height": round(bottom - top, 2),
                "orientation": "vertical"
            })

    return extracted_lines
