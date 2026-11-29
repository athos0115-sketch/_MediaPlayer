"""MediaPlayer 커스텀 위젯 모듈 (Darkroom Filament v1.1 토큰 전용)."""

import math

from PyQt6.QtCore import (
    QEasingCurve, QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer,
    QVariantAnimation
)
from PyQt6.QtGui import (
    QBrush, QCursor, QLinearGradient, QMovie, QPainter, QPainterPath, QPen,
    QPixmap, QPolygonF, QTransform
)
from PyQt6.QtWidgets import (
    QApplication, QFrame, QGraphicsPixmapItem, QGraphicsScene, QGraphicsView,
    QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget
)

from storage import (
    compute_magnetic_snap, compute_resized_rect, cursor_shape_for_edges,
    detect_rect_resize_edges
)
from theme import (
    MOTION_ENABLED, RIM_CLAMP_MAX, RIM_CLAMP_MIN, float_token, ms_int,
    paint_ember_core_dot, paint_warm_rim_light, px_int, qcolor, repolish,
    snap_border_rect
)


class EmberDotWidget(QWidget):
    """Darkroom Ember Core Dot 상태 인디케이터 위젯."""

    def __init__(self, active: bool = True, parent=None):
        super().__init__(parent)
        self._active = active
        self.setFixedSize(16, 16)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_active(self, active: bool) -> None:
        if self._active != active:
            self._active = active
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        center = QPointF(self.width() / 2.0, self.height() / 2.0)
        paint_ember_core_dot(painter, center, active=self._active)
        painter.end()


class WarmRimFrame(QFrame):
    """상단 1px Warm Rim-Light가 적용되는 포컬 표면 프레임 (최대 2개 포컬 요소 전용)."""

    def __init__(self, radius_token: str = "--radius-card", parent=None):
        super().__init__(parent)
        self._radius_token = radius_token
        self._focus_ratio = float_token("--rim-center-default")
        self.setMouseTracking(True)

    def mouseMoveEvent(self, event):
        w = max(1, self.width())
        ratio = event.position().x() / float(w)
        self._focus_ratio = max(RIM_CLAMP_MIN, min(RIM_CLAMP_MAX, ratio))
        self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._focus_ratio = float_token("--rim-center-default")
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        dpr = self.devicePixelRatioF()
        rect = snap_border_rect(QRectF(self.rect()), dpr=dpr)
        radius = float(px_int(self._radius_token))
        paint_warm_rim_light(painter, rect, radius=radius, focus_ratio=self._focus_ratio)
        painter.end()


class DetachablePanel(QWidget):
    """재생목록을 위한 도킹(우측/하단)·독립 분리 & 마그네틱 스냅 패널 위젯."""

    RESIZE_MARGIN = 8

    def __init__(self, player_window, title_text: str, default_dock_width: int = 320):
        super().__init__(player_window)
        self.player_win = player_window
        self.dock_width = default_dock_width
        self.mode = "right"
        self.bottom_height = 600

        self._drag_pos = QPoint()
        self._is_dragging = False
        self._is_resizing = False
        self._resize_edges = Qt.Edge(0)
        self._resize_start_global = QPoint()
        self._resize_start_geom = QRect()
        self._resize_start_dock_width = default_dock_width

        self.setObjectName("panelContainer")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMouseTracking(True)
        self.setFixedWidth(self.dock_width)

        self.root_layout = QVBoxLayout(self)
        self.root_layout.setContentsMargins(0, 0, 0, 0)
        self.root_layout.setSpacing(0)

        self.header = QWidget(self)
        self.header.setObjectName("panelHeader")
        self.header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.header.setFixedHeight(38)
        self.header.setMouseTracking(True)
        self.header.setCursor(QCursor(Qt.CursorShape.SizeAllCursor))

        h_layout = QHBoxLayout(self.header)
        h_layout.setContentsMargins(10, 0, 8, 0)
        h_layout.setSpacing(6)

        self.title_label = QLabel(title_text, self.header)
        self.title_label.setProperty("role", "panel-title")
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        h_layout.addWidget(self.title_label)
        h_layout.addStretch()

        self.btn_dock_right = QPushButton("우측", self.header)
        self.btn_dock_right.setProperty("role", "mode-btn")
        self.btn_dock_right.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_dock_right.setToolTip("플레이어 내부 우측에 붙이기 (좌측 경계선 드래그로 폭 조절)")
        self.btn_dock_right.clicked.connect(lambda: self.set_panel_mode("right"))

        self.btn_dock_bottom = QPushButton("하단", self.header)
        self.btn_dock_bottom.setProperty("role", "mode-btn")
        self.btn_dock_bottom.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_dock_bottom.setToolTip("플레이어 아래쪽에 붙이고 가로 폭 맞추기")
        self.btn_dock_bottom.clicked.connect(lambda: self.set_panel_mode("bottom"))

        self.btn_detach = QPushButton("분리", self.header)
        self.btn_detach.setProperty("role", "mode-btn")
        self.btn_detach.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_detach.setToolTip("독립 창으로 분리 (상단 바 드래그 이동 · 자석 스냅 · 8방향 크기 조절)")
        self.btn_detach.clicked.connect(lambda: self.set_panel_mode("floating"))

        self.btn_close = QPushButton("×", self.header)
        self.btn_close.setProperty("role", "panel-close")
        self.btn_close.setFixedSize(24, 24)
        self.btn_close.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_close.setToolTip("패널 숨기기")
        self.btn_close.clicked.connect(self.hide_panel)

        h_layout.addWidget(self.btn_dock_right)
        h_layout.addWidget(self.btn_dock_bottom)
        h_layout.addWidget(self.btn_detach)
        h_layout.addWidget(self.btn_close)

        self.root_layout.addWidget(self.header)
        self._update_mode_buttons_style()

        self.installEventFilter(self)
        self.header.installEventFilter(self)

    def set_content_widget(self, widget: QWidget) -> None:
        widget.setMouseTracking(True)
        self.root_layout.addWidget(widget, stretch=1)

    def _update_mode_buttons_style(self) -> None:
        for btn, mode_key in (
            (self.btn_dock_right, "right"),
            (self.btn_dock_bottom, "bottom"),
            (self.btn_detach, "floating"),
        ):
            btn.setProperty("active", "true" if self.mode == mode_key else "false")
            repolish(btn)

    def set_panel_mode(self, new_mode: str, notify: bool = True) -> None:
        if new_mode not in ("right", "bottom", "floating"):
            new_mode = "right"
        was_visible = self.isVisible()
        self.mode = new_mode
        self._update_mode_buttons_style()

        if new_mode == "right":
            self.setParent(self.player_win.central_widget)
            self.setWindowFlags(Qt.WindowType.Widget)
            self.setMinimumSize(220, 150)
            self.setMaximumSize(900, 16777215)
            self.setFixedWidth(self.dock_width)
            self.player_win.main_layout.addWidget(self, stretch=0)
            if was_visible:
                self.show()
            if notify:
                self.player_win.show_osd("패널 우측 결합 (좌측 경계선 드래그로 폭 조절)")

        elif new_mode == "bottom":
            self.player_win.main_layout.removeWidget(self)
            self.setParent(None)
            self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
            self.setMinimumSize(300, 180)
            self.setMaximumSize(16777215, 16777215)
            self.sync_bottom_geometry()
            if was_visible:
                self.show()
                self.raise_()
                self.activateWindow()
            if notify:
                self.player_win.show_osd("패널 하단 결합 (상단 바 드래그 시 자유 이동)")

        elif new_mode == "floating":
            self.player_win.main_layout.removeWidget(self)
            self.setParent(None)
            self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
            self.setMinimumSize(240, 180)
            self.setMaximumSize(16777215, 16777215)
            p_geom = self.player_win.frameGeometry()
            screen = self.player_win.screen() or QApplication.primaryScreen()
            avail = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)

            target_x = p_geom.right() + 1
            if target_x + self.dock_width > avail.right():
                target_x = max(avail.left(), avail.right() - self.dock_width)

            self.setGeometry(target_x, p_geom.top(), self.dock_width, max(520, p_geom.height()))
            if was_visible:
                self.show()
                self.raise_()
                self.activateWindow()
            if notify:
                self.player_win.show_osd("패널 독립 창 분리 완료")

        if notify and hasattr(self.player_win, "_schedule_save_settings"):
            self.player_win._schedule_save_settings()
        QTimer.singleShot(25, self.player_win._force_layout_sync)

    def sync_bottom_geometry(self) -> None:
        if self.mode != "bottom":
            return
        p_geom = self.player_win.frameGeometry()
        screen = self.player_win.screen() or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)

        target_h = min(self.bottom_height, max(360, avail.height() - 80))
        target_y = p_geom.bottom() + 1
        if target_y + target_h > avail.bottom():
            target_y = max(avail.top(), avail.bottom() - target_h)

        self.setGeometry(p_geom.left(), target_y, p_geom.width(), target_h)

    def show_panel(self) -> None:
        if self.mode == "bottom":
            self.sync_bottom_geometry()
        self.show()
        if self.mode in ("bottom", "floating"):
            self.raise_()

    def hide_panel(self) -> None:
        self.hide()
        self.unsetCursor()
        QTimer.singleShot(25, self.player_win._force_layout_sync)

    def detect_panel_resize_edges(self, global_pos: QPoint) -> Qt.Edge:
        if not self.isVisible():
            return Qt.Edge(0)

        m = self.RESIZE_MARGIN
        if self.mode == "right":
            top_left = self.mapToGlobal(QPoint(0, 0))
            panel_rect = QRect(top_left.x(), top_left.y(), self.width(), self.height())
            if panel_rect.adjusted(-m, 0, 0, 0).contains(global_pos):
                if abs(global_pos.x() - top_left.x()) <= m:
                    return Qt.Edge.LeftEdge
            return Qt.Edge(0)

        return detect_rect_resize_edges(
            self.frameGeometry(),
            global_pos,
            margin=m,
            allow_horizontal=self.mode in ("floating", "bottom"),
            allow_vertical=True,
        )

    def update_panel_cursor(self, edges: Qt.Edge) -> None:
        shape = cursor_shape_for_edges(edges)
        if shape is None:
            self.unsetCursor()
        else:
            self.setCursor(shape)

    def start_panel_interaction(self, global_pos: QPoint) -> bool:
        edges = self.detect_panel_resize_edges(global_pos)
        if edges:
            self._is_resizing = True
            self._resize_edges = edges
            self._resize_start_global = global_pos
            self._resize_start_geom = self.geometry()
            self._resize_start_dock_width = self.width()
            return True

        if self.mode in ("bottom", "floating"):
            local_pos = self.mapFromGlobal(global_pos)
            if 0 <= local_pos.y() <= self.header.height():
                if self.mode == "bottom":
                    self.mode = "floating"
                    self._update_mode_buttons_style()
                    if hasattr(self.player_win, "_schedule_save_settings"):
                        self.player_win._schedule_save_settings()
                self._is_dragging = True
                self._drag_pos = global_pos - self.frameGeometry().topLeft()
                return True

        return False

    def perform_panel_drag_or_resize(self, global_pos: QPoint) -> bool:
        if self._is_resizing:
            delta = global_pos - self._resize_start_global

            if self.mode == "right" and (self._resize_edges & Qt.Edge.LeftEdge):
                new_w = max(220, min(900, self._resize_start_dock_width - delta.x()))
                self.dock_width = new_w
                self.setFixedWidth(new_w)
                self.player_win._force_layout_sync()
                return True

            g = compute_resized_rect(
                self._resize_start_geom,
                self._resize_edges,
                delta,
                self.minimumWidth(),
                self.minimumHeight(),
            )
            self.setGeometry(g)
            if self.mode == "bottom":
                self.bottom_height = g.height()
            else:
                self.dock_width = g.width()
            return True

        if self._is_dragging:
            raw_tl = global_pos - self._drag_pos
            cand_rect = QRect(raw_tl.x(), raw_tl.y(), self.width(), self.height())
            targets = self.player_win._get_snap_target_rects(exclude_widget=self)
            snapped_tl = compute_magnetic_snap(cand_rect, targets, snap_dist=18)
            self.move(snapped_tl)
            return True

        return False

    def stop_panel_interaction(self) -> bool:
        if self._is_resizing or self._is_dragging:
            was_resizing = self._is_resizing
            self._is_resizing = False
            self._is_dragging = False
            self._resize_edges = Qt.Edge(0)
            self.unsetCursor()
            if was_resizing and hasattr(self.player_win, "_schedule_save_settings"):
                self.player_win._schedule_save_settings()
            return True
        return False

    def eventFilter(self, watched, event):
        if watched in (self, self.header):
            etype = event.type()
            if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                child = self.childAt(self.mapFromGlobal(event.globalPosition().toPoint()))
                if isinstance(child, QPushButton):
                    return False
                if self.start_panel_interaction(event.globalPosition().toPoint()):
                    event.accept()
                    return True
            elif etype == QEvent.Type.MouseMove:
                global_pos = event.globalPosition().toPoint()
                if self._is_dragging or self._is_resizing:
                    if self.perform_panel_drag_or_resize(global_pos):
                        event.accept()
                        return True
                else:
                    edges = self.detect_panel_resize_edges(global_pos)
                    self.update_panel_cursor(edges)
            elif etype == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                if self.stop_panel_interaction():
                    event.accept()
                    return True
        return super().eventFilter(watched, event)


class AnimatedGraphicsView(QGraphicsView):
    """QGraphicsView 기반 이미지 뷰어 (4대 전환 애니메이션 탑재)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scene_obj = QGraphicsScene(self)
        self.setScene(self.scene_obj)

        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)

        self.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setBackgroundBrush(QBrush(qcolor("--bg-inset")))

        self.back_item = QGraphicsPixmapItem()
        self.front_item = QGraphicsPixmapItem()
        self.back_item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.front_item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)

        self.back_item.setZValue(0)
        self.front_item.setZValue(1)

        self.scene_obj.addItem(self.back_item)
        self.scene_obj.addItem(self.front_item)

        self.current_raw_pixmap = None
        self.next_raw_pixmap = None
        self._cached_front_scaled = None
        self._cached_back_scaled = None

        self.transition_mode = 4
        self.is_animating = False
        self._movie: QMovie | None = None
        self.is_movie_active: bool = False

        self.anim = QVariantAnimation(self)
        self.anim.valueChanged.connect(self._on_anim_step)
        self.anim.finished.connect(self._on_anim_finished)

    def _stop_movie(self) -> None:
        if self._movie is not None:
            self._movie.stop()
            try:
                self._movie.frameChanged.disconnect(self._on_movie_frame)
            except (TypeError, RuntimeError):
                pass
            self._movie.setFileName("")
            self._movie.deleteLater()
            self._movie = None
        self.is_movie_active = False

    def _on_movie_frame(self, _frame_number: int = 0) -> None:
        if not self.is_movie_active or self._movie is None:
            return
        pix = self._movie.currentPixmap()
        if not pix.isNull():
            self.current_raw_pixmap = pix
            scaled = self._fit_pixmap_to_view(pix)
            self.front_item.setPixmap(scaled)
            self._center_item(self.front_item)

    def show_movie(self, gif_path: str, play_sound_callback=None) -> bool:
        self.anim.stop()
        self._stop_movie()

        movie = QMovie(gif_path, parent=self)
        if not gif_path or not movie.isValid():
            movie.setFileName("")
            movie.deleteLater()
            return False

        movie.frameChanged.connect(self._on_movie_frame)
        self.front_item.setPixmap(QPixmap())
        self.back_item.setPixmap(QPixmap())
        self._movie = movie
        self.is_movie_active = True
        self.is_animating = False
        self.current_raw_pixmap = None
        self.next_raw_pixmap = None
        self._reset_item_states()

        movie.start()
        self._on_movie_frame()
        if play_sound_callback:
            play_sound_callback()
        return True

    def set_movie_paused(self, paused: bool) -> None:
        if self._movie is not None:
            self._movie.setPaused(paused)

    def _fit_pixmap_to_view(self, raw_pixmap: QPixmap) -> QPixmap:
        if not raw_pixmap or raw_pixmap.isNull():
            return QPixmap()
        vw = max(10, self.viewport().width())
        vh = max(10, self.viewport().height())
        dpr = max(1.0, float(self.viewport().devicePixelRatioF()))
        scaled = raw_pixmap.scaled(
            max(10, int(round(vw * dpr))),
            max(10, int(round(vh * dpr))),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(dpr)
        return scaled

    def _reset_item_states(self) -> None:
        vw = max(1, self.viewport().width())
        vh = max(1, self.viewport().height())
        self.scene_obj.setSceneRect(0, 0, vw, vh)

        for item in (self.back_item, self.front_item):
            item.setOpacity(1.0)
            item.setScale(1.0)
            item.setTransform(QTransform())

        self._center_item(self.back_item)
        self._center_item(self.front_item)

    def _center_item(self, item: QGraphicsPixmapItem) -> None:
        pix = item.pixmap()
        if pix.isNull():
            return
        vw = max(1, self.viewport().width())
        vh = max(1, self.viewport().height())
        dpr = max(1.0, float(pix.devicePixelRatioF()))
        pw = pix.width() / dpr
        ph = pix.height() / dpr

        item.setTransformOriginPoint(pw / 2.0, ph / 2.0)
        item.setPos((vw - pw) / 2.0, (vh - ph) / 2.0)

    def _render_page_curl_frame(self, front_pix: QPixmap, back_pix: QPixmap, p: float) -> QPixmap:
        vw = max(10, self.viewport().width())
        vh = max(10, self.viewport().height())
        dpr = max(1.0, float(self.viewport().devicePixelRatioF()))

        canvas = QPixmap(max(10, int(round(vw * dpr))), max(10, int(round(vh * dpr))))
        canvas.setDevicePixelRatio(dpr)
        canvas.fill(qcolor("--bg-inset"))

        painter = QPainter(canvas)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )

        if back_pix and not back_pix.isNull():
            b_dpr = max(1.0, float(back_pix.devicePixelRatioF()))
            bw = back_pix.width() / b_dpr
            bh = back_pix.height() / b_dpr
            bx = (vw - bw) / 2.0
            by = (vh - bh) / 2.0
            painter.drawPixmap(QPointF(bx, by), back_pix)

        if not front_pix or front_pix.isNull():
            painter.end()
            return canvas

        f_dpr = max(1.0, float(front_pix.devicePixelRatioF()))
        fw = front_pix.width() / f_dpr
        fh = front_pix.height() / f_dpr
        fx = (vw - fw) / 2.0
        fy = (vh - fh) / 2.0

        dx = max(4.0, p * fw * 1.48)
        dy = max(4.0, p * fh * 1.38)

        e1 = QPointF(fw - dx, fh)
        e2 = QPointF(fw, fh - dy)

        page_rect_path = QPainterPath()
        page_rect_path.addRect(QRectF(0.0, 0.0, fw, fh))

        peeled_triangle = QPainterPath()
        peeled_triangle.moveTo(fw + 2.0, fh + 2.0)
        peeled_triangle.lineTo(e1.x(), e1.y())
        peeled_triangle.lineTo(e2.x(), e2.y())
        peeled_triangle.closeSubpath()

        remain_path = page_rect_path.subtracted(peeled_triangle)

        painter.save()
        painter.translate(fx, fy)

        painter.save()
        painter.setClipPath(remain_path)
        painter.drawPixmap(0, 0, front_pix)
        painter.restore()

        vx = e2.x() - e1.x()
        vy = e2.y() - e1.y()
        len_sq = vx * vx + vy * vy

        if len_sq > 1e-3:
            t_proj = (dx * vx) / len_sq
            proj_x = e1.x() + t_proj * vx
            proj_y = e1.y() + t_proj * vy

            cp_x = 2.0 * proj_x - fw
            cp_y = 2.0 * proj_y - fh
            c_prime = QPointF(cp_x, cp_y)

            fold_poly_path = QPainterPath()
            fold_poly_path.addPolygon(QPolygonF([c_prime, e1, e2]))
            visible_flap_path = fold_poly_path.intersected(page_rect_path)

            if not visible_flap_path.isEmpty():
                painter.save()
                painter.setClipPath(page_rect_path)
                shadow_grad = QLinearGradient(QPointF(proj_x, proj_y), QPointF(fw, fh))
                shadow_alpha = 0.63 * (1.0 - 0.5 * p)
                shadow_grad.setColorAt(0.0, qcolor("--shadow-alpha-heavy", alpha_override=shadow_alpha))
                shadow_grad.setColorAt(0.28, qcolor("--shadow-alpha-heavy", alpha_override=shadow_alpha * 0.35))
                shadow_grad.setColorAt(1.0, qcolor("--shadow-alpha-heavy", alpha_override=0.0))
                painter.fillPath(page_rect_path.subtracted(remain_path), QBrush(shadow_grad))
                painter.restore()

                curved_flap = QPainterPath()
                curved_flap.moveTo(e1)
                ctrl_pt1 = QPointF((e1.x() + cp_x) * 0.5 + vy * 0.05, (e1.y() + cp_y) * 0.5 - vx * 0.05)
                ctrl_pt2 = QPointF((e2.x() + cp_x) * 0.5 + vy * 0.05, (e2.y() + cp_y) * 0.5 - vx * 0.05)
                curved_flap.quadTo(ctrl_pt1, c_prime)
                curved_flap.quadTo(ctrl_pt2, e2)
                curved_flap.closeSubpath()

                clipped_curved_flap = curved_flap.intersected(page_rect_path)

                angle_deg = math.degrees(math.atan2(vy, vx))
                refl_transform = QTransform()
                refl_transform.translate(e1.x(), e1.y())
                refl_transform.rotate(angle_deg)
                refl_transform.scale(1.0, -1.0)
                refl_transform.rotate(-angle_deg)
                refl_transform.translate(-e1.x(), -e1.y())

                painter.save()
                painter.setClipPath(clipped_curved_flap)
                painter.setTransform(refl_transform, True)
                painter.drawPixmap(0, 0, front_pix)
                painter.restore()

                painter.save()
                flap_shade = QLinearGradient(c_prime, QPointF(proj_x, proj_y))
                flap_shade.setColorAt(0.0, qcolor("--shadow-alpha-heavy", alpha_override=0.29))
                flap_shade.setColorAt(0.55, qcolor("--text-primary", alpha_override=0.18))
                flap_shade.setColorAt(0.88, qcolor("--shadow-alpha-heavy", alpha_override=0.25))
                flap_shade.setColorAt(1.0, qcolor("--shadow-alpha-heavy", alpha_override=0.43))
                painter.fillPath(clipped_curved_flap, QBrush(flap_shade))

                pen = QPen(qcolor("--text-primary", alpha_override=0.50), 1.2)
                painter.setPen(pen)
                painter.drawPath(clipped_curved_flap)
                painter.restore()

        painter.restore()
        painter.end()
        return canvas

    def show_image(self, new_pixmap: QPixmap, play_sound_callback=None, force: bool = False) -> bool:
        if new_pixmap is None or new_pixmap.isNull():
            return False

        if self.is_animating:
            if force:
                self.anim.stop()
                if self.next_raw_pixmap is not None:
                    self.current_raw_pixmap = self.next_raw_pixmap
                    self.next_raw_pixmap = None
                self.is_animating = False
            else:
                return False

        self._stop_movie()

        if (
            self.current_raw_pixmap is None
            or self.transition_mode == 1
            or not MOTION_ENABLED
            or ms_int("--motion-optic") <= 0
        ):
            if self.current_raw_pixmap is not None and play_sound_callback:
                play_sound_callback()
            self.current_raw_pixmap = new_pixmap
            self._reset_item_states()
            self.front_item.setPixmap(self._fit_pixmap_to_view(self.current_raw_pixmap))
            self._center_item(self.front_item)
            self.back_item.setPixmap(QPixmap())
            return True

        self.is_animating = True
        if play_sound_callback:
            play_sound_callback()

        self.next_raw_pixmap = new_pixmap
        self._reset_item_states()

        self._cached_front_scaled = self._fit_pixmap_to_view(self.current_raw_pixmap)
        self._cached_back_scaled = self._fit_pixmap_to_view(self.next_raw_pixmap)

        self.front_item.setPixmap(self._cached_front_scaled)
        self.back_item.setPixmap(self._cached_back_scaled)
        self._center_item(self.front_item)
        self._center_item(self.back_item)

        self.anim.stop()
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)

        optic_ms = ms_int("--motion-optic")
        if self.transition_mode == 2:
            self.anim.setDuration(optic_ms)
            self.anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
            self.back_item.setOpacity(1.0)
            self.front_item.setOpacity(1.0)
        elif self.transition_mode == 3:
            self.anim.setDuration(int(round(optic_ms * 1.3)))
            self.anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
            self.back_item.setOpacity(0.0)
            self.front_item.setOpacity(1.0)
        elif self.transition_mode == 4:
            self.anim.setDuration(int(round(optic_ms * 1.6)))
            self.anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
            self.back_item.setOpacity(0.0)
            self.front_item.setOpacity(1.0)
            self.front_item.setPos(0, 0)

        self.anim.start()
        return True

    def _on_anim_step(self, progress: float) -> None:
        p = float(progress)
        if self.transition_mode == 2:
            self.front_item.setOpacity(1.0 - p)
        elif self.transition_mode == 3:
            if p < 0.5:
                t = p * 2.0
                scale = 1.0 - (0.28 * t)
                self.front_item.setScale(scale)
                self.front_item.setOpacity(1.0 - (0.3 * t))
                self.back_item.setOpacity(0.0)
            else:
                t = (p - 0.5) * 2.0
                self.front_item.setOpacity(0.0)
                scale = 0.72 + (0.28 * t)
                self.back_item.setScale(scale)
                self.back_item.setOpacity(t)
        elif self.transition_mode == 4:
            curled_frame = self._render_page_curl_frame(
                self._cached_front_scaled, self._cached_back_scaled, p
            )
            self.front_item.setPos(0, 0)
            self.front_item.setPixmap(curled_frame)

    def _on_anim_finished(self) -> None:
        if self.next_raw_pixmap is not None:
            self.current_raw_pixmap = self.next_raw_pixmap
            self.next_raw_pixmap = None
        self._reset_item_states()
        if self.current_raw_pixmap is not None:
            self.front_item.setPixmap(self._fit_pixmap_to_view(self.current_raw_pixmap))
            self._center_item(self.front_item)
        self.back_item.setPixmap(QPixmap())
        self.is_animating = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh_scale_on_resize()

    def refresh_scale_on_resize(self) -> None:
        if self.is_animating:
            return
        self._reset_item_states()
        if self.is_movie_active and self._movie is not None:
            self._on_movie_frame()
            return
        if self.current_raw_pixmap and not self.current_raw_pixmap.isNull():
            self.front_item.setPixmap(self._fit_pixmap_to_view(self.current_raw_pixmap))
            self._center_item(self.front_item)

    def clear_view(self) -> None:
        self._stop_movie()
        self.anim.stop()
        self.is_animating = False
        self.current_raw_pixmap = None
        self.next_raw_pixmap = None
        self.front_item.setPixmap(QPixmap())
        self.back_item.setPixmap(QPixmap())
