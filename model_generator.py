# -*- coding: utf-8 -*-
"""
DEM 3D 地形模型生成器 - 核心模型生成模块
将 DEM 高程数据转换为 3D 网格模型，支持 STL/STEP 导出
"""

import numpy as np
import os
import tempfile
import zipfile

from scipy.interpolate import RegularGridInterpolator
from scipy.ndimage import distance_transform_edt, gaussian_filter, zoom
from scipy.spatial import Delaunay


# 尝试导入 OCP (cadquery 的 Open CASCADE 绑定)
HAVE_OCP = False
try:
    from OCP.StlAPI import StlAPI_Reader
    from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs
    HAVE_OCP = True
except ImportError:
    pass


class DEMto3D:
    """将 DEM 高程数据转换为 3D 打印模型"""

    def __init__(self, dem_data, shape="矩形", width_mm=100, depth_mm=100,
                 max_height_mm=15.0, base_thickness=3.0, subdivision=3,
                 smooth_sigma=0.0, clip_low=0.0, clip_high=100.0,
                 invert_height=False, height_curve=1.0,
                 corner_radius_mm=8.0,
                 edge_fade_enabled=False, edge_fade_width_mm=8.0,
                 edge_fade_curve="柔和", edge_min_height_mm=0.0,
                 projection_mode="拉伸填满", projection_scale=1.0,
                 projection_offset_x=0.0, projection_offset_y=0.0,
                 base_style="直壁", base_slope_mm=5.0,
                 polygon_sides=6):
        """
        初始化参数

        Args:
            dem_data: 2D numpy array of elevation data
            shape: "矩形", "圆形", "椭圆", "圆角矩形", or "多边形"
            width_mm: 模型宽度 (mm)；圆形/多边形时为直径
            depth_mm: 模型深度 (mm)
            max_height_mm: 地形最高点到基底的高度 (mm)
            base_thickness: 基底厚度 (mm)
            subdivision: 网格细分级别 (1-10)
            smooth_sigma: 高程平滑强度，0 表示不平滑
            clip_low: 低端高程裁剪百分位
            clip_high: 高端高程裁剪百分位
            invert_height: 是否反转高低地形
            corner_radius_mm: 圆角矩形的圆角半径 (mm)
            edge_fade_enabled: 是否启用边缘平缓
            edge_fade_width_mm: 从边缘到中心恢复高度的距离 (mm)
            edge_fade_curve: "线性", "柔和", or "更柔和"
            edge_min_height_mm: 边缘保留的最低地形高度 (mm)
            projection_mode: "拉伸填满", "保持比例完整显示", or "保持比例裁切填满"
            projection_scale: 贴图缩放倍率
            projection_offset_x: 贴图横向偏移，单位为形状宽度百分比
            projection_offset_y: 贴图纵向偏移，单位为形状深度百分比
            base_style: "直壁", "外扩斜坡", or "内收斜坡"
            base_slope_mm: 斜坡底部相对顶部边界的水平偏移 (mm)
            polygon_sides: 多边形的边数 (3-12)，仅 shape="多边形" 时生效
        """
        self.raw_data = dem_data
        self.shape = shape
        self.width_mm = width_mm
        self.depth_mm = depth_mm
        self.max_height_mm = max_height_mm
        self.base_thickness = base_thickness
        self.subdivision = subdivision
        self.smooth_sigma = smooth_sigma
        self.clip_low = clip_low
        self.clip_high = clip_high
        self.invert_height = invert_height
        self.height_curve = height_curve
        self.corner_radius_mm = corner_radius_mm
        self.edge_fade_enabled = edge_fade_enabled
        self.edge_fade_width_mm = edge_fade_width_mm
        self.edge_fade_curve = edge_fade_curve
        self.edge_min_height_mm = edge_min_height_mm
        self.projection_mode = projection_mode
        self.projection_scale = projection_scale
        self.projection_offset_x = projection_offset_x
        self.projection_offset_y = projection_offset_y
        self.base_style = base_style
        self.base_slope_mm = base_slope_mm
        self.polygon_sides = polygon_sides

        self.vertices = None
        self.faces = None
        self.normals = None
        self.stats = {}
        self.preview_vertices = None
        self.preview_faces = None

    def _base_bottom_xy(self, boundary_xy, center=None):
        """根据底座样式计算底部边界轮廓。"""
        boundary_xy = np.asarray(boundary_xy, dtype=np.float32)
        if len(boundary_xy) == 0:
            return boundary_xy
        if center is None:
            center = boundary_xy.mean(axis=0)
        center = np.asarray(center, dtype=np.float32)

        if self.base_style == "直壁" or self.base_slope_mm <= 0:
            return boundary_xy.copy()

        direction = boundary_xy - center
        lengths = np.linalg.norm(direction, axis=1)
        valid = lengths > 1e-6
        unit = np.zeros_like(direction)
        unit[valid] = direction[valid] / lengths[valid, None]

        offset = float(self.base_slope_mm)
        if self.base_style == "内收斜坡":
            per_point_offset = -np.minimum(offset, lengths * 0.8)
            return boundary_xy + unit * per_point_offset[:, None]
        return boundary_xy + unit * offset

    def _subsample_dem(self, target_cells=50000):
        """对 DEM 数据进行降采样到目标网格数"""
        h, w = self.raw_data.shape
        current_cells = h * w
        if current_cells <= target_cells:
            return self.raw_data

        scale = np.sqrt(target_cells / current_cells)
        new_h = max(int(h * scale), 10)
        new_w = max(int(w * scale), 10)

        factor_h = new_h / h
        factor_w = new_w / w
        data = zoom(self.raw_data, (factor_h, factor_w), order=1)
        return data

    def _create_shape_mask(self, nx, ny):
        """根据形状创建裁剪遮罩"""
        x = np.linspace(-1, 1, nx)
        y = np.linspace(-1, 1, ny)
        xx, yy = np.meshgrid(x, y)

        if self.shape == "圆形":
            return (xx ** 2 + yy ** 2) <= 1.0
        elif self.shape == "椭圆":
            return (xx ** 2 + yy ** 2) <= 1.0
        elif self.shape == "多边形":
            n = max(3, int(self.polygon_sides))
            angles = np.linspace(0, 2 * np.pi, n, endpoint=False) - np.pi / 2
            px = np.cos(angles)
            py = np.sin(angles)
            # 凸多边形点检测：对每条边，内点在 CCW 边的左侧
            mask = np.ones((ny, nx), dtype=bool)
            for k in range(n):
                x1, y1 = px[k], py[k]
                x2, y2 = px[(k + 1) % n], py[(k + 1) % n]
                # 边内向法线
                nx_edge = -(y2 - y1)
                ny_edge = x2 - x1
                mask &= ((xx - x1) * nx_edge + (yy - y1) * ny_edge) >= 0
            return mask
        elif self.shape == "圆角矩形":
            half_w = self.width_mm / 2.0
            half_d = self.depth_mm / 2.0
            radius = max(0.0, min(float(self.corner_radius_mm), half_w, half_d))
            if radius <= 0:
                return np.ones((ny, nx), dtype=bool)

            x_mm = xx * half_w
            y_mm = yy * half_d
            qx = np.abs(x_mm) - (half_w - radius)
            qy = np.abs(y_mm) - (half_d - radius)
            outside = np.sqrt(np.maximum(qx, 0) ** 2 + np.maximum(qy, 0) ** 2)
            inside = np.minimum(np.maximum(qx, qy), 0)
            return (outside + inside) <= radius
        # 矩形 - 全1遮罩
        return np.ones((ny, nx), dtype=bool)

    def _normalize_elevations(self, elevations):
        """清理、裁剪、平滑并归一化高程到 0~1。"""
        elevations = np.asarray(elevations, dtype=np.float32)
        finite_mask = np.isfinite(elevations)
        if not np.any(finite_mask):
            return np.zeros_like(elevations, dtype=np.float32)

        valid = elevations[finite_mask]
        fill_value = float(valid.min())
        elevations = np.nan_to_num(
            elevations,
            nan=fill_value,
            posinf=float(valid.max()),
            neginf=fill_value
        )

        if self.smooth_sigma > 0:
            elevations = gaussian_filter(elevations, sigma=self.smooth_sigma)

        low = max(0.0, min(float(self.clip_low), 100.0))
        high = max(0.0, min(float(self.clip_high), 100.0))
        if high <= low:
            low, high = 0.0, 100.0

        clip_min, clip_max = np.percentile(elevations, [low, high])
        elevations = np.clip(elevations, clip_min, clip_max)

        elev_min, elev_max = elevations.min(), elevations.max()
        if elev_max > elev_min:
            elevations = (elevations - elev_min) / (elev_max - elev_min)
        else:
            elevations = np.zeros_like(elevations, dtype=np.float32)

        # 非线性高度曲线：<1 提升中低海拔、压缩高峰，>1 反之
        if self.height_curve != 1.0:
            elevations = elevations ** self.height_curve

        if self.invert_height:
            elevations = 1.0 - elevations

        return elevations.astype(np.float32, copy=False)

    def _projection_coordinates(self, x_target, y_target, dem_width, dem_height):
        """根据投射模式生成 DEM 采样坐标。"""
        xx, yy = np.meshgrid(x_target, y_target)
        scale = max(float(self.projection_scale), 0.01)
        offset_x = float(self.projection_offset_x) / 100.0
        offset_y = float(self.projection_offset_y) / 100.0

        if self.projection_mode == "拉伸填满":
            sample_x = (xx - offset_x) / scale
            sample_y = (yy - offset_y) / scale
            return sample_x, sample_y

        dem_aspect = dem_width / max(float(dem_height), 1.0)
        model_aspect = self.width_mm / max(float(self.depth_mm), 1.0)

        if self.projection_mode == "保持比例裁切填满":
            if dem_aspect > model_aspect:
                fit_x = dem_aspect / model_aspect
                fit_y = 1.0
            else:
                fit_x = 1.0
                fit_y = model_aspect / dem_aspect
        else:
            if dem_aspect > model_aspect:
                fit_x = 1.0
                fit_y = model_aspect / dem_aspect
            else:
                fit_x = dem_aspect / model_aspect
                fit_y = 1.0

        sample_x = (xx - offset_x) / (fit_x * scale)
        sample_y = (yy - offset_y) / (fit_y * scale)
        return sample_x, sample_y

    def _apply_edge_fade(self, elevations, mask):
        """将外形边缘的地形高度柔和压低。"""
        if not self.edge_fade_enabled or self.edge_fade_width_mm <= 0:
            return elevations

        ny, nx = mask.shape
        if nx < 2 or ny < 2:
            return elevations

        pixel_w = self.width_mm / max(nx - 1, 1)
        pixel_d = self.depth_mm / max(ny - 1, 1)
        padded_mask = np.pad(mask, 1, mode="constant", constant_values=False)
        distances = distance_transform_edt(padded_mask, sampling=(pixel_d, pixel_w))[1:-1, 1:-1]
        if np.any(mask):
            edge_offset = float(distances[mask].min())
            distances = np.maximum(distances - edge_offset, 0.0)
        distances = np.where(mask, distances, 0.0)
        t = np.clip(distances / self.edge_fade_width_mm, 0.0, 1.0)

        if self.edge_fade_curve == "线性":
            weight = t
        elif self.edge_fade_curve == "更柔和":
            weight = t * t * t * (t * (t * 6 - 15) + 10)
        else:
            weight = t * t * (3 - 2 * t)

        min_ratio = 0.0
        if self.max_height_mm > 0:
            min_ratio = np.clip(self.edge_min_height_mm / self.max_height_mm, 0.0, 1.0)
        weight = min_ratio + (1.0 - min_ratio) * weight

        faded = elevations * weight
        return faded.astype(np.float32, copy=False)

    def _build_preview_mesh(self, x_target, y_target, elevations, mask, target_edge=180):
        """为界面预览生成连续的低分辨率地形表面。"""
        ny, nx = mask.shape
        step = max(1, int(np.ceil(max(nx, ny) / target_edge)))
        row_ids = list(range(0, ny, step))
        col_ids = list(range(0, nx, step))
        if row_ids[-1] != ny - 1:
            row_ids.append(ny - 1)
        if col_ids[-1] != nx - 1:
            col_ids.append(nx - 1)

        half_w = self.width_mm / 2.0
        half_d = self.depth_mm / 2.0
        vertex_index = np.full((len(row_ids), len(col_ids)), -1, dtype=np.int32)
        vertices = []

        for r, j in enumerate(row_ids):
            for c, i in enumerate(col_ids):
                if not mask[j, i]:
                    continue
                vertex_index[r, c] = len(vertices)
                vertices.append([
                    x_target[i] * half_w,
                    -y_target[j] * half_d,
                    elevations[j, i] * self.max_height_mm
                ])

        faces = []
        for r in range(len(row_ids) - 1):
            for c in range(len(col_ids) - 1):
                i00 = vertex_index[r, c]
                i10 = vertex_index[r, c + 1]
                i01 = vertex_index[r + 1, c]
                i11 = vertex_index[r + 1, c + 1]
                if i00 < 0 or i10 < 0 or i01 < 0 or i11 < 0:
                    continue
                faces.append([i00, i10, i01])
                faces.append([i10, i11, i01])

        self.preview_vertices = np.array(vertices, dtype=np.float32)
        self.preview_faces = np.array(faces, dtype=np.int32)

    def _round_rect_sdf(self, x, y):
        """圆角矩形有符号距离，内部为负，边界为 0。"""
        half_w = self.width_mm / 2.0
        half_d = self.depth_mm / 2.0
        radius = max(0.0, min(float(self.corner_radius_mm), half_w, half_d))
        qx = np.abs(x) - (half_w - radius)
        qy = np.abs(y) - (half_d - radius)
        outside = np.sqrt(np.maximum(qx, 0) ** 2 + np.maximum(qy, 0) ** 2)
        inside = np.minimum(np.maximum(qx, qy), 0)
        return outside + inside - radius

    def _create_round_rect_boundary(self, target_step):
        """生成连续圆角矩形外轮廓点，按逆时针顺序排列。"""
        half_w = self.width_mm / 2.0
        half_d = self.depth_mm / 2.0
        radius = max(0.0, min(float(self.corner_radius_mm), half_w, half_d))
        if radius <= 0:
            return np.empty((0, 2), dtype=np.float32)

        arc_count = int(np.clip(np.ceil((np.pi * radius / 2.0) / max(target_step, 0.5)), 12, 96))
        line_count_x = int(max(2, np.ceil((self.width_mm - 2 * radius) / max(target_step, 0.5))))
        line_count_y = int(max(2, np.ceil((self.depth_mm - 2 * radius) / max(target_step, 0.5))))

        points = []

        def add_line(start, end, count):
            for t in np.linspace(0.0, 1.0, count, endpoint=False):
                points.append(start * (1.0 - t) + end * t)

        def add_arc(center, start_angle, end_angle):
            for angle in np.linspace(start_angle, end_angle, arc_count, endpoint=False):
                points.append(center + radius * np.array([np.cos(angle), np.sin(angle)], dtype=np.float32))

        add_line(
            np.array([half_w, -half_d + radius], dtype=np.float32),
            np.array([half_w, half_d - radius], dtype=np.float32),
            line_count_y
        )
        add_arc(np.array([half_w - radius, half_d - radius], dtype=np.float32), 0.0, np.pi / 2.0)
        add_line(
            np.array([half_w - radius, half_d], dtype=np.float32),
            np.array([-half_w + radius, half_d], dtype=np.float32),
            line_count_x
        )
        add_arc(np.array([-half_w + radius, half_d - radius], dtype=np.float32), np.pi / 2.0, np.pi)
        add_line(
            np.array([-half_w, half_d - radius], dtype=np.float32),
            np.array([-half_w, -half_d + radius], dtype=np.float32),
            line_count_y
        )
        add_arc(np.array([-half_w + radius, -half_d + radius], dtype=np.float32), np.pi, 3.0 * np.pi / 2.0)
        add_line(
            np.array([-half_w + radius, -half_d], dtype=np.float32),
            np.array([half_w - radius, -half_d], dtype=np.float32),
            line_count_x
        )
        add_arc(np.array([half_w - radius, -half_d + radius], dtype=np.float32), 3.0 * np.pi / 2.0, 2.0 * np.pi)

        return np.array(points, dtype=np.float32)

    def _generate_round_rect_mesh(self, x_target, y_target, elevations, mask):
        """用连续轮廓三角剖分生成圆角矩形模型，避免圆角像素锯齿。"""
        ny, nx = mask.shape
        half_w = self.width_mm / 2.0
        half_d = self.depth_mm / 2.0
        pixel_step = min(
            self.width_mm / max(nx - 1, 1),
            self.depth_mm / max(ny - 1, 1)
        )

        xx_mm, yy_mm = np.meshgrid(x_target * half_w, -y_target * half_d)
        interior_mask = mask & (self._round_rect_sdf(xx_mm, yy_mm) < -pixel_step * 0.35)
        interior_xy = np.column_stack([xx_mm[interior_mask], yy_mm[interior_mask]]).astype(np.float32)
        interior_z = elevations[interior_mask].astype(np.float32) * self.max_height_mm

        boundary_xy = self._create_round_rect_boundary(pixel_step)
        if len(boundary_xy) == 0 or len(interior_xy) < 3:
            return False

        elev_interpolator = RegularGridInterpolator(
            (y_target, x_target), elevations, bounds_error=False, fill_value=0.0
        )
        boundary_norm = np.column_stack([
            -boundary_xy[:, 1] / half_d,
            boundary_xy[:, 0] / half_w
        ])
        boundary_elev = elev_interpolator(boundary_norm).astype(np.float32)
        if self.edge_fade_enabled:
            boundary_z = np.full(
                len(boundary_xy),
                min(float(self.edge_min_height_mm), float(self.max_height_mm)),
                dtype=np.float32
            )
        else:
            boundary_z = boundary_elev * self.max_height_mm

        top_xy = np.vstack([interior_xy, boundary_xy]).astype(np.float32)
        top_z = np.concatenate([interior_z, boundary_z]).astype(np.float32)
        top_vertices = np.column_stack([top_xy, top_z]).astype(np.float32)
        boundary_start = len(interior_xy)
        boundary_indices = np.arange(boundary_start, boundary_start + len(boundary_xy), dtype=np.int32)

        triangulation = Delaunay(top_xy)
        simplices = triangulation.simplices.astype(np.int32)
        centroids = top_xy[simplices].mean(axis=1)
        inside = self._round_rect_sdf(centroids[:, 0], centroids[:, 1]) <= pixel_step * 0.25
        faces = simplices[inside].tolist()

        base_z = -self.base_thickness
        bottom_xy = self._base_bottom_xy(boundary_xy, center=np.array([0.0, 0.0], dtype=np.float32))
        bottom_vertices = np.column_stack([
            bottom_xy[:, 0],
            bottom_xy[:, 1],
            np.full(len(boundary_xy), base_z, dtype=np.float32)
        ]).astype(np.float32)
        bottom_start = len(top_vertices)
        vertices = np.vstack([top_vertices, bottom_vertices])

        n = len(boundary_indices)
        for i in range(n):
            curr_top = int(boundary_indices[i])
            next_top = int(boundary_indices[(i + 1) % n])
            curr_bot = bottom_start + i
            next_bot = bottom_start + (i + 1) % n
            faces.append([curr_top, next_top, curr_bot])
            faces.append([next_top, next_bot, curr_bot])

        center_idx = len(vertices)
        bottom_center = bottom_xy.mean(axis=0)
        vertices = np.vstack([vertices, np.array([[bottom_center[0], bottom_center[1], base_z]], dtype=np.float32)])
        for i in range(n):
            curr = bottom_start + i
            nxt = bottom_start + (i + 1) % n
            faces.append([curr, nxt, center_idx])

        self.vertices = vertices.astype(np.float32, copy=False)
        self.faces = np.array(faces, dtype=np.int32)
        self.preview_vertices = self.vertices
        self.preview_faces = self.faces
        self.stats = self.get_stats()
        return True

    def generate_mesh(self, progress_callback=None):
        """
        生成 3D 网格模型

        流程：
        1. 对 DEM 进行降采样
        2. 创建规则网格
        3. 按形状裁剪
        4. 应用高度缩放
        5. 添加基底
        6. 生成三角网格
        """
        if progress_callback:
            progress_callback(10, "处理 DEM 数据...")

        # 根据细分级别确定网格分辨率
        # 每个细分级别增加 100 个网格单元（每条边）
        base_res = 100
        cells_per_edge = base_res * self.subdivision
        nx = cells_per_edge
        ny = max(int(cells_per_edge * (self.depth_mm / self.width_mm)), 10)

        # 限制最大顶点数以避免内存溢出。圆角矩形会使用 Delaunay 三角剖分，
        # 点数过大时会明显变慢，因此单独收紧上限。
        use_smooth_round_rect = self.shape == "圆角矩形" and self.corner_radius_mm > 0
        max_vertices = 160000 if use_smooth_round_rect else 800000
        if nx * ny > max_vertices:
            ratio = (max_vertices / (nx * ny)) ** 0.5
            nx = int(nx * ratio)
            ny = int(ny * ratio)

        # 对 DEM 重采样
        data = self._subsample_dem(nx * ny * 2)
        h, w = data.shape

        # 创建目标网格坐标
        x_target = np.linspace(-1, 1, nx)
        y_target = np.linspace(-1, 1, ny)
        x_src = np.linspace(-1, 1, w)
        y_src = np.linspace(-1, 1, h)

        if progress_callback:
            progress_callback(20, "插值高程数据...")

        # 插值 DEM 到目标网格
        interpolator = RegularGridInterpolator(
            (y_src, x_src), data, bounds_error=False, fill_value=np.nan
        )

        sample_x, sample_y = self._projection_coordinates(x_target, y_target, w, h)
        points = np.column_stack([sample_y.ravel(), sample_x.ravel()])
        elevations = interpolator(points).reshape(ny, nx)
        if np.isnan(elevations).any():
            valid_values = elevations[np.isfinite(elevations)]
            fill_value = float(valid_values.min()) if len(valid_values) else 0.0
            elevations = np.nan_to_num(elevations, nan=fill_value)

        elevations = self._normalize_elevations(elevations)

        if progress_callback:
            progress_callback(30, "应用形状裁剪...")

        mask = self._create_shape_mask(nx, ny)
        half_w = self.width_mm / 2.0
        half_d = self.depth_mm / 2.0
        elevations = self._apply_edge_fade(elevations, mask)

        if use_smooth_round_rect:
            if progress_callback:
                progress_callback(40, "生成平滑圆角矩形网格...")
            if self._generate_round_rect_mesh(x_target, y_target, elevations, mask):
                if progress_callback:
                    progress_callback(80, f"网格完成: {len(self.vertices)} 顶点, {len(self.faces)} 三角面")
                return

        self._build_preview_mesh(x_target, y_target, elevations, mask)

        if progress_callback:
            progress_callback(40, "生成网格顶点...")

        # 生成顶点（仅限遮罩区域内）
        vertices = []
        vertex_index = np.full((ny, nx), -1, dtype=np.int32)
        idx = 0

        for j in range(ny):
            for i in range(nx):
                if not mask[j, i]:
                    continue
                x_pos = x_target[i] * half_w
                y_pos = -y_target[j] * half_d
                z_pos = elevations[j, i] * self.max_height_mm
                vertices.append([x_pos, y_pos, z_pos])
                vertex_index[j, i] = idx
                idx += 1

        vertices = np.array(vertices, dtype=np.float32)

        if progress_callback:
            progress_callback(50, "生成三角面...")

        # 生成三角面
        faces = []
        for j in range(ny - 1):
            for i in range(nx - 1):
                i00 = vertex_index[j, i]
                i10 = vertex_index[j, i + 1]
                i01 = vertex_index[j + 1, i]
                i11 = vertex_index[j + 1, i + 1]
                if i00 < 0 or i10 < 0 or i01 < 0 or i11 < 0:
                    continue
                faces.append([i00, i10, i01])
                faces.append([i10, i11, i01])

        if progress_callback:
            progress_callback(60, "添加基底...")

        # ==== 添加基底侧面和底面 ====
        base_z = -self.base_thickness

        # 找到所有边界顶点
        edge_indices = []
        for j in range(ny):
            for i in range(nx):
                if not mask[j, i]:
                    continue
                is_edge = False
                for di, dj in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
                    ni, nj = i + di, j + dj
                    if ni < 0 or ni >= nx or nj < 0 or nj >= ny or not mask[nj, ni]:
                        is_edge = True
                        break
                if is_edge:
                    edge_indices.append(vertex_index[j, i])

        # 对边界顶点按角度排序
        if edge_indices:
            center_x = np.mean([vertices[i][0] for i in edge_indices])
            center_y = np.mean([vertices[i][1] for i in edge_indices])

            def angle_from_center(idx):
                v = vertices[idx]
                return np.arctan2(v[1] - center_y, v[0] - center_x)

            sorted_edges = sorted(edge_indices, key=angle_from_center)
            n = len(sorted_edges)

            # 添加底部顶点
            bottom_start = len(vertices)
            boundary_xy = vertices[sorted_edges, :2]
            bottom_xy = self._base_bottom_xy(boundary_xy, center=np.array([center_x, center_y], dtype=np.float32))
            bottom_vertices = np.column_stack([
                bottom_xy[:, 0],
                bottom_xy[:, 1],
                np.full(n, base_z, dtype=vertices.dtype)
            ]).astype(vertices.dtype, copy=False)
            vertices = np.vstack([vertices, bottom_vertices])

            # 侧面三角面
            for i in range(n):
                curr_top = sorted_edges[i]
                next_top = sorted_edges[(i + 1) % n]
                curr_bot = bottom_start + i
                next_bot = bottom_start + (i + 1) % n
                faces.append([curr_top, next_top, curr_bot])
                faces.append([next_top, next_bot, curr_bot])

            # 底面扇形三角剖分
            center_idx = len(vertices)
            bottom_center = bottom_xy.mean(axis=0)
            center_vertex = np.array([[bottom_center[0], bottom_center[1], base_z]], dtype=vertices.dtype)
            vertices = np.vstack([vertices, center_vertex])
            for i in range(n):
                curr = bottom_start + i
                nxt = bottom_start + (i + 1) % n
                faces.append([curr, nxt, center_idx])

        self.vertices = vertices
        self.faces = np.array(faces, dtype=np.int32)
        self.stats = self.get_stats()

        if progress_callback:
            progress_callback(80, f"网格完成: {len(vertices)} 顶点, {len(faces)} 三角面")

    def get_stats(self):
        """返回模型统计信息，供界面显示和导出前判断。"""
        if self.vertices is None or self.faces is None:
            return {}

        mins = self.vertices.min(axis=0)
        maxs = self.vertices.max(axis=0)
        face_count = int(len(self.faces))
        return {
            "vertices": int(len(self.vertices)),
            "faces": face_count,
            "width_mm": float(maxs[0] - mins[0]),
            "depth_mm": float(maxs[1] - mins[1]),
            "height_mm": float(maxs[2] - mins[2]),
            "terrain_height_mm": float(maxs[2]),
            "base_thickness_mm": float(abs(mins[2])),
            "estimated_stl_mb": float((84 + face_count * 50) / (1024 * 1024)),
        }

    def export(self, output_path, file_type="stl", progress_callback=None):
        """
        导出 3D 模型文件，支持 stl / step / 3mf / ply
        """
        if self.vertices is None or self.faces is None:
            raise ValueError("请先调用 generate_mesh() 生成网格")

        if file_type.lower() == "stl":
            self._export_stl(output_path, progress_callback)
        elif file_type.lower() == "step":
            self._export_step(output_path, progress_callback)
        elif file_type.lower() == "3mf":
            self._export_3mf(output_path, progress_callback)
        elif file_type.lower() == "ply":
            self._export_ply(output_path, progress_callback)
        else:
            raise ValueError(f"不支持的文件类型: {file_type}")

    def _export_stl(self, output_path, progress_callback=None):
        """导出为二进制 STL 文件，不依赖额外三维库。"""
        if progress_callback:
            progress_callback(80, "计算三角面法线...")

        triangles = self.vertices[self.faces].astype(np.float32, copy=False)
        normals = np.cross(
            triangles[:, 1] - triangles[:, 0],
            triangles[:, 2] - triangles[:, 0]
        ).astype(np.float32, copy=False)
        lengths = np.linalg.norm(normals, axis=1)
        valid = lengths > 0
        normals[valid] /= lengths[valid, None]

        if progress_callback:
            progress_callback(90, "写入 STL...")

        header = "DEM 3D terrain model".encode("ascii")[:80].ljust(80, b"\0")
        face_count = len(triangles)
        with open(output_path, "wb") as f:
            f.write(header)
            f.write(np.uint32(face_count).tobytes())
            for normal, triangle in zip(normals, triangles):
                f.write(normal.astype("<f4", copy=False).tobytes())
                f.write(triangle.astype("<f4", copy=False).tobytes())
                f.write(np.uint16(0).tobytes())

        if progress_callback:
            progress_callback(100, f"STL 已保存: {output_path}")

    def _export_step(self, output_path, progress_callback=None):
        """导出为 STEP 文件 (通过 STL 中间格式)"""
        try:
            import trimesh
        except ImportError:
            raise ImportError("需要安装 trimesh: pip install trimesh")

        if progress_callback:
            progress_callback(70, "构建网格...")

        mesh = trimesh.Trimesh(vertices=self.vertices, faces=self.faces, process=False)
        mesh.fix_normals()

        if progress_callback:
            progress_callback(80, "写入临时 STL...")

        # 写入临时 STL 文件
        tmp_file = tempfile.NamedTemporaryFile(suffix=".stl", delete=False)
        tmp_stl = tmp_file.name
        tmp_file.close()
        try:
            mesh.export(tmp_stl, file_type="stl")

            if HAVE_OCP:
                if progress_callback:
                    progress_callback(85, "OCP: STL→STEP 转换...")

                # 使用 OCP 读取 STL 并写入 STEP（保留所有几何细节）
                reader = StlAPI_Reader()
                from OCP.TopoDS import TopoDS_Shape
                shape = TopoDS_Shape()
                reader.Read(shape, tmp_stl)

                writer = STEPControl_Writer()
                writer.Transfer(shape, STEPControl_AsIs)
                writer.Write(output_path)

                if progress_callback:
                    progress_callback(100, f"STEP 已保存: {output_path}")
            else:
                # 回退：使用 cadquery 导入 STL 再导出 STEP
                if progress_callback:
                    progress_callback(85, "cadquery: STL→STEP...")

                try:
                    import cadquery as cq
                    from cadquery import importers
                    wp = importers.importStep(tmp_stl)
                    cq.exporters.export(wp, output_path)
                except Exception:
                    # 最终回退：直接另存为 STL
                    stl_path = output_path.replace(".step", ".stl").replace(".stp", ".stl")
                    mesh.export(stl_path, file_type="stl")
                    raise RuntimeError(
                        f"STEP 导出需要 OCP 支持。\n已另存为 STL: {stl_path}\n"
                        "可安装 cadquery 获取 STEP 支持: pip install cadquery"
                    )

                if progress_callback:
                    progress_callback(100, f"STEP 已保存: {output_path}")
        finally:
            # 清理临时文件
            try:
                os.remove(tmp_stl)
            except OSError:
                pass

    def _export_3mf(self, output_path, progress_callback=None):
        """导出为 3MF 文件（3D Manufacturing Format）。

        3MF 是一个 ZIP 包，内含：
          [Content_Types].xml  — 内容类型声明
          _rels/.rels         — 关系定义
          3D/3dmodel.model    — 网格模型数据（XML）
        """
        # [Content_Types].xml — 必须作为 ZIP 中第一个条目且不压缩
        content_types = (
            '<?xml version="1.0" encoding="UTF-8"?>\r\n'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\r\n'
            '  <Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\r\n'
            '  <Default Extension="model" '
            'ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\r\n'
            '</Types>'
        )

        # _rels/.rels — 声明模型文件的位置
        rels = (
            '<?xml version="1.0" encoding="UTF-8"?>\r\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\r\n'
            '  <Relationship Target="/3D/3dmodel.model" Id="rel0" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\r\n'
            '</Relationships>'
        )

        # 3D/3dmodel.model — 用临时文件渐进写入，避免大模型撑爆内存
        if progress_callback:
            progress_callback(30, "写入 3MF 顶点数据…")

        fd, tmp_path = tempfile.mkstemp(suffix=".model")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write('<?xml version="1.0" encoding="UTF-8"?>\r\n')
                f.write(
                    '<model unit="millimeter" xml:lang="en-US" '
                    'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\r\n'
                )
                f.write('  <resources>\r\n')
                f.write('    <object id="1" type="model">\r\n')
                f.write('      <mesh>\r\n')
                f.write('        <vertices>\r\n')

                total_verts = len(self.vertices)
                for i, v in enumerate(self.vertices):
                    f.write(
                        f'          <vertex x="{v[0]:.6f}" y="{v[1]:.6f}" z="{v[2]:.6f}"/>\r\n'
                    )
                    if progress_callback and i % 50000 == 0:
                        progress_callback(
                            30 + int(20 * i / max(total_verts, 1)),
                            f"写入顶点 {i:,}/{total_verts:,}…"
                        )

                f.write('        </vertices>\r\n')

                if progress_callback:
                    progress_callback(50, "写入 3MF 三角面…")

                f.write('        <triangles>\r\n')
                total_faces = len(self.faces)
                for i, face in enumerate(self.faces):
                    f.write(
                        f'          <triangle v1="{face[0]}" v2="{face[1]}" v3="{face[2]}"/>\r\n'
                    )
                    if progress_callback and i % 100000 == 0:
                        progress_callback(
                            50 + int(20 * i / max(total_faces, 1)),
                            f"写入三角面 {i:,}/{total_faces:,}…"
                        )

                f.write('        </triangles>\r\n')
                f.write('      </mesh>\r\n')
                f.write('    </object>\r\n')
                f.write('  </resources>\r\n')
                f.write('  <build>\r\n')
                f.write('    <item objectid="1"/>\r\n')
                f.write('  </build>\r\n')
                f.write('</model>\r\n')

            if progress_callback:
                progress_callback(75, "打包 3MF 压缩包…")

            with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
                # [Content_Types].xml 必须不压缩且放在第一个
                zi = zipfile.ZipInfo("[Content_Types].xml")
                zi.compress_type = zipfile.ZIP_STORED
                zf.writestr(zi, content_types)
                # _rels 也建议不压缩
                zi_rel = zipfile.ZipInfo("_rels/.rels")
                zi_rel.compress_type = zipfile.ZIP_STORED
                zf.writestr(zi_rel, rels)
                # 模型数据写入
                zf.write(tmp_path, "3D/3dmodel.model")

            if progress_callback:
                progress_callback(100, f"3MF 已保存: {output_path}")

        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    def _export_ply(self, output_path, progress_callback=None):
        """导出为带顶点颜色的 PLY 文件（二进制小端序）。

        PLY 格式原生支持顶点颜色，Bambu Studio / PrusaSlicer 可直接读取
        用于多材料（彩色）3D 打印。颜色映射与 3D 预览一致：低→绿、中→棕、高→米白。
        """
        import struct

        if progress_callback:
            progress_callback(40, "计算顶点颜色…")

        # ---- 高度 → 颜色映射（与 3D 预览一致） ----
        z_vals = self.vertices[:, 2]
        z_min = float(z_vals.min())
        z_range = max(float(z_vals.max() - z_min), 1e-6)
        height_mix = (z_vals - z_min) / z_range

        low = np.array([92, 128, 97], dtype=np.float32)       # 深绿
        mid = np.array([117, 158, 87], dtype=np.float32)      # 橄榄
        high = np.array([179, 158, 122], dtype=np.float32)    # 米白

        colors = np.empty((len(z_vals), 3), dtype=np.uint8)
        lower_half = height_mix < 0.50
        t_low = (height_mix[lower_half] / 0.50).clip(0, 1)[:, None]
        colors[lower_half] = (low * (1 - t_low) + mid * t_low).astype(np.uint8)
        t_high = ((height_mix[~lower_half] - 0.50) / 0.50).clip(0, 1)[:, None]
        colors[~lower_half] = (mid * (1 - t_high) + high * t_high).astype(np.uint8)

        if progress_callback:
            progress_callback(60, "写入 PLY 文件头…")

        # ---- PLY 二进制小端序写入 ----
        n_verts = len(self.vertices)
        n_faces = len(self.faces)

        header = (
            "ply\n"
            "format binary_little_endian 1.0\n"
            f"comment DEM 3D Terrain Model: {n_verts} vertices, {n_faces} faces\n"
            f"element vertex {n_verts}\n"
            "property float x\n"
            "property float y\n"
            "property float z\n"
            "property uchar red\n"
            "property uchar green\n"
            "property uchar blue\n"
            f"element face {n_faces}\n"
            "property list uchar int vertex_indices\n"
            "end_header\n"
        ).encode("ascii")

        with open(output_path, "wb") as f:
            f.write(header)

            if progress_callback:
                progress_callback(75, "写入顶点和颜色…")
            for v, (r, g, b) in zip(self.vertices, colors):
                f.write(struct.pack("<3f3B", float(v[0]), float(v[1]), float(v[2]), int(r), int(g), int(b)))

            if progress_callback:
                progress_callback(85, "写入三角面…")
            for face in self.faces:
                f.write(struct.pack("<B3i", 3, int(face[0]), int(face[1]), int(face[2])))

        if progress_callback:
            progress_callback(100, f"PLY 已保存: {output_path}")
