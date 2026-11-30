"""
患者监护系统 —— PySide6 桌面客户端

与 Web 端共用同一套服务层（认证 / 患者 / 监测 / 报告 / 打印），
界面使用 Qt Widgets + QSS 实现扁平化现代风格：
- 顶部栏、KPI 汇总卡、患者侧栏、患者体征卡（含趋势线）
- 浅色 / 深色主题切换（QSettings 记忆）
- 表格斑马纹、超限行高亮、报警处理、报告、打印、审计、改密
"""
import sys
from datetime import datetime

from PySide6.QtCore import QObject, QPointF, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QSizePolicy, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from src.services import auth_service, print_service
from src.services.patient_service import PatientService
from src.services.monitor_service import MonitorService, AlarmService
from src.services.report_service import ReportService
from src.models.log_dao import LogDAO
from src.models.threshold_dao import ThresholdDAO
from src.utils.db import init_database, METRIC_NAMES, METRIC_UNITS, VIOLATION_NAMES

METRICS = ['pulse', 'temperature', 'systolic_bp', 'diastolic_bp', 'heart_rate']

LIGHT = dict(
    bg='#f4f6fb', card='#ffffff', soft='#f8fafc', line='#e3e8f2',
    text='#0f172a', muted='#64748b', accent='#2563eb', accent2='#1d4ed8',
    ok='#059669', ok_bg='#ecfdf5', warn='#b45309', warn_bg='#fffbeb',
    btn='#2563eb', btn2='#1d4ed8',
    danger='#dc2626', danger_bg='#fef2f2', head='#f1f5fb', hover='#eef2f8',
    sel='#e8f0fe',
)
DARK = dict(
    bg='#0b1220', card='#111a2e', soft='#0f1830', line='#22304d',
    text='#e7eefc', muted='#8fa1bd', accent='#60a5fa', accent2='#3b82f6',
    ok='#34d399', ok_bg='#0c2a22', warn='#fbbf24', warn_bg='#2b2310',
    btn='#2563eb', btn2='#1d4ed8',
    danger='#f87171', danger_bg='#2c1417', head='#16203a', hover='#1a2643',
    sel='#1b2b4a',
)


def _qss(t):
    return """
    * { font-family: "Noto Sans CJK SC", "Microsoft YaHei UI", "Microsoft YaHei",
                    "PingFang SC", "Segoe UI", sans-serif; font-size: 13px; }
    QWidget#Root, QMainWindow, QDialog { background: %(bg)s; }
    QMessageBox { background: %(card)s; }
    QWidget { color: %(text)s; }
    QFrame#Card { background: %(card)s; border: 1px solid %(line)s; border-radius: 14px; }
    QFrame#TopBar { background: %(card)s; border: 1px solid %(line)s; border-radius: 16px; }
    QLabel#Title { font-size: 20px; font-weight: 700; }
    QLabel#Brand { font-size: 15px; font-weight: 700; }
    QLabel#BrandSub { color: %(muted)s; font-size: 11px; letter-spacing: 1px; }
    QLabel#Muted { color: %(muted)s; font-size: 12px; }
    QLabel#KpiLabel { color: %(muted)s; font-size: 12px; font-weight: 600; }
    QLabel#KpiValue { font-size: 26px; font-weight: 700; }
    QLabel#Chip { background: %(soft)s; border: 1px solid %(line)s; border-radius: 10px;
                  padding: 2px 9px; color: %(muted)s; font-size: 11px; }
    QLabel#ChipAccent { background: %(sel)s; color: %(accent)s; border-radius: 10px;
                        padding: 2px 9px; font-size: 11px; font-weight: 600; }
    QLabel#ChipOk { background: %(ok_bg)s; color: %(ok)s; border-radius: 10px;
                    padding: 2px 9px; font-size: 11px; font-weight: 600; }
    QPushButton { background: %(hover)s; color: %(text)s; border: 1px solid %(line)s;
                  border-radius: 10px; padding: 7px 14px; }
    QPushButton:hover { border-color: %(accent)s; color: %(accent)s; }
    QPushButton:pressed { background: %(sel)s; }
    QPushButton#Primary { background: %(btn)s; color: #ffffff; border: none; font-weight: 600; }
    QPushButton#Primary:hover { background: %(btn2)s; color: #ffffff; }
    QPushButton#Primary:disabled { background: %(line)s; color: %(muted)s; }
    QPushButton#Ghost { background: transparent; border: none; color: %(muted)s; }
    QPushButton#Ghost:hover { background: %(hover)s; color: %(text)s; }
    QPushButton#Danger { color: %(danger)s; }
    QPushButton#Danger:hover { border-color: %(danger)s; background: %(danger_bg)s; }
    QLineEdit, QComboBox, QDoubleSpinBox {
        background: %(soft)s; border: 1px solid %(line)s; border-radius: 10px;
        padding: 7px 10px; selection-background-color: %(accent)s; }
    QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus { border-color: %(accent)s; background: %(card)s; }
    QListWidget { background: transparent; border: none; outline: 0; }
    QListWidget::item { border-radius: 12px; margin: 2px 4px; }
    QListWidget::item:hover { background: %(soft)s; }
    QListWidget::item:selected { background: %(sel)s; }
    QTabWidget::pane { border: 1px solid %(line)s; border-radius: 12px; background: %(card)s; top: -1px; }
    QTabBar::tab { background: %(hover)s; color: %(muted)s; padding: 8px 18px;
                   border-top-left-radius: 9px; border-top-right-radius: 9px; margin-right: 3px; }
    QTabBar::tab:selected { background: %(card)s; color: %(accent)s; font-weight: 600; }
    QTableWidget { background: %(card)s; alternate-background-color: %(soft)s;
                   border: none; gridline-color: transparent; }
    QTableWidget::item { padding: 4px 6px; }
    QHeaderView::section { background: %(head)s; color: %(muted)s; border: none;
                           padding: 8px 6px; font-size: 11px; font-weight: 700; }
    QMenuBar { background: transparent; }
    QMenu { background: %(card)s; border: 1px solid %(line)s; border-radius: 8px; padding: 4px; }
    QMenu::item { padding: 6px 26px 6px 18px; border-radius: 6px; }
    QMenu::item:selected { background: %(sel)s; color: %(accent)s; }
    QLabel#Status { color: %(muted)s; font-size: 11px; padding: 4px 12px; }
    QScrollBar:vertical { background: transparent; width: 10px; }
    QScrollBar::handle:vertical { background: %(line)s; border-radius: 5px; min-height: 26px; }
    QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
    """ % t


# ═══════════════════════════ 小组件 ═══════════════════════════

class Sparkline(QWidget):
    """用 QPainter 画的 24 点趋势线，无第三方图表依赖"""
    def __init__(self, color, parent=None):
        super().__init__(parent)
        self._values = []
        self._color = QColor(color)
        self.setMinimumHeight(38)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_values(self, values):
        self._values = [float(v) for v in values if v is not None]
        self.update()

    def set_color(self, color):
        self._color = QColor(color)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        values = self._values[-24:]
        if len(values) < 2:
            return
        width, height = self.width(), self.height()
        pad = 3.0
        low, high = min(values), max(values)
        span = (high - low) or 1.0
        step = (width - 2 * pad) / (len(values) - 1)
        points = [QPointF(pad + i * step,
                          height - pad - (v - low) / span * (height - 2 * pad))
                  for i, v in enumerate(values)]
        pen = QPen(self._color)
        pen.setWidthF(2.0)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline(QPolygonF(points))


class KpiCard(QFrame):
    def __init__(self, title, unit, color, parent=None):
        super().__init__(parent)
        self.setObjectName('Card')
        self.unit = unit
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 10)
        lay.setSpacing(2)
        top = QHBoxLayout()
        self.label = QLabel(title)
        self.label.setObjectName('KpiLabel')
        self.pill = QLabel('—')
        self.pill.setObjectName('Chip')
        self.pill.setAlignment(Qt.AlignCenter)
        top.addWidget(self.label)
        top.addStretch(1)
        top.addWidget(self.pill)
        lay.addLayout(top)
        value_row = QHBoxLayout()
        value_row.setSpacing(6)
        self.value = QLabel('—')
        self.value.setObjectName('KpiValue')
        self.unit_label = QLabel(unit)
        self.unit_label.setObjectName('Muted')
        value_row.addWidget(self.value)
        value_row.addWidget(self.unit_label, 0, Qt.AlignBottom)
        value_row.addStretch(1)
        lay.addLayout(value_row)
        self.range_label = QLabel('')
        self.range_label.setObjectName('Muted')
        lay.addWidget(self.range_label)
        self._base_color = color
        self.spark = Sparkline(color)
        lay.addWidget(self.spark)

    def update_card(self, value_text, status_text, status_kind, range_text, series, tokens):
        self.value.setText(value_text)
        self.pill.setText(status_text)
        colors = {
            'ok': (tokens['ok_bg'], tokens['ok']),
            'warn': (tokens['warn_bg'], tokens['warn']),
            'danger': (tokens['danger_bg'], tokens['danger']),
            'muted': (tokens['soft'], tokens['muted']),
        }
        bg, fg = colors.get(status_kind, colors['muted'])
        self.pill.setStyleSheet(
            'background:%s; color:%s; border-radius:10px; padding:2px 9px;'
            ' font-size:11px; font-weight:700;' % (bg, fg))
        self.range_label.setText(range_text)
        self.spark.set_values(series)
        self.spark.set_color(self._base_color)

    def apply_tokens(self, tokens):
        # 趋势线保留各指标的品牌色；深色主题下同样可读
        pass


class PatientRow(QWidget):
    """侧栏患者条目：首字母头像 + 姓名/诊断 + 床位标签 + 报警红点"""
    def __init__(self, patient, has_alarm):
        super().__init__()
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(10)
        hue = (int(patient['patient_id']) * 47) % 360
        color = QColor.fromHsv(hue, 170, 210)
        self.avatar = QLabel((patient.get('name') or '?')[:1])
        self.avatar.setFixedSize(34, 34)
        self.avatar.setAlignment(Qt.AlignCenter)
        self.avatar.setStyleSheet(
            'background:%s; color:white; border-radius:10px; font-weight:700; font-size:13px;'
            % color.name())
        lay.addWidget(self.avatar)
        text = QVBoxLayout()
        text.setSpacing(1)
        name = QLabel(patient.get('name') or '—')
        name.setStyleSheet('font-weight:600; font-size:13px;')
        meta = QLabel(patient.get('diagnosis') or '暂无诊断')
        meta.setObjectName('Muted')
        meta.setStyleSheet('font-size:11px;')
        text.addWidget(name)
        text.addWidget(meta)
        lay.addLayout(text, 1)
        if has_alarm:
            dot = QLabel('●')
            dot.setStyleSheet('color:#dc2626; font-size:13px;')
            lay.addWidget(dot)
        bed = QLabel('%s-%s' % (patient.get('ward_no') or '-', patient.get('bed_no') or '-'))
        bed.setObjectName('Chip')
        lay.addWidget(bed)


# ═══════════════════════════ 登录 ═══════════════════════════

class LoginDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.session = None
        self.setWindowTitle('登录 · 患者监护系统')
        self.setFixedWidth(380)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 24, 26, 22)
        lay.setSpacing(8)

        brand = QLabel('患者监护系统')
        brand.setObjectName('Title')
        sub = QLabel('Patient Monitoring · 请使用院内账号登录')
        sub.setObjectName('Muted')
        lay.addWidget(brand)
        lay.addWidget(sub)
        lay.addSpacing(10)

        lay.addWidget(QLabel('账号'))
        self.username = QLineEdit()
        self.username.setPlaceholderText('username')
        self.username.setText('')
        lay.addWidget(self.username)
        lay.addWidget(QLabel('密码'))
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText('password')
        lay.addWidget(self.password)
        self.error = QLabel('')
        self.error.setStyleSheet('color:#dc2626; font-size:12px; min-height:18px;')
        lay.addWidget(self.error)
        self.button = QPushButton('登 录')
        self.button.setObjectName('Primary')
        self.button.clicked.connect(self.submit)
        lay.addWidget(self.button)
        tip = QLabel('初始账号：admin / doctor / nurse\n首次登录后请立即修改密码')
        tip.setObjectName('Muted')
        lay.addWidget(tip)

        self.password.returnPressed.connect(self.submit)
        self.username.setFocus()

    def submit(self):
        try:
            self.session = auth_service.login(self.username.text().strip(),
                                              self.password.text(), ip='local')
        except auth_service.AuthError as e:
            self.error.setText(str(e))
            self.password.clear()
            self.password.setFocus()
            return
        self.accept()


# ═══════════════════════════ 对话框 ═══════════════════════════

class AddPatientDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('新增患者')
        self.setMinimumWidth(460)
        form = QGridLayout(self)
        form.setContentsMargins(22, 20, 22, 16)
        form.setSpacing(10)
        self.fields = {}
        specs = [('name', '姓名 *', ''), ('gender', '性别 *', '男'), ('age', '年龄', ''),
                 ('ward_no', '病房号', ''), ('bed_no', '床位号', ''),
                 ('doctor', '主治医生', ''), ('diagnosis', '诊断', '')]
        for i, (key, label, default) in enumerate(specs):
            form.addWidget(QLabel(label), i, 0)
            if key == 'gender':
                widget = QComboBox()
                widget.addItems(['男', '女'])
            else:
                widget = QLineEdit(default)
            self.fields[key] = widget
            form.addWidget(widget, i, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText('保存')
        buttons.button(QDialogButtonBox.Cancel).setText('取消')
        buttons.accepted.connect(self.submit)
        buttons.rejected.connect(self.reject)
        form.addWidget(buttons, len(specs), 0, 1, 2)

    def submit(self):
        name = self.fields['name'].text().strip()
        if not name:
            QMessageBox.warning(self, '提示', '姓名必填')
            return
        data = {
            'name': name,
            'gender': self.fields['gender'].currentText(),
            'age': int(self.fields['age'].text()) if self.fields['age'].text().strip().isdigit() else None,
            'ward_no': self.fields['ward_no'].text().strip() or None,
            'bed_no': self.fields['bed_no'].text().strip() or None,
            'doctor': self.fields['doctor'].text().strip() or None,
            'diagnosis': self.fields['diagnosis'].text().strip() or None,
        }
        try:
            pid = PatientService.add(data)
        except Exception as e:  # noqa: BLE001
            QMessageBox.critical(self, '新增失败', str(e))
            return
        self.pid = pid
        self.accept()


class ThresholdDialog(QDialog):
    def __init__(self, patient, thresholds, setter, parent=None):
        super().__init__(parent)
        self.patient = patient
        self.setter = setter
        self.setWindowTitle('安全阈值 · %s' % patient['name'])
        self.setMinimumWidth(430)
        grid = QGridLayout(self)
        grid.setContentsMargins(22, 20, 22, 16)
        grid.setSpacing(10)
        for col, text in enumerate(['指标', '下限', '上限', '单位']):
            label = QLabel(text)
            label.setObjectName('Muted')
            grid.addWidget(label, 0, col)
        current = {t['metric_type']: t for t in thresholds}
        self.inputs = {}
        for i, metric in enumerate(METRICS, start=1):
            grid.addWidget(QLabel(METRIC_NAMES[metric]), i, 0)
            lo = QDoubleSpinBox()
            hi = QDoubleSpinBox()
            for box in (lo, hi):
                box.setRange(0, 1000)
                box.setDecimals(1)
                box.setSingleStep(0.5)
            t = current.get(metric)
            if t:
                lo.setValue(float(t['lower_bound']))
                hi.setValue(float(t['upper_bound']))
            grid.addWidget(lo, i, 1)
            grid.addWidget(hi, i, 2)
            grid.addWidget(QLabel(METRIC_UNITS.get(metric, '')), i, 3)
            self.inputs[metric] = (lo, hi)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText('保存')
        buttons.button(QDialogButtonBox.Cancel).setText('取消')
        buttons.accepted.connect(self.submit)
        buttons.rejected.connect(self.reject)
        grid.addWidget(buttons, len(METRICS) + 1, 0, 1, 4)

    def submit(self):
        for metric, (lo, hi) in self.inputs.items():
            if lo.value() >= hi.value():
                QMessageBox.warning(self, '提示', '%s：下限必须小于上限' % METRIC_NAMES[metric])
                return
        for metric, (lo, hi) in self.inputs.items():
            ThresholdDAO.upsert(self.patient['patient_id'], metric,
                                lo.value(), hi.value(), setter=self.setter)
        self.accept()


class ReportDialog(QDialog):
    def __init__(self, text, operator, on_print, parent=None):
        super().__init__(parent)
        self.text = text
        self.operator = operator
        self.on_print = on_print
        self.setWindowTitle('病情报告')
        self.resize(760, 600)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 12)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        font = QFont('DejaVu Sans Mono')
        font.setStyleHint(QFont.Monospace)
        font.setPointSize(10)
        self.view.setFont(font)
        self.view.setPlainText(text)
        lay.addWidget(self.view, 1)
        row = QHBoxLayout()
        save = QPushButton('保存 TXT')
        save.clicked.connect(self.save)
        print_btn = QPushButton('打印')
        print_btn.setObjectName('Primary')
        print_btn.clicked.connect(lambda: self.on_print())
        close = QPushButton('关闭')
        close.clicked.connect(self.reject)
        row.addWidget(save)
        row.addStretch(1)
        row.addWidget(print_btn)
        row.addWidget(close)
        lay.addLayout(row)

    def save(self):
        path, _ = QFileDialog.getSaveFileName(self, '保存报告', 'report.txt', 'Text (*.txt)')
        if path:
            with open(path, 'w', encoding='utf-8') as f:
                f.write(self.text)
            QMessageBox.information(self, '成功', '已保存：%s' % path)


class PrintDialog(QDialog):
    def __init__(self, patient_id, operator, parent=None):
        super().__init__(parent)
        self.patient_id = patient_id
        self.operator = operator
        self.setWindowTitle('打印病情报告')
        self.setMinimumWidth(430)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 16)
        lay.setSpacing(10)
        lay.addWidget(QLabel('选择打印机'))
        self.combo = QComboBox()
        self.printers = print_service.list_printers()
        default = print_service.default_printer()
        self.combo.addItem('（系统默认）', '')
        for p in self.printers:
            label = p['name'] + ('（默认）' if p['default'] else '')
            self.combo.addItem(label, p['name'])
        if default:
            for i in range(self.combo.count()):
                if self.combo.itemData(i) == default:
                    self.combo.setCurrentIndex(i)
                    break
        lay.addWidget(self.combo)
        tip = QLabel('检测到 %d 台打印机' % len(self.printers) if self.printers
                     else '未检测到系统打印机：可用浏览器打印预览，或另存为 PDF')
        tip.setObjectName('Muted')
        lay.addWidget(tip)
        row = QHBoxLayout()
        self.direct = QPushButton('直接打印')
        self.direct.setObjectName('Primary')
        self.direct.setEnabled(bool(self.printers))
        self.direct.clicked.connect(self.do_print)
        preview = QPushButton('浏览器打印预览')
        preview.clicked.connect(self.do_preview)
        cancel = QPushButton('取消')
        cancel.clicked.connect(self.reject)
        row.addWidget(self.direct)
        row.addWidget(preview)
        row.addStretch(1)
        row.addWidget(cancel)
        lay.addLayout(row)

    def do_print(self):
        printer = self.combo.currentData() or None
        try:
            res = print_service.print_report_direct(self.patient_id,
                                                    operator=self.operator, printer=printer)
        except print_service.PrintError as e:
            QMessageBox.critical(self, '打印失败', str(e))
            return
        self.result_message = '已提交到「%s」' % res['printer']
        self.accept()

    def do_preview(self):
        try:
            res = print_service.print_report(self.patient_id,
                                             operator=self.operator, force_browser=True)
        except print_service.PrintError as e:
            QMessageBox.critical(self, '打印失败', str(e))
            return
        self.result_message = res['message']
        self.accept()


class PasswordDialog(QDialog):
    def __init__(self, user, parent=None):
        super().__init__(parent)
        self.user = user
        self.changed = False
        self.setWindowTitle('修改登录密码')
        self.setFixedWidth(400)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 16)
        lay.setSpacing(8)
        who = QLabel('%s（%s）' % (user['display_name'], user['username']))
        who.setObjectName('Muted')
        lay.addWidget(who)
        self.old = QLineEdit()
        self.old.setEchoMode(QLineEdit.Password)
        self.new = QLineEdit()
        self.new.setEchoMode(QLineEdit.Password)
        self.again = QLineEdit()
        self.again.setEchoMode(QLineEdit.Password)
        for label, widget in [('原密码', self.old), ('新密码（至少 6 位）', self.new),
                              ('确认新密码', self.again)]:
            lay.addWidget(QLabel(label))
            lay.addWidget(widget)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton('取消')
        cancel.clicked.connect(self.reject)
        ok = QPushButton('提交')
        ok.setObjectName('Primary')
        ok.clicked.connect(self.submit)
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)

    def submit(self):
        if self.new.text() != self.again.text():
            QMessageBox.warning(self, '提示', '两次输入的新密码不一致')
            return
        try:
            auth_service.change_password(self.user, self.old.text(), self.new.text(), ip='local')
        except auth_service.AuthError as e:
            QMessageBox.warning(self, '修改失败', str(e))
            return
        self.changed = True
        self.accept()


class AuditDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('操作审计')
        self.resize(900, 560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 12)
        tip = QLabel('记录所有登录、敏感操作与越权尝试，用于事后审查与追责')
        tip.setObjectName('Muted')
        lay.addWidget(tip)
        table = QTableWidget()
        rows = auth_service.list_audit(limit=300)
        headers = ['时间', '账号', '角色', '操作', '对象', '详情', '来源']
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setRowCount(len(rows))
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setAlternatingRowColors(True)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        for r, item in enumerate(rows):
            values = [item.get('created_at', ''), item.get('username', ''),
                      auth_service.ROLE_NAMES.get(item.get('role'), item.get('role', '')),
                      item.get('action_label', ''),
                      item.get('target') or '', item.get('detail') or '',
                      item.get('ip') or '']
            for c, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setTextAlignment(Qt.AlignCenter)
                table.setItem(r, c, cell)
        lay.addWidget(table, 1)


# ═══════════════════════════ 主窗口 ═══════════════════════════

class Bridge(QObject):
    """把监控线程的回调安全地送回 GUI 线程"""
    alarm = Signal(list)
    tick = Signal()


class MainWindow(QMainWindow):
    def __init__(self, session, start_monitor=True):
        super().__init__()
        self.session = session
        self.user = session['user']
        self.setWindowTitle('患者监护系统 · Patient Monitoring')
        self.resize(1280, 820)
        self.setMinimumSize(1080, 700)

        self.settings = QSettings('PMS', 'PatientMonitor')
        self.theme = self.settings.value('theme', 'light')
        self.tokens = DARK if self.theme == 'dark' else LIGHT

        self.selected_patient_id = None
        self._detail = None
        self._patients = []
        self._alarms = []

        self.bridge = Bridge()
        self.bridge.alarm.connect(self.show_alarm)
        self.bridge.tick.connect(lambda: QTimer.singleShot(0, self.refresh))

        self.monitor = MonitorService(
            interval=30,
            on_alarm=self.bridge.alarm.emit,
            on_data_update=self.bridge.tick.emit)

        self._build_ui()
        self.apply_theme()
        self.refresh()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(3000)
        if start_monitor:
            self.monitor.start()

    # ---------- 构建界面 ----------
    def _build_ui(self):
        self.setStyleSheet(_qss(self.tokens))
        central = QWidget()
        central.setObjectName('Root')
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 14, 16, 6)
        root.setSpacing(10)

        root.addWidget(self._build_topbar())
        root.addWidget(self._build_kpibar())

        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self._build_sidebar())
        body.addLayout(self._build_main(), 1)
        root.addLayout(body, 1)

        self.status = QLabel('系统启动中...')
        self.status.setObjectName('Status')
        self._build_menu()
        root.addWidget(self.status)

    def _build_menu(self):
        bar = self.menuBar()
        action_menu = bar.addMenu('操作')
        act_pwd = action_menu.addAction('修改密码')
        act_pwd.triggered.connect(self.change_password)
        action_menu.addSeparator()
        act_quit = action_menu.addAction('退出登录')
        act_quit.triggered.connect(self.logout)
        if auth_service.can(self.user, 'audit.view'):
            audit_menu = bar.addMenu('审计')
            act_audit = audit_menu.addAction('查看审计日志')
            act_audit.triggered.connect(self.show_audit)
        help_menu = bar.addMenu('帮助')
        act_about = help_menu.addAction('关于')
        act_about.triggered.connect(self.about)

    def about(self):
        QMessageBox.about(self, '关于',
                          '患者监护系统 (Patient Monitoring System)\n'
                          '《软件工程》综合实验\n'
                          '技术栈: Python + PySide6 (Qt 6) + SQLite')

    def _build_topbar(self):
        bar = QFrame()
        bar.setObjectName('TopBar')
        bar.setFixedHeight(64)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(18, 8, 14, 8)
        lay.setSpacing(10)

        logo = QLabel('⌁')
        logo.setFixedSize(34, 34)
        logo.setAlignment(Qt.AlignCenter)
        logo.setStyleSheet(
            'background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #2563eb,stop:1 #06b6d4);'
            'color:white;border-radius:10px;font-size:18px;font-weight:700;')
        lay.addWidget(logo)
        brand = QVBoxLayout()
        brand.setSpacing(0)
        title = QLabel('患者监护系统')
        title.setObjectName('Brand')
        sub = QLabel('PATIENT MONITORING')
        sub.setObjectName('BrandSub')
        brand.addWidget(title)
        brand.addWidget(sub)
        lay.addLayout(brand)
        live = QLabel('● 实时')
        live.setStyleSheet('color:#059669; font-size:12px; margin-left:8px;')
        lay.addWidget(live)
        lay.addStretch(1)

        self.btn_collect = QPushButton('立即采集')
        self.btn_collect.setObjectName('Ghost')
        self.btn_collect.clicked.connect(self.collect)
        self.btn_add = QPushButton('＋ 新增患者')
        self.btn_add.setObjectName('Primary')
        self.btn_add.clicked.connect(self.add_patient)
        lay.addWidget(self.btn_collect)
        lay.addWidget(self.btn_add)

        self.user_chip = QLabel('%s · %s' % (self.user['display_name'], self.user['role_name']))
        self.user_chip.setObjectName('Chip')
        lay.addWidget(self.user_chip)
        self.btn_theme = QPushButton('◐')
        self.btn_theme.setObjectName('Ghost')
        self.btn_theme.setFixedWidth(38)
        self.btn_theme.setToolTip('切换深色 / 浅色')
        self.btn_theme.clicked.connect(self.toggle_theme)
        lay.addWidget(self.btn_theme)
        btn_logout = QPushButton('退出')
        btn_logout.setObjectName('Ghost')
        btn_logout.clicked.connect(self.logout)
        lay.addWidget(btn_logout)

        if not auth_service.can(self.user, 'patient.write'):
            self.btn_add.hide()
            self.btn_collect.hide()
        return bar

    def _build_kpibar(self):
        bar = QWidget()
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.kpi_patients = self._mini_kpi('在院患者')
        self.kpi_alarms = self._mini_kpi('待处理报警')
        self.kpi_updated = self._mini_kpi('最后刷新')
        self.kpi_user = self._mini_kpi('当前用户')
        self.kpi_user['value'].setText(self.user['display_name'])
        for card in (self.kpi_patients, self.kpi_alarms, self.kpi_updated, self.kpi_user):
            lay.addWidget(card['frame'], 1)
        return bar

    @staticmethod
    def _mini_kpi(title):
        frame = QFrame()
        frame.setObjectName('Card')
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(16, 9, 16, 9)
        lay.setSpacing(0)
        label = QLabel(title)
        label.setObjectName('KpiLabel')
        value = QLabel('—')
        value.setStyleSheet('font-size:20px; font-weight:700;')
        lay.addWidget(label)
        lay.addWidget(value)
        return {'frame': frame, 'value': value}

    def _build_sidebar(self):
        side = QFrame()
        side.setObjectName('Card')
        side.setFixedWidth(300)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)
        head = QHBoxLayout()
        title = QLabel('在院患者')
        title.setStyleSheet('font-weight:600;')
        self.count_label = QLabel('0')
        self.count_label.setObjectName('ChipAccent')
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self.count_label)
        lay.addLayout(head)
        self.search = QLineEdit()
        self.search.setPlaceholderText('搜索姓名 / 病房')
        self.search.textChanged.connect(self.refresh_patients)
        lay.addWidget(self.search)
        self.patient_list = QListWidget()
        self.patient_list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.patient_list.currentItemChanged.connect(self._on_patient_changed)
        lay.addWidget(self.patient_list, 1)
        return side

    def _build_main(self):
        box = QVBoxLayout()
        box.setSpacing(12)

        header = QWidget()
        head = QHBoxLayout(header)
        head.setContentsMargins(2, 0, 2, 0)
        head.setSpacing(12)
        self.patient_avatar = QLabel('—')
        self.patient_avatar.setFixedSize(50, 50)
        self.patient_avatar.setAlignment(Qt.AlignCenter)
        self.patient_avatar.setStyleSheet(
            'background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #6366f1,stop:1 #06b6d4);'
            'color:white;border-radius:15px;font-size:18px;font-weight:700;')
        head.addWidget(self.patient_avatar)
        info = QVBoxLayout()
        info.setSpacing(3)
        self.patient_name = QLabel('—')
        self.patient_name.setObjectName('Title')
        info.addWidget(self.patient_name)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.chip_code = QLabel('')
        self.chip_code.setObjectName('ChipAccent')
        self.chip_bed = QLabel('')
        self.chip_bed.setObjectName('Chip')
        self.chip_doc = QLabel('')
        self.chip_doc.setObjectName('Chip')
        self.chip_status = QLabel('')
        self.chip_status.setObjectName('ChipOk')
        self.chip_diag = QLabel('')
        self.chip_diag.setObjectName('Chip')
        for chip in (self.chip_code, self.chip_bed, self.chip_doc,
                     self.chip_status, self.chip_diag):
            chips.addWidget(chip)
        chips.addStretch(1)
        info.addLayout(chips)
        head.addLayout(info, 1)
        self.btn_threshold = QPushButton('阈值设置')
        self.btn_threshold.clicked.connect(self.edit_thresholds)
        self.btn_report = QPushButton('病情报告')
        self.btn_report.clicked.connect(self.show_report)
        self.btn_print = QPushButton('打印')
        self.btn_print.clicked.connect(self.print_report)
        self.btn_discharge = QPushButton('办理出院')
        self.btn_discharge.setObjectName('Danger')
        self.btn_discharge.clicked.connect(self.discharge)
        for btn in (self.btn_threshold, self.btn_report, self.btn_print, self.btn_discharge):
            head.addWidget(btn)
        if not auth_service.can(self.user, 'patient.write'):
            self.btn_threshold.hide()
            self.btn_discharge.hide()
        box.addWidget(header)

        cards = QHBoxLayout()
        cards.setSpacing(10)
        self.cards = {
            'pulse': KpiCard('脉搏', '次/分', '#e11d48'),
            'temperature': KpiCard('体温', '℃', '#d97706'),
            'bp': KpiCard('血压', 'mmHg', '#7c3aed'),
            'heart_rate': KpiCard('心率', '次/分', '#0891b2'),
        }
        for key, card in self.cards.items():
            cards.addWidget(card, 1)
        box.addLayout(cards)

        self.tabs = QTabWidget()
        self.live_table = self._table(['记录时间', '脉搏', '体温', '收缩压', '舒张压', '心率', 'ECG', '状态'])
        self.tabs.addTab(self.live_table, '实时监测')

        alarm_page = QWidget()
        alarm_lay = QVBoxLayout(alarm_page)
        alarm_lay.setContentsMargins(8, 8, 8, 8)
        alarm_tools = QHBoxLayout()
        self.alarm_count = QLabel('待处理 0 条')
        self.alarm_count.setObjectName('Muted')
        self.btn_confirm_alarm = QPushButton('确认选中报警')
        self.btn_confirm_alarm.setObjectName('Primary')
        self.btn_confirm_alarm.clicked.connect(self.confirm_alarms)
        alarm_tools.addWidget(self.alarm_count)
        alarm_tools.addStretch(1)
        alarm_tools.addWidget(self.btn_confirm_alarm)
        alarm_lay.addLayout(alarm_tools)
        self.alarm_table = self._table(['报警时间', '患者', '病房', '指标', '当前值', '安全范围', '违规类型'])
        alarm_lay.addWidget(self.alarm_table, 1)
        self.tabs.addTab(alarm_page, '报警')

        self.history_table = self._table(['记录时间', '脉搏', '体温', '收缩压', '舒张压', '心率', 'ECG'])
        self.tabs.addTab(self.history_table, '历史日志')
        box.addWidget(self.tabs, 1)
        return box

    @staticmethod
    def _table(headers):
        table = QTableWidget()
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setAlternatingRowColors(True)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setHighlightSections(False)
        table.verticalHeader().setDefaultSectionSize(30)
        return table

    # ---------- 主题 ----------
    def toggle_theme(self):
        self.theme = 'dark' if self.theme == 'light' else 'light'
        self.tokens = DARK if self.theme == 'dark' else LIGHT
        self.settings.setValue('theme', self.theme)
        self.apply_theme()

    def apply_theme(self):
        stylesheet = _qss(self.tokens)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(stylesheet)   # 登录框、消息框也跟随主题
        self.setStyleSheet(stylesheet)
        for card in self.cards.values():
            card.apply_tokens(self.tokens)
        if self._detail:
            self.render_detail()

    # ---------- 数据刷新 ----------
    def refresh(self):
        self._patients = PatientService.list_active()
        self._alarms = AlarmService.list_pending()
        self.refresh_patients()
        self.refresh_alarms()
        if self.selected_patient_id:
            self.load_detail()
        now = datetime.now().strftime('%H:%M:%S')
        self.kpi_patients['value'].setText(str(len(self._patients)))
        self.kpi_alarms['value'].setText(str(len(self._alarms)))
        self.kpi_updated['value'].setText(now)
        self.status.setText('用户: %s（%s）  |  最后更新: %s  |  定时采集运行中 (间隔 30 秒)'
                            % (self.user['display_name'], self.user['role_name'], now))

    def refresh_patients(self):
        keyword = self.search.text().strip().lower()
        alarming = {a['patient_id'] for a in self._alarms}
        self.patient_list.blockSignals(True)
        self.patient_list.clear()
        current_row = -1
        for p in self._patients:
            hay = '%s%s' % (p.get('name') or '', p.get('ward_no') or '')
            if keyword and keyword not in hay.lower():
                continue
            row_widget = PatientRow(p, p['patient_id'] in alarming)
            item = QListWidgetItem()
            item.setData(Qt.UserRole, p['patient_id'])
            item.setSizeHint(row_widget.sizeHint())
            self.patient_list.addItem(item)
            self.patient_list.setItemWidget(item, row_widget)
            if p['patient_id'] == self.selected_patient_id:
                current_row = self.patient_list.row(item)
        self.count_label.setText(str(len(self._patients)))
        if current_row >= 0:
            self.patient_list.setCurrentRow(current_row)
        self.patient_list.blockSignals(False)

    def _on_patient_changed(self, current, previous):
        if current is None:
            return
        pid = current.data(Qt.UserRole)
        if pid != self.selected_patient_id:
            self.selected_patient_id = pid
            self.load_detail()

    def select_patient(self, pid):
        self.selected_patient_id = pid
        self.load_detail()
        self.refresh_patients()

    def load_detail(self):
        pid = self.selected_patient_id
        detail = {
            'patient': PatientService.get(pid),
            'thresholds': ThresholdDAO.get_by_patient(pid),
            'latest': LogDAO.get_latest(pid, limit=10),
            'history': LogDAO.get_range(pid)[-50:],
        }
        if not detail['patient']:
            return
        self._detail = detail
        self.render_detail()

    def render_detail(self):
        d = self._detail
        if not d:
            return
        p = d['patient']
        tmap = {t['metric_type']: t for t in d['thresholds']}
        self.patient_avatar.setText((p.get('name') or '?')[:1])
        self.patient_name.setText(p.get('name') or '—')
        self.chip_code.setText('P%03d' % p['patient_id'])
        self.chip_bed.setText('%s 房 %s 床' % (p.get('ward_no') or '-', p.get('bed_no') or '-'))
        self.chip_doc.setText('主治 %s' % (p.get('doctor') or '—'))
        self.chip_status.setText('在院' if p.get('status') else '已出院')
        self.chip_diag.setText(p.get('diagnosis') or '')
        self.chip_diag.setVisible(bool(p.get('diagnosis')))

        latest = d['latest'][0] if d['latest'] else {}
        history = d['history']

        def status_of(metric):
            t = tmap.get(metric)
            value = latest.get(metric)
            if value is None or not t:
                return '—', 'muted'
            if value < t['lower_bound']:
                return '过低', 'warn'
            if value > t['upper_bound']:
                return '过高', 'danger'
            return '正常', 'ok'

        def num(value, digits=0):
            if value is None:
                return '—'
            return ('%.1f' % value) if digits else ('%d' % round(value))

        pulse_txt, pulse_kind = status_of('pulse')
        temp_txt, temp_kind = status_of('temperature')
        hr_txt, hr_kind = status_of('heart_rate')
        sbp_txt, sbp_kind = status_of('systolic_bp')
        dbp_txt, dbp_kind = status_of('diastolic_bp')
        bp_kind = 'danger' if 'danger' in (sbp_kind, dbp_kind) else (
            'warn' if 'warn' in (sbp_kind, dbp_kind) else (
                'ok' if sbp_kind == dbp_kind == 'ok' else 'muted'))

        def range_text(metric_list):
            parts = []
            for metric in metric_list:
                t = tmap.get(metric)
                if t:
                    parts.append('%g~%g' % (t['lower_bound'], t['upper_bound']))
            return ('参考 ' + ' / '.join(parts)) if parts else '未设置阈值'

        self.cards['pulse'].update_card(
            num(latest.get('pulse')), pulse_txt, pulse_kind,
            range_text(['pulse']) + ' 次/分',
            [row.get('pulse') for row in history], self.tokens)
        self.cards['temperature'].update_card(
            num(latest.get('temperature'), 1), temp_txt, temp_kind,
            range_text(['temperature']) + ' ℃',
            [row.get('temperature') for row in history], self.tokens)
        self.cards['bp'].update_card(
            '%s/%s' % (num(latest.get('systolic_bp')), num(latest.get('diastolic_bp'))),
            {'danger': '过高', 'warn': '过低', 'ok': '正常'}.get(bp_kind, '无数据'),
            bp_kind, range_text(['systolic_bp', 'diastolic_bp']) + ' mmHg',
            [row.get('systolic_bp') for row in history], self.tokens)
        self.cards['heart_rate'].update_card(
            num(latest.get('heart_rate')), hr_txt, hr_kind,
            range_text(['heart_rate']) + ' 次/分',
            [row.get('heart_rate') for row in history], self.tokens)

        self.fill_table(self.live_table, d['latest'], with_status=True)
        self.fill_table(self.history_table, list(reversed(history)), with_status=False)

    def fill_table(self, table, rows, with_status):
        table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            values = [row.get('record_time'), row.get('pulse'), row.get('temperature'),
                      row.get('systolic_bp'), row.get('diastolic_bp'), row.get('heart_rate'),
                      row.get('ecg_summary') or '']
            warn = False
            for metric in METRICS:
                if row.get(metric) is None:
                    continue
                t = {x['metric_type']: x for x in (self._detail or {}).get('thresholds', [])}.get(metric)
                if t and (row[metric] < t['lower_bound'] or row[metric] > t['upper_bound']):
                    warn = True
            cells = []
            for c, value in enumerate(values):
                if value is None:
                    text = ''
                elif isinstance(value, float):
                    text = ('%.1f' % value) if c == 2 else ('%g' % value)
                else:
                    text = str(value)
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignCenter)
                cells.append(item)
            if with_status:
                status_item = QTableWidgetItem('超限' if warn else '正常')
                status_item.setTextAlignment(Qt.AlignCenter)
                status_item.setForeground(QColor(self.tokens['danger'] if warn else self.tokens['ok']))
                cells.append(status_item)
            for c, item in enumerate(cells):
                if warn:
                    item.setBackground(QColor(self.tokens['danger_bg']))
                table.setItem(r, c, item)

    def refresh_alarms(self):
        rows = self._alarms
        self.alarm_count.setText('待处理 %d 条' % len(rows))
        self.tabs.setTabText(1, '报警 (%d)' % len(rows) if rows else '报警')
        self.alarm_table.setRowCount(len(rows))
        for r, a in enumerate(rows):
            values = [a.get('alarm_time'), a.get('patient_name'),
                      '%s-%s' % (a.get('ward_no') or '-', a.get('bed_no') or '-'),
                      METRIC_NAMES.get(a['metric_type'], a['metric_type']),
                      a.get('current_value'),
                      '%s ~ %s' % (a.get('threshold_lower'), a.get('threshold_upper')),
                      VIOLATION_NAMES.get(a.get('violation_type') or '', '-')]
            for c, value in enumerate(values):
                item = QTableWidgetItem('' if value is None else str(value))
                item.setTextAlignment(Qt.AlignCenter)
                if c == 6:
                    item.setForeground(QColor(
                        self.tokens['danger'] if a.get('violation_type') != 'low'
                        else self.tokens['warn']))
                self.alarm_table.setItem(r, c, item)

    # ---------- 操作 ----------
    def current_pid(self):
        if not self.selected_patient_id:
            QMessageBox.information(self, '提示', '请先在左侧选择患者')
            return None
        return self.selected_patient_id

    def _audit(self, action, target='', detail=''):
        auth_service.audit(self.user, action, target=target, detail=detail, ip='local')

    def add_patient(self):
        dialog = AddPatientDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return
        self._audit('patient.add', target='P%03d' % dialog.pid)
        self.refresh()

    def discharge(self):
        pid = self.current_pid()
        if pid is None:
            return
        patient = PatientService.get(pid)
        if QMessageBox.question(self, '出院确认',
                                '确定让 %s（P%03d）办理出院？' % (patient['name'], pid)) != QMessageBox.Yes:
            return
        PatientService.discharge(pid)
        self._audit('patient.discharge', target='P%03d' % pid)
        self.selected_patient_id = None
        self._detail = None
        self.clear_patient_view()
        self.refresh()

    def clear_patient_view(self):
        self.patient_name.setText('—')
        self.patient_avatar.setText('—')
        for chip in (self.chip_code, self.chip_bed, self.chip_doc, self.chip_diag):
            chip.setText('')
        self.chip_status.setText('')
        for card in self.cards.values():
            card.value.setText('—')
        self.live_table.setRowCount(0)
        self.history_table.setRowCount(0)

    def edit_thresholds(self):
        pid = self.current_pid()
        if pid is None:
            return
        patient = PatientService.get(pid)
        dialog = ThresholdDialog(patient, ThresholdDAO.get_by_patient(pid),
                                 self.user['display_name'], self)
        if dialog.exec() == QDialog.Accepted:
            self._audit('threshold.update', target='P%03d' % pid)
            self.load_detail()

    def show_report(self):
        pid = self.current_pid()
        if pid is None:
            return
        text = ReportService.generate(pid)
        if not text:
            QMessageBox.critical(self, '失败', '无法生成报告')
            return
        self._audit('report.view', target='P%03d' % pid)

        def print_current():
            dialog = PrintDialog(pid, self.user['display_name'], self)
            if dialog.exec() == QDialog.Accepted:
                self._audit('report.print', target='P%03d' % pid)
                QMessageBox.information(self, '打印', getattr(dialog, 'result_message', '已提交'))

        ReportDialog(text, self.user['display_name'], print_current, self).exec()

    def print_report(self):
        pid = self.current_pid()
        if pid is None:
            return
        dialog = PrintDialog(pid, self.user['display_name'], self)
        if dialog.exec() == QDialog.Accepted:
            self._audit('report.print', target='P%03d' % pid)
            QMessageBox.information(self, '打印', getattr(dialog, 'result_message', '已提交'))

    def confirm_alarms(self):
        rows = self.alarm_table.selectionModel().selectedRows()
        if not rows:
            QMessageBox.information(self, '提示', '请先选择一条报警记录')
            return
        if QMessageBox.question(self, '确认', '确定已处理选中的报警？') != QMessageBox.Yes:
            return
        for index in rows:
            alarm_id = int(self._alarms[index.row()]['alarm_id'])
            AlarmService.confirm(alarm_id, handler=self.user['display_name'],
                                 note='Qt 界面确认处理')
            self._audit('alarm.confirm', target='#%d' % alarm_id)
        self.refresh()

    def collect(self):
        self.monitor._tick()
        self._audit('collect.manual', detail='手动触发一次采集')
        QMessageBox.information(self, '采集', '已完成一次采集')
        self.refresh()

    def show_alarm(self, violations):
        if not violations:
            return
        lines = ['%s（P%03d）  %s %s%s，正常范围 %s~%s' % (
            v['patient_name'], v['patient_id'], v['metric_name'],
            v['current_value'], METRIC_UNITS.get(v['metric_type'], ''),
            v['lower_bound'], v['upper_bound']) for v in violations]
        QMessageBox.warning(self, '⚠ 生理信号超限', '\n'.join(lines))

    def change_password(self):
        dialog = PasswordDialog(self.user, self)
        if dialog.exec() == QDialog.Accepted and dialog.changed:
            QMessageBox.information(self, '成功', '密码已修改，请重新登录')
            self.logout()

    def show_audit(self):
        AuditDialog(self).exec()

    def logout(self):
        auth_service.logout(self.session.get('token'), ip='local')
        self.monitor.stop()
        self.close()

    def closeEvent(self, event):  # noqa: N802
        try:
            self.monitor.stop()
        except Exception:
            pass
        super().closeEvent(event)


# ═══════════════════════════ 入口 ═══════════════════════════

def run_qt():
    init_database()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle('Fusion')
    saved = QSettings('PMS', 'PatientMonitor').value('theme', 'light')
    app.setStyleSheet(_qss(DARK if saved == 'dark' else LIGHT))
    dialog = LoginDialog()
    if dialog.exec() != QDialog.Accepted or not dialog.session:
        return
    window = MainWindow(dialog.session)
    window.show()
    sys.exit(app.exec())