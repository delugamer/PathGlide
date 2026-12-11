import sys
import math
import time
import threading
import pyautogui
from pynput import keyboard, mouse
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QSlider, QCheckBox, QMessageBox,
    QGraphicsDropShadowEffect
)
from PySide6.QtCore import Qt, QPoint, QPointF, QTimer, Signal, QObject
from PySide6.QtGui import QPainter, QPen, QColor, QBrush, QPainterPath

pyautogui.PAUSE = 0


class WorkerSignals(QObject):
    finished = Signal()
    progress = Signal(int)
    esc_pressed = Signal()
    record_stopped = Signal(int)


class OverlayCanvas(QWidget):
    """Capa transparente que cubre la pantalla (excepto la barra de tareas)."""
    def __init__(self, parent_panel):
        super().__init__()
        self.parent_panel = parent_panel
        # Cada elemento en self.nodes es un dict:
        # {'pos': QPointF, 'is_curve': bool, 'ctrl': QPointF | None}
        self.nodes = []
        self.recorded_events = []  # [(t_delta, x, y, action)]
        self.current_target_idx = -1
        self.pulse_phase = 0.0
        self.is_active = False

        # Estados de edición con Shift
        self.dragging_node_idx = None
        self.dragging_ctrl_idx = None

        self.setWindowFlags(
            Qt.FramelessWindowHint |
            Qt.WindowStaysOnTopHint |
            Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setCursor(Qt.CrossCursor)

        screen_geo = QApplication.primaryScreen().availableGeometry()
        self.setGeometry(screen_geo)

        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self.update_animation)
        self.anim_timer.start(16)

    def update_animation(self):
        if self.is_active or self.nodes or self.recorded_events:
            self.pulse_phase = (self.pulse_phase + 0.12) % (2 * math.pi)
            self.update()

    def set_line_mode(self, enabled: bool):
        self.is_active = enabled
        if enabled:
            screen_geo = QApplication.primaryScreen().availableGeometry()
            self.setGeometry(screen_geo)
            self.show()
            self.raise_()
            self.parent_panel.raise_()
        else:
            self.hide()

    def _find_handle_at(self, pos: QPointF, radius=14.0):
        # Prioridad a los puntos de control de curva (naranjas)
        for i, node in enumerate(self.nodes):
            if node['is_curve'] and node['ctrl'] is not None:
                if math.hypot(pos.x() - node['ctrl'].x(), pos.y() - node['ctrl'].y()) <= radius:
                    return None, i
        # Buscar nodos principales
        for i, node in enumerate(self.nodes):
            if math.hypot(pos.x() - node['pos'].x(), pos.y() - node['pos'].y()) <= radius:
                return i, None
        return None, None

    def mousePressEvent(self, event):
        if not self.is_active or self.parent_panel.chk_record_mode.isChecked():
            return

        pos = event.position()
        modifiers = QApplication.keyboardModifiers()

        if event.button() == Qt.LeftButton:
            # Shift + Clic: agarrar punto o control de curva para moverlo
            if modifiers & Qt.ShiftModifier:
                n_idx, c_idx = self._find_handle_at(pos)
                self.dragging_node_idx = n_idx
                self.dragging_ctrl_idx = c_idx
                return

            # Alt + Clic: crear curva hacia este nuevo punto desde el anterior
            if (modifiers & Qt.AltModifier) and len(self.nodes) >= 1:
                prev_pos = self.nodes[-1]['pos']
                mid = QPointF((prev_pos.x() + pos.x()) / 2, (prev_pos.y() + pos.y()) / 2)
                # Desplazar el punto de control perpendicularmente para que la curva se note al instante
                dx = pos.x() - prev_pos.x()
                dy = pos.y() - prev_pos.y()
                ctrl = QPointF(mid.x() - dy * 0.25, mid.y() + dx * 0.25)
                self.nodes.append({'pos': pos, 'is_curve': True, 'ctrl': ctrl})
            else:
                self.nodes.append({'pos': pos, 'is_curve': False, 'ctrl': None})

            self.parent_panel.update_status()
            self.update()

        elif event.button() == Qt.RightButton and self.nodes:
            self.nodes.pop()
            self.parent_panel.update_status()
            self.update()

    def mouseMoveEvent(self, event):
        if not self.is_active:
            return
        pos = event.position()
        if self.dragging_node_idx is not None:
            self.nodes[self.dragging_node_idx]['pos'] = pos
            self.update()
        elif self.dragging_ctrl_idx is not None:
            self.nodes[self.dragging_ctrl_idx]['ctrl'] = pos
            self.update()

    def mouseReleaseEvent(self, event):
        self.dragging_node_idx = None
        self.dragging_ctrl_idx = None

    def get_sampled_points(self, samples_per_curve=20):
        """Convierte nodos rectos y curvas Bézier en una lista fina de coordenadas."""
        if not self.nodes:
            return []
        result = [self.nodes[0]['pos']]
        for i in range(1, len(self.nodes)):
            p0 = self.nodes[i - 1]['pos']
            node = self.nodes[i]
            p2 = node['pos']
            if node['is_curve'] and node['ctrl'] is not None:
                p1 = node['ctrl']
                for step in range(1, samples_per_curve + 1):
                    t = step / samples_per_curve
                    mt = 1 - t
                    x = (mt ** 2) * p0.x() + 2 * mt * t * p1.x() + (t ** 2) * p2.x()
                    y = (mt ** 2) * p0.y() + 2 * mt * t * p1.y() + (t ** 2) * p2.y()
                    result.append(QPointF(x, y))
            else:
                result.append(p2)
        return result

    def paintEvent(self, event):
        if not self.is_active:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        # Fondo translúcido para bloquear clics en escritorio
        painter.fillRect(self.rect(), QColor(15, 18, 28, 85))

        # Borde neón indicador
        painter.setPen(QPen(QColor(0, 229, 255, 130), 2))
        painter.drawRect(self.rect().adjusted(1, 1, -1, -1))

        # Dibujar trazo grabado si estamos en modo grabación
        if self.parent_panel.chk_record_mode.isChecked():
            if len(self.recorded_events) > 1:
                rec_path = QPainterPath()
                offset = self.pos()
                first = self.recorded_events[0]
                rec_path.moveTo(first[1] - offset.x(), first[2] - offset.y())
                for ev in self.recorded_events[1:]:
                    rec_path.lineTo(ev[1] - offset.x(), ev[2] - offset.y())
                painter.setPen(QPen(QColor(255, 64, 129, 210), 3, Qt.SolidLine, Qt.RoundCap))
                painter.drawPath(rec_path)
            return

        if not self.nodes:
            return

        # Construir QPainterPath con líneas y curvas cuadráticas
        path = QPainterPath()
        path.moveTo(self.nodes[0]['pos'])
        for i in range(1, len(self.nodes)):
            node = self.nodes[i]
            if node['is_curve'] and node['ctrl'] is not None:
                path.quadTo(node['ctrl'], node['pos'])
            else:
                path.lineTo(node['pos'])

        if len(self.nodes) > 1:
            painter.setPen(QPen(QColor(0, 229, 255, 55), 8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(path)
            painter.setPen(QPen(QColor(0, 229, 255, 235), 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(path)

        # Dibujar puntos y manejadores de curva
        pulse_radius = 4 * math.sin(self.pulse_phase)
        for i, node in enumerate(self.nodes):
            pt = node['pos']
            is_current = (i == self.current_target_idx)
            base_color = QColor(255, 64, 129) if is_current else QColor(0, 229, 255)

            # Si es curva, dibujar líneas guía y nodo de control naranja
            if node['is_curve'] and node['ctrl'] is not None and i > 0:
                ctrl = node['ctrl']
                guide_pen = QPen(QColor(255, 171, 64, 150), 1.5, Qt.DashLine)
                painter.setPen(guide_pen)
                painter.drawLine(self.nodes[i - 1]['pos'], ctrl)
                painter.drawLine(ctrl, pt)

                painter.setBrush(QBrush(QColor(255, 171, 64)))
                painter.setPen(QPen(QColor(255, 255, 255), 1.5))
                painter.drawEllipse(ctrl, 5, 5)

            # Halo pulsante del nodo principal
            halo_color = QColor(base_color)
            halo_color.setAlpha(70)
            painter.setBrush(QBrush(halo_color))
            painter.setPen(Qt.NoPen)
            r = (14 if is_current else 10) + pulse_radius
            painter.drawEllipse(pt, r, r)

            painter.setBrush(QBrush(QColor(255, 255, 255)))
            painter.setPen(QPen(base_color, 2.5))
            painter.drawEllipse(pt, 6, 6)

            painter.setPen(QColor(255, 255, 255))
            painter.drawText(pt.toPoint() + QPoint(10, -10), str(i + 1))


class ControlPanel(QWidget):
    """Panel flotante de control para PathGlide."""
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

        self.is_running = False
        self.is_recording = False
        self.stop_event = threading.Event()
        self.drag_pos = None
        self.mouse_listener = None

        self.signals = WorkerSignals()
        self.signals.finished.connect(self.on_execution_finished)
        self.signals.progress.connect(self.on_progress_update)
        self.signals.esc_pressed.connect(self.handle_global_esc)
        self.signals.record_stopped.connect(self.on_record_finished)

        self.canvas = OverlayCanvas(self)
        self.init_ui()
        self.setup_global_hotkey()

    def _create_setting_row(self, checkbox_text: str, tooltip_info: str):
        row = QHBoxLayout()
        row.setSpacing(6)
        chk = QCheckBox(checkbox_text)
        row.addWidget(chk)
        row.addStretch()

        btn_info = QPushButton("?")
        btn_info.setFixedSize(22, 22)
        btn_info.setToolTip(tooltip_info)
        btn_info.setStyleSheet("""
            QPushButton {
                padding: 0;
                border-radius: 11px;
                font-size: 11px;
                font-weight: bold;
                background-color: rgba(0, 229, 255, 30);
                border: 1px solid rgba(0, 229, 255, 110);
                color: #00E5FF;
            }
            QPushButton:hover {
                background-color: #00E5FF;
                color: #0B0F19;
            }
        """)
        btn_info.clicked.connect(lambda: QMessageBox.information(self, checkbox_text, tooltip_info))
        row.addWidget(btn_info)
        return row, chk

    def init_ui(self):
        self.setFixedWidth(340)
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(12, 12, 12, 12)

        self.container = QWidget()
        self.container.setObjectName("Container")
        self.container.setStyleSheet("""
            #Container {
                background-color: rgba(22, 25, 37, 242);
                border: 1px solid rgba(0, 229, 255, 95);
                border-radius: 16px;
            }
            QLabel {
                color: #E2E8F0;
                font-family: 'Segoe UI', sans-serif;
            }
            QCheckBox {
                color: #E2E8F0;
                font-family: 'Segoe UI', sans-serif;
                font-size: 12px;
                spacing: 8px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
                border-radius: 4px;
                border: 1px solid rgba(0, 229, 255, 130);
                background: rgba(255, 255, 255, 15);
            }
            QCheckBox::indicator:checked {
                background: #00E5FF;
                border: 1px solid #00E5FF;
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 15);
                color: #FFFFFF;
                border: 1px solid rgba(255, 255, 255, 25);
                border-radius: 8px;
                padding: 8px 12px;
                font-family: 'Segoe UI', sans-serif;
                font-weight: 600;
                font-size: 12px;
            }
            QPushButton:hover {
                background-color: rgba(0, 229, 255, 45);
                border: 1px solid #00E5FF;
            }
            QPushButton#PrimaryBtn {
                background-color: #00B8D4;
                color: #0B0F19;
                border: none;
            }
            QPushButton#PrimaryBtn:hover {
                background-color: #00E5FF;
            }
            QPushButton#StopBtn {
                background-color: #FF4081;
                color: #FFFFFF;
                border: none;
            }
            QSlider::groove:horizontal {
                height: 6px;
                background: rgba(255, 255, 255, 30);
                border-radius: 3px;
            }
            QSlider::handle:horizontal {
                background: #00E5FF;
                width: 14px;
                height: 14px;
                margin: -4px 0;
                border-radius: 7px;
            }
        """)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(25)
        shadow.setColor(QColor(0, 0, 0, 160))
        shadow.setOffset(0, 8)
        self.container.setGraphicsEffect(shadow)

        layout = QVBoxLayout(self.container)
        layout.setSpacing(10)
        layout.setContentsMargins(16, 14, 16, 16)

        # Cabecera
        header = QHBoxLayout()
        title = QLabel("✦ PathGlide")
        title.setStyleSheet("font-size: 16px; font-weight: bold; color: #00E5FF;")
        header.addWidget(title)
        header.addStretch()

        btn_close = QPushButton("✕")
        btn_close.setFixedSize(26, 26)
        btn_close.setStyleSheet("padding: 0; border-radius: 13px; background: rgba(255, 64, 129, 45);")
        btn_close.clicked.connect(self.close_app)
        header.addWidget(btn_close)
        layout.addLayout(header)

        # Estado
        self.lbl_status = QLabel("Modo Línea: Inactivo • Puntos: 0")
        self.lbl_status.setStyleSheet("font-size: 12px; color: #94A3B8;")
        layout.addWidget(self.lbl_status)

        # Botón Modo Línea
        self.btn_mode = QPushButton("Activar Modo Línea")
        self.btn_mode.setCheckable(True)
        self.btn_mode.clicked.connect(self.toggle_line_mode)
        layout.addWidget(self.btn_mode)

        # --- Configuraciones con botón de información ---
        row1, self.chk_click_start = self._create_setting_row(
            "Clic al iniciar",
            "Hace un clic izquierdo automático en el primer punto justo al comenzar el recorrido."
        )
        layout.addLayout(row1)

        row2, self.chk_alt_curve = self._create_setting_row(
            "Alt + Clic: Crear curva",
            "Mantén ALT y haz clic para crear una curva suave entre el punto anterior y el nuevo. Arrastra el punto naranja con Shift para moldearla."
        )
        self.chk_alt_curve.setChecked(True)
        self.chk_alt_curve.setEnabled(False)
        layout.addLayout(row2)

        row3, self.chk_shift_move = self._create_setting_row(
            "Shift + Arrastrar: Mover",
            "Mantén SHIFT presionado y arrastra con clic izquierdo cualquier punto azul o nodo naranja para cambiar su posición."
        )
        self.chk_shift_move.setChecked(True)
        self.chk_shift_move.setEnabled(False)
        layout.addLayout(row3)

        row4, self.chk_record_mode = self._create_setting_row(
            "Modo Grabar ratón",
            "Graba en tiempo real todo el movimiento y clics de tu ratón en lugar de trazar líneas por puntos, para luego reproducirlo."
        )
        self.chk_record_mode.toggled.connect(self.on_record_mode_toggled)
        layout.addLayout(row4)

        # Control de velocidad
        speed_layout = QHBoxLayout()
        self.lbl_speed = QLabel("Velocidad: Media")
        self.lbl_speed.setStyleSheet("font-size: 12px;")
        speed_layout.addWidget(self.lbl_speed)

        self.slider_speed = QSlider(Qt.Horizontal)
        self.slider_speed.setRange(1, 10)
        self.slider_speed.setValue(5)
        self.slider_speed.valueChanged.connect(self.update_speed_label)
        speed_layout.addWidget(self.slider_speed)
        layout.addLayout(speed_layout)

        # Botones principales
        actions = QHBoxLayout()
        self.btn_clear = QPushButton("Limpiar")
        self.btn_clear.clicked.connect(self.clear_all)
        actions.addWidget(self.btn_clear)

        self.btn_record = QPushButton("● Grabar")
        self.btn_record.setVisible(False)
        self.btn_record.clicked.connect(self.toggle_recording)
        actions.addWidget(self.btn_record)

        self.btn_start = QPushButton("▶ Iniciar")
        self.btn_start.setObjectName("PrimaryBtn")
        self.btn_start.clicked.connect(self.toggle_execution)
        actions.addWidget(self.btn_start)
        layout.addLayout(actions)

        hint = QLabel("ESC en cualquier momento para detener o salir")
        hint.setStyleSheet("font-size: 11px; color: #64748B;")
        hint.setAlignment(Qt.AlignCenter)
        layout.addWidget(hint)

        main_layout.addWidget(self.container)

        screen_geo = QApplication.primaryScreen().availableGeometry()
        self.move(screen_geo.width() - self.width() - 24, 24)

    def update_speed_label(self, val):
        labels = {1: "Muy Lenta", 3: "Lenta", 5: "Media", 8: "Rápida", 10: "Turbo"}
        closest = min(labels.keys(), key=lambda k: abs(k - val))
        self.lbl_speed.setText(f"Velocidad: {labels[closest]}")

    def update_status(self):
        if self.chk_record_mode.isChecked():
            rec_state = "Grabando..." if self.is_recording else f"Eventos: {len(self.canvas.recorded_events)}"
            self.lbl_status.setText(f"Modo Grabar • {rec_state}")
        else:
            state = "Activo" if self.btn_mode.isChecked() else "Inactivo"
            self.lbl_status.setText(f"Modo Línea: {state} • Puntos: {len(self.canvas.nodes)}")

    def on_record_mode_toggled(self, checked):
        self.btn_record.setVisible(checked)
        self.btn_mode.setEnabled(not checked)
        if checked and self.btn_mode.isChecked():
            self.btn_mode.setChecked(False)
            self.toggle_line_mode()
        self.update_status()

    def toggle_line_mode(self):
        active = self.btn_mode.isChecked()
        self.btn_mode.setText("Salir Modo Línea (ESC)" if active else "Activar Modo Línea")
        self.canvas.set_line_mode(active)
        self.update_status()

    def clear_all(self):
        self.canvas.nodes.clear()
        self.canvas.recorded_events.clear()
        self.canvas.current_target_idx = -1
        self.canvas.update()
        self.update_status()

    # --- Grabación de ratón en tiempo real ---
    def toggle_recording(self):
        if self.is_recording:
            self.stop_recording()
        else:
            self.start_recording()

    def start_recording(self):
        self.is_recording = True
        self.canvas.recorded_events.clear()
        self.btn_record.setText("■ Parar (ESC)")
        self.btn_record.setObjectName("StopBtn")
        self.btn_record.setStyle(self.btn_record.style())
        self.update_status()

        start_t = time.perf_counter()

        def on_move(x, y):
            if self.is_recording:
                self.canvas.recorded_events.append((time.perf_counter() - start_t, x, y, "move"))

        def on_click(x, y, button, pressed):
            if self.is_recording and button == mouse.Button.left:
                # Ignorar clics dentro del propio panel de control
                panel_geo = self.frameGeometry()
                if panel_geo.contains(int(x), int(y)):
                    return
                act = "down" if pressed else "up"
                self.canvas.recorded_events.append((time.perf_counter() - start_t, x, y, act))

        self.mouse_listener = mouse.Listener(on_move=on_move, on_click=on_click)
        self.mouse_listener.start()

    def stop_recording(self):
        if not self.is_recording:
            return
        self.is_recording = False
        if self.mouse_listener:
            self.mouse_listener.stop()
            self.mouse_listener = None
        self.signals.record_stopped.emit(len(self.canvas.recorded_events))

    def on_record_finished(self, count):
        self.btn_record.setText("● Grabar")
        self.btn_record.setObjectName("")
        self.btn_record.setStyle(self.btn_record.style())
        self.update_status()

    # --- Ejecución del recorrido ---
    def toggle_execution(self):
        if self.is_running:
            self.stop_event.set()
            return

        is_rec_mode = self.chk_record_mode.isChecked()
        if is_rec_mode and len(self.canvas.recorded_events) < 2:
            self.lbl_status.setText("⚠ Graba un movimiento primero")
            return
        if not is_rec_mode and len(self.canvas.nodes) < 2:
            self.lbl_status.setText("⚠ Traza al menos 2 puntos primero")
            return

        self.is_running = True
        self.stop_event.clear()
        self.btn_start.setText("■ Detener (ESC)")
        self.btn_start.setObjectName("StopBtn")
        self.btn_start.setStyle(self.btn_start.style())

        # Permitir que los clics reales atraviesen la capa visual durante la reproducción
        self.canvas.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        if is_rec_mode:
            events_copy = list(self.canvas.recorded_events)
            speed_mult = self.slider_speed.value() / 5.0
            threading.Thread(
                target=self.run_recorded_path,
                args=(events_copy, speed_mult),
                daemon=True
            ).start()
        else:
            offset = self.canvas.pos()
            sampled = self.canvas.get_sampled_points(samples_per_curve=18)
            global_points = [(pt.x() + offset.x(), pt.y() + offset.y()) for pt in sampled]
            total_duration = max(0.2, (11 - self.slider_speed.value()) * 0.25)
            click_on_start = self.chk_click_start.isChecked()

            threading.Thread(
                target=self.run_node_path,
                args=(global_points, total_duration, click_on_start),
                daemon=True
            ).start()

    def run_node_path(self, points, segment_duration, click_on_start):
        step_delay = segment_duration / max(1, len(points) / 4)
        for idx, (x, y) in enumerate(points):
            if self.stop_event.is_set():
                break
            pyautogui.moveTo(x, y, duration=min(0.08, step_delay))
            if idx == 0 and click_on_start:
                pyautogui.click()
        self.signals.finished.emit()

    def run_recorded_path(self, events, speed_mult):
        prev_t = 0.0
        for t, x, y, action in events:
            if self.stop_event.is_set():
                break
            wait = max(0.0, (t - prev_t) / speed_mult)
            if wait > 0:
                time.sleep(wait)
            prev_t = t

            if action == "move":
                pyautogui.moveTo(x, y)
            elif action == "down":
                pyautogui.mouseDown(x, y)
            elif action == "up":
                pyautogui.mouseUp(x, y)
        self.signals.finished.emit()

    def on_progress_update(self, idx):
        self.canvas.current_target_idx = idx
        self.canvas.update()

    def on_execution_finished(self):
        self.is_running = False
        self.canvas.current_target_idx = -1
        self.canvas.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.canvas.update()

        self.btn_start.setText("▶ Iniciar")
        self.btn_start.setObjectName("PrimaryBtn")
        self.btn_start.setStyle(self.btn_start.style())

    # --- Tecla ESC global ---
    def setup_global_hotkey(self):
        def on_press(key):
            if key == keyboard.Key.esc:
                self.signals.esc_pressed.emit()

        self.listener = keyboard.Listener(on_press=on_press)
        self.listener.start()

    def handle_global_esc(self):
        if self.is_running:
            self.stop_event.set()
        elif self.is_recording:
            self.stop_recording()
        elif self.btn_mode.isChecked():
            self.btn_mode.setChecked(False)
            self.toggle_line_mode()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.handle_global_esc()

    # Arrastre de la ventana flotante
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self.drag_pos is not None and event.buttons() == Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self.drag_pos)

    def mouseReleaseEvent(self, event):
        self.drag_pos = None

    def close_app(self):
        self.stop_event.set()
        self.stop_recording()
        self.canvas.close()
        QApplication.quit()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    panel = ControlPanel()
    panel.show()
    sys.exit(app.exec())
