"""
打印服务 —— 把病情报告排版成可打印文本 / HTML，并提交给系统打印机

三种落地方式（按可用性自动选择）：
1. 系统打印命令：Windows 用 `notepad /p`；Linux/macOS 用 CUPS 的 `lp`/`lpr`
   （可用环境变量 PMS_PRINT_CMD 覆盖，便于测试或指定自定义打印脚本）
2. 没有打印命令时：生成排版好的 HTML，用默认浏览器打开打印预览，按 Ctrl+P 打印
3. 浏览器也打不开时：把文件落盘并返回路径，提示手动打印

打印内容包含：患者基本信息、安全阈值、指标统计、报警明细（含违规类型与处理人）、
最近 50 条监测日志，以及打印人与打印时间。
"""
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import webbrowser
from datetime import datetime
from html import escape

from src.models.patient_dao import PatientDAO
from src.models.log_dao import LogDAO
from src.models.threshold_dao import ThresholdDAO
from src.models.alarm_dao import AlarmDAO
from src.services.report_service import ReportService
from src.utils.db import METRIC_NAMES, METRIC_UNITS, VIOLATION_NAMES

PRINT_METRICS = ['pulse', 'temperature', 'systolic_bp', 'diastolic_bp', 'heart_rate']


class PrintError(Exception):
    """打印失败，消息可直接展示给使用者"""


# ═══════════════════════════ 数据汇总 ═══════════════════════════

def collect_report_data(patient_id, start_time=None, end_time=None, log_limit=50):
    """一次性取齐打印所需数据；患者不存在时返回 None"""
    patient = PatientDAO.get_by_id(patient_id)
    if not patient:
        return None
    logs = LogDAO.get_range(patient_id, start_time, end_time)
    return {
        'patient': patient,
        'thresholds': ThresholdDAO.get_by_patient(patient_id),
        'alarms': AlarmDAO.get_by_patient(patient_id, only_pending=False),
        'stats': ReportService._calc_stats(logs),
        'logs': logs[-log_limit:],
        'log_total': len(logs),
        'log_limit': log_limit,
        'time_range': f"{start_time or '最早'} ~ {end_time or '最新'}",
        'now': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    }


def _violation_text(alarm):
    text = VIOLATION_NAMES.get(alarm.get('violation_type') or '')
    if text:
        return text
    return '过高' if alarm['current_value'] > (alarm['threshold_upper'] or 0) else '过低'


# ═══════════════════════════ 纯文本版 ═══════════════════════════

def build_report_text(patient_id, operator='', start_time=None, end_time=None):
    """面向打印机的纯文本报告（不含制表符框线，避免打印机错位）"""
    data = collect_report_data(patient_id, start_time, end_time)
    if not data:
        raise PrintError('患者不存在')
    p = data['patient']

    lines = []
    add = lines.append
    add('患 者 病 情 报 告')
    add('=' * 52)
    add(f"打印时间: {data['now']}    打印人: {operator or '—'}")
    add(f"数据范围: {data['time_range']}")
    add('-' * 52)
    add('【基本信息】')
    add(f"  姓名: {p['name']}    编号: P{p['patient_id']:03d}")
    add(f"  性别: {p['gender']}    年龄: {p['age']}")
    add(f"  病房/床位: {p['ward_no'] or '-'} / {p['bed_no'] or '-'}")
    add(f"  主治医生: {p['doctor'] or '-'}")
    add(f"  诊断: {p['diagnosis'] or '-'}")
    add(f"  入院时间: {p['admit_time']}")
    add(f"  状态: {'在院' if p['status'] else '已出院'}")
    add('-' * 52)
    add('【安全阈值】')
    for t in data['thresholds']:
        name = METRIC_NAMES.get(t['metric_type'], t['metric_type'])
        unit = METRIC_UNITS.get(t['metric_type'], '')
        add(f"  {name}: {t['lower_bound']} ~ {t['upper_bound']} {unit}")
    if not data['thresholds']:
        add('  (未设置)')
    add('-' * 52)
    add('【指标统计】')
    if data['stats']:
        for metric, s in data['stats'].items():
            unit = METRIC_UNITS.get(metric, '')
            add(f"  {METRIC_NAMES.get(metric, metric)}: 最低 {s['min']} / 最高 {s['max']} "
                f"/ 平均 {s['avg']} {unit}（{s['count']} 次）")
    else:
        add('  (无数据)')
    add('-' * 52)
    add(f"【报警明细】（共 {len(data['alarms'])} 条）")
    if data['alarms']:
        add(f"  {'时间':<20}{'指标':<6}{'当前值':<8}{'安全范围':<14}{'违规':<6}{'状态':<8}处理人")
        for a in data['alarms']:
            name = METRIC_NAMES.get(a['metric_type'], a['metric_type'])
            status = '已处理' if a['status'] == 'handled' else '待处理'
            add(f"  {a['alarm_time']:<20}{name:<6}{a['current_value']:<8}"
                f"{a['threshold_lower']}~{a['threshold_upper']:<9}{_violation_text(a):<6}"
                f"{status:<8}{a['handler'] or '-'}")
    else:
        add('  无异常报警')
    add('-' * 52)
    add(f"【监测日志】（最近 {len(data['logs'])} / {data['log_total']} 条）")
    add(f"  {'时间':<20}{'脉搏':<6}{'体温':<6}{'收缩压':<7}{'舒张压':<7}{'心率':<6}ECG")
    for lg in data['logs']:
        add(f"  {lg['record_time']:<20}{lg['pulse'] or '-':<6}{lg['temperature'] or '-':<6}"
            f"{lg['systolic_bp'] or '-':<7}{lg['diastolic_bp'] or '-':<7}"
            f"{lg['heart_rate'] or '-':<6}{lg['ecg_summary'] or ''}")
    if not data['logs']:
        add('  暂无数据')
    add('=' * 52)
    add('患者监护系统 (Patient Monitoring System) · 本报告由系统自动生成')
    return '\n'.join(lines)


# ═══════════════════════════ HTML 版 ═══════════════════════════

def build_report_html(patient_id, operator='', start_time=None, end_time=None,
                      auto_print=False):
    """排好版、带打印样式的 HTML（浏览器打印 / Web 端打印页共用）"""
    data = collect_report_data(patient_id, start_time, end_time)
    if not data:
        raise PrintError('患者不存在')
    p = data['patient']
    e = lambda v: escape(str(v if v is not None else ''))

    th_rows = ''.join(
        f"<tr><td>{e(METRIC_NAMES.get(t['metric_type'], t['metric_type']))}</td>"
        f"<td>{e(t['lower_bound'])}</td><td>{e(t['upper_bound'])}</td>"
        f"<td>{e(METRIC_UNITS.get(t['metric_type'], ''))}</td>"
        f"<td>{e(t['setter'] or '-')}</td></tr>"
        for t in data['thresholds']) or '<tr><td colspan="5" class="empty">未设置</td></tr>'

    stat_rows = ''.join(
        f"<tr><td>{e(METRIC_NAMES.get(m, m))}</td><td>{e(s['min'])}</td>"
        f"<td>{e(s['max'])}</td><td>{e(s['avg'])}</td>"
        f"<td>{e(METRIC_UNITS.get(m, ''))}</td><td>{e(s['count'])}</td></tr>"
        for m, s in data['stats'].items()) or '<tr><td colspan="6" class="empty">无数据</td></tr>'

    alarm_rows = ''.join(
        f"<tr><td>{e(a['alarm_time'])}</td>"
        f"<td>{e(METRIC_NAMES.get(a['metric_type'], a['metric_type']))}</td>"
        f"<td>{e(a['current_value'])}</td>"
        f"<td>{e(a['threshold_lower'])} ~ {e(a['threshold_upper'])}</td>"
        f"<td>{e(_violation_text(a))}</td>"
        f"<td>{'已处理' if a['status'] == 'handled' else '待处理'}</td>"
        f"<td>{e(a['handler'] or '-')}</td>"
        f"<td>{e(a['handle_time'] or '-')}</td></tr>"
        for a in data['alarms']) or '<tr><td colspan="8" class="empty">无异常报警</td></tr>'

    log_rows = ''.join(
        f"<tr><td>{e(lg['record_time'])}</td><td>{e(lg['pulse'])}</td>"
        f"<td>{e(lg['temperature'])}</td><td>{e(lg['systolic_bp'])}</td>"
        f"<td>{e(lg['diastolic_bp'])}</td><td>{e(lg['heart_rate'])}</td>"
        f"<td>{e(lg['ecg_summary'] or '')}</td></tr>"
        for lg in data['logs']) or '<tr><td colspan="7" class="empty">暂无数据</td></tr>'

    auto_print_js = ("<script>window.addEventListener('load',"
                     "function(){setTimeout(function(){window.print();},300)});</script>"
                     if auto_print else '')

    return f"""<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<title>病情报告 - {e(p['name'])} (P{p['patient_id']:03d})</title>
<style>
  @page {{ size: A4; margin: 16mm 14mm; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif;
         color: #222; font-size: 12pt; margin: 0; padding: 18px 22px; }}
  h1 {{ text-align: center; font-size: 20pt; margin: 0 0 6px; letter-spacing: 4px; }}
  .meta {{ text-align: center; color: #555; font-size: 10pt; margin-bottom: 14px; }}
  h2 {{ font-size: 12.5pt; margin: 14px 0 6px; padding-left: 8px;
        border-left: 4px solid #1976d2; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 10.5pt; }}
  th, td {{ border: 1px solid #999; padding: 4px 6px; text-align: center; }}
  th {{ background: #eef3f9; font-weight: 600; }}
  td.left {{ text-align: left; }}
  .empty {{ color: #888; text-align: center; }}
  .info {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 4px 18px;
           font-size: 11pt; border: 1px solid #999; padding: 8px 10px; }}
  .info span b {{ color: #444; }}
  .toolbar {{ text-align: right; margin-bottom: 8px; }}
  .toolbar button {{ padding: 6px 16px; font-size: 11pt; cursor: pointer; }}
  .foot {{ margin-top: 14px; color: #666; font-size: 9pt; display: flex;
           justify-content: space-between; }}
  tr {{ page-break-inside: avoid; }}
  thead {{ display: table-header-group; }}
  @media print {{
    body {{ padding: 0; }}
    .toolbar {{ display: none; }}
  }}
</style>
</head>
<body>
  <div class="toolbar"><button onclick="window.print()">🖨 打印 / 另存为 PDF</button></div>
  <h1>患者病情报告</h1>
  <div class="meta">打印时间 {e(data['now'])} · 打印人 {e(operator or '—')} ·
       数据范围 {e(data['time_range'])}</div>

  <h2>一、基本信息</h2>
  <div class="info">
    <span><b>姓名：</b>{e(p['name'])}</span>
    <span><b>编号：</b>P{p['patient_id']:03d}</span>
    <span><b>性别/年龄：</b>{e(p['gender'])} / {e(p['age'])}</span>
    <span><b>病房/床位：</b>{e(p['ward_no'] or '-')} / {e(p['bed_no'] or '-')}</span>
    <span><b>主治医生：</b>{e(p['doctor'] or '-')}</span>
    <span><b>状态：</b>{'在院' if p['status'] else '已出院'}</span>
    <span style="grid-column: span 2"><b>诊断：</b>{e(p['diagnosis'] or '-')}</span>
    <span><b>入院时间：</b>{e(p['admit_time'])}</span>
  </div>

  <h2>二、安全阈值</h2>
  <table>
    <thead><tr><th>指标</th><th>下限</th><th>上限</th><th>单位</th><th>设置人</th></tr></thead>
    <tbody>{th_rows}</tbody>
  </table>

  <h2>三、指标统计</h2>
  <table>
    <thead><tr><th>指标</th><th>最低</th><th>最高</th><th>平均</th><th>单位</th><th>采集次数</th></tr></thead>
    <tbody>{stat_rows}</tbody>
  </table>

  <h2>四、报警明细（共 {len(data['alarms'])} 条）</h2>
  <table>
    <thead><tr><th>报警时间</th><th>指标</th><th>当前值</th><th>安全范围</th><th>违规类型</th>
      <th>状态</th><th>处理人</th><th>处理时间</th></tr></thead>
    <tbody>{alarm_rows}</tbody>
  </table>

  <h2>五、监测日志（最近 {len(data['logs'])} / {data['log_total']} 条）</h2>
  <table>
    <thead><tr><th>记录时间</th><th>脉搏</th><th>体温</th><th>收缩压</th><th>舒张压</th>
      <th>心率</th><th>ECG</th></tr></thead>
    <tbody>{log_rows}</tbody>
  </table>

  <div class="foot">
    <span>患者监护系统（Patient Monitoring System）· 本报告由系统自动生成</span>
    <span>打印人：{e(operator or '—')}</span>
  </div>
  {auto_print_js}
</body>
</html>
"""


# ═══════════════════════════ 打印机发现 ═══════════════════════════

def _run(cmd, timeout=10):
    """执行探测命令；失败时返回空字符串，不抛异常"""
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               universal_newlines=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return ''
    return proc.stdout if proc.returncode == 0 else ''


def _parse_lpstat(printers_out, default_out):
    """解析 `lpstat -p` 与 `lpstat -d` 的输出（独立函数，便于测试）"""
    default = ''
    for line in (default_out or '').splitlines():
        line = line.strip()
        if line.lower().startswith('system default destination:'):
            default = line.split(':', 1)[1].strip()
    env_default = os.environ.get('PMS_PRINTER', '').strip()
    if env_default:
        default = env_default

    result = []
    seen = set()
    for line in (printers_out or '').splitlines():
        line = line.strip()
        if line.startswith('printer '):
            parts = line.split(None, 2)      # printer <name> is <status>
            if len(parts) < 2:
                continue
            name = parts[1]
            status = parts[2][3:].strip() if len(parts) > 2 and parts[2].startswith('is ') else ''
            status = status.split(' since ')[0].split('.')[0].strip()
        elif ' accepting ' in line:          # lpstat -a 形式：<name> accepting requests since ...
            name = line.split(' accepting ', 1)[0].strip()
            status = 'accepting'
        else:
            continue
        if name in seen:
            continue
        seen.add(name)
        result.append({'name': name, 'status': status, 'default': name == default})
    return result


def list_printers():
    """
    列出可用打印机。
    :return: [{'name': str, 'status': str, 'default': bool}, ...]
    """
    if os.environ.get('PMS_PRINT_CMD', '').strip():
        return []          # 自定义打印命令不可枚举，交由使用者自行指定

    if sys.platform == 'win32':
        script = ('$d=(Get-CimInstance Win32_Printer -Filter "Default=True").Name; '
                  'Get-Printer | ForEach-Object { $_.Name + "|" + ($_.Name -eq $d) }')
        out = _run(['powershell', '-NoProfile', '-NonInteractive', '-Command', script])
        items = []
        for line in out.splitlines():
            line = line.strip()
            if '|' not in line:
                continue
            name, flag = line.rsplit('|', 1)
            items.append({'name': name.strip(), 'status': '',
                          'default': flag.strip().lower() == 'true'})
        env_default = os.environ.get('PMS_PRINTER', '').strip()
        if env_default:
            for it in items:
                it['default'] = (it['name'] == env_default)
        return items

    lpstat = shutil.which('lpstat')
    if not lpstat:
        return []
    printers_out = _run([lpstat, '-p'])
    default_out = _run([lpstat, '-d'])
    if not printers_out:
        # 部分系统需要 -a 才列队列（例如仅配置了队列）
        printers_out = _run([lpstat, '-a'])
    return _parse_lpstat(printers_out, default_out)


def default_printer():
    """返回默认打印机名，没有则返回空串"""
    for p in list_printers():
        if p['default']:
            return p['name']
    return ''


# ═══════════════════════════ 打印投递 ═══════════════════════════

def detect_printer():
    """
    :return: (kind, detail)
        kind: 'custom' / 'windows' / 'lp' / 'lpr' / None
        detail: 命令路径或说明
    """
    override = os.environ.get('PMS_PRINT_CMD', '').strip()
    if override:
        return 'custom', override
    if sys.platform == 'win32':
        return 'windows', 'notepad /p'
    for name in ('lp', 'lpr'):
        path = shutil.which(name)
        if path:
            return name, path
    return None, '未检测到 lp/lpr 打印命令（可安装 CUPS，或设置 PMS_PRINT_CMD）'


def _can_open_browser():
    """无图形环境的 Linux（无 DISPLAY）不调浏览器，避免拉起 lynx/w3m 之类的终端浏览器"""
    if sys.platform.startswith('linux'):
        return bool(os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'))
    return True


def _open_in_browser(path):
    if not _can_open_browser():
        return False
    try:
        return webbrowser.open('file://' + path)
    except Exception:
        return False


def _write_temp(content, suffix, encoding='utf-8'):
    """以 600 权限写入临时文件，返回绝对路径（报告含患者信息，不放开读权限）"""
    fd, path = tempfile.mkstemp(prefix='pms_report_', suffix=suffix)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    with os.fdopen(fd, 'w', encoding=encoding) as f:
        f.write(content)
    return path


def _submit(kind, detail, path, printer=None, title='患者病情报告'):
    if kind == 'custom':
        cmd = shlex.split(detail) + [path]
    elif kind == 'windows':
        cmd = ['notepad', '/p', path]
    elif kind == 'lp':
        cmd = [detail, '-t', title]
        if printer:
            cmd += ['-d', printer]
        cmd.append(path)
    elif kind == 'lpr':
        cmd = [detail]
        if printer:
            cmd += ['-P', printer]
        cmd.append(path)
    else:
        raise PrintError(detail or '没有可用的打印命令')

    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               universal_newlines=True, timeout=30)
    except FileNotFoundError:
        raise PrintError(f'打印命令不存在: {cmd[0]}')
    except subprocess.TimeoutExpired:
        raise PrintError('打印命令超时，请检查打印机状态')
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or '').strip() or f'退出码 {proc.returncode}'
        raise PrintError(f'打印失败: {msg}')
    return ' '.join(shlex.quote(c) for c in cmd)


def _effective_printer(printer):
    """未显式指定时，读取 PMS_PRINTER 环境变量"""
    return (printer or os.environ.get('PMS_PRINTER', '').strip() or None)


def print_report_direct(patient_id, operator='', printer=None,
                        start_time=None, end_time=None):
    """
    直接提交到系统打印机（失败即抛 PrintError，不回退浏览器）。
    供 Web「按所选打印机打印」与需要明确结果的服务端调用。

    :return: {'ok': True, 'mode': 'printer', 'path': str, 'command': str, 'printer': str}
    """
    if not collect_report_data(patient_id, start_time, end_time):
        raise PrintError('患者不存在')
    printer = _effective_printer(printer)

    kind, detail = detect_printer()
    if kind is None:
        raise PrintError(detail or '未检测到可用的打印命令')
    if kind == 'windows' and printer:
        raise PrintError('Windows 下无法指定打印机，请改用浏览器打印预览选择打印机')

    text = build_report_text(patient_id, operator, start_time, end_time)
    path = _write_temp(text, '.txt',
                       encoding='utf-8-sig' if kind == 'windows' else 'utf-8')
    used = _submit(kind, detail, path, printer=printer)
    return {'ok': True, 'mode': 'printer', 'path': path, 'command': used,
            'printer': printer or '系统默认'}


def print_report(patient_id, operator='', printer=None, force_browser=False,
                 start_time=None, end_time=None):
    """
    打印（或打开打印预览）指定患者的病情报告。

    :return: {'ok': bool, 'mode': 'printer'|'browser'|'file', 'message': str, 'path': str}
    """
    if not collect_report_data(patient_id, start_time, end_time):
        raise PrintError('患者不存在')
    printer = _effective_printer(printer)

    kind, detail = detect_printer()

    if force_browser or kind is None:
        html = build_report_html(patient_id, operator, start_time, end_time, auto_print=False)
        path = _write_temp(html, '.html')
        opened = _open_in_browser(path)
        if opened:
            return {'ok': True, 'mode': 'browser', 'path': path,
                    'message': '未检测到系统打印命令，已在浏览器打开打印预览，请按 Ctrl+P 打印'}
        return {'ok': False, 'mode': 'file', 'path': path,
                'message': f'无法自动打开浏览器，报告已生成：{path}（手动打开后可打印）'}

    text = build_report_text(patient_id, operator, start_time, end_time)
    # Windows 记事本打印对无 BOM 的 UTF-8 兼容性差，带 BOM 更稳；lp/lpr 用无 BOM
    path = _write_temp(text, '.txt',
                       encoding='utf-8-sig' if kind == 'windows' else 'utf-8')
    try:
        used = _submit(kind, detail, path, printer=printer)
    except PrintError as e:
        # 系统打印失败 → 退回浏览器预览，保证“打印”这条路仍可用
        html = build_report_html(patient_id, operator, start_time, end_time)
        html_path = _write_temp(html, '.html')
        opened = _open_in_browser(html_path)
        msg = f'{e}；已改用浏览器打印预览（{html_path}）' if opened else \
              f'{e}；报告已生成：{html_path}'
        return {'ok': False, 'mode': 'browser' if opened else 'file',
                'path': html_path, 'message': msg}

    return {'ok': True, 'mode': 'printer', 'path': path,
            'message': f'已提交到系统打印机（{kind}）'}