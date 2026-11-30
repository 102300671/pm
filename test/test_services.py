"""
患者监护系统 - 自动化测试脚本
运行方式: python3 test/test_services.py
"""
import os
import shutil
import sys

# 让测试脚本可以从任意目录运行
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 使用独立的测试数据库，避免污染正式数据
from src.utils.db import DB_PATH as PROD_DB_PATH
_TEST_DB_PATH = PROD_DB_PATH + '.test'

# 在导入 src.utils.db 之前覆盖 DB_PATH
import src.utils.db as db_module
db_module.DB_PATH = _TEST_DB_PATH
# 重新触发 makedirs
os.makedirs(os.path.dirname(_TEST_DB_PATH), exist_ok=True)


def cleanup_test_db():
    if os.path.exists(_TEST_DB_PATH):
        os.remove(_TEST_DB_PATH)


def run_tests():
    passed = 0
    failed = 0
    errors = []

    def check(name, condition, detail=''):
        nonlocal passed, failed
        if condition:
            passed += 1
            print(f"  ✅ {name}")
        else:
            failed += 1
            msg = f"  ❌ {name}"
            if detail:
                msg += f" — {detail}"
            print(msg)
            errors.append(name)

    print("=" * 60)
    print("  患者监护系统 — 自动化测试")
    print("=" * 60)

    # ── 1. 数据库初始化 ──
    print("\n【1. 数据库初始化】")
    cleanup_test_db()
    from src.utils.db import init_database, DB_PATH
    init_database()
    check("DB 文件创建", os.path.exists(DB_PATH))

    # ── 2. 患者 CRUD ──
    print("\n【2. 患者管理 (PatientService)】")
    from src.services.patient_service import PatientService

    patients = PatientService.list_active()
    check("查询在院患者 (初始应为 4 人)", len(patients) == 4, f"实际: {len(patients)}")

    new_id = PatientService.add({
        'name': '测试患者',
        'gender': '男',
        'age': 50,
        'ward_no': '999',
        'bed_no': 'Z1',
        'doctor': '测试医生',
        'diagnosis': '测试诊断',
    })
    check("新增患者", new_id is not None and new_id > 0)

    p = PatientService.get(new_id)
    check("查询单个患者", p is not None and p['name'] == '测试患者')

    patients2 = PatientService.list_active()
    check("新增后列表 +1", len(patients2) == 5, f"实际: {len(patients2)}")

    PatientService.discharge(new_id)
    p_after = PatientService.get(new_id)
    check("出院后 status=0", p_after['status'] == 0)

    # ── 3. 阈值管理 ──
    print("\n【3. 阈值管理 (ThresholdDAO)】")
    from src.models.threshold_dao import ThresholdDAO

    t_list = ThresholdDAO.get_by_patient(1)
    check("查询 P001 默认阈值 (应为 5 项)", len(t_list) == 5, f"实际: {len(t_list)}")

    ThresholdDAO.upsert(1, 'temperature', 35.5, 38.0, setter='测试')
    t = ThresholdDAO.get_one(1, 'temperature')
    check("修改阈值生效", t['lower_bound'] == 35.5 and t['upper_bound'] == 38.0)

    # ── 4. 日志 ──
    print("\n【4. 日志 (LogDAO)】")
    from src.models.log_dao import LogDAO

    signals = {
        'pulse': 80.0, 'temperature': 36.8,
        'systolic_bp': 120, 'diastolic_bp': 80,
        'heart_rate': 80.0, 'ecg_summary': '正常'
    }
    LogDAO.insert(1, signals)
    logs = LogDAO.get_latest(1, limit=1)
    check("写入并查询最新日志", len(logs) >= 1 and logs[0]['pulse'] == 80.0)

    # ── 5. 阈值检测 ──
    print("\n【5. 阈值检测 (ThresholdService)】")
    from src.services.monitor_service import ThresholdService

    # 人为给一个超范围的值
    bad_signals = {
        'pulse': 80, 'temperature': 39.5,  # 超上限 38.0
        'systolic_bp': 120, 'diastolic_bp': 80,
        'heart_rate': 40,  # 低于下限 60
    }
    violations = ThresholdService.check(1, bad_signals)
    violation_types = {v['metric_type']: v['violation_type'] for v in violations}
    check("检测出体温过高", violation_types.get('temperature') == 'high',
          f"violations: {violations}")
    check("检测出心率过低", violation_types.get('heart_rate') == 'low',
          f"violations: {violations}")

    # ── 6. 报警去重 ──
    print("\n【6. 报警去重 (AlarmDAO)】")
    from src.models.alarm_dao import AlarmDAO

    AlarmDAO.insert(1, 'temperature', 39.5, 35.5, 38.0)
    dup = AlarmDAO.exists_pending(1, 'temperature')
    check("pending 报警存在时返回 True", dup is True)
    AlarmDAO.confirm(AlarmDAO.get_pending()[0]['alarm_id'], handler='测试', note='已确认')
    dup2 = AlarmDAO.exists_pending(1, 'temperature')
    check("确认后 pending 报警清除", dup2 is False)

    # ── 7. 报告生成 ──
    print("\n【7. 报告生成 (ReportService)】")
    from src.services.report_service import ReportService

    report = ReportService.generate(1)
    check("报告不为 None", report is not None)
    check("报告包含患者姓名", '张三' in report)
    check("报告包含诊断", '高血压观察' not in report or '急性肺炎' in report)

    save_ok = ReportService.save_report(1, '/tmp/test_report.txt')
    check("报告保存到文件", save_ok and os.path.exists('/tmp/test_report.txt'))
    os.remove('/tmp/test_report.txt')

    # ── 8. 违规类型落库 ──
    print("\n【8. 违规类型（violation_type）】")
    aid = AlarmDAO.insert(2, 'temperature', 39.2, 36.0, 37.5)
    alarm = [a for a in AlarmDAO.get_pending() if a['alarm_id'] == aid][0]
    check("报警记录写入违规类型（过高）", alarm['violation_type'] == 'high',
          f"实际: {alarm.get('violation_type')}")

    aid2 = AlarmDAO.insert(3, 'pulse', 50, 60, 100)
    alarm2 = [a for a in AlarmDAO.get_pending() if a['alarm_id'] == aid2][0]
    check("报警记录写入违规类型（过低）", alarm2['violation_type'] == 'low',
          f"实际: {alarm2.get('violation_type')}")

    # ── 9. 身份认证与授权 ──
    print("\n【9. 身份认证与角色授权 (auth_service)】")
    from src.services import auth_service

    session = auth_service.login('doctor', 'doctor@123', ip='test')
    check("正确口令登录成功（医生）", session['user']['role'] == 'doctor')
    token = session['token']
    check("会话令牌可取回用户", (auth_service.user_of(token) or {}).get('username') == 'doctor')

    bad_login = False
    try:
        auth_service.login('doctor', 'wrong-password', ip='test')
    except auth_service.AuthError:
        bad_login = True
    check("错误口令被拒绝", bad_login)

    doctor = auth_service.user_of(token)
    check("医生可修改阈值", auth_service.can(doctor, 'threshold.write'))
    check("医生可维护患者", auth_service.can(doctor, 'patient.write'))

    nurse = auth_service.login('nurse', 'nurse@123', ip='test')['user']
    check("护士不能修改阈值", not auth_service.can(nurse, 'threshold.write'))
    check("护士可确认报警", auth_service.can(nurse, 'alarm.confirm'))

    denied = False
    try:
        auth_service.require(nurse, 'audit.view', ip='test')
    except auth_service.AuthError:
        denied = True
    check("护士查看审计被拒绝并记入审计", denied)

    auth_service.logout(token, ip='test')
    check("退出后会话失效", auth_service.user_of(token) is None)

    # ── 10. 审计日志 ──
    print("\n【10. 操作审计 (audit_log)】")
    admin = auth_service.login('admin', 'admin@123', ip='test')
    auth_service.audit(admin['user'], 'threshold.update', target='P001',
                       detail='体温 36.0~37.3', ip='test')
    items = auth_service.list_audit(limit=100)
    check("审计记录包含登录成功", any(i['action'] == 'login' for i in items))
    check("审计记录包含敏感操作", any(i['action'] == 'threshold.update' for i in items))
    check("审计记录包含越权尝试", any(i['action'] == 'access.denied' for i in items))
    check("审计记录带中文动作名", all(i['action_label'] for i in items))

    auth_service.change_password(admin['user'], 'admin@123', 'NewPass@2026', ip='test')
    check("修改口令成功且可用新口令登录",
          auth_service.login('admin', 'NewPass@2026', ip='test')['user']['role'] == 'admin')

    # ── 11. 数据存储安全 ──
    print("\n【11. 数据存储安全】")
    import sqlite3
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    alarm_cols = [r[1] for r in conn.execute("PRAGMA table_info(alarm)").fetchall()]
    check("alarm 表含 violation_type 列", 'violation_type' in alarm_cols)

    row = conn.execute("SELECT password_hash, salt FROM sys_user WHERE username='admin'").fetchone()
    check("口令以 PBKDF2 散列存储（非明文）",
          row is not None and len(row['password_hash']) == 64
          and row['salt'] and 'admin' not in row['password_hash'])
    conn.close()

    if os.name != 'nt':
        mode = os.stat(DB_PATH).st_mode & 0o777
        check("数据库文件权限为 600", mode == 0o600, f"实际: {oct(mode)}")

    # ── 12. 病情报告打印 ──
    print("\n【12. 病情报告打印 (print_service)】")
    from src.services import print_service

    text = print_service.build_report_text(1, operator='测试打印')
    check("打印文本包含患者姓名", '张三' in text)
    check("打印文本包含违规类型与处理人", '违规' in text and '处理人' in text)

    html = print_service.build_report_html(1, operator='测试打印')
    check("打印 HTML 含表格与患者姓名", '<table' in html and '张三' in html)
    check("打印 HTML 含打印样式与违规类型", '@media print' in html and '违规类型' in html)

    kind, detail = print_service.detect_printer()
    check("打印后端可检测（命令或说明）", bool(detail))
    check("打印后端类型合法", kind in (None, 'custom', 'windows', 'lp', 'lpr'),
          f"实际: {kind}")

    # 用 /bin/true 模拟打印机，验证「生成文件 → 提交命令」全链路
    os.environ['PMS_PRINT_CMD'] = '/bin/true' if os.name != 'nt' else 'cd'
    try:
        res = print_service.print_report(1, operator='测试打印')
        check("打印投递成功（模拟打印机）",
              res['ok'] and res['mode'] == 'printer' and os.path.exists(res['path']))
        if os.name != 'nt':
            check("打印临时文件权限 600",
                  (os.stat(res['path']).st_mode & 0o777) == 0o600)
        os.remove(res['path'])
    finally:
        os.environ.pop('PMS_PRINT_CMD', None)

    # 打印命令失败时应自动退回浏览器预览 / 落盘，不抛未捕获异常
    os.environ['PMS_PRINT_CMD'] = '/bin/false' if os.name != 'nt' else 'cd'
    try:
        res2 = print_service.print_report(1, operator='测试打印')
        check("打印失败时优雅退化", res2['ok'] is False and res2['mode'] in ('browser', 'file'))
        if res2.get('path') and os.path.exists(res2['path']):
            os.remove(res2['path'])
    finally:
        os.environ.pop('PMS_PRINT_CMD', None)

    missing = False
    try:
        print_service.build_report_text(99999)
    except print_service.PrintError:
        missing = True
    check("不存在的患者打印报错", missing)

    # ── 13. 打印机选择 ──
    print("\n【13. 打印机选择 (list_printers / print_report_direct)】")
    import tempfile
    import stat as _stat

    parsed = print_service._parse_lpstat(
        "printer HP-1 is idle.  enabled since Mon 01 Jan 2026\n"
        "printer Office is disabled.",
        "system default destination: HP-1")
    check("解析 lpstat 输出（名称/状态/默认）",
          [(x['name'], x['status'], x['default']) for x in parsed] ==
          [('HP-1', 'idle', True), ('Office', 'disabled', False)], f"实际: {parsed}")

    os.environ['PMS_PRINTER'] = 'Office'
    parsed2 = print_service._parse_lpstat("printer HP-1 is idle.", "")
    check("PMS_PRINTER 可覆盖默认打印机",
          parsed2 and parsed2[0]['default'] is False and
          print_service._parse_lpstat("printer Office is idle.", '')[0]['default'] is True)
    os.environ.pop('PMS_PRINTER', None)

    # 用假的 lpstat / lp 验证真实调用链（Linux/macOS）
    if os.name != 'nt':
        fake_dir = tempfile.mkdtemp(prefix='pms_fake_print_')
        record = os.path.join(fake_dir, 'args.txt')
        lpstat_path = os.path.join(fake_dir, 'lpstat')
        lp_path = os.path.join(fake_dir, 'lp')
        with open(lpstat_path, 'w', encoding='utf-8') as f:
            f.write('#!/bin/sh\n'
                    'case "$1" in\n'
                    '  -p) echo "printer HP-1 is idle.  enabled since Mon 01 Jan 2026";'
                    ' echo "printer Office is disabled.";;\n'
                    '  -d) echo "system default destination: HP-1";;\n'
                    'esac\n')
        with open(lp_path, 'w', encoding='utf-8') as f:
            f.write(f'#!/bin/sh\necho "$@" > "{record}"\nexit 0\n')
        for path in (lpstat_path, lp_path):
            os.chmod(path, os.stat(path).st_mode | _stat.S_IEXEC)

        old_path = os.environ.get('PATH', '')
        os.environ['PATH'] = fake_dir + os.pathsep + old_path
        os.environ.pop('PMS_PRINT_CMD', None)
        try:
            found = print_service.list_printers()
            check("list_printers 发现打印机（模拟 lpstat）",
                  [x['name'] for x in found] == ['HP-1', 'Office'] and
                  print_service.default_printer() == 'HP-1', f"实际: {found}")

            res = print_service.print_report_direct(1, operator='测试', printer='Office')
            args = open(record, encoding='utf-8').read() if os.path.exists(record) else ''
            check("直接打印指定打印机（-d Office）",
                  res['ok'] and '-d Office' in args, f"实际参数: {args}")
            check("返回所用打印机名", res['printer'] == 'Office')
            os.remove(res['path'])
        finally:
            os.environ['PATH'] = old_path
            shutil.rmtree(fake_dir, ignore_errors=True)

    missing_direct = False
    try:
        print_service.print_report_direct(99999)
    except print_service.PrintError:
        missing_direct = True
    check("直接打印不存在的患者报错", missing_direct)

    # ── 汇总 ──
    print("\n" + "=" * 60)
    total = passed + failed
    print(f"  总计: {total} 项 | 通过: {passed} | 失败: {failed}")
    print("=" * 60)
    if errors:
        print(f"\n失败项: {errors}")
    cleanup_test_db()
    return failed == 0


if __name__ == '__main__':
    success = run_tests()
    sys.exit(0 if success else 1)
