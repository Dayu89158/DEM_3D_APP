# -*- coding: utf-8 -*-
"""
DEM 3D 地形模型生成器 - GUI 主界面
"""

import os
import ctypes
import json
import numpy as np
from PyQt5.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QComboBox, QDoubleSpinBox,
    QFileDialog, QMessageBox, QGroupBox, QGridLayout,
    QSpinBox, QProgressBar, QStatusBar, QTextEdit,
    QSplitter, QCheckBox, QOpenGLWidget
)
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QPointF
from PyQt5.QtGui import QPixmap, QImage, QPainter, QColor, QPen, QBrush, QPolygonF
import rasterio

from model_generator import DEMto3D

try:
    from OpenGL import GL
    HAVE_OPENGL = True
except ImportError:
    GL = None
    HAVE_OPENGL = False


class GenerateMeshThread(QThread):
    """后台生成网格线程"""
    progress = pyqtSignal(int, str)
    finished = pyqtSignal()
    error = pyqtSignal(str)

    def __init__(self, generator):
        super().__init__()
        self.generator = generator

    def run(self):
        try:
            self.progress.emit(10, "生成 3D 网格...")
            self.generator.generate_mesh(self.progress.emit)
            self.progress.emit(100, "网格生成完成！")
            self.finished.emit()
        except Exception as e:
            self.error.emit(str(e))


class ExportThread(QThread):
    """后台导出模型线程"""
    progress = pyqtSignal(int, str)
    finished = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, generator, output_path, file_type):
        super().__init__()
        self.generator = generator
        self.output_path = output_path
        self.file_type = file_type

    def run(self):
        try:
            self.progress.emit(10, f"导出 {self.file_type.upper()} 文件...")
            self.generator.export(self.output_path, self.file_type, self.progress.emit)
            self.progress.emit(100, "完成！")
            self.finished.emit(self.output_path)
        except Exception as e:
            self.error.emit(str(e))


class ImagePreview(QLabel):
    """可缩放的图片预览控件"""
    cropChanged = pyqtSignal(float, float, float, float)
    projectionChanged = pyqtSignal(float, float, float)

    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet("background-color: #1a1a2e; border: 1px solid #444; border-radius: 4px;")
        self.setMinimumSize(400, 220)
        self.setText("请导入高程图文件")
        self.setScaledContents(False)
        self.original_pixmap = None
        self.crop_rect = (0.0, 0.0, 100.0, 100.0)
        self.show_crop_overlay = False
        self.dragging_crop = False
        self.drag_start = None
        self.edit_projection = False
        self.projection_mode = "保持比例完整显示"
        self.projection_scale = 1.0
        self.projection_offset_x = 0.0
        self.projection_offset_y = 0.0
        self.model_aspect = 1.0
        self.projection_drag_mode = None
        self.projection_drag_start = None
        self.projection_start_rect = None
        self.handle_size = 9
        self.setMouseTracking(True)
        self.setToolTip("左键拖拽框选地形区域，右键重置裁剪")

    def set_image(self, pixmap):
        self.original_pixmap = pixmap
        scaled = pixmap.scaled(
            self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
        self.setPixmap(scaled)
        self.update()

    def set_crop(self, left, top, right, bottom):
        self.crop_rect = (left, top, right, bottom)
        self.update()

    def set_crop_overlay_visible(self, visible):
        self.show_crop_overlay = visible
        self.update()

    def set_projection_editing(self, enabled):
        self.edit_projection = enabled
        if enabled:
            self.setToolTip("拖动蓝色投射框移动贴图，拖角缩放；关闭编辑后可框选裁剪")
        else:
            self.setToolTip("左键拖拽框选地形区域，右键重置裁剪")
        self.update()

    def set_projection(self, mode, scale, offset_x, offset_y, model_aspect):
        self.projection_mode = mode
        self.projection_scale = max(float(scale), 0.1)
        self.projection_offset_x = float(offset_x)
        self.projection_offset_y = float(offset_y)
        self.model_aspect = max(float(model_aspect), 0.001)
        self.update()

    def _displayed_pixmap_rect(self):
        pix = self.pixmap()
        if not pix or pix.isNull():
            return None
        x0 = (self.width() - pix.width()) / 2.0
        y0 = (self.height() - pix.height()) / 2.0
        return x0, y0, float(pix.width()), float(pix.height())

    def _point_to_percent(self, pos):
        rect = self._displayed_pixmap_rect()
        if rect is None:
            return None
        x0, y0, width, height = rect
        x = min(max(float(pos.x()), x0), x0 + width)
        y = min(max(float(pos.y()), y0), y0 + height)
        return ((x - x0) / width * 100.0, (y - y0) / height * 100.0)

    def _projection_fit(self):
        left, top, right, bottom = self.crop_rect
        crop_w = max(right - left, 0.001)
        crop_h = max(bottom - top, 0.001)
        pix = self.original_pixmap
        image_aspect = pix.width() / max(float(pix.height()), 1.0) if pix else 1.0
        dem_aspect = image_aspect * crop_w / crop_h

        if self.projection_mode == "保持比例裁切填满":
            if dem_aspect > self.model_aspect:
                return dem_aspect / self.model_aspect, 1.0
            return 1.0, self.model_aspect / dem_aspect
        if self.projection_mode == "保持比例完整显示":
            if dem_aspect > self.model_aspect:
                return 1.0, self.model_aspect / dem_aspect
            return dem_aspect / self.model_aspect, 1.0
        return 1.0, 1.0

    def _projection_rect_percent(self):
        left, top, right, bottom = self.crop_rect
        crop_w = right - left
        crop_h = bottom - top
        if crop_w <= 0 or crop_h <= 0:
            return None

        fit_x, fit_y = self._projection_fit()
        scale = max(self.projection_scale, 0.1)
        off_x = self.projection_offset_x / 100.0
        off_y = self.projection_offset_y / 100.0

        sx0 = (-1.0 - off_x) / (fit_x * scale)
        sx1 = (1.0 - off_x) / (fit_x * scale)
        sy0 = (-1.0 - off_y) / (fit_y * scale)
        sy1 = (1.0 - off_y) / (fit_y * scale)

        local_left = (min(sx0, sx1) + 1.0) * 50.0
        local_right = (max(sx0, sx1) + 1.0) * 50.0
        local_top = (min(sy0, sy1) + 1.0) * 50.0
        local_bottom = (max(sy0, sy1) + 1.0) * 50.0

        return (
            left + crop_w * local_left / 100.0,
            top + crop_h * local_top / 100.0,
            left + crop_w * local_right / 100.0,
            top + crop_h * local_bottom / 100.0,
        )

    def _rect_percent_to_widget(self, rect_percent):
        display = self._displayed_pixmap_rect()
        if display is None or rect_percent is None:
            return None
        x0, y0, pix_w, pix_h = display
        left, top, right, bottom = rect_percent
        return (
            x0 + pix_w * left / 100.0,
            y0 + pix_h * top / 100.0,
            pix_w * (right - left) / 100.0,
            pix_h * (bottom - top) / 100.0,
        )

    def _projection_hit_test(self, pos):
        rect = self._rect_percent_to_widget(self._projection_rect_percent())
        if rect is None:
            return None
        x, y, w, h = rect
        px, py = float(pos.x()), float(pos.y())
        handles = {
            "nw": (x, y),
            "ne": (x + w, y),
            "sw": (x, y + h),
            "se": (x + w, y + h),
        }
        for name, (hx, hy) in handles.items():
            if abs(px - hx) <= self.handle_size and abs(py - hy) <= self.handle_size:
                return name
        if x <= px <= x + w and y <= py <= y + h:
            return "move"
        return None

    def _emit_projection_from_rect(self, rect_percent):
        left, top, right, bottom = self.crop_rect
        crop_w = max(right - left, 0.001)
        crop_h = max(bottom - top, 0.001)
        rl, rt, rr, rb = rect_percent
        local_left = (rl - left) / crop_w * 100.0
        local_right = (rr - left) / crop_w * 100.0
        local_top = (rt - top) / crop_h * 100.0
        local_bottom = (rb - top) / crop_h * 100.0

        local_w = max(local_right - local_left, 1.0)
        local_h = max(local_bottom - local_top, 1.0)
        fit_x, fit_y = self._projection_fit()
        scale_x = 100.0 / (local_w * fit_x)
        scale_y = 100.0 / (local_h * fit_y)
        scale = float(np.clip((scale_x + scale_y) * 0.5, 0.1, 5.0))

        center_x = (local_left + local_right) * 0.5
        center_y = (local_top + local_bottom) * 0.5
        sample_center_x = center_x / 50.0 - 1.0
        sample_center_y = center_y / 50.0 - 1.0
        offset_x = float(np.clip(-sample_center_x * fit_x * scale * 100.0, -100.0, 100.0))
        offset_y = float(np.clip(-sample_center_y * fit_y * scale * 100.0, -100.0, 100.0))

        self.projectionChanged.emit(scale, offset_x, offset_y)

    def mousePressEvent(self, event):
        if not self.original_pixmap:
            return super().mousePressEvent(event)
        if event.button() == Qt.RightButton:
            if self.edit_projection:
                self.projectionChanged.emit(1.0, 0.0, 0.0)
            else:
                self.cropChanged.emit(0.0, 0.0, 100.0, 100.0)
            return
        if event.button() == Qt.LeftButton:
            if self.edit_projection:
                hit = self._projection_hit_test(event.pos())
                if hit is None:
                    return
                self.projection_drag_mode = hit
                self.projection_drag_start = self._point_to_percent(event.pos())
                self.projection_start_rect = self._projection_rect_percent()
                return
            point = self._point_to_percent(event.pos())
            if point is None:
                return
            self.dragging_crop = True
            self.drag_start = point
            left, top = point
            self.set_crop(left, top, left, top)
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.edit_projection and self.projection_drag_mode:
            point = self._point_to_percent(event.pos())
            if point is None or self.projection_drag_start is None or self.projection_start_rect is None:
                return
            start_x, start_y = self.projection_drag_start
            dx = point[0] - start_x
            dy = point[1] - start_y
            left, top, right, bottom = self.projection_start_rect
            if self.projection_drag_mode == "move":
                new_rect = (left + dx, top + dy, right + dx, bottom + dy)
            else:
                nl, nt, nr, nb = left, top, right, bottom
                if "w" in self.projection_drag_mode:
                    nl += dx
                if "e" in self.projection_drag_mode:
                    nr += dx
                if "n" in self.projection_drag_mode:
                    nt += dy
                if "s" in self.projection_drag_mode:
                    nb += dy
                if nr < nl:
                    nl, nr = nr, nl
                if nb < nt:
                    nt, nb = nb, nt
                new_rect = (nl, nt, nr, nb)
            self._emit_projection_from_rect(new_rect)
            return

        if not self.dragging_crop or self.drag_start is None:
            return super().mouseMoveEvent(event)
        point = self._point_to_percent(event.pos())
        if point is None:
            return
        x0, y0 = self.drag_start
        x1, y1 = point
        left, right = sorted((x0, x1))
        top, bottom = sorted((y0, y1))
        self.set_crop(left, top, right, bottom)

    def mouseReleaseEvent(self, event):
        if self.edit_projection and self.projection_drag_mode:
            self.projection_drag_mode = None
            self.projection_drag_start = None
            self.projection_start_rect = None
            return
        if event.button() == Qt.LeftButton and self.dragging_crop:
            self.dragging_crop = False
            point = self._point_to_percent(event.pos())
            if point is None or self.drag_start is None:
                self.drag_start = None
                return
            x0, y0 = self.drag_start
            x1, y1 = point
            self.drag_start = None
            left, right = sorted((x0, x1))
            top, bottom = sorted((y0, y1))
            if right - left < 1.0 or bottom - top < 1.0:
                self.cropChanged.emit(0.0, 0.0, 100.0, 100.0)
            else:
                self.cropChanged.emit(left, top, right, bottom)
            return
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event):
        if self.original_pixmap:
            scaled = self.original_pixmap.scaled(
                self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
            self.setPixmap(scaled)
        super().resizeEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.original_pixmap or not self.pixmap():
            return

        left, top, right, bottom = self.crop_rect
        rect = self._displayed_pixmap_rect()
        if rect is None:
            return
        x0, y0, pix_w, pix_h = rect
        rect_x = x0 + pix_w * left / 100.0
        rect_y = y0 + pix_h * top / 100.0
        rect_w = pix_w * (right - left) / 100.0
        rect_h = pix_h * (bottom - top) / 100.0

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.show_crop_overlay and not (left <= 0 and top <= 0 and right >= 100 and bottom >= 100):
            painter.fillRect(0, 0, self.width(), int(max(rect_y, 0)), QColor(0, 0, 0, 90))
            painter.fillRect(0, int(rect_y + rect_h), self.width(), self.height(), QColor(0, 0, 0, 90))
            painter.fillRect(0, int(rect_y), int(max(rect_x, 0)), int(rect_h), QColor(0, 0, 0, 90))
            painter.fillRect(int(rect_x + rect_w), int(rect_y), self.width(), int(rect_h), QColor(0, 0, 0, 90))
            painter.setPen(QPen(QColor("#facc15"), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(int(rect_x), int(rect_y), int(rect_w), int(rect_h))

        projection_rect = self._rect_percent_to_widget(self._projection_rect_percent())
        if projection_rect is not None:
            px, py, pw, ph = projection_rect
            painter.setPen(QPen(QColor("#38bdf8"), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(int(px), int(py), int(pw), int(ph))
            if self.edit_projection:
                painter.setBrush(QBrush(QColor("#38bdf8")))
                for hx, hy in (
                    (px, py), (px + pw, py), (px, py + ph), (px + pw, py + ph)
                ):
                    painter.drawRect(
                        int(hx - self.handle_size / 2),
                        int(hy - self.handle_size / 2),
                        self.handle_size,
                        self.handle_size
                    )


class MeshPreview(QWidget):
    """轻量 3D 模型预览控件，支持拖拽旋转和滚轮缩放。"""

    def __init__(self):
        super().__init__()
        self.vertices = None
        self.faces = None
        self.preview_faces = None
        self.z_values = None
        self.fast_drag = False
        self.rotate_x = 55.0
        self.rotate_z = -35.0
        self.zoom = 1.0
        self.last_pos = None
        self.max_faces = 2500
        self.setMinimumSize(360, 220)
        self.setMouseTracking(True)
        self.setToolTip("拖拽旋转模型，滚轮缩放")

    def clear(self):
        self.vertices = None
        self.faces = None
        self.preview_faces = None
        self.z_values = None
        self.update()

    def set_quality(self, max_faces):
        self.max_faces = int(max_faces)
        if self.vertices is not None and self.faces is not None:
            self._build_preview_faces()
            self.update()

    def set_mesh(self, vertices, faces):
        self.vertices = np.asarray(vertices, dtype=np.float32)
        faces = np.asarray(faces, dtype=np.int32)
        self.faces = faces
        self.z_values = self.vertices[:, 2]
        self._build_preview_faces()
        self.update()

    def _build_preview_faces(self):
        if self.vertices is None or self.faces is None:
            self.preview_faces = None
            return

        z_min = float(self.vertices[:, 2].min())
        face_z = self.vertices[self.faces][:, :, 2]
        top_faces = self.faces[np.all(face_z >= z_min + 1e-5, axis=1)]
        if len(top_faces) == 0:
            top_faces = self.faces

        max_faces = max(300, int(self.max_faces))
        if len(top_faces) > max_faces:
            indices = np.linspace(0, len(top_faces) - 1, max_faces, dtype=np.int32)
            top_faces = top_faces[indices]
        self.preview_faces = top_faces

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.last_pos = event.pos()
            self.fast_drag = True

    def mouseMoveEvent(self, event):
        if self.last_pos is None:
            return
        delta = event.pos() - self.last_pos
        self.rotate_z += delta.x() * 0.5
        self.rotate_x = max(10.0, min(85.0, self.rotate_x + delta.y() * 0.5))
        self.last_pos = event.pos()
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.last_pos = None
            self.fast_drag = False
            self.update()

    def wheelEvent(self, event):
        factor = 1.12 if event.angleDelta().y() > 0 else 0.89
        self.zoom = max(0.35, min(4.0, self.zoom * factor))
        self.update()

    def reset_view(self):
        self.rotate_x = 55.0
        self.rotate_z = -35.0
        self.zoom = 1.0
        self.update()

    def _project_vertices(self):
        mins = self.vertices.min(axis=0)
        maxs = self.vertices.max(axis=0)
        center = (mins + maxs) / 2.0
        points = self.vertices - center

        rx = np.deg2rad(self.rotate_x)
        rz = np.deg2rad(self.rotate_z)
        cosx, sinx = np.cos(rx), np.sin(rx)
        cosz, sinz = np.cos(rz), np.sin(rz)

        x = points[:, 0]
        y = points[:, 1] * cosx - points[:, 2] * sinx
        z = points[:, 1] * sinx + points[:, 2] * cosx
        x2 = x * cosz - y * sinz
        y2 = x * sinz + y * cosz

        span_x = max(float(x2.max() - x2.min()), 1.0)
        span_y = max(float(y2.max() - y2.min()), 1.0)
        scale = min(self.width() * 0.82 / span_x, self.height() * 0.72 / span_y) * self.zoom
        screen_x = x2 * scale + self.width() / 2.0
        screen_y = -y2 * scale + self.height() * 0.56
        return np.column_stack([screen_x, screen_y, z])

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor("#101424"))

        if self.vertices is None or self.preview_faces is None or len(self.preview_faces) == 0:
            painter.setPen(QColor("#9aa4b2"))
            painter.drawText(self.rect(), Qt.AlignCenter, "生成模型后显示 3D 预览")
            return

        projected = self._project_vertices()
        faces = self.preview_faces
        if self.fast_drag and len(faces) > 600:
            faces = faces[np.linspace(0, len(faces) - 1, 600, dtype=np.int32)]

        face_depth = projected[faces][:, :, 2].mean(axis=1)
        order = np.argsort(face_depth)
        z_values = self.z_values
        z_min, z_max = float(z_values.min()), float(z_values.max())
        z_range = max(z_max - z_min, 1e-6)

        painter.setPen(Qt.NoPen if len(faces) > 1200 else QPen(QColor(34, 41, 53, 110), 1))
        for face_idx in order:
            face = faces[face_idx]
            pts = projected[face]
            polygon = QPolygonF([QPointF(float(x), float(y)) for x, y, _ in pts])
            height_mix = float((z_values[face].mean() - z_min) / z_range)
            red = int(64 + 145 * height_mix)
            green = int(118 + 72 * height_mix)
            blue = int(110 - 58 * height_mix)
            painter.setBrush(QBrush(QColor(red, green, blue)))
            painter.drawPolygon(polygon)

        painter.setPen(QColor("#cbd5e1"))
        painter.drawText(12, 22, f"拖拽旋转 · 滚轮缩放 · 预览面数 {len(faces):,}")


class OpenGLMeshPreview(QOpenGLWidget):
    """OpenGL 3D 模型预览控件。"""

    def __init__(self):
        super().__init__()
        self.vertices = None
        self.faces = None
        self.render_data = None
        self.normalized_vertices = None
        self.program = None
        self.vbo = None
        self.vertex_count = 0
        self.face_count = 0
        self.displayed_face_count = 0
        self.pitch = 55.0
        self.yaw = -35.0
        self.zoom = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.last_pos = None
        self.orbit_anchor_pos = None
        self.orbit_anchor_point = None
        self.drag_mode = None
        self.max_faces = 0
        self.gl_error = None
        self.setMinimumSize(360, 260)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setToolTip("左键旋转，中键/Shift+左键平移，右键缩放；1前视，3右视，7顶视，I等轴测，F回中")
        self._show_dirty_overlay = False

    def set_dirty_overlay(self, visible):
        self._show_dirty_overlay = visible
        if visible:
            for child in self.children():
                if isinstance(child, QLabel):
                    child.resize(self.size())
                    child.setVisible(True)
        else:
            for child in self.children():
                if isinstance(child, QLabel):
                    child.setVisible(False)
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for child in self.children():
            if isinstance(child, QLabel):
                child.resize(event.size())

    def clear(self):
        self.vertices = None
        self.faces = None
        self.render_data = None
        self.normalized_vertices = None
        self.vertex_count = 0
        self.face_count = 0
        self.displayed_face_count = 0
        self.update()

    def set_quality(self, max_faces):
        self.max_faces = int(max_faces)
        if self.vertices is not None and self.faces is not None:
            self._build_render_data()
            self._upload_render_data()
            self.update()

    def set_mesh(self, vertices, faces):
        self.vertices = np.asarray(vertices, dtype=np.float32)
        self.faces = np.asarray(faces, dtype=np.int32)
        self.face_count = len(self.faces)
        self._build_render_data()
        self._upload_render_data()
        self.update()

    def reset_view(self):
        self.set_view("iso")

    def set_view(self, view_name):
        if view_name == "front":
            self.pitch, self.yaw = 0.0, 0.0
        elif view_name == "right":
            self.pitch, self.yaw = 0.0, -90.0
        elif view_name == "top":
            self.pitch, self.yaw = 90.0, 0.0
        elif view_name == "back":
            self.pitch, self.yaw = 0.0, 180.0
        elif view_name == "left":
            self.pitch, self.yaw = 0.0, 90.0
        else:
            self.pitch, self.yaw = 55.0, -35.0
        self.frame_model(keep_angles=True)
        self.update()

    def frame_model(self, keep_angles=True):
        if not keep_angles:
            self.pitch, self.yaw = 55.0, -35.0
        self.zoom = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.update()

    def mousePressEvent(self, event):
        self.setFocus()
        self.last_pos = event.pos()
        self.orbit_anchor_pos = None
        self.orbit_anchor_point = None
        modifiers = event.modifiers()
        if event.button() == Qt.MiddleButton or (
            event.button() == Qt.LeftButton and modifiers & Qt.ShiftModifier
        ):
            self.drag_mode = "pan"
        elif event.button() == Qt.RightButton:
            self.drag_mode = "zoom"
        elif event.button() == Qt.LeftButton and modifiers & Qt.AltModifier:
            self.drag_mode = "orbit_cursor"
            self.orbit_anchor_pos = event.pos()
            self.orbit_anchor_point = self._pick_anchor_point(event.pos())
        elif event.button() == Qt.LeftButton:
            self.drag_mode = "orbit"

    def mouseMoveEvent(self, event):
        if self.last_pos is None:
            return
        delta = event.pos() - self.last_pos
        if self.drag_mode == "pan":
            scale = 0.004 / max(self.zoom, 0.001)
            self.pan_x += delta.x() * scale
            self.pan_y -= delta.y() * scale
        elif self.drag_mode == "zoom":
            self.zoom = max(0.25, min(12.0, self.zoom * (1.0 - delta.y() * 0.01)))
        else:
            self.yaw += delta.x() * 0.35
            self.pitch = max(-89.0, min(89.0, self.pitch + delta.y() * 0.35))
            if self.drag_mode == "orbit_cursor" and self.orbit_anchor_point is not None:
                self._keep_anchor_under_cursor()
        self.last_pos = event.pos()
        self.update()

    def mouseReleaseEvent(self, event):
        self.last_pos = None
        self.orbit_anchor_pos = None
        self.orbit_anchor_point = None
        self.drag_mode = None

    def wheelEvent(self, event):
        factor = 1.12 if event.angleDelta().y() > 0 else 0.89
        self.zoom = max(0.25, min(12.0, self.zoom * factor))
        self.update()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key_1:
            self.set_view("front")
        elif key == Qt.Key_3:
            self.set_view("right")
        elif key == Qt.Key_7:
            self.set_view("top")
        elif key == Qt.Key_I:
            self.set_view("iso")
        elif key == Qt.Key_F:
            self.frame_model(keep_angles=True)
        elif key in (Qt.Key_Plus, Qt.Key_Equal):
            self.zoom = min(12.0, self.zoom * 1.2)
            self.update()
        elif key in (Qt.Key_Minus, Qt.Key_Underscore):
            self.zoom = max(0.25, self.zoom / 1.2)
            self.update()
        else:
            super().keyPressEvent(event)

    def _current_projection(self):
        aspect = max(self.width(), 1) / max(self.height(), 1)
        return self._perspective(45.0, aspect, 0.1, 100.0)

    def _view_matrix(self):
        view = np.eye(4, dtype=np.float32)
        view[0, 3] = self.pan_x
        view[1, 3] = self.pan_y
        view[2, 3] = -4.0 / self.zoom
        return view

    def _screen_to_ndc(self, pos):
        x = (float(pos.x()) / max(self.width(), 1)) * 2.0 - 1.0
        y = 1.0 - (float(pos.y()) / max(self.height(), 1)) * 2.0
        return x, y

    def _project_points_to_screen(self, points):
        if points is None or len(points) == 0:
            return None
        homo = np.column_stack([points, np.ones(len(points), dtype=np.float32)])
        mvp = self._current_projection() @ self._view_matrix() @ self._rotation_matrix()
        clip = homo @ mvp.T
        w = clip[:, 3]
        valid = np.abs(w) > 1e-6
        ndc = np.zeros((len(points), 2), dtype=np.float32)
        ndc[valid, 0] = clip[valid, 0] / w[valid]
        ndc[valid, 1] = clip[valid, 1] / w[valid]
        screen = np.empty((len(points), 2), dtype=np.float32)
        screen[:, 0] = (ndc[:, 0] + 1.0) * 0.5 * self.width()
        screen[:, 1] = (1.0 - ndc[:, 1]) * 0.5 * self.height()
        return screen, valid

    def _pick_anchor_point(self, pos):
        if self.normalized_vertices is None or len(self.normalized_vertices) == 0:
            return None

        vertices = self.normalized_vertices
        max_pick_points = 12000
        if len(vertices) > max_pick_points:
            step = max(1, len(vertices) // max_pick_points)
            sample_indices = np.arange(0, len(vertices), step, dtype=np.int32)
            points = vertices[sample_indices]
        else:
            sample_indices = None
            points = vertices

        projected = self._project_points_to_screen(points)
        if projected is None:
            return None
        screen, valid = projected
        if not np.any(valid):
            return None

        cursor = np.array([float(pos.x()), float(pos.y())], dtype=np.float32)
        dist2 = np.sum((screen - cursor) ** 2, axis=1)
        dist2[~valid] = np.inf
        idx = int(np.argmin(dist2))
        if not np.isfinite(dist2[idx]):
            return None
        if sample_indices is not None:
            return vertices[int(sample_indices[idx])].copy()
        return vertices[idx].copy()

    def _keep_anchor_under_cursor(self):
        if self.orbit_anchor_point is None or self.orbit_anchor_pos is None:
            return

        projection = self._current_projection()
        model = self._rotation_matrix()
        point = np.array([
            self.orbit_anchor_point[0],
            self.orbit_anchor_point[1],
            self.orbit_anchor_point[2],
            1.0
        ], dtype=np.float32)
        rotated = model @ point
        view_z = rotated[2] - 4.0 / self.zoom
        w = -view_z
        if abs(w) < 1e-6 or projection[0, 0] == 0 or projection[1, 1] == 0:
            return

        target_x, target_y = self._screen_to_ndc(self.orbit_anchor_pos)
        self.pan_x = target_x * w / projection[0, 0] - rotated[0]
        self.pan_y = target_y * w / projection[1, 1] - rotated[1]

    def _build_render_data(self):
        if self.vertices is None or self.faces is None or len(self.faces) == 0:
            self.render_data = None
            self.vertex_count = 0
            return

        vertices = self.vertices.copy()
        mins = vertices.min(axis=0)
        maxs = vertices.max(axis=0)
        center = (mins + maxs) / 2.0
        scale = max(float((maxs - mins).max()), 1e-6)
        vertices = (vertices - center) / scale * 2.0
        self.normalized_vertices = vertices

        original_z = self.vertices[:, 2]
        z_min = float(original_z.min())
        z_range = max(float(original_z.max() - z_min), 1e-6)
        selected_faces = self.faces

        max_faces = int(self.max_faces)
        if max_faces > 0 and len(selected_faces) > max_faces:
            max_faces = max(500, max_faces)
            rng = np.random.default_rng(42)
            indices = np.sort(rng.choice(len(selected_faces), size=max_faces, replace=False))
            selected_faces = selected_faces[indices]

        triangles = vertices[selected_faces]
        face_normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        face_lengths = np.linalg.norm(face_normals, axis=1)
        valid_faces = face_lengths > 0
        face_normals[valid_faces] /= face_lengths[valid_faces, None]

        face_mean_z = original_z[selected_faces].mean(axis=1)
        flip_top = (face_mean_z > z_min + 1e-5) & (face_normals[:, 2] < 0)
        face_normals[flip_top] *= -1.0

        vertex_normals = np.zeros_like(vertices, dtype=np.float32)
        repeated_normals = np.repeat(face_normals[:, None, :], 3, axis=1)
        np.add.at(vertex_normals, selected_faces.reshape(-1), repeated_normals.reshape(-1, 3))
        normal_lengths = np.linalg.norm(vertex_normals, axis=1)
        valid_normals = normal_lengths > 0
        vertex_normals[valid_normals] /= normal_lengths[valid_normals, None]
        normals = vertex_normals[selected_faces]

        height_mix = ((original_z[selected_faces] - z_min) / z_range).mean(axis=1)
        low = np.array([0.36, 0.50, 0.38], dtype=np.float32)
        mid = np.array([0.46, 0.62, 0.34], dtype=np.float32)
        high = np.array([0.70, 0.62, 0.48], dtype=np.float32)
        colors = np.empty((len(selected_faces), 3), dtype=np.float32)
        lower = height_mix < 0.55
        t_low = np.clip(height_mix[lower] / 0.55, 0, 1)[:, None]
        colors[lower] = low * (1 - t_low) + mid * t_low
        t_high = np.clip((height_mix[~lower] - 0.55) / 0.45, 0, 1)[:, None]
        colors[~lower] = mid * (1 - t_high) + high * t_high
        colors = np.repeat(colors[:, None, :], 3, axis=1)

        packed = np.concatenate([triangles, normals, colors], axis=2).astype(np.float32)
        self.render_data = np.ascontiguousarray(packed.reshape(-1, 9))
        self.vertex_count = len(self.render_data)
        self.displayed_face_count = len(selected_faces)

    def _upload_render_data(self):
        if not HAVE_OPENGL or self.render_data is None or not self.isValid():
            return
        self.makeCurrent()
        if self.vbo is None:
            self.vbo = GL.glGenBuffers(1)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.vbo)
        GL.glBufferData(
            GL.GL_ARRAY_BUFFER,
            self.render_data.nbytes,
            self.render_data,
            GL.GL_STATIC_DRAW
        )
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, 0)
        self.doneCurrent()

    def _compile_shader(self, shader_type, source):
        shader = GL.glCreateShader(shader_type)
        GL.glShaderSource(shader, source)
        GL.glCompileShader(shader)
        if not GL.glGetShaderiv(shader, GL.GL_COMPILE_STATUS):
            msg = GL.glGetShaderInfoLog(shader).decode("utf-8", errors="ignore")
            raise RuntimeError(msg)
        return shader

    def initializeGL(self):
        if not HAVE_OPENGL:
            self.gl_error = "未安装 PyOpenGL，无法使用 OpenGL 预览"
            return
        try:
            GL.glClearColor(0.06, 0.08, 0.14, 1.0)
            GL.glEnable(GL.GL_DEPTH_TEST)
            GL.glDisable(GL.GL_CULL_FACE)

            vertex_source = """
                #version 120
                attribute vec3 a_position;
                attribute vec3 a_normal;
                attribute vec3 a_color;
                uniform mat4 u_mvp;
                uniform mat4 u_model;
                varying vec3 v_normal;
                varying vec3 v_color;
                void main() {
                    gl_Position = u_mvp * vec4(a_position, 1.0);
                    v_normal = mat3(u_model) * a_normal;
                    v_color = a_color;
                }
            """
            fragment_source = """
                #version 120
                varying vec3 v_normal;
                varying vec3 v_color;
                void main() {
                    vec3 n = normalize(v_normal);
                    vec3 light = normalize(vec3(0.35, -0.45, 0.82));
                    float diffuse = max(dot(n, light), 0.0);
                    vec3 color = v_color * (0.55 + 0.45 * diffuse);
                    gl_FragColor = vec4(color, 1.0);
                }
            """
            vertex_shader = self._compile_shader(GL.GL_VERTEX_SHADER, vertex_source)
            fragment_shader = self._compile_shader(GL.GL_FRAGMENT_SHADER, fragment_source)
            self.program = GL.glCreateProgram()
            GL.glAttachShader(self.program, vertex_shader)
            GL.glAttachShader(self.program, fragment_shader)
            GL.glLinkProgram(self.program)
            if not GL.glGetProgramiv(self.program, GL.GL_LINK_STATUS):
                msg = GL.glGetProgramInfoLog(self.program).decode("utf-8", errors="ignore")
                raise RuntimeError(msg)
            GL.glDeleteShader(vertex_shader)
            GL.glDeleteShader(fragment_shader)
            self._upload_render_data()
        except Exception as exc:
            self.gl_error = f"OpenGL 初始化失败: {exc}"

    def resizeGL(self, width, height):
        if HAVE_OPENGL:
            GL.glViewport(0, 0, max(width, 1), max(height, 1))

    def _perspective(self, fov_deg, aspect, near, far):
        f = 1.0 / np.tan(np.deg2rad(fov_deg) / 2.0)
        matrix = np.zeros((4, 4), dtype=np.float32)
        matrix[0, 0] = f / aspect
        matrix[1, 1] = f
        matrix[2, 2] = (far + near) / (near - far)
        matrix[2, 3] = (2 * far * near) / (near - far)
        matrix[3, 2] = -1.0
        return matrix

    def _rotation_matrix(self):
        rx = np.deg2rad(self.pitch)
        rz = np.deg2rad(self.yaw)
        cosx, sinx = np.cos(rx), np.sin(rx)
        cosz, sinz = np.cos(rz), np.sin(rz)
        rot_x = np.array([
            [1, 0, 0, 0],
            [0, cosx, -sinx, 0],
            [0, sinx, cosx, 0],
            [0, 0, 0, 1],
        ], dtype=np.float32)
        rot_z = np.array([
            [cosz, -sinz, 0, 0],
            [sinz, cosz, 0, 0],
            [0, 0, 1, 0],
            [0, 0, 0, 1],
        ], dtype=np.float32)
        return rot_z @ rot_x

    def paintGL(self):
        if not HAVE_OPENGL or self.gl_error:
            return
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        if self.program is None or self.vbo is None or self.vertex_count == 0:
            return

        projection = self._current_projection()
        model = self._rotation_matrix()
        view = self._view_matrix()
        mvp = projection @ view @ model

        GL.glUseProgram(self.program)
        GL.glUniformMatrix4fv(GL.glGetUniformLocation(self.program, "u_mvp"), 1, GL.GL_TRUE, mvp)
        GL.glUniformMatrix4fv(GL.glGetUniformLocation(self.program, "u_model"), 1, GL.GL_TRUE, model)

        stride = 9 * 4
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, self.vbo)
        for name, offset in (("a_position", 0), ("a_normal", 12), ("a_color", 24)):
            loc = GL.glGetAttribLocation(self.program, name)
            if loc >= 0:
                GL.glEnableVertexAttribArray(loc)
                GL.glVertexAttribPointer(loc, 3, GL.GL_FLOAT, False, stride, ctypes.c_void_p(offset))
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, self.vertex_count)
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, 0)
        GL.glUseProgram(0)

    def paintEvent(self, event):
        if HAVE_OPENGL and not self.gl_error:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#101424"))
        painter.setPen(QColor("#fca5a5"))
        msg = self.gl_error or "未安装 PyOpenGL，无法使用 OpenGL 预览"
        painter.drawText(self.rect(), Qt.AlignCenter, msg + "\n请安装: pip install PyOpenGL PyOpenGL_accelerate")


class DEMApp(QMainWindow):
    """DEM 3D 模型生成器主窗口"""

    def __init__(self):
        super().__init__()
        self.dem_data = None
        self.dem_transform = None
        self.dem_crs = None
        self.file_path = None
        self.generator = None
        self.loading_project = False
        self._params_dirty = False
        self.init_ui()
        self.setAcceptDrops(True)
        self.setWindowTitle("DEM 3D 地形模型生成器")
        self.setMinimumSize(900, 700)

    def init_ui(self):
        """初始化界面"""
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setSpacing(8)

        # ==== 顶部控制区 ====
        top_layout = QHBoxLayout()

        # 导入文件
        self.btn_import = QPushButton("📂 导入高程图 (TIFF)")
        self.btn_import.setMinimumHeight(40)
        self.btn_import.setStyleSheet("""
            QPushButton {
                background-color: #2d5a8e; color: white; font-size: 14px;
                border: none; border-radius: 6px; padding: 8px 20px;
            }
            QPushButton:hover { background-color: #3a7bc8; }
        """)
        self.btn_import.clicked.connect(self.import_dem)
        top_layout.addWidget(self.btn_import)

        self.btn_save_project = QPushButton("💾 保存项目")
        self.btn_save_project.setMinimumHeight(40)
        self.btn_save_project.clicked.connect(self.save_project)
        top_layout.addWidget(self.btn_save_project)

        self.btn_load_project = QPushButton("📁 加载项目")
        self.btn_load_project.setMinimumHeight(40)
        self.btn_load_project.clicked.connect(self.load_project)
        top_layout.addWidget(self.btn_load_project)

        # 文件信息
        self.lbl_file = QLabel("未选择文件")
        self.lbl_file.setStyleSheet("color: #aaa; font-size: 12px; padding: 0 10px;")
        top_layout.addWidget(self.lbl_file, 1)

        main_layout.addLayout(top_layout)

        # ==== 中间内容区 ====
        content = QSplitter(Qt.Horizontal)

        # ---- 左侧控制面板 ----
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setSpacing(6)

        # 预设
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("预设:"))
        self.preset_combo = QComboBox()
        self.preset_combo.addItems(list(self.PRESETS.keys()))
        self.preset_combo.currentTextChanged.connect(self.on_preset_changed)
        preset_row.addWidget(self.preset_combo)
        left_layout.addLayout(preset_row)

        # 形状设置
        shape_group, shape_layout = self._add_collapsible_group(left_layout, "地形摆件形状", True)

        shape_layout.addWidget(QLabel("形状:"), 0, 0)
        self.shape_combo = QComboBox()
        self.shape_combo.addItems(["矩形", "圆角矩形", "圆形", "椭圆", "多边形"])
        self.shape_combo.currentTextChanged.connect(self.on_shape_changed)
        shape_layout.addWidget(self.shape_combo, 0, 1)

        self.lbl_dim1 = QLabel("宽度 (mm):")
        shape_layout.addWidget(self.lbl_dim1, 1, 0)
        self.spin_width = QDoubleSpinBox()
        self.spin_width.setRange(10, 500)
        self.spin_width.setValue(100)
        self.spin_width.setSuffix(" mm")
        self.spin_width.setDecimals(1)
        self.spin_width.valueChanged.connect(self.update_projection_preview)
        shape_layout.addWidget(self.spin_width, 1, 1)

        self.lbl_dim2 = QLabel("深度 (mm):")
        shape_layout.addWidget(self.lbl_dim2, 2, 0)
        self.spin_depth = QDoubleSpinBox()
        self.spin_depth.setRange(10, 500)
        self.spin_depth.setValue(100)
        self.spin_depth.setSuffix(" mm")
        self.spin_depth.setDecimals(1)
        self.spin_depth.valueChanged.connect(self.update_projection_preview)
        shape_layout.addWidget(self.spin_depth, 2, 1)

        self.lbl_dim3 = QLabel("圆角半径 (mm):")
        shape_layout.addWidget(self.lbl_dim3, 3, 0)
        self.spin_corner = QDoubleSpinBox()
        self.spin_corner.setRange(0, 250)
        self.spin_corner.setValue(8)
        self.spin_corner.setSuffix(" mm")
        self.spin_corner.setDecimals(1)
        shape_layout.addWidget(self.spin_corner, 3, 1)

        self.lbl_dim4 = QLabel("边数:")
        shape_layout.addWidget(self.lbl_dim4, 4, 0)
        self.spin_polygon_sides = QSpinBox()
        self.spin_polygon_sides.setRange(3, 12)
        self.spin_polygon_sides.setValue(6)
        self.spin_polygon_sides.setToolTip("正多边形的边数，3=三角形，6=六边形")
        self.spin_polygon_sides.valueChanged.connect(self.update_projection_preview)
        shape_layout.addWidget(self.spin_polygon_sides, 4, 1)

        # 初始状态：矩形 → 隐藏圆角和边数
        self.lbl_dim3.setVisible(False)
        self.spin_corner.setVisible(False)
        self.lbl_dim4.setVisible(False)
        self.spin_polygon_sides.setVisible(False)

        # 高度设置
        height_group, height_layout = self._add_collapsible_group(left_layout, "地形参数", True)

        height_layout.addWidget(QLabel("地形最大高度 (mm):"), 0, 0)
        self.spin_max_height = QDoubleSpinBox()
        self.spin_max_height.setRange(1.0, 500.0)
        self.spin_max_height.setValue(15.0)
        self.spin_max_height.setSuffix(" mm")
        self.spin_max_height.setDecimals(1)
        self.spin_max_height.setSingleStep(1.0)
        height_layout.addWidget(self.spin_max_height, 0, 1)

        height_layout.addWidget(QLabel("基底厚度 (mm):"), 1, 0)
        self.spin_base = QDoubleSpinBox()
        self.spin_base.setRange(0, 20)
        self.spin_base.setValue(3)
        self.spin_base.setSuffix(" mm")
        self.spin_base.setDecimals(1)
        height_layout.addWidget(self.spin_base, 1, 1)

        height_layout.addWidget(QLabel("底座样式:"), 2, 0)
        self.combo_base_style = QComboBox()
        self.combo_base_style.addItems(["直壁", "外扩斜坡", "内收斜坡"])
        height_layout.addWidget(self.combo_base_style, 2, 1)

        height_layout.addWidget(QLabel("斜坡宽度 (mm):"), 3, 0)
        self.spin_base_slope = QDoubleSpinBox()
        self.spin_base_slope.setRange(0.0, 50.0)
        self.spin_base_slope.setValue(5.0)
        self.spin_base_slope.setSuffix(" mm")
        self.spin_base_slope.setDecimals(1)
        self.spin_base_slope.setSingleStep(1.0)
        height_layout.addWidget(self.spin_base_slope, 3, 1)

        height_layout.addWidget(QLabel("细分级别:"), 4, 0)
        self.spin_subdiv = QSpinBox()
        self.spin_subdiv.setRange(1, 10)
        self.spin_subdiv.setValue(3)
        self.spin_subdiv.setToolTip("数值越高模型越精细，但文件越大")
        height_layout.addWidget(self.spin_subdiv, 4, 1)

        # 地形裁剪
        crop_group, crop_layout = self._add_collapsible_group(left_layout, "地形裁剪", False)

        self.check_use_crop = QCheckBox("启用高级裁剪")
        self.check_use_crop.setChecked(False)
        self.check_use_crop.setStyleSheet("color: #ccc;")
        self.check_use_crop.toggled.connect(self.on_crop_enabled_changed)
        crop_layout.addWidget(self.check_use_crop, 0, 0, 1, 4)

        crop_layout.addWidget(QLabel("左 (%):"), 1, 0)
        self.spin_crop_left = QDoubleSpinBox()
        self.spin_crop_left.setRange(0.0, 99.0)
        self.spin_crop_left.setValue(0.0)
        self.spin_crop_left.setSuffix(" %")
        self.spin_crop_left.setDecimals(1)
        crop_layout.addWidget(self.spin_crop_left, 1, 1)

        crop_layout.addWidget(QLabel("右 (%):"), 1, 2)
        self.spin_crop_right = QDoubleSpinBox()
        self.spin_crop_right.setRange(1.0, 100.0)
        self.spin_crop_right.setValue(100.0)
        self.spin_crop_right.setSuffix(" %")
        self.spin_crop_right.setDecimals(1)
        crop_layout.addWidget(self.spin_crop_right, 1, 3)

        crop_layout.addWidget(QLabel("上 (%):"), 2, 0)
        self.spin_crop_top = QDoubleSpinBox()
        self.spin_crop_top.setRange(0.0, 99.0)
        self.spin_crop_top.setValue(0.0)
        self.spin_crop_top.setSuffix(" %")
        self.spin_crop_top.setDecimals(1)
        crop_layout.addWidget(self.spin_crop_top, 2, 1)

        crop_layout.addWidget(QLabel("下 (%):"), 2, 2)
        self.spin_crop_bottom = QDoubleSpinBox()
        self.spin_crop_bottom.setRange(1.0, 100.0)
        self.spin_crop_bottom.setValue(100.0)
        self.spin_crop_bottom.setSuffix(" %")
        self.spin_crop_bottom.setDecimals(1)
        crop_layout.addWidget(self.spin_crop_bottom, 2, 3)

        self.btn_reset_crop = QPushButton("重置裁剪")
        self.btn_reset_crop.clicked.connect(self.reset_crop)
        crop_layout.addWidget(self.btn_reset_crop, 3, 0, 1, 4)

        for spin in (
            self.spin_crop_left, self.spin_crop_right,
            self.spin_crop_top, self.spin_crop_bottom
        ):
            spin.valueChanged.connect(self.on_crop_changed)

        self.crop_controls = [
            self.spin_crop_left,
            self.spin_crop_right,
            self.spin_crop_top,
            self.spin_crop_bottom,
            self.btn_reset_crop,
        ]
        self.on_crop_enabled_changed(False)

        # 投射控制
        projection_group, projection_layout = self._add_collapsible_group(left_layout, "投射控制", False)

        projection_layout.addWidget(QLabel("投射模式:"), 0, 0)
        self.combo_projection_mode = QComboBox()
        self.combo_projection_mode.addItems(["保持比例完整显示", "拉伸填满", "保持比例裁切填满"])
        projection_layout.addWidget(self.combo_projection_mode, 0, 1, 1, 3)

        projection_layout.addWidget(QLabel("缩放:"), 1, 0)
        self.spin_projection_scale = QDoubleSpinBox()
        self.spin_projection_scale.setRange(0.1, 5.0)
        self.spin_projection_scale.setValue(1.0)
        self.spin_projection_scale.setDecimals(2)
        self.spin_projection_scale.setSingleStep(0.1)
        self.spin_projection_scale.setToolTip("数值越大，高程图贴图越大")
        projection_layout.addWidget(self.spin_projection_scale, 1, 1)

        projection_layout.addWidget(QLabel("偏移 X (%):"), 2, 0)
        self.spin_projection_offset_x = QDoubleSpinBox()
        self.spin_projection_offset_x.setRange(-100.0, 100.0)
        self.spin_projection_offset_x.setValue(0.0)
        self.spin_projection_offset_x.setSuffix(" %")
        self.spin_projection_offset_x.setDecimals(1)
        projection_layout.addWidget(self.spin_projection_offset_x, 2, 1)

        projection_layout.addWidget(QLabel("偏移 Y (%):"), 2, 2)
        self.spin_projection_offset_y = QDoubleSpinBox()
        self.spin_projection_offset_y.setRange(-100.0, 100.0)
        self.spin_projection_offset_y.setValue(0.0)
        self.spin_projection_offset_y.setSuffix(" %")
        self.spin_projection_offset_y.setDecimals(1)
        projection_layout.addWidget(self.spin_projection_offset_y, 2, 3)

        self.check_edit_projection = QCheckBox("在预览图中编辑投射框")
        self.check_edit_projection.setChecked(True)
        self.check_edit_projection.setStyleSheet("color: #ccc;")
        self.check_edit_projection.toggled.connect(self.on_projection_edit_toggled)
        projection_layout.addWidget(self.check_edit_projection, 3, 0, 1, 4)

        self.btn_reset_projection = QPushButton("重置投射")
        self.btn_reset_projection.clicked.connect(self.reset_projection)
        projection_layout.addWidget(self.btn_reset_projection, 4, 0, 1, 4)

        self.combo_projection_mode.currentTextChanged.connect(self.on_projection_params_changed)
        self.spin_projection_scale.valueChanged.connect(self.on_projection_params_changed)
        self.spin_projection_offset_x.valueChanged.connect(self.on_projection_params_changed)
        self.spin_projection_offset_y.valueChanged.connect(self.on_projection_params_changed)

        # 高程处理
        process_group, process_layout = self._add_collapsible_group(left_layout, "高程处理", False)

        process_layout.addWidget(QLabel("低端裁剪 (%):"), 0, 0)
        self.spin_clip_low = QDoubleSpinBox()
        self.spin_clip_low.setRange(0.0, 20.0)
        self.spin_clip_low.setValue(0.0)
        self.spin_clip_low.setSuffix(" %")
        self.spin_clip_low.setDecimals(1)
        self.spin_clip_low.setSingleStep(0.5)
        process_layout.addWidget(self.spin_clip_low, 0, 1)

        process_layout.addWidget(QLabel("高端裁剪 (%):"), 1, 0)
        self.spin_clip_high = QDoubleSpinBox()
        self.spin_clip_high.setRange(80.0, 100.0)
        self.spin_clip_high.setValue(100.0)
        self.spin_clip_high.setSuffix(" %")
        self.spin_clip_high.setDecimals(1)
        self.spin_clip_high.setSingleStep(0.5)
        process_layout.addWidget(self.spin_clip_high, 1, 1)

        process_layout.addWidget(QLabel("平滑强度:"), 2, 0)
        self.spin_smooth = QDoubleSpinBox()
        self.spin_smooth.setRange(0.0, 5.0)
        self.spin_smooth.setValue(0.0)
        self.spin_smooth.setDecimals(1)
        self.spin_smooth.setSingleStep(0.2)
        self.spin_smooth.setToolTip("0 为保留原始细节，数值越高地形越平滑")
        process_layout.addWidget(self.spin_smooth, 2, 1)

        process_layout.addWidget(QLabel("高度曲线:"), 3, 0)
        self.spin_height_curve = QDoubleSpinBox()
        self.spin_height_curve.setRange(0.1, 3.0)
        self.spin_height_curve.setValue(1.0)
        self.spin_height_curve.setDecimals(2)
        self.spin_height_curve.setSingleStep(0.05)
        self.spin_height_curve.setToolTip("1.0=线性；<1 提升丘陵抑制高峰（推荐0.3~0.5）；>1 突出高峰")
        process_layout.addWidget(self.spin_height_curve, 3, 1)

        self.check_invert = QCheckBox("反转高低地形")
        self.check_invert.setStyleSheet("color: #ccc;")
        process_layout.addWidget(self.check_invert, 4, 0, 1, 2)

        # 边缘平缓
        edge_group, edge_layout = self._add_collapsible_group(left_layout, "边缘平缓", False)

        self.check_edge_fade = QCheckBox("启用边缘平缓")
        self.check_edge_fade.setChecked(True)
        self.check_edge_fade.setStyleSheet("color: #ccc;")
        edge_layout.addWidget(self.check_edge_fade, 0, 0, 1, 2)

        edge_layout.addWidget(QLabel("平缓宽度 (mm):"), 1, 0)
        self.spin_edge_width = QDoubleSpinBox()
        self.spin_edge_width.setRange(0.0, 100.0)
        self.spin_edge_width.setValue(8.0)
        self.spin_edge_width.setSuffix(" mm")
        self.spin_edge_width.setDecimals(1)
        self.spin_edge_width.setSingleStep(1.0)
        edge_layout.addWidget(self.spin_edge_width, 1, 1)

        edge_layout.addWidget(QLabel("过渡曲线:"), 2, 0)
        self.combo_edge_curve = QComboBox()
        self.combo_edge_curve.addItems(["柔和", "更柔和", "线性"])
        edge_layout.addWidget(self.combo_edge_curve, 2, 1)

        edge_layout.addWidget(QLabel("边缘最低高度 (mm):"), 3, 0)
        self.spin_edge_min = QDoubleSpinBox()
        self.spin_edge_min.setRange(0.0, 50.0)
        self.spin_edge_min.setValue(0.0)
        self.spin_edge_min.setSuffix(" mm")
        self.spin_edge_min.setDecimals(1)
        self.spin_edge_min.setSingleStep(0.5)
        edge_layout.addWidget(self.spin_edge_min, 3, 1)

        # 操作按钮
        self.btn_generate = QPushButton("🔄 生成 3D 模型")
        self.btn_generate.setMinimumHeight(40)
        self.btn_generate.setStyleSheet("""
            QPushButton {
                background-color: #2d7d46; color: white; font-size: 14px;
                border: none; border-radius: 6px; padding: 8px 20px;
            }
            QPushButton:hover { background-color: #3a9e5a; }
            QPushButton:disabled { background-color: #555; color: #888; }
        """)
        self.btn_generate.clicked.connect(self.generate_model)
        self.btn_generate.setEnabled(False)
        left_layout.addWidget(self.btn_generate)

        self.btn_export = QPushButton("💾 导出模型...")
        self.btn_export.setMinimumHeight(40)
        self.btn_export.setStyleSheet("""
            QPushButton {
                background-color: #8e5a2d; color: white; font-size: 14px;
                border: none; border-radius: 6px; padding: 8px 20px;
            }
            QPushButton:hover { background-color: #b0743a; }
            QPushButton:disabled { background-color: #555; color: #888; }
        """)
        self.btn_export.clicked.connect(self.export_model)
        self.btn_export.setEnabled(False)
        left_layout.addWidget(self.btn_export)

        left_layout.addStretch()

        # ---- 右侧预览区 ----
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_splitter = QSplitter(Qt.Vertical)

        preview_group = QGroupBox("高程图预览")
        preview_group.setStyleSheet(shape_group.styleSheet())
        preview_layout = QVBoxLayout(preview_group)
        self.preview = ImagePreview()
        self.preview.cropChanged.connect(self.on_preview_crop_changed)
        self.preview.projectionChanged.connect(self.on_preview_projection_changed)
        self.preview.set_projection_editing(self.check_edit_projection.isChecked())
        self.update_projection_preview()
        preview_layout.addWidget(self.preview)
        right_splitter.addWidget(preview_group)

        model_group = QGroupBox("3D 模型预览")
        model_group.setStyleSheet(shape_group.styleSheet())
        model_layout = QVBoxLayout(model_group)
        model_toolbar = QHBoxLayout()
        model_toolbar.addWidget(QLabel("预览精度:"))
        self.preview_quality = QComboBox()
        self.preview_quality.addItems(["完整", "细节", "均衡", "流畅"])
        self.preview_quality.setCurrentText("完整")
        self.preview_quality.currentTextChanged.connect(self.on_preview_quality_changed)
        model_toolbar.addWidget(self.preview_quality)
        self.btn_view_front = QPushButton("前")
        self.btn_view_front.clicked.connect(lambda: self.mesh_preview.set_view("front"))
        model_toolbar.addWidget(self.btn_view_front)
        self.btn_view_right = QPushButton("右")
        self.btn_view_right.clicked.connect(lambda: self.mesh_preview.set_view("right"))
        model_toolbar.addWidget(self.btn_view_right)
        self.btn_view_top = QPushButton("顶")
        self.btn_view_top.clicked.connect(lambda: self.mesh_preview.set_view("top"))
        model_toolbar.addWidget(self.btn_view_top)
        self.btn_view_iso = QPushButton("等轴")
        self.btn_view_iso.clicked.connect(lambda: self.mesh_preview.set_view("iso"))
        model_toolbar.addWidget(self.btn_view_iso)
        self.btn_reset_preview = QPushButton("重置视角")
        self.btn_reset_preview.clicked.connect(self.mesh_preview_reset)
        model_toolbar.addWidget(self.btn_reset_preview)
        model_toolbar.addStretch()
        model_layout.addLayout(model_toolbar)
        self.mesh_preview = OpenGLMeshPreview()
        model_layout.addWidget(self.mesh_preview)

        # 参数脏状态遮罩（覆盖在 3D 预览上）
        self.dirty_overlay_label = QLabel(self.mesh_preview)
        self.dirty_overlay_label.setText("参数已修改\n点击「重新生成」刷新预览")
        self.dirty_overlay_label.setAlignment(Qt.AlignCenter)
        self.dirty_overlay_label.setStyleSheet("""
            QLabel {
                background-color: rgba(16, 20, 36, 190);
                color: #facc15; font-size: 14px; font-weight: bold;
                border: 2px dashed #facc15; border-radius: 8px;
            }
        """)
        self.dirty_overlay_label.setVisible(False)
        right_splitter.addWidget(model_group)

        # 信息显示
        self.info_text = QTextEdit()
        self.info_text.setReadOnly(True)
        self.info_text.setMinimumHeight(90)
        self.info_text.setStyleSheet("""
            QTextEdit {
                background-color: #0d0d1a; color: #0f0;
                border: 1px solid #333; border-radius: 4px;
                font-family: Consolas, monospace; font-size: 11px;
            }
        """)
        self.info_text.setText("就绪，请导入高程图文件...")
        right_splitter.addWidget(self.info_text)
        right_splitter.setSizes([260, 360, 120])
        right_layout.addWidget(right_splitter)

        content.addWidget(left_panel)
        content.addWidget(right_panel)
        content.setSizes([300, 600])
        main_layout.addWidget(content, 1)

        # ==== 底部进度条 ====
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.progress_bar.setStyleSheet("""
            QProgressBar {
                border: 1px solid #555; border-radius: 4px;
                text-align: center; color: white; height: 22px;
            }
            QProgressBar::chunk { background-color: #3a7bc8; border-radius: 3px; }
        """)
        main_layout.addWidget(self.progress_bar)

        # 状态栏
        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.status.showMessage("就绪")

        # 应用暗色主题
        self.setStyleSheet("""
            QMainWindow { background-color: #1a1a2e; }
            QLabel { color: #ccc; }
            QComboBox {
                background-color: #2a2a3e; color: #ddd; border: 1px solid #555;
                border-radius: 4px; padding: 4px 8px;
            }
            QDoubleSpinBox, QSpinBox {
                background-color: #2a2a3e; color: #ddd; border: 1px solid #555;
                border-radius: 4px; padding: 4px;
            }
            QSplitter::handle { background-color: #444; width: 2px; }
        """)

        # ---- 将所有参数控件连接到脏标记 ----
        for ctrl in (
            self.spin_width, self.spin_depth, self.spin_corner,
            self.spin_polygon_sides, self.spin_max_height, self.spin_base,
            self.spin_base_slope, self.spin_subdiv, self.spin_clip_low,
            self.spin_clip_high, self.spin_smooth,
            self.spin_edge_width, self.spin_edge_min,
            self.spin_height_curve,
        ):
            ctrl.valueChanged.connect(self._mark_dirty)
        for ctrl in (
            self.combo_base_style, self.combo_edge_curve,
        ):
            ctrl.currentTextChanged.connect(self._mark_dirty)
        self.check_invert.toggled.connect(self._mark_dirty)
        self.check_edge_fade.toggled.connect(self._mark_dirty)

    # ---------- 可折叠面板辅助 ----------

    def _add_collapsible_group(self, parent_layout, title, default_expanded=True):
        """创建带折叠箭头的设置组，返回 (group, inner_layout)。"""
        group = QGroupBox()
        group.setCheckable(True)
        group.setChecked(default_expanded)

        def _update_title(checked):
            group.setTitle(f"{'▼' if checked else '▶'}  {title}")

        _update_title(default_expanded)
        group.toggled.connect(_update_title)
        group.setStyleSheet("""
            QGroupBox {
                font-size: 13px; font-weight: bold; color: #ddd;
                border: 1px solid #555; border-radius: 6px;
                margin-top: 10px; padding-top: 16px;
            }
            QGroupBox::title {
                subcontrol-origin: margin; left: 18px; padding: 0 5px;
            }
            QGroupBox::indicator { width: 0px; height: 0px; }
        """)

        content = QWidget()
        inner = QGridLayout(content)
        inner.setContentsMargins(4, 4, 4, 4)
        inner.setSpacing(4)

        group_inner = QVBoxLayout(group)
        group_inner.setContentsMargins(0, 4, 0, 4)
        group_inner.addWidget(content)

        group.toggled.connect(lambda checked: content.setVisible(checked))
        content.setVisible(default_expanded)

        parent_layout.addWidget(group)
        return group, inner

    # ---------- 参数脏状态 ----------

    def _mark_dirty(self):
        """参数变更：按钮变色、预览区显示遮罩提醒重新生成。"""
        if self.loading_project:
            return
        self._params_dirty = True
        if self.generator is not None:
            self.generator = None
            self.btn_export.setEnabled(False)
        self.btn_generate.setStyleSheet("""
            QPushButton {
                background-color: #d47500; color: white; font-size: 14px;
                border: none; border-radius: 6px; padding: 8px 20px;
            }
            QPushButton:hover { background-color: #e88c20; }
        """)
        self.btn_generate.setText("🔄 重新生成 3D 模型")
        if hasattr(self, 'mesh_preview') and self.mesh_preview.vertices is not None:
            self.mesh_preview.set_dirty_overlay(True)

    def _clear_dirty(self):
        """生成完成：恢复按钮样式，隐藏遮罩。"""
        self._params_dirty = False
        self.btn_generate.setStyleSheet("""
            QPushButton {
                background-color: #2d7d46; color: white; font-size: 14px;
                border: none; border-radius: 6px; padding: 8px 20px;
            }
            QPushButton:hover { background-color: #3a9e5a; }
            QPushButton:disabled { background-color: #555; color: #888; }
        """)
        self.btn_generate.setText("🔄 生成 3D 模型")
        if hasattr(self, 'mesh_preview'):
            self.mesh_preview.set_dirty_overlay(False)

    # ---------- 预设 ----------

    PRESETS = {
        "自定义": None,
        "快速预览": {
            "shape": "矩形", "width": 80, "depth": 60,
            "height": 8, "base": 1.5, "subdiv": 1, "smooth": 0.0,
        },
        "桌面摆件": {
            "shape": "圆角矩形", "width": 100, "depth": 80, "corner": 10,
            "height": 14, "base": 2.5, "subdiv": 3, "smooth": 0.3,
        },
        "精细打印": {
            "shape": "矩形", "width": 120, "depth": 90,
            "height": 18, "base": 3, "subdiv": 5, "smooth": 0.2,
        },
        "挂墙装饰": {
            "shape": "椭圆", "width": 150, "depth": 100,
            "height": 8, "base": 2, "subdiv": 3, "smooth": 0.5,
        },
    }

    def on_preset_changed(self, preset_name):
        if not preset_name or preset_name == "自定义" or self.loading_project:
            return
        p = self.PRESETS.get(preset_name)
        if not p:
            return
        self.set_combo_text(self.shape_combo, p["shape"])
        self.spin_width.setValue(p["width"])
        self.spin_depth.setValue(p.get("depth", p["width"]))
        self.spin_corner.setValue(p.get("corner", 8))
        self.spin_max_height.setValue(p["height"])
        self.spin_base.setValue(p["base"])
        self.spin_subdiv.setValue(p["subdiv"])
        self.spin_smooth.setValue(p["smooth"])
        self._mark_dirty()

    def on_shape_changed(self, shape):
        """形状变更时调整控件标签和可见性"""
        if shape == "矩形":
            self.lbl_dim1.setText("宽度 (mm):")
            self.lbl_dim2.setText("深度 (mm):")
            self._show_dim(True, True, False, False)
        elif shape == "圆角矩形":
            self.lbl_dim1.setText("宽度 (mm):")
            self.lbl_dim2.setText("深度 (mm):")
            self.lbl_dim3.setText("圆角半径 (mm):")
            self._show_dim(True, True, True, False)
        elif shape == "圆形":
            self.lbl_dim1.setText("直径 (mm):")
            self._show_dim(True, False, False, False)
        elif shape == "椭圆":
            self.lbl_dim1.setText("长轴 (mm):")
            self.lbl_dim2.setText("短轴 (mm):")
            self._show_dim(True, True, False, False)
        elif shape == "多边形":
            self.lbl_dim1.setText("直径 (mm):")
            self._show_dim(True, False, False, True)
        self.update_projection_preview()
        self._mark_dirty()

    def _show_dim(self, show_dim1, show_dim2, show_dim3, show_dim4):
        """统一控制四个维度控件的可见性。"""
        for lbl, spin, show in (
            (self.lbl_dim1, self.spin_width, show_dim1),
            (self.lbl_dim2, self.spin_depth, show_dim2),
            (self.lbl_dim3, self.spin_corner, show_dim3),
            (self.lbl_dim4, self.spin_polygon_sides, show_dim4),
        ):
            lbl.setVisible(show)
            spin.setVisible(show)

    def get_model_aspect(self):
        """返回当前模型宽深比。"""
        width = self.spin_width.value()
        shape = self.shape_combo.currentText()
        if shape in ("圆形", "多边形"):
            return 1.0
        depth = self.spin_depth.value()
        return width / max(depth, 0.001)

    def on_preview_quality_changed(self, quality):
        """调整 3D 预览抽样精度。"""
        quality_map = {
            "完整": 0,
            "细节": 300000,
            "均衡": 100000,
            "流畅": 30000,
        }
        self.mesh_preview.set_quality(quality_map.get(quality, 0))

    def mesh_preview_reset(self):
        """重置 3D 预览视角。"""
        self.mesh_preview.reset_view()

    def collect_project_state(self):
        """收集当前项目参数。"""
        return {
            "version": 1,
            "dem_path": self.file_path,
            "shape": {
                "type": self.shape_combo.currentText(),
                "width_mm": self.spin_width.value(),
                "depth_mm": self.spin_depth.value(),
                "corner_radius_mm": self.spin_corner.value(),
                "polygon_sides": self.spin_polygon_sides.value(),
            },
            "terrain": {
                "max_height_mm": self.spin_max_height.value(),
                "base_thickness_mm": self.spin_base.value(),
                "subdivision": self.spin_subdiv.value(),
                "base_style": self.combo_base_style.currentText(),
                "base_slope_mm": self.spin_base_slope.value(),
            },
            "advanced_crop": {
                "enabled": self.check_use_crop.isChecked(),
                "left": self.spin_crop_left.value(),
                "right": self.spin_crop_right.value(),
                "top": self.spin_crop_top.value(),
                "bottom": self.spin_crop_bottom.value(),
            },
            "projection": {
                "mode": self.combo_projection_mode.currentText(),
                "scale": self.spin_projection_scale.value(),
                "offset_x": self.spin_projection_offset_x.value(),
                "offset_y": self.spin_projection_offset_y.value(),
                "edit_in_preview": self.check_edit_projection.isChecked(),
            },
            "elevation_processing": {
                "clip_low": self.spin_clip_low.value(),
                "clip_high": self.spin_clip_high.value(),
                "smooth_sigma": self.spin_smooth.value(),
                "invert": self.check_invert.isChecked(),
                "height_curve": self.spin_height_curve.value(),
            },
            "edge_fade": {
                "enabled": self.check_edge_fade.isChecked(),
                "width_mm": self.spin_edge_width.value(),
                "curve": self.combo_edge_curve.currentText(),
                "min_height_mm": self.spin_edge_min.value(),
            },
            "preview": {
                "quality": self.preview_quality.currentText() if hasattr(self, "preview_quality") else "完整",
            },
        }

    def save_project(self):
        """保存项目参数到 JSON 文件。"""
        if not self.file_path:
            QMessageBox.warning(self, "提示", "请先导入高程图文件")
            return

        default_name = os.path.splitext(os.path.basename(self.file_path))[0] + ".dem3d.json"
        path, _ = QFileDialog.getSaveFileName(
            self,
            "保存项目",
            default_name,
            "DEM 3D 项目 (*.dem3d.json);;JSON 文件 (*.json);;所有文件 (*)"
        )
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".dem3d.json"

        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.collect_project_state(), f, ensure_ascii=False, indent=2)
            self.status.showMessage("项目已保存", 3000)
            QMessageBox.information(self, "保存成功", f"项目已保存到:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "保存失败", str(e))

    def set_combo_text(self, combo, text):
        index = combo.findText(text)
        if index >= 0:
            combo.setCurrentIndex(index)

    def apply_project_state(self, state):
        """恢复项目参数到界面。"""
        self.loading_project = True
        try:
            shape = state.get("shape", {})
            self.set_combo_text(self.shape_combo, shape.get("type", "矩形"))
            self.spin_width.setValue(float(shape.get("width_mm", 100)))
            self.spin_depth.setValue(float(shape.get("depth_mm", 100)))
            self.spin_corner.setValue(float(shape.get("corner_radius_mm", 8)))
            self.spin_polygon_sides.setValue(int(shape.get("polygon_sides", 6)))

            terrain = state.get("terrain", {})
            self.spin_max_height.setValue(float(terrain.get("max_height_mm", 15)))
            self.spin_base.setValue(float(terrain.get("base_thickness_mm", 3)))
            self.spin_subdiv.setValue(int(terrain.get("subdivision", 3)))
            self.set_combo_text(self.combo_base_style, terrain.get("base_style", "直壁"))
            self.spin_base_slope.setValue(float(terrain.get("base_slope_mm", 5)))

            crop = state.get("advanced_crop", {})
            self.check_use_crop.setChecked(bool(crop.get("enabled", False)))
            self.set_crop_values(
                float(crop.get("left", 0)),
                float(crop.get("top", 0)),
                float(crop.get("right", 100)),
                float(crop.get("bottom", 100)),
            )
            self.on_crop_changed()

            projection = state.get("projection", {})
            self.set_combo_text(self.combo_projection_mode, projection.get("mode", "保持比例完整显示"))
            self.spin_projection_scale.setValue(float(projection.get("scale", 1.0)))
            self.spin_projection_offset_x.setValue(float(projection.get("offset_x", 0.0)))
            self.spin_projection_offset_y.setValue(float(projection.get("offset_y", 0.0)))
            self.check_edit_projection.setChecked(bool(projection.get("edit_in_preview", True)))
            self.update_projection_preview()

            processing = state.get("elevation_processing", {})
            self.spin_clip_low.setValue(float(processing.get("clip_low", 0)))
            self.spin_clip_high.setValue(float(processing.get("clip_high", 100)))
            self.spin_smooth.setValue(float(processing.get("smooth_sigma", 0)))
            self.check_invert.setChecked(bool(processing.get("invert", False)))
            self.spin_height_curve.setValue(float(processing.get("height_curve", 1.0)))

            edge = state.get("edge_fade", {})
            self.check_edge_fade.setChecked(bool(edge.get("enabled", True)))
            self.spin_edge_width.setValue(float(edge.get("width_mm", 8)))
            self.set_combo_text(self.combo_edge_curve, edge.get("curve", "柔和"))
            self.spin_edge_min.setValue(float(edge.get("min_height_mm", 0)))

            preview = state.get("preview", {})
            if hasattr(self, "preview_quality"):
                self.set_combo_text(self.preview_quality, preview.get("quality", "完整"))
        finally:
            self.loading_project = False

        self.update_projection_preview()
        self.generator = None
        self.btn_export.setEnabled(False)
        self.mesh_preview.clear()

    def load_project(self):
        """从 JSON 文件加载项目参数。"""
        path, _ = QFileDialog.getOpenFileName(
            self,
            "加载项目",
            "",
            "DEM 3D 项目 (*.dem3d.json *.json);;所有文件 (*)"
        )
        if not path:
            return

        try:
            with open(path, "r", encoding="utf-8") as f:
                state = json.load(f)

            dem_path = state.get("dem_path")
            if not dem_path or not os.path.exists(dem_path):
                QMessageBox.warning(self, "缺少高程图", "项目中的高程图路径不存在，请重新选择高程图文件。")
                dem_path, _ = QFileDialog.getOpenFileName(
                    self,
                    "重新选择高程图文件",
                    "",
                    "GeoTIFF 文件 (*.tif *.tiff);;TIFF 文件 (*.tif *.tiff);;所有文件 (*)"
                )
                if not dem_path:
                    return
                state["dem_path"] = dem_path

            self.load_dem_file(dem_path, reset_controls=False)
            self.apply_project_state(state)
            self.status.showMessage("项目已加载", 3000)
            QMessageBox.information(self, "加载成功", "项目参数已恢复，点击“生成 3D 模型”即可重新生成。")
        except Exception as e:
            QMessageBox.critical(self, "加载失败", str(e))

    def reset_projection(self):
        """重置 DEM 投射参数。"""
        self.combo_projection_mode.setCurrentText("保持比例完整显示")
        self.spin_projection_scale.setValue(1.0)
        self.spin_projection_offset_x.setValue(0.0)
        self.spin_projection_offset_y.setValue(0.0)
        self.update_projection_preview()
        self._mark_dirty()

    def on_crop_enabled_changed(self, enabled):
        """启用或隐藏高级裁剪。"""
        for widget in getattr(self, "crop_controls", []):
            widget.setEnabled(enabled)
        if not hasattr(self, "preview"):
            return
        self.preview.set_crop_overlay_visible(enabled)
        if not enabled:
            self.set_crop_values(0.0, 0.0, 100.0, 100.0)
            self.preview.set_crop(0.0, 0.0, 100.0, 100.0)
        self.update_projection_preview()
        self._mark_dirty()

    def on_projection_edit_toggled(self, enabled):
        """切换预览图里的投射框编辑模式。"""
        self.preview.set_projection_editing(enabled)
        self.update_projection_preview()

    def on_projection_params_changed(self, *args):
        """投射参数变化后同步预览框，并要求重新生成模型。"""
        self.update_projection_preview()
        self._mark_dirty()

    def on_preview_projection_changed(self, scale, offset_x, offset_y):
        """从预览图拖动投射框更新投射参数。"""
        for spin, value in (
            (self.spin_projection_scale, scale),
            (self.spin_projection_offset_x, offset_x),
            (self.spin_projection_offset_y, offset_y),
        ):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)
        self.on_projection_params_changed()

    def update_projection_preview(self, *args):
        """同步蓝色投射框显示。"""
        if not hasattr(self, "preview"):
            return
        self.preview.set_projection(
            self.combo_projection_mode.currentText(),
            self.spin_projection_scale.value(),
            self.spin_projection_offset_x.value(),
            self.spin_projection_offset_y.value(),
            self.get_model_aspect()
        )

    def reset_crop(self):
        """重置高程图裁剪范围。"""
        self.set_crop_values(0.0, 0.0, 100.0, 100.0)
        self.on_crop_changed()

    def set_crop_values(self, left, top, right, bottom):
        """同步设置裁剪参数控件。"""
        for spin, value in (
            (self.spin_crop_left, left),
            (self.spin_crop_right, right),
            (self.spin_crop_top, top),
            (self.spin_crop_bottom, bottom),
        ):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)

    def on_preview_crop_changed(self, left, top, right, bottom):
        """从预览图框选更新裁剪参数。"""
        if not self.check_use_crop.isChecked():
            return
        self.set_crop_values(left, top, right, bottom)
        self.on_crop_changed()

    def on_crop_changed(self):
        """更新高程图裁剪框显示，并要求重新生成模型。"""
        left, top, right, bottom = self.get_crop_bounds()
        self.preview.set_crop(left, top, right, bottom)
        self.update_projection_preview()
        self._mark_dirty()

    def get_crop_bounds(self):
        """返回裁剪百分比边界: left, top, right, bottom。"""
        if not self.check_use_crop.isChecked():
            return 0.0, 0.0, 100.0, 100.0
        left = self.spin_crop_left.value()
        right = self.spin_crop_right.value()
        top = self.spin_crop_top.value()
        bottom = self.spin_crop_bottom.value()
        return left, top, right, bottom

    def get_cropped_dem(self):
        """按当前百分比裁剪 DEM 数据。"""
        if self.dem_data is None:
            raise ValueError("请先导入高程图文件")

        if not self.check_use_crop.isChecked():
            h, w = self.dem_data.shape
            return self.dem_data.copy(), {
                "left": 0.0,
                "top": 0.0,
                "right": 100.0,
                "bottom": 100.0,
                "width_px": w,
                "height_px": h,
                "enabled": False,
            }

        left, top, right, bottom = self.get_crop_bounds()
        if right - left < 1.0 or bottom - top < 1.0:
            raise ValueError("裁剪区域太小，请扩大裁剪范围")

        h, w = self.dem_data.shape
        x0 = int(np.floor(w * left / 100.0))
        x1 = int(np.ceil(w * right / 100.0))
        y0 = int(np.floor(h * top / 100.0))
        y1 = int(np.ceil(h * bottom / 100.0))

        x0 = max(0, min(x0, w - 2))
        x1 = max(x0 + 2, min(x1, w))
        y0 = max(0, min(y0, h - 2))
        y1 = max(y0 + 2, min(y1, h))

        return self.dem_data[y0:y1, x0:x1].copy(), {
            "left": left,
            "top": top,
            "right": right,
            "bottom": bottom,
            "width_px": x1 - x0,
            "height_px": y1 - y0,
            "enabled": True,
        }

    def import_dem(self):
        """导入高程图 TIFF 文件"""
        path, _ = QFileDialog.getOpenFileName(
            self, "选择高程图文件", "",
            "GeoTIFF 文件 (*.tif *.tiff);;TIFF 文件 (*.tif *.tiff);;所有文件 (*)"
        )
        if not path:
            return

        try:
            self.load_dem_file(path, reset_controls=True)

        except Exception as e:
            QMessageBox.critical(self, "导入错误", f"无法加载高程图文件:\n{str(e)}")
            self.status.showMessage("导入失败")

    def load_dem_file(self, path, reset_controls=True):
        """加载 DEM 文件并刷新预览。"""
        self.status.showMessage("正在加载高程图...")
        with rasterio.open(path) as src:
            data = src.read(1, masked=True).astype(np.float32)
            if np.ma.isMaskedArray(data):
                self.dem_data = data.filled(np.nan).astype(np.float32)
            else:
                self.dem_data = np.asarray(data, dtype=np.float32)

            self.dem_transform = src.transform
            self.dem_crs = src.crs
            self.file_path = path

            finite_mask = np.isfinite(self.dem_data)
            if not np.any(finite_mask):
                raise ValueError("高程图没有可用的有效高程数据")

            valid_values = self.dem_data[finite_mask]
            valid_min = float(valid_values.min())
            valid_max = float(valid_values.max())

            self.dem_data = np.nan_to_num(
                self.dem_data,
                nan=valid_min,
                posinf=valid_max,
                neginf=valid_min
            )

            data_norm = (self.dem_data - self.dem_data.min())
            data_range = data_norm.max()
            if data_range > 0:
                data_norm = data_norm / data_range
            data_8bit = (data_norm * 255).astype(np.uint8)

            height, width = data_8bit.shape
            img = QImage(data_8bit.data, width, height, width, QImage.Format_Grayscale8)
            pix = QPixmap.fromImage(img)
            self.preview.set_image(pix)
            if reset_controls:
                self.reset_crop()
            self.mesh_preview.clear()
            self.generator = None

            info = (
                f"📄 文件: {os.path.basename(path)}\n"
                f"📐 尺寸: {width} × {height} 像素\n"
                f"📏 高程范围: {valid_min:.1f} ~ {valid_max:.1f} m\n"
                f"🗺️ CRS: {src.crs or '未知'}"
            )
            self.info_text.setText(info)

            self.lbl_file.setText(f"已加载: {os.path.basename(path)}")
            self._clear_dirty()
            self.btn_generate.setEnabled(True)
            self.btn_export.setEnabled(False)
            self.status.showMessage("高程图加载完成", 3000)

    def generate_model(self):
        """生成 3D 模型"""
        if self.dem_data is None:
            QMessageBox.warning(self, "提示", "请先导入高程图文件")
            return

        shape = self.shape_combo.currentText()
        width_mm = self.spin_width.value()
        if shape in ("圆形", "多边形"):
            depth_mm = width_mm
        else:
            depth_mm = self.spin_depth.value()
        polygon_sides = self.spin_polygon_sides.value() if shape == "多边形" else 6
        max_height_mm = self.spin_max_height.value()
        base_thick = self.spin_base.value()
        subdiv = self.spin_subdiv.value()
        base_style = self.combo_base_style.currentText()
        base_slope = self.spin_base_slope.value()
        clip_low = self.spin_clip_low.value()
        clip_high = self.spin_clip_high.value()
        smooth_sigma = self.spin_smooth.value()
        invert_height = self.check_invert.isChecked()
        height_curve = self.spin_height_curve.value()
        corner_radius = self.spin_corner.value() if shape == "圆角矩形" else 0.0
        edge_fade_enabled = self.check_edge_fade.isChecked()
        edge_fade_width = self.spin_edge_width.value()
        edge_fade_curve = self.combo_edge_curve.currentText()
        edge_min_height = self.spin_edge_min.value()
        projection_mode = self.combo_projection_mode.currentText()
        projection_scale = self.spin_projection_scale.value()
        projection_offset_x = self.spin_projection_offset_x.value()
        projection_offset_y = self.spin_projection_offset_y.value()

        if clip_high <= clip_low:
            QMessageBox.warning(self, "参数错误", "高端裁剪百分位必须大于低端裁剪百分位")
            return

        try:
            cropped_dem, crop_info = self.get_cropped_dem()
            self.generator = DEMto3D(
                cropped_dem,
                shape=shape,
                width_mm=width_mm,
                depth_mm=depth_mm,
                max_height_mm=max_height_mm,
                base_thickness=base_thick,
                subdivision=subdiv,
                smooth_sigma=smooth_sigma,
                clip_low=clip_low,
                clip_high=clip_high,
                invert_height=invert_height,
                height_curve=height_curve,
                corner_radius_mm=corner_radius,
                edge_fade_enabled=edge_fade_enabled,
                edge_fade_width_mm=edge_fade_width,
                edge_fade_curve=edge_fade_curve,
                edge_min_height_mm=edge_min_height,
                projection_mode=projection_mode,
                projection_scale=projection_scale,
                projection_offset_x=projection_offset_x,
                projection_offset_y=projection_offset_y,
                base_style=base_style,
                base_slope_mm=base_slope,
                polygon_sides=polygon_sides
            )

            # 显示生成信息
            info = f"🔄 正在生成 {shape} 地形模型...\n"
            info += f"   尺寸: {width_mm}mm × {depth_mm}mm\n"
            if crop_info.get("enabled"):
                info += f"   高级裁剪: {crop_info['width_px']} × {crop_info['height_px']} 像素\n"
            else:
                info += f"   DEM 输入: 整张图 {crop_info['width_px']} × {crop_info['height_px']} 像素\n"
            info += (
                f"   投射: {projection_mode}, 缩放 {projection_scale:.2f}, "
                f"偏移 {projection_offset_x:.1f}% / {projection_offset_y:.1f}%\n"
            )
            if shape == "圆角矩形":
                info += f"   圆角半径: {corner_radius}mm\n"
            if shape == "多边形":
                info += f"   边数: {polygon_sides}\n"
            info += f"   地形最大高度: {max_height_mm}mm\n"
            info += f"   基底: {base_thick}mm, {base_style}"
            if base_style != "直壁":
                info += f", 斜坡 {base_slope:.1f}mm"
            info += "\n"
            info += f"   高程处理: 裁剪 {clip_low:.1f}%~{clip_high:.1f}%, 平滑 {smooth_sigma:.1f}"
            if invert_height:
                info += ", 反转"
            info += "\n"
            if edge_fade_enabled:
                info += (
                    f"   边缘平缓: {edge_fade_width:.1f}mm, "
                    f"{edge_fade_curve}, 最低 {edge_min_height:.1f}mm\n"
                )
            self.info_text.setText(info)

            # 后台生成
            self.mesh_preview.set_dirty_overlay(False)
            self.mesh_preview.clear()
            self.btn_generate.setEnabled(False)
            self.btn_export.setEnabled(False)
            self.btn_import.setEnabled(False)
            self.progress_bar.setVisible(True)
            self.progress_bar.setValue(0)

            self.gen_thread = GenerateMeshThread(self.generator)
            self.gen_thread.progress.connect(self.update_progress)
            self.gen_thread.finished.connect(self.on_generate_finished)
            self.gen_thread.error.connect(self.on_generate_error)
            self.gen_thread.start()

        except Exception as e:
            QMessageBox.critical(self, "生成错误", str(e))
            self.status.showMessage("生成失败")

    def update_progress(self, value, msg):
        """更新进度"""
        self.progress_bar.setValue(value)
        self.status.showMessage(msg)

    def on_generate_finished(self):
        """生成完成"""
        self._clear_dirty()
        self.btn_generate.setEnabled(True)
        self.btn_export.setEnabled(True)
        self.btn_import.setEnabled(True)
        self.progress_bar.setVisible(False)

        stats = self.generator.get_stats() if self.generator else {}
        if self.generator and self.generator.vertices is not None and self.generator.faces is not None:
            self.mesh_preview.set_mesh(self.generator.vertices, self.generator.faces)

        if stats:
            report = self._format_model_report(stats)
            if self.mesh_preview.displayed_face_count == self.mesh_preview.face_count:
                report += "\n预览: 完整模型网格"
            else:
                report += (
                    f"\n预览: {self.mesh_preview.displayed_face_count:,} / "
                    f"{self.mesh_preview.face_count:,} 面"
                )
            self.info_text.setText(report)
        else:
            self.info_text.setText("✅ 模型生成完成！\n点击「导出模型」保存为 STL 或 STEP 文件。")
        self.status.showMessage("模型生成完成", 3000)

    def _format_model_report(self, stats):
        """生成面向打印前检查的简短报告。"""
        checks = []
        if stats["base_thickness_mm"] < 2.0:
            checks.append("基底偏薄")
        if stats["faces"] > 500000:
            checks.append("面数较高")
        if stats["estimated_stl_mb"] > 60:
            checks.append("文件较大")
        if stats["terrain_height_mm"] > stats["width_mm"] * 0.45:
            checks.append("山体偏陡")
        status = "检查通过" if not checks else "注意: " + "、".join(checks)
        return (
            "✅ 模型生成完成！\n"
            f"尺寸: {stats['width_mm']:.1f} × {stats['depth_mm']:.1f} × {stats['height_mm']:.1f} mm\n"
            f"顶点: {stats['vertices']:,}  三角面: {stats['faces']:,}  STL: {stats['estimated_stl_mb']:.1f} MB\n"
            f"打印检查: {status}"
        )

    def on_generate_error(self, err_msg):
        """生成出错"""
        self.btn_generate.setEnabled(True)
        self.btn_export.setEnabled(False)
        self.btn_import.setEnabled(True)
        self.progress_bar.setVisible(False)
        QMessageBox.critical(self, "生成错误", f"模型生成失败:\n{err_msg}")
        self.status.showMessage("生成失败")

    def export_model(self):
        """导出模型文件"""
        if self.generator is None:
            QMessageBox.warning(self, "提示", "请先生成 3D 模型")
            return

        path, selected_filter = QFileDialog.getSaveFileName(
            self, "导出 3D 模型", "terrain_model",
            "STL 文件 (*.stl);;STEP 文件 (*.step *.stp);;3MF 文件 (*.3mf);;PLY 彩色网格 (*.ply);;所有文件 (*)"
        )
        if not path:
            return

        ext = os.path.splitext(path)[1].lower()
        if ext == ".stl":
            file_type = "stl"
        elif ext in (".step", ".stp"):
            file_type = "step"
        elif ext == ".3mf":
            file_type = "3mf"
        elif ext == ".ply":
            file_type = "ply"
        else:
            # 根据用户选择的过滤器推断文件类型
            if "PLY" in selected_filter:
                file_type = "ply"
                path += ".ply"
            elif "3MF" in selected_filter:
                file_type = "3mf"
                path += ".3mf"
            elif "STEP" in selected_filter:
                file_type = "step"
                path += ".step"
            else:
                file_type = "stl"
                path += ".stl"

        try:
            self.btn_generate.setEnabled(False)
            self.btn_export.setEnabled(False)
            self.btn_import.setEnabled(False)
            self.progress_bar.setVisible(True)
            self.progress_bar.setValue(0)

            self.export_thread = ExportThread(self.generator, path, file_type)
            self.export_thread.progress.connect(self.update_progress)
            self.export_thread.finished.connect(self.on_export_finished)
            self.export_thread.error.connect(self.on_export_error)
            self.export_thread.start()

        except Exception as e:
            QMessageBox.critical(self, "导出错误", str(e))

    def on_export_error(self, err_msg):
        """导出出错"""
        self.btn_generate.setEnabled(True)
        self.btn_export.setEnabled(True)
        self.btn_import.setEnabled(True)
        self.progress_bar.setVisible(False)
        QMessageBox.critical(self, "导出错误", f"模型导出失败:\n{err_msg}")
        self.status.showMessage("导出失败")

    def on_export_finished(self, path):
        """导出完成"""
        self.btn_generate.setEnabled(True)
        self.btn_export.setEnabled(True)
        self.btn_import.setEnabled(True)
        self.progress_bar.setVisible(False)

        size_kb = os.path.getsize(path) / 1024
        ext = os.path.splitext(path)[1].upper()

        msg = f"✅ 模型已导出到:\n{path}\n\n文件大小: {size_kb:.1f} KB\n可直接用于 3D 打印切片软件。"
        QMessageBox.information(self, "导出成功", msg)
        self.info_text.setText(f"📁 已导出 {ext} 文件:\n{path}\n大小: {size_kb:.1f} KB")
        self.status.showMessage("导出完成", 3000)

    # ======== 拖拽导入 ========

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                path = url.toLocalFile()
                if path.lower().endswith((".tif", ".tiff")):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path.lower().endswith((".tif", ".tiff")):
                try:
                    self.load_dem_file(path, reset_controls=True)
                    self.status.showMessage(f"已拖拽导入: {os.path.basename(path)}", 5000)
                except Exception as e:
                    QMessageBox.critical(self, "导入错误", f"无法加载拖拽的文件:\n{str(e)}")
                return
        QMessageBox.warning(self, "不支持的文件", "请拖入 .tif 或 .tiff 格式的高程图文件。")
