"""
患者监护系统 - 主程序入口

三种界面模式：
- 默认：Web 模式（零依赖，浏览器）
- --gui：桌面模式，优先 PySide6（现代 Qt 界面），未安装则回退 tkinter
- --cli：命令行模式
"""
import sys
import os
import threading
import time
import getpass
from datetime import datetime

# 最低版本要求：f-string 等语法从 3.6 起可用
if sys.version_info < (3, 6):
    sys.exit('需要 Python 3.6 及以上版本（当前 %s）' % sys.version.split()[0])


def _ensure_console_encoding():
    """Windows 控制台默认 GBK，打印 emoji 会抛 UnicodeEncodeError：
    编码不支持时把输出流降级为 errors='replace'，保证 CLI 不因此崩溃。"""
    for name in ('stdout', 'stderr'):
        stream = getattr(sys, name)
        try:
            '🏥'.encode(getattr(stream, 'encoding', None) or 'utf-8')
            continue
        except (UnicodeEncodeError, LookupError, AttributeError):
            pass
        try:
            stream.reconfigure(errors='replace')        # Python 3.7+
        except AttributeError:                          # Python 3.6
            import io
            buffer = getattr(stream, 'buffer', None)
            if buffer is None:
                continue
            wrapped = io.TextIOWrapper(buffer, encoding=stream.encoding or 'utf-8',
                                       errors='replace', line_buffering=True)
            setattr(sys, name, wrapped)


_ensure_console_encoding()

# 确保 src 包可导入
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

GUI_AVAILABLE = True
try:
    import tkinter as tk
    from tkinter import ttk, messagebox, simpledialog, filedialog
except ImportError:
    GUI_AVAILABLE = False

from src.utils.db import init_database, METRIC_NAMES, METRIC_UNITS, VIOLATION_NAMES
from src.services.patient_service import PatientService
from src.services.monitor_service import MonitorService, AlarmService
from src.services.report_service import ReportService
from src.services import print_service
from src.services import auth_service
from src.models.log_dao import LogDAO
from src.models.threshold_dao import ThresholdDAO


# ═══════════════════════════════════════════════════════════
#  CLI 降级模式 —— 当 tkinter 不可用时使用
# ═══════════════════════════════════════════════════════════

def _clear():
    os.system('cls' if os.name == 'nt' else 'clear')


def _cli_header(user=None):
    print("=" * 56)
    print("  🏥 患者监护系统 (CLI 模式)")
    print("=" * 56)
    print(f"  时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    if user:
        print(f"  用户: {user['display_name']}（{user['role_name']}）")
    print("=" * 56)


def _cli_login():
    """CLI 登录，最多 3 次尝试"""
    print("=" * 56)
    print("  🏥 患者监护系统 —— 身份认证")
    print("=" * 56)
    for _ in range(3):
        username = input("  账号: ").strip()
        password = getpass.getpass("  密码: ")
        try:
            session = auth_service.login(username, password, ip='local')
        except auth_service.AuthError as e:
            print(f"  ❌ {e}\n")
            continue
        print(f"\n  ✅ 欢迎，{session['user']['display_name']}"
              f"（{session['user']['role_name']}）\n")
        return session
    print("\n  ❌ 登录失败，程序退出")
    return None


def cli_mode():
    init_database()
    session = _cli_login()
    if not session:
        return
    user = session['user']

    def _allow(action, target=''):
        """校验当前角色是否可执行该动作，不足时打印原因"""
        try:
            auth_service.require(user, action, target=target, ip='local')
            return True
        except auth_service.AuthError as e:
            print(f"\n  ❌ {e}")
            return False

    def _audit(action, target='', detail=''):
        auth_service.audit(user, action, target=target, detail=detail, ip='local')

    monitor = MonitorService(
        interval=30,
        on_alarm=lambda vs: _cli_alarm(vs),
        on_data_update=lambda: None,
    )
    monitor.start()
    print("\n✅ 监控线程已启动（30 秒周期采集）\n")

    while True:
        _clear()
        _cli_header(user)
        print("""
  【主菜单】
   1. 查看所有在院患者
   2. 查看某患者最新生命体征
   3. 查看待处理报警
   4. 确认处理报警
   5. 设置/修改阈值          [医生/管理员]
   6. 生成病情报告
   7. 新增患者              [医生/管理员]
   8. 手动触发一次采集        [医生/管理员]
   9. 修改登录密码
  10. 查看审计日志           [管理员]
   0. 退出
""")
        choice = input("  请选择 > ").strip()

        if choice == '1':
            patients = PatientService.list_active()
            print(f"\n  在院患者 ({len(patients)} 人):")
            print(f"  {'编号':<8}{'姓名':<10}{'性别':<6}{'病房':<8}{'诊断'}")
            print("  " + "-" * 50)
            for p in patients:
                print(f"  P{p['patient_id']:03d}   {p['name']:<10}{p['gender']:<6}"
                      f"{p['ward_no'] or '-':<8}{p['diagnosis'] or '-'}")
            input("\n  回车继续...")

        elif choice == '2':
            pid = _ask_pid()
            if pid:
                p = PatientService.get(pid)
                if not p:
                    print("  ❌ 未找到")
                else:
                    print(f"\n  📋 {p['name']} (P{pid:03d}) | {p['ward_no']} {p['bed_no']}床"
                          f" | {p['doctor']} | {p['diagnosis']}")
                    for l in LogDAO.get_latest(pid, limit=5):
                        print(f"  {l['record_time']} | 脉{l['pulse']} "
                              f"温{l['temperature']} 血{l['systolic_bp']}/{l['diastolic_bp']} "
                              f"心{l['heart_rate']} ECG:{l['ecg_summary']}")
                    if not LogDAO.get_latest(pid, limit=1):
                        print("  (暂无日志，选 8 手动采集)")
                    print("  ── 阈值 ──")
                    for t in ThresholdDAO.get_by_patient(pid):
                        print(f"    {METRIC_NAMES[t['metric_type']]}: "
                              f"{t['lower_bound']} ~ {t['upper_bound']}")
            input("\n  回车继续...")

        elif choice == '3':
            alarms = AlarmService.list_pending()
            print(f"\n  🔔 待处理报警 ({len(alarms)} 条):")
            for a in alarms:
                name = METRIC_NAMES.get(a['metric_type'], a['metric_type'])
                unit = METRIC_UNITS.get(a['metric_type'], '')
                vtype = VIOLATION_NAMES.get(a.get('violation_type') or '', '-')
                print(f"  #{a['alarm_id']} | {a['alarm_time']} | "
                      f"{a['patient_name']}({a['ward_no']}-{a['bed_no']}) | "
                      f"{name} {a['current_value']}{unit} {vtype} "
                      f"→ {a['threshold_lower']}~{a['threshold_upper']}")
            input("\n  回车继续...")

        elif choice == '4':
            if not _allow('alarm.confirm'):
                input("\n  回车继续..."); continue
            alarms = AlarmService.list_pending()
            if not alarms:
                print("\n  ✅ 没有待处理报警")
            else:
                for a in alarms:
                    print(f"  #{a['alarm_id']} P{a['patient_id']:03d} "
                          f"{a['patient_name']} {METRIC_NAMES[a['metric_type']]}")
                ids = input("  输入要确认的报警编号 (空格分隔): ").strip()
                for sid in ids.split():
                    try:
                        AlarmService.confirm(int(sid), handler=user['display_name'],
                                             note='命令行确认')
                        _audit('alarm.confirm', target=f'#{sid}')
                        print(f"  ✅ 报警 #{sid} 已处理")
                    except ValueError:
                        print(f"  ❌ 无效: {sid}")
            input("\n  回车继续...")

        elif choice == '5':
            pid = _ask_pid()
            if pid and _allow('threshold.write', target=f'P{pid:03d}'):
                patient = PatientService.get(pid)
                print(f"\n  为 {patient['name']} 设置阈值 (直接回车保持不变)")
                for m in ['pulse', 'temperature', 'systolic_bp', 'diastolic_bp', 'heart_rate']:
                    cur = ThresholdDAO.get_one(pid, m)
                    cur_lo = cur['lower_bound'] if cur else ''
                    cur_hi = cur['upper_bound'] if cur else ''
                    print(f"\n  {METRIC_NAMES[m]} ({METRIC_UNITS[m]}) 当前: {cur_lo} ~ {cur_hi}")
                    lo_s = input("  下限: ").strip()
                    hi_s = input("  上限: ").strip()
                    if lo_s and hi_s:
                        try:
                            lo, hi = float(lo_s), float(hi_s)
                            if lo < hi:
                                ThresholdDAO.upsert(pid, m, lo, hi,
                                                    setter=user['display_name'])
                                _audit('threshold.update', target=f'P{pid:03d}',
                                       detail=f'{METRIC_NAMES[m]} {lo}~{hi}')
                                print(f"  ✅ {METRIC_NAMES[m]}: {lo} ~ {hi}")
                            else:
                                print("  ❌ 下限必须小于上限")
                        except ValueError:
                            print("  ❌ 请输入数字")
            input("\n  回车继续...")

        elif choice == '6':
            pid = _ask_pid()
            if pid:
                report = ReportService.generate(pid)
                if report:
                    _audit('report.view', target=f'P{pid:03d}')
                    print(report)
                    if input("  保存到文件? (y/n): ").strip().lower() == 'y':
                        p = f"report_P{pid:03d}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
                        ReportService.save_report(pid, p)
                        print(f"  ✅ 已保存: {p}")
                    if input("  打印报告? (y/n): ").strip().lower() == 'y':
                        try:
                            res = _cli_print_report(pid, user['display_name'])
                        except print_service.PrintError as e:
                            print(f"  ❌ 打印失败: {e}")
                        else:
                            _audit('report.print', target=f'P{pid:03d}',
                                   detail=f"方式 {res.get('mode', '-')}")
                            print(f"  {'✅' if res['ok'] else '⚠️'} {res['message']}")
            input("\n  回车继续...")

        elif choice == '7':
            if not _allow('patient.write'):
                input("\n  回车继续..."); continue
            print("\n  新增患者")
            data = {}
            data['name'] = input("  姓名 *: ").strip()
            if not data['name']:
                print("  ❌ 姓名必填"); input(); continue
            data['gender'] = input("  性别(男/女) *: ").strip() or '男'
            age = input("  年龄: ").strip()
            data['age'] = int(age) if age.isdigit() else None
            data['ward_no'] = input("  病房号: ").strip() or None
            data['bed_no'] = input("  床位号: ").strip() or None
            data['doctor'] = input("  主治医生: ").strip() or None
            data['diagnosis'] = input("  诊断: ").strip() or None
            pid = PatientService.add(data)
            _audit('patient.add', target=f'P{pid:03d}', detail=f"姓名 {data['name']}")
            print(f"  ✅ 新增成功！P{pid:03d}，已创建默认阈值")
            input("\n  回车继续...")

        elif choice == '8':
            if not _allow('collect.manual'):
                input("\n  回车继续..."); continue
            print("\n  正在手动触发一次采集...")
            monitor._tick()
            _audit('collect.manual', detail='手动触发一次采集')
            print("  ✅ 采集完成")
            input("\n  回车继续...")

        elif choice == '9':
            print("\n  修改登录密码")
            old = getpass.getpass("  原密码: ")
            new = getpass.getpass("  新密码（至少 6 位）: ")
            again = getpass.getpass("  再次输入新密码: ")
            if new != again:
                print("  ❌ 两次输入不一致")
            else:
                try:
                    auth_service.change_password(user, old, new, ip='local')
                    print("  ✅ 密码已修改，请重新登录")
                    input("\n  回车继续...")
                    monitor.stop()
                    return
                except auth_service.AuthError as e:
                    print(f"  ❌ {e}")
            input("\n  回车继续...")

        elif choice == '10':
            if not _allow('audit.view'):
                input("\n  回车继续..."); continue
            items = auth_service.list_audit(limit=50)
            print(f"\n  🔐 最近审计记录（{len(items)} 条）")
            print(f"  {'时间':<20}{'账号':<10}{'角色':<10}{'操作':<16}{'对象'}")
            print("  " + "-" * 68)
            for a in items:
                print(f"  {a['created_at']:<20}{a['username']:<10}{a['role']:<10}"
                      f"{a['action_label']:<16}{a['target'] or '-'}")
            input("\n  回车继续...")

        elif choice == '0':
            monitor.stop()
            print("\n  👋 再见！")
            break
        else:
            print("\n  ⚠️ 无效选择"); time.sleep(0.5)


def _ask_pid():
    patients = PatientService.list_active()
    if not patients:
        print("\n  ❌ 没有在院患者"); input(); return None
    print(f"\n  在院患者:")
    for p in patients:
        print(f"    P{p['patient_id']:03d} {p['name']} ({p['ward_no']}-{p['bed_no']})")
    raw = input("  输入患者编号 (q 返回): ").strip()
    if raw.lower() == 'q': return None
    try:
        pid = int(raw)
        if any(p['patient_id'] == pid for p in patients):
            return pid
    except ValueError: pass
    print("  ❌ 无效编号")
    return None


def _cli_print_report(pid, operator):
    """CLI 打印：列出打印机供选择；输入 p 走浏览器打印预览"""
    printers = print_service.list_printers()
    if not printers:
        print("  (未检测到打印机，改用浏览器打印预览)")
        return print_service.print_report(pid, operator=operator, force_browser=True)

    print("\n  可用打印机:")
    for i, p in enumerate(printers, 1):
        print(f"    {i}. {p['name']}" + ('（默认）' if p['default'] else ''))
    sel = input("  选择打印机编号（回车=系统默认，p=浏览器预览）: ").strip().lower()
    if sel == 'p':
        return print_service.print_report(pid, operator=operator, force_browser=True)

    printer = None
    if sel:
        try:
            idx = int(sel)
            if 1 <= idx <= len(printers):
                printer = printers[idx - 1]['name']
            else:
                print("  ⚠️ 编号超出范围，使用系统默认打印机")
        except ValueError:
            print("  ⚠️ 无效输入，使用系统默认打印机")
    return print_service.print_report_direct(pid, operator=operator, printer=printer)


def _cli_alarm(violations):
    print("\n" + "💥" * 20)
    print("  🚨 检测到生理信号超限！")
    for v in violations:
        unit = METRIC_UNITS.get(v['metric_type'], '')
        direction = '过低' if v['violation_type'] == 'low' else '过高'
        print(f"    → {v['patient_name']} P{v['patient_id']:03d} | "
              f"{v['metric_name']} {v['current_value']}{unit} ({direction}) | "
              f"范围 {v['lower_bound']}~{v['upper_bound']}{unit}")
    print("💥" * 20 + "\n")


# ═══════════════════════════════════════════════════════════
#  GUI 模式 —— 当 tkinter 可用时使用
# ═══════════════════════════════════════════════════════════

REFRESH_MS = 3000

# ── 扁平化主题（与 Web 端同一套视觉语言）────────────────────────
UI_BG = '#f4f6fb'
UI_CARD = '#ffffff'
UI_LINE = '#e3e8f2'
UI_TEXT = '#0f172a'
UI_MUTED = '#64748b'
UI_ACCENT = '#2563eb'
UI_ACCENT_2 = '#1d4ed8'
UI_HEAD = '#f1f5fb'
UI_SOFT = '#f9fbfe'
UI_FONT = 'TkDefaultFont'


def _pick_ui_font(root):
    """优先使用系统里较现代的中文无衬线字体"""
    try:
        import tkinter.font as tkfont
        families = set(tkfont.families(root))
    except Exception:
        families = set()
    for name in ('Microsoft YaHei UI', 'Microsoft YaHei', 'PingFang SC',
                 'Noto Sans CJK SC', 'WenQuanYi Micro Hei', 'DejaVu Sans'):
        if name in families:
            return name
    return 'TkDefaultFont'


def _setup_styles(root):
    """clam + 自定义配色：去掉 90 年代灰底凸起控件，换成扁平卡片风格"""
    global UI_FONT
    UI_FONT = _pick_ui_font(root)
    style = ttk.Style(root)
    try:
        style.theme_use('clam')
    except tk.TclError:
        pass
    root.configure(bg=UI_BG)

    base = (UI_FONT, 10)
    style.configure('.', background=UI_CARD, foreground=UI_TEXT, font=base)
    style.configure('TFrame', background=UI_CARD)
    style.configure('Bg.TFrame', background=UI_BG)
    style.configure('TLabel', background=UI_CARD, foreground=UI_TEXT, font=base)
    style.configure('Muted.TLabel', background=UI_CARD, foreground=UI_MUTED,
                    font=(UI_FONT, 9))
    style.configure('KpiLabel.TLabel', background=UI_CARD, foreground=UI_MUTED,
                    font=(UI_FONT, 9))
    style.configure('KpiValue.TLabel', background=UI_CARD, foreground=UI_TEXT,
                    font=(UI_FONT, 15, 'bold'))

    style.configure('TButton', background='#eef2f8', foreground=UI_TEXT,
                    borderwidth=0, focusthickness=0, padding=(12, 6),
                    font=(UI_FONT, 10))
    style.map('TButton',
              background=[('active', '#e2e8f2'), ('pressed', '#dbe3ef'),
                          ('disabled', '#f3f5f9')],
              foreground=[('disabled', '#98a2b3')])
    style.configure('Accent.TButton', background=UI_ACCENT, foreground='#ffffff',
                    borderwidth=0, padding=(14, 6), font=(UI_FONT, 10, 'bold'))
    style.map('Accent.TButton',
              background=[('active', UI_ACCENT_2), ('pressed', UI_ACCENT_2)],
              foreground=[('disabled', '#cfe0ff')])
    style.configure('Danger.TButton', background='#fef2f2', foreground='#dc2626')
    style.map('Danger.TButton', background=[('active', '#fee2e2')])

    style.configure('TLabelframe', background=UI_CARD, bordercolor=UI_LINE,
                    relief='solid', borderwidth=1)
    style.configure('TLabelframe.Label', background=UI_CARD, foreground=UI_MUTED,
                    font=(UI_FONT, 9, 'bold'))

    style.configure('TNotebook', background=UI_BG, borderwidth=0,
                    tabmargins=(0, 4, 0, 0))
    style.configure('TNotebook.Tab', background='#e8edf6', foreground=UI_MUTED,
                    padding=(18, 8), borderwidth=0, font=(UI_FONT, 10))
    style.map('TNotebook.Tab',
              background=[('selected', UI_CARD)],
              foreground=[('selected', UI_ACCENT)])

    style.configure('Treeview', background=UI_CARD, fieldbackground=UI_CARD,
                    foreground=UI_TEXT, rowheight=30, borderwidth=0,
                    font=(UI_FONT, 10))
    style.map('Treeview',
              background=[('selected', '#dbeafe')],
              foreground=[('selected', UI_TEXT)])
    style.configure('Treeview.Heading', background=UI_HEAD, foreground=UI_MUTED,
                    relief='flat', borderwidth=0, padding=(8, 8),
                    font=(UI_FONT, 9, 'bold'))
    style.map('Treeview.Heading', background=[('active', '#e6edf8')])

    style.configure('TEntry', fieldbackground=UI_CARD, bordercolor=UI_LINE,
                    lightcolor=UI_LINE, darkcolor=UI_LINE, padding=6)
    style.configure('TCombobox', fieldbackground=UI_CARD, padding=5)
    style.configure('TPanedwindow', background=UI_BG)


if GUI_AVAILABLE:
    class PatientMonitorApp:
        """主应用"""
        def __init__(self, root, session):
            self.root = root
            self.session = session
            self.user = session['user']
            self.root.title("患者监护系统 - Patient Monitoring System")
            self.root.geometry("1180x760")
            self.root.minsize(1000, 640)
            init_database()
            _setup_styles(self.root)
            self.monitor = MonitorService(
                interval=30,
                on_alarm=self._handle_alarm,
                on_data_update=self._schedule_refresh)
            self.selected_patient_id = None
            self._build_ui()
            self._refresh()
            self.monitor.start()

        def _audit(self, action, target='', detail=''):
            auth_service.audit(self.user, action, target=target, detail=detail, ip='local')

        def _build_kpis(self):
            bar = tk.Frame(self.root, bg=UI_BG)
            bar.pack(fill=tk.X, padx=10, pady=(10, 0))
            self.kpi_vars = {}
            cards = [('patients', '在院患者'), ('alarms', '待处理报警'),
                     ('updated', '最后刷新'), ('who', '当前用户')]
            for i, (key, title) in enumerate(cards):
                card = tk.Frame(bar, bg=UI_CARD, highlightbackground=UI_LINE,
                                highlightthickness=1)
                card.pack(side=tk.LEFT, fill=tk.X, expand=True,
                          padx=(0 if i == 0 else 8, 0))
                tk.Label(card, text=title, bg=UI_CARD, fg=UI_MUTED,
                         font=(UI_FONT, 9)).pack(anchor='w', padx=14, pady=(9, 0))
                var = tk.StringVar(value='—')
                self.kpi_vars[key] = var
                tk.Label(card, textvariable=var, bg=UI_CARD, fg=UI_TEXT,
                         font=(UI_FONT, 14, 'bold')).pack(anchor='w', padx=14, pady=(1, 9))
            self.kpi_vars['who'].set(f"{self.user['display_name']} · {self.user['role_name']}")

        def _build_ui(self):
            menubar = tk.Menu(self.root)
            file_menu = tk.Menu(menubar, tearoff=0)
            if auth_service.can(self.user, 'patient.write'):
                file_menu.add_command(label="新增患者", command=self._on_add_patient)
                file_menu.add_command(label="阈值设置", command=self._on_set_thresholds)
            if auth_service.can(self.user, 'report.view'):
                file_menu.add_command(label="生成报告", command=self._on_generate_report)
                file_menu.add_command(label="打印报告", command=self._on_print_report)
            file_menu.add_separator()
            file_menu.add_command(label="修改密码", command=self._on_password)
            file_menu.add_command(label="退出登录", command=self._on_quit)
            menubar.add_cascade(label="操作", menu=file_menu)

            if auth_service.can(self.user, 'audit.view'):
                audit_menu = tk.Menu(menubar, tearoff=0)
                audit_menu.add_command(label="查看审计日志", command=self._on_audit_log)
                menubar.add_cascade(label="审计", menu=audit_menu)

            help_menu = tk.Menu(menubar, tearoff=0)
            help_menu.add_command(label="关于", command=self._on_about)
            menubar.add_cascade(label="帮助", menu=help_menu)
            self.root.config(menu=menubar)

            self.status_var = tk.StringVar(value="系统启动中...")
            tk.Label(self.root, textvariable=self.status_var, anchor='w',
                     bg=UI_BG, fg=UI_MUTED, padx=14, pady=6,
                     font=(UI_FONT, 9)).pack(side=tk.BOTTOM, fill=tk.X)

            self._build_kpis()

            paned = ttk.Panedwindow(self.root, orient=tk.HORIZONTAL)
            paned.pack(fill=tk.BOTH, expand=True, padx=10, pady=(6, 8))

            left = ttk.LabelFrame(paned, text=" 在院患者 ")
            paned.add(left, weight=1)
            sf = ttk.Frame(left); sf.pack(fill=tk.X, padx=5, pady=(5, 2))
            ttk.Label(sf, text="搜索:").pack(side=tk.LEFT)
            self.search_var = tk.StringVar()
            self.search_var.trace_add('write', lambda *_: self._refresh_patient_list())
            ttk.Entry(sf, textvariable=self.search_var).pack(side=tk.LEFT, fill=tk.X, expand=True)
            cols = ('id', 'name', 'gender', 'ward', 'bed')
            self.patient_tree = ttk.Treeview(left, columns=cols, show='headings', height=20)
            for c, t, w in [('id','编号',50),('name','姓名',70),('gender','性别',45),('ward','病房',55),('bed','床位',50)]:
                self.patient_tree.heading(c, text=t); self.patient_tree.column(c, width=w, anchor='center')
            self.patient_tree.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
            self.patient_tree.bind('<<TreeviewSelect>>', self._on_patient_select)
            self.patient_tree.tag_configure('odd', background=UI_SOFT)
            bf = ttk.Frame(left); bf.pack(fill=tk.X, padx=5, pady=5)
            can_write = auth_service.can(self.user, 'patient.write')
            self.btn_add = ttk.Button(bf, text="＋ 新增", style='Accent.TButton',
                                      command=self._on_add_patient)
            self.btn_add.pack(side=tk.LEFT, padx=2)
            self.btn_discharge = ttk.Button(bf, text="办理出院", style='Danger.TButton',
                                            command=self._on_discharge)
            self.btn_discharge.pack(side=tk.LEFT, padx=2)
            if not can_write:
                self.btn_add.state(['disabled'])
                self.btn_discharge.state(['disabled'])

            right = ttk.Frame(paned)
            paned.add(right, weight=3)
            self.notebook = ttk.Notebook(right)
            self.notebook.pack(fill=tk.BOTH, expand=True)

            # Tab 1: 实时监测
            t1 = ttk.Frame(self.notebook); self.notebook.add(t1, text="实时监测")
            info_frame = ttk.LabelFrame(t1, text=" 患者基本信息 ")
            info_frame.pack(fill=tk.X, padx=8, pady=8)
            self.info_labels = {}
            for i, key in enumerate(['姓名','编号','病房','医生','诊断']):
                ttk.Label(info_frame, text=f"{key}:", font=("",10,"bold")).grid(
                    row=0, column=i*2, sticky='w', padx=(8,4), pady=4)
                lbl = ttk.Label(info_frame, text="—"); lbl.grid(row=0, column=i*2+1, sticky='w', padx=(0,16), pady=4)
                self.info_labels[key] = lbl
            dlg = ttk.LabelFrame(t1, text=" 生命体征 "); dlg.pack(fill=tk.X, padx=8, pady=4)
            dcols = ('time','pulse','temp','sbp','dbp','hr','ecg','status')
            self.data_tree = ttk.Treeview(dlg, columns=dcols, show='headings', height=6)
            for c, t in zip(dcols, ['时间','脉搏','体温','收缩压','舒张压','心率','ECG','状态']):
                self.data_tree.heading(c, text=t)
                self.data_tree.column(c, width=140 if c == 'time' else 90, anchor='center')
            self.data_tree.column('ecg', width=140); self.data_tree.column('status', width=70)
            self.data_tree.pack(fill=tk.X, padx=5, pady=5)
            thf = ttk.LabelFrame(t1, text=" 安全阈值 "); thf.pack(fill=tk.X, padx=8, pady=4)
            self.threshold_labels = {}
            for i, m in enumerate(['pulse','temperature','systolic_bp','diastolic_bp','heart_rate']):
                ttk.Label(thf, text=METRIC_NAMES[m], style='Muted.TLabel').grid(
                    row=0, column=i, padx=12, pady=(6, 0), sticky='w')
                lbl = ttk.Label(thf, text="—")
                lbl.grid(row=1, column=i, padx=12, pady=(0, 8), sticky='w')
                thf.columnconfigure(i, weight=1, uniform='th')
                self.threshold_labels[m] = lbl

            # Tab 2: 报警
            t2 = ttk.Frame(self.notebook); self.notebook.add(t2, text="待处理报警")
            tb = ttk.Frame(t2); tb.pack(fill=tk.X, padx=8, pady=8)
            ttk.Button(tb, text="确认选中报警", style='Accent.TButton',
                       command=self._on_confirm_alarm).pack(side=tk.LEFT)
            ttk.Button(tb, text="刷新", command=self._refresh_alarm).pack(side=tk.LEFT, padx=5)
            self.alarm_count_var = tk.StringVar(value="")
            ttk.Label(tb, textvariable=self.alarm_count_var, foreground='red',
                      font=("",10,"bold")).pack(side=tk.RIGHT)
            acols = ('time','patient','ward','metric','value','range','vtype')
            self.alarm_tree = ttk.Treeview(t2, columns=acols, show='headings')
            for c, t in zip(acols, ['报警时间','患者','病房','指标','当前值','安全范围','违规类型']):
                self.alarm_tree.heading(c, text=t); self.alarm_tree.column(c, width=110, anchor='center')
            self.alarm_tree.column('metric', width=140)
            self.alarm_tree.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0,8))
            self.alarm_tree.tag_configure('odd', background=UI_SOFT)

            # Tab 3: 历史日志
            t3 = ttk.Frame(self.notebook); self.notebook.add(t3, text="历史日志")
            hcols = ('time','pulse','temp','sbp','dbp','hr','ecg')
            self.history_tree = ttk.Treeview(t3, columns=hcols, show='headings')
            for c, t in zip(hcols, ['时间','脉搏','体温','收缩压','舒张压','心率','ECG']):
                self.history_tree.heading(c, text=t)
                self.history_tree.column(c, width=110 if c!='ecg' else 140, anchor='center')
            self.history_tree.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
            self.history_tree.tag_configure('odd', background=UI_SOFT)

        def _schedule_refresh(self): self.root.after(0, self._refresh)

        def _refresh(self):
            self._refresh_patient_list()
            self._refresh_selected_patient()
            self._refresh_alarm()
            now = datetime.now().strftime('%H:%M:%S')
            self.status_var.set(
                f"用户: {self.user['display_name']}（{self.user['role_name']}）"
                f"  |  最后更新: {now}  |  定时采集运行中 (间隔 30 秒)")
            self.kpi_vars['patients'].set(str(len(self.patient_tree.get_children())))
            self.kpi_vars['alarms'].set(str(len(self.alarm_tree.get_children())))
            self.kpi_vars['updated'].set(now)
            self.root.after(REFRESH_MS, self._refresh)

        def _refresh_patient_list(self):
            for item in self.patient_tree.get_children():
                self.patient_tree.delete(item)
            kw = self.search_var.get().strip()
            for idx, p in enumerate(PatientService.list_active()):
                if kw and kw not in (p['name'] or '') and kw not in (p['ward_no'] or ''):
                    continue
                self.patient_tree.insert('', tk.END, iid=str(p['patient_id']),
                    values=(p['patient_id'], p['name'], p['gender'], p['ward_no'], p['bed_no']),
                    tags=('odd',) if idx % 2 else ())
            # 刷新重排后恢复选中项，避免每 3 秒把高亮清掉
            if self.selected_patient_id and self.patient_tree.exists(str(self.selected_patient_id)):
                self.patient_tree.selection_set(str(self.selected_patient_id))

        def _on_patient_select(self, _e):
            sel = self.patient_tree.selection()
            if sel:
                self.selected_patient_id = int(sel[0])
                self._refresh_selected_patient()

        def _refresh_selected_patient(self):
            pid = self.selected_patient_id
            p = PatientService.get(pid) if pid else None
            if not p:
                for k in self.info_labels: self.info_labels[k].config(text="—")
                for m in self.threshold_labels: self.threshold_labels[m].config(text="—")
                for tree in (self.data_tree, self.history_tree):
                    for it in tree.get_children(): tree.delete(it)
                return
            self.info_labels['姓名'].config(text=p['name'])
            self.info_labels['编号'].config(text=f"P{p['patient_id']:03d}")
            self.info_labels['病房'].config(text=f"{p['ward_no']} 房 {p['bed_no']} 床")
            self.info_labels['医生'].config(text=p['doctor'] or '—')
            self.info_labels['诊断'].config(text=p['diagnosis'] or '—')
            t_map = {t['metric_type']: t for t in ThresholdDAO.get_by_patient(pid)}
            for m in ['pulse','temperature','systolic_bp','diastolic_bp','heart_rate']:
                t = t_map.get(m)
                self.threshold_labels[m].config(
                    text=f"{t['lower_bound']} ~ {t['upper_bound']} {METRIC_UNITS[m]}" if t else "—")
            for it in self.data_tree.get_children(): self.data_tree.delete(it)
            for idx, l in enumerate(LogDAO.get_latest(pid, limit=10)):
                st = self._judge(pid, l)
                stxt = {'ok':'正常','warn':'超限'}.get(st,'—')
                self.data_tree.insert('', tk.END, values=(
                    l['record_time'], l['pulse'], l['temperature'],
                    l['systolic_bp'], l['diastolic_bp'], l['heart_rate'],
                    l['ecg_summary'], stxt),
                    tags=('warn',) if st == 'warn' else (('odd',) if idx % 2 else ()))
            self.data_tree.tag_configure('warn', background='#fff1f2')
            self.data_tree.tag_configure('odd', background=UI_SOFT)
            for it in self.history_tree.get_children(): self.history_tree.delete(it)
            for idx, l in enumerate(LogDAO.get_range(pid)[-50:]):
                self.history_tree.insert('', tk.END, values=(
                    l['record_time'], l['pulse'], l['temperature'],
                    l['systolic_bp'], l['diastolic_bp'], l['heart_rate'], l['ecg_summary']),
                    tags=('odd',) if idx % 2 else ())

        def _judge(self, pid, log):
            t_map = {t['metric_type']: t for t in ThresholdDAO.get_by_patient(pid)}
            for m in ['pulse','temperature','systolic_bp','diastolic_bp','heart_rate']:
                v = log.get(m)
                if v is None or m not in t_map: continue
                t = t_map[m]
                if v < t['lower_bound'] or v > t['upper_bound']: return 'warn'
            return 'ok'

        def _refresh_alarm(self):
            for it in self.alarm_tree.get_children(): self.alarm_tree.delete(it)
            alarms = AlarmService.list_pending()
            for idx, a in enumerate(alarms):
                mt = a['metric_type']
                self.alarm_tree.insert('', tk.END, iid=str(a['alarm_id']), values=(
                    a['alarm_time'], a['patient_name'], f"{a['ward_no']}-{a['bed_no']}",
                    METRIC_NAMES.get(mt, mt), a['current_value'],
                    f"{a['threshold_lower']} ~ {a['threshold_upper']}",
                    VIOLATION_NAMES.get(a.get('violation_type') or '', '-')),
                    tags=('odd',) if idx % 2 else ())
            self.alarm_count_var.set(f"待处理: {len(alarms)}")

        def _handle_alarm(self, vs): self.root.after(0, lambda: self._alarm_dialog(vs))

        def _alarm_dialog(self, vs):
            top = tk.Toplevel(self.root)
            top.title("⚠️ 生理信号超限报警")
            top.geometry("560x280")
            top.configure(bg=UI_CARD); top.attributes('-topmost', True)
            tk.Label(top, text="⚠ 检测到以下患者生理信号超出安全范围！",
                     font=(UI_FONT, 12, "bold"), bg=UI_CARD,
                     fg='#dc2626').pack(pady=10)
            frame = ttk.Frame(top); frame.pack(fill=tk.BOTH, expand=True, padx=15, pady=5)
            tree = ttk.Treeview(frame, columns=('name','metric','value','range'), show='headings', height=6)
            for c,t,w in [('name','患者',100),('metric','指标',100),('value','当前值',100),('range','安全范围',150)]:
                tree.heading(c, text=t); tree.column(c, width=w, anchor='center')
            tree.pack(fill=tk.BOTH, expand=True)
            for v in vs:
                unit = METRIC_UNITS.get(v['metric_type'], '')
                dir = '过低' if v['violation_type']=='low' else '过高'
                tree.insert('', tk.END, values=(
                    v['patient_name'], v['metric_name'],
                    f"{v['current_value']} {unit} ({dir})",
                    f"{v['lower_bound']} ~ {v['upper_bound']} {unit}"))
            ttk.Button(top, text="我知道了", style='Accent.TButton',
                       command=top.destroy).pack(pady=10)

        def _on_confirm_alarm(self):
            sel = self.alarm_tree.selection()
            if not sel:
                messagebox.showinfo("提示", "请先选择一条报警记录"); return
            if not messagebox.askyesno("确认", "确定已处理该报警？"): return
            for iid in sel:
                AlarmService.confirm(int(iid), handler=self.user['display_name'],
                                     note='GUI 确认处理')
                self._audit('alarm.confirm', target=f'#{iid}')
            self._refresh_alarm(); messagebox.showinfo("成功", "报警已标记为已处理")

        def _on_add_patient(self):
            dlg = tk.Toplevel(self.root); dlg.title("新增患者"); dlg.geometry("400x380")
            dlg.transient(self.root); dlg.grab_set()
            entries = {}
            for i,(k,l) in enumerate([('name','姓名 *'),('gender','性别(男/女) *'),('age','年龄'),
                    ('ward_no','病房号'),('bed_no','床位号'),('doctor','主治医生'),('diagnosis','诊断')]):
                ttk.Label(dlg, text=l).grid(row=i, column=0, sticky='e', padx=8, pady=4)
                v = tk.StringVar(); ttk.Entry(dlg, textvariable=v, width=25).grid(row=i, column=1, padx=4, pady=4)
                entries[k] = v
            def submit():
                data = {k: v.get().strip() for k,v in entries.items()}
                if not data['name'] or not data['gender']:
                    messagebox.showerror("错误", "姓名和性别必填", parent=dlg); return
                data['age'] = int(data['age']) if data['age'].isdigit() else None
                pid = PatientService.add(data)
                self._audit('patient.add', target=f'P{pid:03d}', detail=f"姓名 {data['name']}")
                messagebox.showinfo("成功", f"新增 P{pid:03d}", parent=dlg)
                dlg.destroy(); self._refresh()
            ttk.Button(dlg, text="提交", style='Accent.TButton',
                       command=submit).grid(row=7, column=0, columnspan=2, pady=15)

        def _on_discharge(self):
            if not self.selected_patient_id:
                messagebox.showinfo("提示", "请先在左侧选择患者"); return
            p = PatientService.get(self.selected_patient_id)
            if messagebox.askyesno("出院确认", f"确定让 {p['name']} (P{p['patient_id']:03d}) 出院？"):
                PatientService.discharge(p['patient_id'])
                self._audit('patient.discharge', target=f"P{p['patient_id']:03d}")
                self.selected_patient_id = None; self._refresh()

        def _on_set_thresholds(self):
            if not self.selected_patient_id:
                messagebox.showinfo("提示", "请先在左侧选择患者"); return
            pid = self.selected_patient_id
            p = PatientService.get(pid)
            t_map = {t['metric_type']: t for t in ThresholdDAO.get_by_patient(pid)}
            dlg = tk.Toplevel(self.root); dlg.title(f"阈值设置 - {p['name']}"); dlg.geometry("450x380")
            dlg.transient(self.root); dlg.grab_set()
            ttk.Label(dlg, text="指标", font=("",10,"bold")).grid(row=0, column=0, padx=10, pady=8)
            ttk.Label(dlg, text="下限", font=("",10,"bold")).grid(row=0, column=1, padx=10, pady=8)
            ttk.Label(dlg, text="上限", font=("",10,"bold")).grid(row=0, column=2, padx=10, pady=8)
            ttk.Label(dlg, text="单位", font=("",10,"bold")).grid(row=0, column=3, padx=10, pady=8)
            entries = {}
            for i, m in enumerate(['pulse','temperature','systolic_bp','diastolic_bp','heart_rate']):
                row = i+1
                ttk.Label(dlg, text=METRIC_NAMES[m]).grid(row=row, column=0, sticky='e', padx=8, pady=4)
                cur = t_map.get(m, {})
                lv = tk.StringVar(value=str(cur.get('lower_bound','')))
                hv = tk.StringVar(value=str(cur.get('upper_bound','')))
                ttk.Entry(dlg, textvariable=lv, width=10).grid(row=row, column=1, padx=8, pady=4)
                ttk.Entry(dlg, textvariable=hv, width=10).grid(row=row, column=2, padx=8, pady=4)
                ttk.Label(dlg, text=METRIC_UNITS[m]).grid(row=row, column=3, padx=8, pady=4)
                entries[m] = (lv, hv)
            def save():
                for m,(lv,hv) in entries.items():
                    try:
                        lo, hi = float(lv.get()), float(hv.get())
                        if lo >= hi:
                            messagebox.showerror("错误", f"{METRIC_NAMES[m]}: 下限<上限", parent=dlg); return
                        ThresholdDAO.upsert(pid, m, lo, hi, setter=self.user['display_name'])
                        self._audit('threshold.update', target=f'P{pid:03d}',
                                    detail=f'{METRIC_NAMES[m]} {lo}~{hi}')
                    except ValueError:
                        messagebox.showerror("错误", f"{METRIC_NAMES[m]}: 请输入数字", parent=dlg); return
                messagebox.showinfo("成功", "阈值已保存", parent=dlg)
                dlg.destroy(); self._refresh_selected_patient()
            ttk.Button(dlg, text="保存阈值", style='Accent.TButton',
                       command=save).grid(row=6, column=1, columnspan=2, pady=20)

        def _on_generate_report(self):
            if not self.selected_patient_id:
                messagebox.showinfo("提示", "请先在左侧选择患者"); return
            report = ReportService.generate(self.selected_patient_id)
            if report is None: messagebox.showerror("错误", "无法生成报告"); return
            self._audit('report.view', target=f"P{self.selected_patient_id:03d}")
            dlg = tk.Toplevel(self.root); dlg.title("病情报告"); dlg.geometry("720x600")
            text = tk.Text(dlg, font=("Consolas",10), wrap='none'); text.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
            text.insert('1.0', report); text.config(state='disabled')
            def save():
                path = filedialog.asksaveasfilename(
                    defaultextension=".txt",
                    initialfile=f"report_P{self.selected_patient_id:03d}.txt",
                    filetypes=[("文本文件","*.txt"),("所有文件","*.*")])
                if path:
                    open(path,'w',encoding='utf-8').write(report)
                    messagebox.showinfo("成功", f"已保存:\n{path}")
            bf = ttk.Frame(dlg); bf.pack(fill=tk.X, pady=5)
            ttk.Button(bf, text="保存报告", command=save).pack(side=tk.LEFT, padx=10)
            ttk.Button(bf, text="打印",
                       command=lambda: self._print_patient(self.selected_patient_id, parent=dlg)
                       ).pack(side=tk.LEFT, padx=4)
            ttk.Button(bf, text="关闭", command=dlg.destroy).pack(side=tk.RIGHT, padx=10)

        def _on_print_report(self):
            if not self.selected_patient_id:
                messagebox.showinfo("提示", "请先在左侧选择患者"); return
            self._print_patient(self.selected_patient_id)

        def _print_patient(self, pid, parent=None):
            parent = parent or self.root
            printers = print_service.list_printers()
            default_name = print_service.default_printer()

            dlg = tk.Toplevel(parent); dlg.title("打印病情报告"); dlg.geometry("440x235")
            dlg.transient(parent); dlg.grab_set(); dlg.resizable(False, False)
            tk.Label(dlg, text="选择打印机", font=("", 11, "bold")).pack(pady=(16, 6))

            options = [('', '（系统默认）')] + [
                (p['name'], p['name'] + ('（默认）' if p['default'] else '')) for p in printers]
            combo = ttk.Combobox(dlg, values=[o[1] for o in options],
                                 state='readonly', width=34)
            if printers:
                combo.current(next((i for i, o in enumerate(options)
                                    if o[0] == default_name), 0))
            else:
                combo.current(0)
            combo.pack(pady=4)

            tip = tk.StringVar(value=(
                f"检测到 {len(printers)} 台打印机" if printers else
                "未检测到系统打印机：可使用浏览器打印预览（可选打印机/另存为 PDF）"))
            tk.Label(dlg, textvariable=tip, foreground="#666").pack(pady=4)

            def do_direct():
                if not printers:
                    messagebox.showinfo("提示", "未检测到打印机，请使用浏览器打印预览",
                                        parent=dlg)
                    return
                name = options[combo.current()][0] or None
                try:
                    res = print_service.print_report_direct(
                        pid, operator=self.user['display_name'], printer=name)
                except print_service.PrintError as e:
                    messagebox.showerror("打印失败", str(e), parent=dlg); return
                self._audit('report.print', target=f"P{pid:03d}",
                            detail=f"打印机 {res['printer']}")
                dlg.destroy()
                messagebox.showinfo("打印", f"已提交到「{res['printer']}」", parent=parent)

            def do_preview():
                try:
                    res = print_service.print_report(pid, operator=self.user['display_name'],
                                                     force_browser=True)
                except print_service.PrintError as e:
                    messagebox.showerror("打印失败", str(e), parent=dlg); return
                self._audit('report.print', target=f"P{pid:03d}", detail='浏览器打印预览')
                dlg.destroy()
                modal = messagebox.showinfo if res['ok'] else messagebox.showwarning
                modal("打印", res['message'], parent=parent)

            bf = ttk.Frame(dlg); bf.pack(pady=10)
            ttk.Button(bf, text="直接打印", style='Accent.TButton',
                       command=do_direct).pack(side=tk.LEFT, padx=6)
            ttk.Button(bf, text="浏览器打印预览", command=do_preview).pack(side=tk.LEFT, padx=6)
            ttk.Button(bf, text="取消", command=dlg.destroy).pack(side=tk.LEFT, padx=6)

        def _on_about(self):
            messagebox.showinfo("关于",
                "患者监护系统 (Patient Monitoring System)\n"
                "──────────────────────────────────\n"
                "《软件工程》综合实验\n"
                "技术栈: Python 3 + SQLite + tkinter\n"
                f"当前用户: {self.user['display_name']}（{self.user['role_name']}）")

        def _on_password(self):
            dlg = tk.Toplevel(self.root); dlg.title("修改登录密码"); dlg.geometry("380x250")
            dlg.transient(self.root); dlg.grab_set()
            tk.Label(dlg, text=f"账号: {self.user['username']}（{self.user['role_name']}）",
                     foreground="#555").pack(pady=(14, 6))
            frm = ttk.Frame(dlg); frm.pack()
            vars_ = []
            for i, text in enumerate(['原密码', '新密码', '确认新密码']):
                ttk.Label(frm, text=text).grid(row=i, column=0, sticky='e', padx=6, pady=6)
                v = tk.StringVar(); vars_.append(v)
                ttk.Entry(frm, textvariable=v, show='*', width=22).grid(row=i, column=1, pady=6)
            def submit():
                if vars_[1].get() != vars_[2].get():
                    messagebox.showerror("错误", "两次输入的新密码不一致", parent=dlg); return
                try:
                    auth_service.change_password(self.user, vars_[0].get(),
                                                 vars_[1].get(), ip='local')
                except auth_service.AuthError as e:
                    messagebox.showerror("错误", str(e), parent=dlg); return
                messagebox.showinfo("成功", "密码已修改，请重新登录", parent=dlg)
                dlg.destroy(); self._on_quit()
            ttk.Button(dlg, text="提交", style='Accent.TButton',
                       command=submit).pack(pady=8)

        def _on_audit_log(self):
            items = auth_service.list_audit(limit=200)
            dlg = tk.Toplevel(self.root); dlg.title("审计日志"); dlg.geometry("880x520")
            cols = ('time', 'user', 'role', 'action', 'target', 'detail', 'ip')
            tree = ttk.Treeview(dlg, columns=cols, show='headings')
            for c, t, w in [('time','时间',150),('user','账号',90),('role','角色',70),
                            ('action','操作',120),('target','对象',90),('detail','详情',230),('ip','来源',90)]:
                tree.heading(c, text=t); tree.column(c, width=w, anchor='center')
            tree.column('detail', anchor='w')
            for a in items:
                tree.insert('', tk.END, values=(a['created_at'], a['username'], a['role'],
                                                a['action_label'], a['target'] or '',
                                                a['detail'] or '', a['ip'] or ''))
            tree.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
            ttk.Button(dlg, text="关闭", command=dlg.destroy).pack(pady=6)

        def _on_quit(self):
            auth_service.logout(self.session.get('token'), ip='local')
            self.monitor.stop(); self.root.destroy()


# ═══════════════════════════════════════════════════════════
#  入口
# ═══════════════════════════════════════════════════════════

def _login_dialog(root):
    """模态登录框；返回 {'token','user'} 或 None"""
    result = {'session': None}
    dlg = tk.Toplevel(root)
    dlg.title("登录 - 患者监护系统")
    dlg.geometry("380x260")
    dlg.transient(root); dlg.grab_set(); dlg.resizable(False, False)
    tk.Label(dlg, text="患者监护系统", font=("", 14, "bold")).pack(pady=(18, 2))
    tk.Label(dlg, text="请使用院内账号登录，所有操作将记入审计日志",
             foreground="#888").pack()
    frm = ttk.Frame(dlg); frm.pack(pady=12)
    ttk.Label(frm, text="账号").grid(row=0, column=0, sticky='e', padx=6, pady=6)
    uvar = tk.StringVar(); u_entry = ttk.Entry(frm, textvariable=uvar, width=22)
    u_entry.grid(row=0, column=1, pady=6)
    ttk.Label(frm, text="密码").grid(row=1, column=0, sticky='e', padx=6, pady=6)
    pvar = tk.StringVar(); p_entry = ttk.Entry(frm, textvariable=pvar, width=22, show='*')
    p_entry.grid(row=1, column=1, pady=6)
    err = tk.StringVar()
    ttk.Label(dlg, textvariable=err, foreground="#c62828").pack()

    def submit(*_):
        try:
            result['session'] = auth_service.login(uvar.get(), pvar.get(), ip='local')
        except auth_service.AuthError as e:
            err.set(str(e)); pvar.set(''); p_entry.focus_set(); return
        dlg.destroy()

    ttk.Button(dlg, text="登 录", style='Accent.TButton', command=submit).pack(pady=8)
    dlg.bind('<Return>', submit)
    u_entry.focus_set()
    root.wait_window(dlg)
    return result['session']


def run_gui_tk():
    """tkinter GUI 模式（备用）—— 修复 WSLg / Windows 高 DPI 下窗口不可见/越界问题"""
    if not GUI_AVAILABLE:
        print("❌ 未安装 PySide6，且当前环境没有 tkinter。")
        print("   请执行 `pip install PySide6` 使用桌面模式，或用默认的 Web 模式：python3 main.py")
        return
    if sys.platform == 'win32':
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # 修复 Windows 高 DPI 模糊/偏移
        except Exception:
            pass
    try:
        root = tk.Tk()
    except tk.TclError as e:
        print(f"❌ 无法打开图形界面（{e}）")
        print("   无图形环境下请使用 Web 模式：python3 main.py")
        return
    root.withdraw()
    session = _login_dialog(root)
    if not session:
        root.destroy()
        print("❌ 未登录或取消登录，程序退出")
        return
    app = PatientMonitorApp(root, session)
    root.update_idletasks()
    # 屏幕可能报告物理像素（如 WSLg 2520x1680），用 85% 比例+固定左上偏移，避免窗口超出可视区
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    ww, wh = min(1100, int(sw * 0.85)), min(700, int(sh * 0.85))
    root.geometry(f"{ww}x{wh}+60+40")
    root.deiconify()
    root.state('normal')
    root.lift()
    root.focus_force()
    print(f"✅ GUI 已启动 — {ww}x{wh}（屏幕 {sw}x{sh}）。若仍不可见请用 Web 模式: python3 main.py")
    try:
        root.mainloop()
    finally:
        app.monitor.stop()


def run_gui():
    """桌面模式：优先 PySide6，未安装时回退 tkinter"""
    try:
        from src.gui_qt import run_qt
    except ImportError as e:
        print(f"[GUI] 未安装 PySide6（{e}），回退 tkinter 界面。")
        print("      想要现代界面请执行：pip install PySide6")
    else:
        run_qt()
        return
    run_gui_tk()


def main():
    argv = sys.argv[1:]
    if '--version' in argv:
        print('患者监护系统 v1.0.0')
        return
    if '--gui' in argv:
        run_gui()
    elif '--tk' in argv:
        run_gui_tk()
    elif '--cli' in argv:
        cli_mode()
    else:
        # 默认 Web 模式：浏览器界面，WSL / Windows / Linux 全平台可见
        from src.webapp import run_web
        run_web()


if __name__ == '__main__':
    main()
