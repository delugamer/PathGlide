import sys
import math
import time
import threading
import pyautogui
from pynput import keyboard
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QSlider, QGraphicsDropShadowEffect
)
from PySide6.QtCore import Qt, QPoint, QTimer, Signal, QObject
from PySide6.QtGui import QPainter, QPen, QColor, QBrush, QPainterPath

# Desactivar el failsafe de esquina si se desea, aunque ESC detendrá todo
pyautogui.PAUSE = 0


class WorkerSignals(QObject):
    finished = Signal()
    progress = Signal(int)


class OverlayCanvas(QWidget):
    """Capa transparente que cubre la pantalla (excepto la barra de tareas) en Modo Línea."""
    def __init__(self, parent_panel):
        super().__init__()
        self.parent_panel = parent_panel
        self.points = []
        self.current_target_idx = -1
        self.pulse_phase = 0.0
        self.is_active = False

        # Configuración de ventana sin bordes, siempre arriba, sin bloquear la taskbar
        self.setWindowFlags(
            Qt.FramelessWindowHint |
            Qt.WindowStaysOnTopHint |
            Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setCursor(Qt.CrossCursor)

        # Ajustar geometría solo al área disponible (excluye la barra de tareas de Windows)
        screen_geo = QApplication.primaryScreen().availableGeometry()
        self.setGeometry(screen_geo)

        # Temporizador para animaciones fluidas (60 FPS)
        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self.update_animation)
        self.anim_timer.start(16)

    def update_animation(self):
        if self.is_active or self.points:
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

    def mousePressEvent(self, event):
        if not self.is_active:
            return
        if event.button() == Qt.LeftButton:
            self.points.append(event.position().toPoint())
            self.parent_panel.update_point_count(len(self.points))
            self.update()
        elif event.button() == Qt.RightButton and self.points:
            # Clic derecho borra el último punto
            self.points.pop()
            self.parent_panel.update_point_count(len(self.points))
            self.update()

    def paintEvent(self, event):
        if not self.is_active:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        # Fondo sutilmente oscurecido para indicar que el "Modo Línea" está bloqueando clics
        painter.fillRect(self.rect(), QColor(15, 18, 28, 85))

        # Dibujar borde neón sutil alrededor del área activa
        border_pen = QPen(QColor(0, 229, 255, 120), 2)
        painter.setPen(border_pen)
        painter.drawRect(self.rect().adjusted(1, 1, -1, -1))

        if not self.points:
            return

        # Dibujar líneas conectando los puntos
        if len(self.points) > 1:
            path = QPainterPath()
            path.moveTo(self.points[0])
            for pt in self.points[1:]:
                path.lineTo(pt)

            # Resplandor exterior de la línea
            glow_pen = QPen(QColor(0, 229, 255, 60), 8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(glow_pen)
            painter.drawPath(path)

            # Línea principal brillante
            main_pen = QPen(QColor(0, 229, 255, 230), 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(main_pen)
            painter.drawPath(path)

        # Dibujar nodos (puntos) con animación de pulso
        pulse_radius = 4 * math.sin(self.pulse_phase)
        for i, pt in enumerate(self.points):
            is_current = (i == self.current_target_idx)
            base_color = QColor(255, 64, 129) if is_current else QColor(0, 229, 255)

            # Halo animado
            halo_color = QColor(base_color)
            halo_color.setAlpha(70)
            painter.setBrush(QBrush(halo_color))
            painter.setPen(Qt.NoPen)
            r = (14 if is_current else 10) + pulse_radius
            painter.drawEllipse(pt, r, r)

            # Centro del punto
            painter.setBrush(QBrush(QColor(255, 255, 255)))
            painter.setPen(QPen(base_color, 2.5))
            painter.drawEllipse(pt, 6, 6)

            # Número de orden
            painter.setPen(QColor(255, 255, 255))
            painter.drawText(pt + QPoint(10, -10), str(i + 1))


class ControlPanel(QWidget):
    """Panel flotante moderno para controlar PathGlide."""
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

        self.is_running = False
        self.stop_event = threading.Event()
        self.drag_pos = None

        self.signals = WorkerSignals()
        self.signals.finished.connect(self.on_execution_finished)
        self.signals.progress.connect(self.on_progress_update)

        self.canvas = OverlayCanvas(self)
        self.init_ui()
        self.setup_global_hotkey()

    def init_ui(self):
        self.setFixedWidth(320)
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(12, 12, 12, 12)

        # Contenedor principal con estilo Glassmorphism oscuro
        self.container = QWidget()
        self.container.setObjectName("Container")
        self.container.setStyleSheet("""
            #Container {
                background-color: rgba(22, 25, 37, 240);
                border: 1px solid rgba(0, 229, 255, 90);
                border-radius: 16px;
            }
            QLabel {
                color: #E2E8F0;
                font-family: 'Segoe UI', sans-serif;
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 15);
                color: #FFFFFF;
                border: 1px solid rgba(255, 255, 255, 25);
                border-radius: 8px;
                padding: 8px 12px;
                font-family: 'Segoe UI', sans-serif;
                font-weight: 600;
                font-size: 13px;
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
        layout.setSpacing(12)
        layout.setContentsMargins(16, 14, 16, 16)

        # Barra superior (Título + Cerrar)
        header = QHBoxLayout()
        title = QLabel("✦ PathGlide")
        title.setStyleSheet("font-size: 16px; font-weight: bold; color: #00E5FF;")
        header.addWidget(title)
        header.addStretch()

        btn_close = QPushButton("✕")
        btn_close.setFixedSize(28, 28)
        btn_close.setStyleSheet("padding: 0; border-radius: 14px; background: rgba(255, 64, 129, 40);")
        btn_close.clicked.connect(self.close_app)
        header.addWidget(btn_close)
        layout.addLayout(header)

        # Estado y contador de puntos
        self.lbl_status = QLabel("Modo Línea: Inactivo • Puntos: 0")
        self.lbl_status.setStyleSheet("font-size: 12px; color: #94A3B8;")
        layout.addWidget(self.lbl_status)

        # Botón Toggle Modo Línea
        self.btn_mode = QPushButton("Activar Modo Línea")
        self.btn_mode.setCheckable(True)
        self.btn_mode.clicked.connect(self.toggle_line_mode)
        layout.addWidget(self.btn_mode)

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

        # Botones de acción (Limpiar e Iniciar)
        actions = QHBoxLayout()
        self.btn_clear = QPushButton("Limpiar")
        self.btn_clear.clicked.connect(self.clear_points)
        actions.addWidget(self.btn_clear)

        self.btn_start = QPushButton("▶ Iniciar Patrón")
        self.btn_start.setObjectName("PrimaryBtn")
        self.btn_start.clicked.connect(self.toggle_execution)
        actions.addWidget(self.btn_start)
        layout.addLayout(actions)

        hint = QLabel("Clic izq: añadir • Clic der: deshacer • ESC: parar")
        hint.setStyleSheet("font-size: 11px; color: #64748B;")
        hint.setAlignment(Qt.AlignCenter)
        layout.addWidget(hint)

        main_layout.addWidget(self.container)

        # Posicionar arriba a la derecha al iniciar
        screen_geo = QApplication.primaryScreen().availableGeometry()
        self.move(screen_geo.width() - self.width() - 24, 24)

    def update_speed_label(self, val):
        labels = {1: "Muy Lenta", 3: "Lenta", 5: "Media", 8: "Rápida", 10: "Turbo"}
        closest = min(labels.keys(), key=lambda k: abs(k - val))
        self.lbl_speed.setText(f"Velocidad: {labels[closest]}")

    def update_point_count(self, count):
        state = "Activo" if self.btn_mode.isChecked() else "Inactivo"
        self.lbl_status.setText(f"Modo Línea: {state} • Puntos: {count}")

    def toggle_line_mode(self):
        active = self.btn_mode.isChecked()
        self.btn_mode.setText("Desactivar Modo Línea" if active else "Activar Modo Línea")
        self.canvas.set_line_mode(active)
        self.update_point_count(len(self.canvas.points))

    def clear_points(self):
        self.canvas.points.clear()
        self.canvas.current_target_idx = -1
        self.canvas.update()
        self.update_point_count(0)

    def toggle_execution(self):
        if self.is_running:
            self.stop_event.set()
            return

        if len(self.canvas.points) < 2:
            self.lbl_status.setText("⚠ Traza al menos 2 puntos primero")
            return

        self.is_running = True
        self.stop_event.clear()
        self.btn_start.setText("■ Detener (ESC)")
        self.btn_start.setObjectName("StopBtn")
        self.btn_start.setStyle(self.btn_start.style())

        # Ocultar temporalmente el bloqueo de clics si se desea que el ratón interactúe,
        # o mantener la estela visual pasando clics a través del overlay
        self.canvas.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        # Convertir puntos locales del canvas a coordenadas globales de pantalla
        offset = self.canvas.pos()
        global_points = [(pt.x() + offset.x(), pt.y() + offset.y()) for pt in self.canvas.points]
        duration = max(0.08, (11 - self.slider_speed.value()) * 0.12)

        threading.Thread(
            target=self.run_mouse_path,
            args=(global_points, duration),
            daemon=True
        ).start()

    def run_mouse_path(self, points, segment_duration):
        for idx, (x, y) in enumerate(points):
            if self.stop_event.is_set():
                break
            self.signals.progress.emit(idx)
            pyautogui.moveTo(x, y, duration=segment_duration, tween=pyautogui.easeInOutQuad)
            time.sleep(0.05)
        self.signals.finished.emit()

    def on_progress_update(self, idx):
        self.canvas.current_target_idx = idx
        self.canvas.update()

    def on_execution_finished(self):
        self.is_running = False
        self.canvas.current_target_idx = -1
        self.canvas.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.canvas.update()

        self.btn_start.setText("▶ Iniciar Patrón")
        self.btn_start.setObjectName("PrimaryBtn")
        self.btn_start.setStyle(self.btn_start.style())

    def setup_global_hotkey(self):
        def on_press(key):
            if key == keyboard.Key.esc and self.is_running:
                self.stop_event.set()

        self.listener = keyboard.Listener(on_press=on_press)
        self.listener.start()

    # Permitir arrastrar el panel flotante libremente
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
        self.canvas.close()
        QApplication.quit()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    panel = ControlPanel()
    panel.show()
    sys.exit(app.exec())
