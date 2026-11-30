"""
患者监护系统 - Web 界面（零依赖，基于 Python 标准库 http.server）
在任意操作系统 / 浏览器中运行，彻底规避 WSLg 下 tkinter 窗口不可见的问题。
"""
import json
import os
import subprocess
import sys
import threading
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    """每请求一线程的 HTTP 服务（等价于 3.7+ 的 http.server.ThreadingHTTPServer，
    自己实现以兼容 Python 3.6）"""
    daemon_threads = True
    allow_reuse_address = True
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.utils.db import init_database, METRIC_NAMES, METRIC_UNITS, VIOLATION_NAMES
from src.services.patient_service import PatientService
from src.services.monitor_service import MonitorService, AlarmService
from src.services.report_service import ReportService
from src.services import print_service
from src.services import auth_service
from src.models.log_dao import LogDAO
from src.models.threshold_dao import ThresholdDAO

METRICS_JSON = json.dumps(
    {m: {'name': METRIC_NAMES[m], 'unit': METRIC_UNITS[m]}
     for m in ['pulse', 'temperature', 'systolic_bp', 'diastolic_bp', 'heart_rate']},
    ensure_ascii=False)

VIOLATIONS_JSON = json.dumps(VIOLATION_NAMES, ensure_ascii=False)

MONITOR = None  # 全局 MonitorService
COOKIE_NAME = 'pms_session'


# ═══════════════════════════ API 处理 ═══════════════════════════

class Handler(BaseHTTPRequestHandler):

    def log_message(self, *a):  # 静默访问日志
        pass

    def _send(self, body, code=200, ctype='application/json; charset=utf-8', headers=None):
        if isinstance(body, bytes):
            data = body
        elif isinstance(body, str):
            data = body.encode('utf-8')
        else:
            data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(n) or b'{}')
        except json.JSONDecodeError:
            return {}

    # ---------- 会话与授权 ----------
    def _client_ip(self):
        return self.client_address[0] if self.client_address else 'local'

    def _token(self):
        raw = self.headers.get('Cookie') or ''
        for part in raw.split(';'):
            key, _, value = part.strip().partition('=')
            if key == COOKIE_NAME:
                return value
        return None

    def _user(self):
        return auth_service.user_of(self._token())

    def _need(self, action='view'):
        """校验登录与权限；不通过时已写好响应，返回 None"""
        user = self._user()
        if not user:
            self._send({'ok': False, 'error': '未登录或会话已过期', 'login': True}, 401)
            return None
        try:
            auth_service.require(user, action, ip=self._client_ip())
        except auth_service.AuthError as e:
            self._send({'ok': False, 'error': str(e)}, 403)
            return None
        return user

    def _audit(self, user, action, target='', detail=''):
        auth_service.audit(user, action, target=target, detail=detail, ip=self._client_ip())

    # ---------- GET ----------
    def do_GET(self):
        u = urlparse(self.path)
        try:
            if u.path in ('/', '/index.html'):
                user = self._user()
                if not user:
                    self._send(LOGIN_HTML.encode('utf-8'), ctype='text/html; charset=utf-8')
                    return
                self._send(page_html(user).encode('utf-8'), ctype='text/html; charset=utf-8')
            elif u.path == '/api/me':
                user = self._need('view')
                if user:
                    self._send({'ok': True, 'user': user})
            elif u.path == '/api/state':
                if self._need('view'):
                    self._send({
                        'now': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                        'patients': PatientService.list_active(),
                        'alarms': AlarmService.list_pending(),
                    })
            elif u.path == '/api/detail':
                if not self._need('view'):
                    return
                pid = int(parse_qs(u.query).get('pid', ['0'])[0])
                p = PatientService.get(pid)
                if not p:
                    self._send({'error': 'patient not found'}, 404)
                    return
                self._send({
                    'patient': p,
                    'thresholds': ThresholdDAO.get_by_patient(pid),
                    'latest': LogDAO.get_latest(pid, limit=10),
                    'history': LogDAO.get_range(pid)[-50:],
                })
            elif u.path.startswith('/api/report/') and u.path.endswith('/print'):
                user = self._need('report.view')
                if not user:
                    return
                pid = int(u.path.split('/')[3])
                try:
                    page = print_service.build_report_html(
                        pid, operator=user['display_name'], auto_print=True)
                except print_service.PrintError as e:
                    self._send({'ok': False, 'error': str(e)}, 400)
                    return
                self._audit(user, 'report.print', target=f'P{pid:03d}',
                            detail=f"打印人 {user['display_name']}")
                self._send(page, ctype='text/html; charset=utf-8')
            elif u.path.startswith('/api/report/'):
                user = self._need('report.view')
                if not user:
                    return
                pid = int(u.path.rsplit('/', 1)[-1])
                report = ReportService.generate(pid)
                self._audit(user, 'report.view', target=f'P{pid:03d}')
                self._send(report if report else {'error': '生成失败'},
                           ctype='text/plain; charset=utf-8')
            elif u.path == '/api/printers':
                user = self._need('report.view')
                if not user:
                    return
                kind, detail = print_service.detect_printer()
                self._send({'ok': True,
                            'printers': print_service.list_printers(),
                            'default': print_service.default_printer(),
                            'backend': kind or '',
                            'backend_detail': detail})
            elif u.path == '/api/audit':
                user = self._need('audit.view')
                if not user:
                    return
                limit = int(parse_qs(u.query).get('limit', ['100'])[0] or 100)
                self._audit(user, 'audit.view', detail=f'查看最近 {limit} 条')
                self._send({'ok': True, 'items': auth_service.list_audit(limit=min(limit, 500))})
            else:
                self._send({'error': 'not found'}, 404)
        except Exception as e:
            self._send({'error': str(e)}, 500)

    # ---------- POST ----------
    def do_POST(self):
        u = urlparse(self.path)
        body = self._body()
        ip = self._client_ip()
        try:
            if u.path == '/api/login':
                try:
                    session = auth_service.login(
                        body.get('username'), body.get('password'), ip=ip)
                except auth_service.AuthError as e:
                    self._send({'ok': False, 'error': str(e)}, 401)
                    return
                cookie = (f'{COOKIE_NAME}={session["token"]}; Path=/; HttpOnly; '
                          f'SameSite=Strict; Max-Age={auth_service.SESSION_TTL}')
                self._send({'ok': True, 'user': session['user']},
                           headers={'Set-Cookie': cookie})

            elif u.path == '/api/logout':
                auth_service.logout(self._token(), ip=ip)
                self._send({'ok': True},
                           headers={'Set-Cookie': f'{COOKIE_NAME}=; Path=/; Max-Age=0'})

            elif u.path == '/api/password':
                user = self._need('password.change')
                if not user:
                    return
                auth_service.change_password(user, body.get('old') or '',
                                             body.get('new') or '', ip=ip)
                self._send({'ok': True, 'msg': '口令已修改，请重新登录'},
                           headers={'Set-Cookie': f'{COOKIE_NAME}=; Path=/; Max-Age=0'})

            elif u.path == '/api/patient':
                user = self._need('patient.write')
                if not user:
                    return
                if not body.get('name') or not body.get('gender'):
                    self._send({'ok': False, 'msg': '姓名和性别为必填'}, 400)
                    return
                age = body.get('age')
                pid = PatientService.add({
                    'name': body['name'].strip(),
                    'gender': body['gender'].strip(),
                    'age': int(age) if str(age).strip().isdigit() else None,
                    'ward_no': (body.get('ward_no') or '').strip() or None,
                    'bed_no': (body.get('bed_no') or '').strip() or None,
                    'doctor': (body.get('doctor') or '').strip() or None,
                    'diagnosis': (body.get('diagnosis') or '').strip() or None,
                })
                self._audit(user, 'patient.add', target=f'P{pid:03d}',
                            detail=f"姓名 {body['name'].strip()}")
                self._send({'ok': True, 'pid': pid, 'msg': f'新增患者成功 P{pid:03d}'})

            elif u.path.startswith('/api/patient/') and u.path.endswith('/discharge'):
                user = self._need('patient.write')
                if not user:
                    return
                pid = int(u.path.split('/')[3])
                PatientService.discharge(pid)
                self._audit(user, 'patient.discharge', target=f'P{pid:03d}')
                self._send({'ok': True, 'msg': '患者已出院'})

            elif u.path.startswith('/api/thresholds/'):
                user = self._need('threshold.write')
                if not user:
                    return
                pid = int(u.path.rsplit('/', 1)[-1])
                for metric, v in body.items():
                    lo, hi = float(v['lo']), float(v['hi'])
                    if lo >= hi:
                        self._send({'ok': False,
                                    'msg': f'{METRIC_NAMES.get(metric, metric)}: 下限必须小于上限'}, 400)
                        return
                for metric, v in body.items():
                    ThresholdDAO.upsert(pid, metric, float(v['lo']), float(v['hi']),
                                        setter=user['display_name'])
                self._audit(user, 'threshold.update', target=f'P{pid:03d}',
                            detail=', '.join(f"{METRIC_NAMES.get(m, m)} {v['lo']}~{v['hi']}"
                                             for m, v in body.items()))
                self._send({'ok': True, 'msg': '阈值已保存'})

            elif u.path.startswith('/api/alarm/'):
                user = self._need('alarm.confirm')
                if not user:
                    return
                aid = int(u.path.split('/')[3])
                AlarmService.confirm(aid, handler=user['display_name'],
                                     note=body.get('note') or f"{user['role_name']}确认处理")
                self._audit(user, 'alarm.confirm', target=f'#{aid}')
                self._send({'ok': True, 'msg': '报警已处理'})

            elif u.path.startswith('/api/print/'):
                user = self._need('report.view')
                if not user:
                    return
                pid = int(u.path.rsplit('/', 1)[-1])
                try:
                    res = print_service.print_report_direct(
                        pid, operator=user['display_name'],
                        printer=(body.get('printer') or None))
                except print_service.PrintError as e:
                    self._audit(user, 'report.print', target=f'P{pid:03d}',
                                detail=f'打印失败: {e}')
                    self._send({'ok': False, 'error': str(e)}, 400)
                    return
                self._audit(user, 'report.print', target=f'P{pid:03d}',
                            detail=f"打印机 {res['printer']}")
                self._send({'ok': True, 'msg': f"已提交到「{res['printer']}」"})

            elif u.path == '/api/collect':
                user = self._need('collect.manual')
                if not user:
                    return
                MONITOR._tick()
                self._audit(user, 'collect.manual', detail='手动触发一次采集')
                self._send({'ok': True, 'msg': '采集完成'})
            else:
                self._send({'error': 'not found'}, 404)
        except auth_service.AuthError as e:
            self._send({'ok': False, 'error': str(e)}, 403)
        except Exception as e:
            self._send({'ok': False, 'error': str(e)}, 500)


# ═══════════════════════════ 前端页面 ═══════════════════════════

HTML = r'''<!DOCTYPE html>
<html lang="zh" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>患者监护系统 · Patient Monitoring</title>
<script>
try {
  var t0 = localStorage.getItem('pms-theme') ||
    (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  document.documentElement.dataset.theme = t0;
} catch(e) {}
</script>
<style>
:root{
  --font:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei","PingFang SC","Noto Sans CJK SC",sans-serif;
  --bg:#f4f6fb; --surface:#ffffff; --surface-2:#f8fafc; --line:#e6eaf2;
  --text:#0f172a; --text-2:#334155; --muted:#6b7a90;
  --accent:#2563eb; --accent-2:#1d4ed8; --accent-soft:#eff6ff;
  --ok:#059669; --ok-soft:#ecfdf5;
  --warn:#b45309; --warn-soft:#fffbeb;
  --danger:#dc2626; --danger-soft:#fef2f2;
  --violet:#7c3aed; --violet-soft:#f5f3ff;
  --m-pulse:#e11d48; --m-temp:#d97706; --m-bp:#7c3aed; --m-hr:#0891b2;
  --shadow:0 1px 2px rgba(15,23,42,.05),0 10px 30px -12px rgba(15,23,42,.16);
  --shadow-sm:0 1px 2px rgba(15,23,42,.06);
  --radius:16px; --radius-sm:10px;
}
html[data-theme="dark"]{
  --bg:#0b1220; --surface:#111a2e; --surface-2:#0f1830; --line:#22304d;
  --text:#e7eefc; --text-2:#c3d0e6; --muted:#8fa1bd;
  --accent:#60a5fa; --accent-2:#93c5fd; --accent-soft:#142544;
  --ok:#34d399; --ok-soft:#0c2a22;
  --warn:#fbbf24; --warn-soft:#2b2310;
  --danger:#f87171; --danger-soft:#2c1417;
  --violet:#c4b5fd; --violet-soft:#1d1836;
  --m-pulse:#fb7185; --m-temp:#fbbf24; --m-bp:#c4b5fd; --m-hr:#22d3ee;
  --shadow:0 1px 2px rgba(0,0,0,.4),0 18px 40px -18px rgba(0,0,0,.7);
  --shadow-sm:0 1px 2px rgba(0,0,0,.4);
}
*{box-sizing:border-box;margin:0;padding:0}
html,body{height:100%}
body{background:var(--bg);color:var(--text);font-family:var(--font);font-size:14px;line-height:1.5;-webkit-font-smoothing:antialiased}
button{font-family:inherit;font-size:inherit;cursor:pointer;border:none;background:none;color:inherit}
input,select{font-family:inherit;font-size:14px;color:var(--text)}
::selection{background:var(--accent);color:#fff}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}

/* ---------- 顶部栏 ---------- */
.topbar{position:sticky;top:0;z-index:30;height:62px;display:flex;align-items:center;gap:18px;padding:0 22px;
  background:var(--surface);background:color-mix(in srgb,var(--surface) 86%,transparent);border-bottom:1px solid var(--line);backdrop-filter:blur(12px)}
.brand{display:flex;align-items:center;gap:10px;min-width:208px}
.logo{width:34px;height:34px;border-radius:10px;background:linear-gradient(135deg,#2563eb,#06b6d4);display:grid;place-items:center;box-shadow:0 6px 14px -6px rgba(37,99,235,.8)}
.logo svg{width:20px;height:20px}
.brand b{display:block;font-size:15px;letter-spacing:.2px}
.brand small{display:block;font-size:11px;color:var(--muted);letter-spacing:.6px;text-transform:uppercase}
.live-dot{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--muted);margin-left:6px}
.live-dot i{width:7px;height:7px;border-radius:50%;background:var(--ok);box-shadow:0 0 0 0 rgba(5,150,105,.55);animation:pulse 2.2s infinite}
@keyframes pulse{0%{box-shadow:0 0 0 0 rgba(5,150,105,.5)}70%{box-shadow:0 0 0 7px rgba(5,150,105,0)}100%{box-shadow:0 0 0 0 rgba(5,150,105,0)}}
.spacer{flex:1}
.hgroup{display:flex;align-items:center;gap:8px}
.btn{display:inline-flex;align-items:center;gap:6px;height:36px;padding:0 14px;border-radius:10px;border:1px solid var(--line);
  background:var(--surface);color:var(--text-2);font-weight:500;transition:.15s;white-space:nowrap}
.btn:hover{border-color:var(--accent);color:var(--accent);transform:translateY(-1px)}
.btn.primary{background:linear-gradient(180deg,#2563eb,#1d4ed8);border-color:transparent;color:#fff;box-shadow:0 6px 16px -8px rgba(37,99,235,.9)}
.btn.primary:hover{filter:brightness(1.06);color:#fff}
.btn.ghost{border-color:transparent;background:transparent;color:var(--muted)}
.btn.ghost:hover{background:var(--surface-2);color:var(--text)}
.btn.danger{color:var(--danger);border-color:var(--line)}
.btn.danger:hover{border-color:var(--danger);background:var(--danger-soft)}
.btn.sm{height:30px;padding:0 10px;border-radius:8px;font-size:13px}
.iconbtn{width:36px;height:36px;border-radius:10px;display:grid;place-items:center;color:var(--muted);transition:.15s}
.iconbtn:hover{background:var(--surface-2);color:var(--text)}
.userchip{display:flex;align-items:center;gap:8px;padding:4px 10px 4px 4px;border-radius:99px;background:var(--surface-2);border:1px solid var(--line)}
.avatar{width:28px;height:28px;border-radius:50%;display:grid;place-items:center;font-size:12px;font-weight:700;color:#fff;
  background:linear-gradient(135deg,#6366f1,#06b6d4)}
.userchip b{font-size:13px;font-weight:600}
.role{font-size:11px;color:var(--muted);border-left:1px solid var(--line);padding-left:8px}

/* ---------- 布局 ---------- */
.layout{display:grid;grid-template-columns:312px minmax(0,1fr);gap:18px;padding:18px 22px 26px;max-width:1680px;margin:0 auto}
@media(max-width:1120px){.layout{grid-template-columns:264px minmax(0,1fr);gap:14px;padding:14px}}
@media(max-width:900px){
  .topbar{height:auto;min-height:56px;flex-wrap:wrap;row-gap:8px;padding:9px 12px}
  .brand{min-width:0;flex:1 1 auto}
  .brand small{display:none}
  .brand b{font-size:14px}
  .live-dot{display:none}
  .spacer{display:none}
  .hgroup{flex:1 1 auto;justify-content:flex-end;gap:6px;flex-wrap:wrap}
  .userchip{max-width:170px}
  .userchip .role{display:none}
  .userchip b{max-width:86px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .layout{grid-template-columns:1fr;padding:12px}
  .rail{position:static;max-height:none}
  .plist{display:flex;overflow-x:auto;gap:10px;padding-bottom:4px}
  .pitem{min-width:206px}
  .pitem .pmeta{display:none}
  .seg{max-width:100%;overflow-x:auto;flex-wrap:nowrap;scrollbar-width:none}
  .seg::-webkit-scrollbar{display:none}
  .seg button{flex-shrink:0;white-space:nowrap}
  .phead{gap:10px}
  .pactions{width:100%;margin-left:0;overflow-x:auto;padding-bottom:2px}
  .pactions .btn{flex-shrink:0}
  .tablewrap{max-width:100%}
}

/* ---------- 侧栏 ---------- */
.rail{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow-sm);
  display:flex;flex-direction:column;position:sticky;top:80px;max-height:calc(100vh - 104px);overflow:hidden}
.rail-head{display:flex;align-items:center;justify-content:space-between;padding:16px 16px 8px;font-weight:600;font-size:13px;color:var(--text-2)}
.count{min-width:24px;height:22px;padding:0 8px;border-radius:99px;background:var(--accent-soft);color:var(--accent);font-size:12px;display:grid;place-items:center;font-weight:700}
.search{position:relative;margin:6px 12px 10px}
.search svg{position:absolute;left:11px;top:50%;transform:translateY(-50%);width:15px;height:15px;color:var(--muted)}
.search input{width:100%;height:36px;padding:0 12px 0 33px;border-radius:10px;border:1px solid var(--line);background:var(--surface-2);transition:.15s}
.search input:focus{outline:none;border-color:var(--accent);background:var(--surface);box-shadow:0 0 0 3px var(--accent-soft)}
.plist{flex:1;overflow-y:auto;padding:2px 8px 8px}
.pitem{display:flex;align-items:center;gap:10px;padding:9px 10px;border-radius:12px;cursor:pointer;border:1px solid transparent;transition:.15s}
.pitem:hover{background:var(--surface-2)}
.pitem.active{background:var(--accent-soft);border-color:color-mix(in srgb,var(--accent) 35%,transparent)}
.pitem .pa{width:34px;height:34px;border-radius:10px;display:grid;place-items:center;font-weight:700;font-size:13px;color:#fff;flex-shrink:0;position:relative}
.pitem .pa.alarm::after{content:"";position:absolute;top:-2px;right:-2px;width:9px;height:9px;border-radius:50%;background:var(--danger);box-shadow:0 0 0 2px var(--surface)}
.pitem .pmain{min-width:0;flex:1}
.pitem .pname{font-weight:600;font-size:13.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pitem .pmeta{font-size:11.5px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pitem .pbed{font-size:11px;color:var(--muted);background:var(--surface-2);border:1px solid var(--line);padding:2px 7px;border-radius:99px}
.rail-foot{padding:8px 12px 14px;border-top:1px solid var(--line)}
.empty-list{padding:26px 12px;text-align:center;color:var(--muted);font-size:13px}

/* ---------- 主区 ---------- */
.main{min-width:0}
.empty-main{display:grid;place-items:center;min-height:60vh;text-align:center;color:var(--muted)}
.empty-main .ico{width:76px;height:76px;border-radius:24px;background:var(--surface);border:1px solid var(--line);display:grid;place-items:center;margin:0 auto 16px;box-shadow:var(--shadow-sm)}
.empty-main .ico svg{width:34px;height:34px;color:var(--accent)}
.empty-main b{display:block;font-size:16px;color:var(--text);margin-bottom:4px}

.phead{display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:16px}
.pavatar-lg{width:52px;height:52px;border-radius:16px;display:grid;place-items:center;color:#fff;font-size:19px;font-weight:700;
  background:linear-gradient(135deg,#6366f1,#06b6d4);box-shadow:0 10px 22px -12px rgba(79,70,229,.9)}
.phead h1{font-size:20px;font-weight:700;letter-spacing:.2px}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:5px}
.chip{font-size:11.5px;padding:2px 9px;border-radius:99px;background:var(--surface);border:1px solid var(--line);color:var(--text-2)}
.chip.accent{background:var(--accent-soft);color:var(--accent);border-color:transparent;font-weight:600}
.chip.ok{background:var(--ok-soft);color:var(--ok);border-color:transparent;font-weight:600}
.pactions{margin-left:auto;display:flex;gap:8px;flex-wrap:wrap}

/* KPI */
.kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:16px}
@media(max-width:1240px){.kpis{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:520px){.kpis{grid-template-columns:1fr}}
.kpi{position:relative;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:14px 16px 10px;
  box-shadow:var(--shadow-sm);overflow:hidden}
.kpi::after{content:"";position:absolute;inset:auto 0 0 0;height:3px;background:var(--kc);opacity:.85}
.kpi-top{display:flex;align-items:center;justify-content:space-between;gap:8px}
.kpi-label{font-size:12.5px;color:var(--muted);font-weight:600;letter-spacing:.3px}
.kpi-value{display:flex;align-items:baseline;gap:6px;margin:6px 0 2px}
.kpi-value b{font-size:29px;font-weight:750;letter-spacing:-.5px;font-variant-numeric:tabular-nums}
.kpi-value small{font-size:12px;color:var(--muted)}
.kpi-range{font-size:11.5px;color:var(--muted);margin-bottom:4px}
.spark{width:100%;height:36px;display:block;overflow:visible}
.pill{font-size:11px;font-weight:700;padding:2px 8px;border-radius:99px;white-space:nowrap}
.pill.ok{background:var(--ok-soft);color:var(--ok)}
.pill.warn{background:var(--warn-soft);color:var(--warn)}
.pill.danger{background:var(--danger-soft);color:var(--danger)}
.pill.muted{background:var(--surface-2);color:var(--muted)}

/* 面板 + 分段控件 */
.panel{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow-sm);overflow:hidden}
.panel-head{display:flex;align-items:center;gap:12px;padding:12px 14px;border-bottom:1px solid var(--line);flex-wrap:wrap}
.seg{display:inline-flex;background:var(--surface-2);border:1px solid var(--line);border-radius:11px;padding:3px;gap:2px}
.seg button{height:30px;padding:0 14px;border-radius:8px;font-size:13px;color:var(--muted);font-weight:600;display:inline-flex;align-items:center;gap:6px;transition:.15s}
.seg button:hover{color:var(--text)}
.seg button.active{background:var(--surface);color:var(--text);box-shadow:var(--shadow-sm)}
.badge{min-width:18px;height:18px;padding:0 5px;border-radius:99px;background:var(--danger);color:#fff;font-size:11px;display:inline-grid;place-items:center;font-weight:700}
.badge.zero{display:none}
.updated{margin-left:auto;font-size:12px;color:var(--muted)}
.view{padding:6px 14px 14px}
.view[hidden]{display:none}

/* 表格 */
.tablewrap{overflow:auto;max-height:52vh;border-radius:10px}
table{width:100%;border-collapse:separate;border-spacing:0;font-size:13px}
thead th{position:sticky;top:0;z-index:1;background:var(--surface-2);color:var(--muted);font-size:11.5px;letter-spacing:.4px;
  font-weight:700;text-align:left;padding:9px 10px;border-bottom:1px solid var(--line);white-space:nowrap}
tbody td{padding:9px 10px;border-bottom:1px solid var(--line);white-space:nowrap;font-variant-numeric:tabular-nums}
tbody tr{transition:background .12s}
tbody tr:hover td{background:var(--surface-2)}
tbody tr:last-child td{border-bottom:none}
td.num{font-weight:600}
td.dim{color:var(--muted)}
.nowrap{white-space:nowrap}
.empty-cell{text-align:center;color:var(--muted);padding:26px 10px !important}

/* 报警卡片行 */
.alarm-card{display:flex;align-items:center;gap:12px;padding:10px 12px;border:1px solid var(--line);border-radius:12px;margin-bottom:8px;background:var(--surface)}
.alarm-card.sev-high{border-left:3px solid var(--danger)}
.alarm-card.sev-low{border-left:3px solid var(--warn)}
.alarm-main{flex:1;min-width:0}
.alarm-main b{font-size:13.5px}
.alarm-main div{font-size:12px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.alarm-val{font-weight:700;font-variant-numeric:tabular-nums;white-space:nowrap}
#alarmList{max-height:52vh;overflow:auto;padding-right:4px}
.alarm-card .btn.sm{border-color:#2563eb;color:#2563eb;font-weight:600;height:32px;padding:0 12px}
.alarm-card .btn.sm:hover{background:#2563eb;color:#fff}

/* 模态 */
.modal{position:fixed;inset:0;z-index:60;display:none;align-items:center;justify-content:center;padding:18px;
  background:rgba(9,15,30,.45);backdrop-filter:blur(3px)}
.modal.show{display:flex;animation:fade .16s ease-out}
@keyframes fade{from{opacity:0}to{opacity:1}}
.modal .box{width:min(560px,96vw);max-height:90vh;overflow:auto;background:var(--surface);border:1px solid var(--line);
  border-radius:18px;box-shadow:var(--shadow);padding:20px;animation:pop .18s ease-out}
@keyframes pop{from{opacity:0;transform:translateY(6px) scale(.985)}to{opacity:1;transform:none}}
.box h3{font-size:16px;margin-bottom:14px;display:flex;align-items:center;justify-content:space-between}
.box h3 .x{width:30px;height:30px;border-radius:8px;display:grid;place-items:center;color:var(--muted)}
.box h3 .x:hover{background:var(--surface-2);color:var(--text)}
.fgrid{display:grid;grid-template-columns:1fr 1fr;gap:10px 12px}
@media(max-width:520px){.fgrid{grid-template-columns:1fr}}
.field label{display:block;font-size:12px;color:var(--muted);margin-bottom:5px;font-weight:600}
.field input,.field select{width:100%;height:38px;padding:0 11px;border:1px solid var(--line);border-radius:10px;background:var(--surface-2);transition:.15s}
.field input:focus,.field select:focus{outline:none;border-color:var(--accent);background:var(--surface);box-shadow:0 0 0 3px var(--accent-soft)}
.foot{display:flex;justify-content:flex-end;gap:8px;margin-top:18px}
.throw{display:grid;grid-template-columns:96px 1fr 1fr 56px;gap:8px;align-items:center;padding:6px 0;border-bottom:1px dashed var(--line)}
.throw:last-child{border-bottom:none}
.throw .nm{font-weight:600;font-size:13px}
.throw input{height:34px}
.throw .u{font-size:12px;color:var(--muted)}
pre.rep{background:var(--surface-2);border:1px solid var(--line);border-radius:12px;padding:14px;max-height:56vh;overflow:auto;
  font-family:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace;font-size:12px;line-height:1.55;white-space:pre-wrap}

/* toast */
.toasts{position:fixed;top:74px;right:18px;z-index:80;display:flex;flex-direction:column;gap:8px;max-width:min(380px,92vw)}
.toast{background:var(--surface);border:1px solid var(--line);border-left:3px solid var(--accent);border-radius:12px;
  padding:10px 13px;box-shadow:var(--shadow);font-size:13px;animation:slide .2s ease-out;line-height:1.45}
.toast.ok{border-left-color:var(--ok)}
.toast.err{border-left-color:var(--danger)}
.toast.warn{border-left-color:var(--warn)}
@keyframes slide{from{opacity:0;transform:translateX(12px)}to{opacity:1;transform:none}}
@media(max-width:600px){
  .toasts{left:12px;right:12px;top:66px;max-width:none}
  #btnCollect{width:36px;padding:0;font-size:0;justify-content:center}
  #btnCollect::before{content:"⟳";font-size:17px;line-height:1}
  .userchip{max-width:150px}
  .userchip b{max-width:58px}
}
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">
    <span class="logo" aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M3 12h4l2.5-6 4 12 2.5-6h5"/>
      </svg>
    </span>
    <div><b>患者监护系统</b><small>Patient Monitoring</small></div>
    <span class="live-dot"><i></i>实时</span>
  </div>
  <span class="spacer"></span>
  <div class="hgroup">
    <button class="btn ghost" id="btnCollect" title="手动触发一次采集">立即采集</button>
    <button class="btn primary" id="btnAdd">＋ 新增患者</button>
    <span class="userchip">
      <span class="avatar" id="uavatar">?</span>
      <b id="uname">—</b>
      <span class="role" id="urole"></span>
    </span>
    <button class="iconbtn" id="btnTheme" title="切换深色 / 浅色" aria-label="切换主题">◐</button>
    <button class="iconbtn" id="btnLogout" title="退出登录" aria-label="退出登录">
      <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="M16 17l5-5-5-5"/><path d="M21 12H9"/></svg>
    </button>
  </div>
</header>

<div class="layout">
  <aside class="rail" aria-label="患者列表">
    <div class="rail-head"><span>在院患者</span><span class="count" id="pcount">0</span></div>
    <div class="search">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>
      <input id="kw" placeholder="搜索姓名 / 病房" autocomplete="off">
    </div>
    <div class="plist" id="plist"></div>
    <div class="rail-foot"><button class="btn ghost" id="btnPwd" style="width:100%">修改登录密码</button></div>
  </aside>

  <main class="main">
    <section class="empty-main" id="emptyMain">
      <div>
        <div class="ico">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path d="M3 12h4l2.5-6 4 12 2.5-6h5"/>
          </svg>
        </div>
        <b>选择一位在院患者</b>
        <span>从左侧列表选择患者，查看实时体征、报警与历史记录</span>
      </div>
    </section>

    <div id="patientView" style="display:none">
      <section class="phead">
        <div class="pavatar-lg" id="pavatar">—</div>
        <div>
          <h1 id="pname">—</h1>
          <div class="chips">
            <span class="chip accent" id="pcode">—</span>
            <span class="chip" id="pbed">—</span>
            <span class="chip" id="pdoc">—</span>
            <span class="chip ok" id="pstatus">在院</span>
            <span class="chip" id="pdiag" style="display:none"></span>
          </div>
        </div>
        <div class="pactions">
          <button class="btn" id="btnTh">阈值设置</button>
          <button class="btn" id="btnRep">病情报告</button>
          <button class="btn" id="btnPrint">打印</button>
          <button class="btn danger" id="btnDis">办理出院</button>
        </div>
      </section>

      <section class="kpis" id="kpis"></section>

      <section class="panel">
        <div class="panel-head">
          <div class="seg" id="seg">
            <button data-v="live" class="active">实时监测</button>
            <button data-v="alarms">报警 <span class="badge zero" id="ab">0</span></button>
            <button data-v="history">历史日志</button>
            <button data-v="audit" id="tabAudit" style="display:none">审计日志</button>
          </div>
          <span class="updated" id="updated"></span>
        </div>
        <div class="view" id="vLive">
          <div class="tablewrap">
            <table><thead><tr><th>记录时间</th><th>脉搏</th><th>体温</th><th>收缩压</th><th>舒张压</th><th>心率</th><th>ECG</th><th>状态</th></tr></thead>
            <tbody id="ltab"></tbody></table>
          </div>
        </div>
        <div class="view" id="vAlarms" hidden>
          <div id="alarmList"></div>
        </div>
        <div class="view" id="vHistory" hidden>
          <div class="tablewrap">
            <table><thead><tr><th>记录时间</th><th>脉搏</th><th>体温</th><th>收缩压</th><th>舒张压</th><th>心率</th><th>ECG</th></tr></thead>
            <tbody id="htab"></tbody></table>
          </div>
        </div>
        <div class="view" id="vAudit" hidden>
          <div class="tablewrap">
            <table><thead><tr><th>时间</th><th>账号</th><th>角色</th><th>操作</th><th>对象</th><th>详情</th><th>来源</th></tr></thead>
            <tbody id="utab"></tbody></table>
          </div>
        </div>
      </section>
    </div>
  </main>
</div>

<div class="toasts" id="toasts"></div>

<div class="modal" id="mAdd">
  <div class="box">
    <h3>新增患者 <button class="x" onclick="closeModal('mAdd')">✕</button></h3>
    <div class="fgrid">
      <div class="field"><label>姓名 *</label><input id="a_name" placeholder="必填"></div>
      <div class="field"><label>性别 *</label><select id="a_gender"><option value="男">男</option><option value="女">女</option></select></div>
      <div class="field"><label>年龄</label><input id="a_age" type="number" min="0" max="150" placeholder="岁"></div>
      <div class="field"><label>病房号</label><input id="a_ward" placeholder="如 301"></div>
      <div class="field"><label>床位号</label><input id="a_bed" placeholder="如 A1"></div>
      <div class="field"><label>主治医生</label><input id="a_doctor" placeholder="如 李医生"></div>
      <div class="field" style="grid-column:1/-1"><label>诊断</label><input id="a_diag" placeholder="入院诊断"></div>
    </div>
    <div class="foot"><button class="btn ghost" onclick="closeModal('mAdd')">取消</button><button class="btn primary" onclick="addPatient()">保存</button></div>
  </div>
</div>

<div class="modal" id="mTh">
  <div class="box">
    <h3>安全阈值 <span class="chip" id="thName"></span></h3>
    <div class="throw" style="grid-template-columns:96px 1fr 1fr 56px;color:var(--muted);font-size:12px;font-weight:600">
      <span>指标</span><span>下限</span><span>上限</span><span>单位</span>
    </div>
    <div id="thForm"></div>
    <div class="foot"><button class="btn ghost" onclick="closeModal('mTh')">取消</button><button class="btn primary" onclick="saveTh()">保存阈值</button></div>
  </div>
</div>

<div class="modal" id="mRep">
  <div class="box" style="width:min(760px,96vw)">
    <h3>病情报告 <button class="x" onclick="closeModal('mRep')">✕</button></h3>
    <pre class="rep" id="repBody"></pre>
    <div class="foot">
      <button class="btn ghost" onclick="closeModal('mRep')">关闭</button>
      <button class="btn" onclick="printReport()">打印 / 另存 PDF</button>
      <button class="btn primary" onclick="downloadReport()">下载 TXT</button>
    </div>
  </div>
</div>

<div class="modal" id="mPrint">
  <div class="box" style="width:min(460px,96vw)">
    <h3>打印病情报告 <button class="x" onclick="closeModal('mPrint')">✕</button></h3>
    <div class="field"><label>打印机</label><select id="prSel"></select></div>
    <p style="font-size:12px;color:var(--muted);margin-top:10px" id="prTip"></p>
    <div class="foot">
      <button class="btn ghost" onclick="closeModal('mPrint')">取消</button>
      <button class="btn" onclick="printPreview()">浏览器打印预览</button>
      <button class="btn primary" id="prGo" onclick="printToPrinter()">直接打印</button>
    </div>
  </div>
</div>

<div class="modal" id="mPwd">
  <div class="box" style="width:min(420px,96vw)">
    <h3>修改登录密码 <button class="x" onclick="closeModal('mPwd')">✕</button></h3>
    <p style="font-size:12px;color:var(--muted);margin-bottom:12px" id="pwdWho"></p>
    <div class="field" style="margin-bottom:10px"><label>原密码</label><input id="p_old" type="password"></div>
    <div class="field" style="margin-bottom:10px"><label>新密码（至少 6 位）</label><input id="p_new" type="password"></div>
    <div class="field"><label>确认新密码</label><input id="p_new2" type="password"></div>
    <div class="foot"><button class="btn ghost" onclick="closeModal('mPwd')">取消</button><button class="btn primary" onclick="savePwd()">提交</button></div>
  </div>
</div>

<script>
const M = __METRICS__;
const VN = __VIOLATIONS__;
const USER = __USER_JSON__;
const ORDER = ['pulse','temperature','systolic_bp','diastolic_bp','heart_rate'];
const BP_METRICS = ['systolic_bp','diastolic_bp'];
const CAN_WRITE = USER.role === 'admin' || USER.role === 'doctor';
let state = {patients:[], alarms:[], now:''};
let detail = null, cur = null, view = 'live', known = null;

const $ = id => document.getElementById(id);
const esc = v => String(v == null ? '' : v).replace(/[&<>"']/g,
  c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

async function api(path, opts){
  const r = await fetch(path, opts || {});
  if(r.status === 401){ location.reload(); throw new Error('未登录'); }
  return r.json();
}
function openModal(id){ $(id).classList.add('show'); }
function closeModal(id){ $(id).classList.remove('show'); }
const toastIcons = {ok:'✓', err:'✕', warn:'!'};
function toast(msg, type){
  const el = document.createElement('div');
  el.className = 'toast ' + (type || '');
  el.innerHTML = '<b>' + (toastIcons[type] || '·') + '</b> ' + esc(msg);
  $('toasts').appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .25s'; }, 4200);
  setTimeout(() => el.remove(), 4600);
}
function initials(name){ return (name || '?').slice(0, 1); }
function shortTime(s){ return (s || '').slice(5, 16); }
function num(v, digits){
  if(v == null || v === '') return '—';
  const n = Number(v);
  if(isNaN(n)) return '—';
  return digits ? n.toFixed(digits) : String(Math.round(n));
}

/* ---------- 主题 ---------- */
function setTheme(t){
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem('pms-theme', t); } catch(e) {}
}
(function initTheme(){
  let t = null;
  try { t = localStorage.getItem('pms-theme'); } catch(e) {}
  if(!t) t = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  setTheme(t);
})();

/* ---------- 患者列表 ---------- */
function alarmIds(){ return new Set((state.alarms || []).map(a => a.patient_id)); }
function renderPatients(){
  const kw = ($('kw').value || '').trim().toLowerCase();
  const withAlarm = alarmIds();
  const list = (state.patients || []).filter(p =>
    !kw || (p.name || '').toLowerCase().includes(kw) || (String(p.ward_no || '')).toLowerCase().includes(kw));
  $('pcount').textContent = (state.patients || []).length;
  if(!list.length){
    $('plist').innerHTML = '<div class="empty-list">' + (kw ? '没有匹配的患者' : '暂无在院患者') + '</div>';
    return;
  }
  $('plist').innerHTML = list.map(p => {
    const hasAlarm = withAlarm.has(p.patient_id);
    const hue = (p.patient_id * 47) % 360;
    return '<div class="pitem ' + (cur === p.patient_id ? 'active' : '') + '" data-pid="' + p.patient_id + '">' +
      '<div class="pa ' + (hasAlarm ? 'alarm' : '') + '" style="background:linear-gradient(135deg,hsl(' + hue + ',72%,52%),hsl(' + (hue + 40) + ',70%,46%))">' + esc(initials(p.name)) + '</div>' +
      '<div class="pmain"><div class="pname">' + esc(p.name) + ' <span style="font-weight:400;color:var(--muted);font-size:12px">' + esc(p.gender || '') + '</span></div>' +
      '<div class="pmeta">' + esc(p.diagnosis || '暂无诊断') + '</div></div>' +
      '<span class="pbed">' + esc((p.ward_no || '-') + '-' + (p.bed_no || '-')) + '</span></div>';
  }).join('');
  Array.prototype.forEach.call($('plist').querySelectorAll('.pitem'), el => {
    el.addEventListener('click', () => selectPatient(Number(el.dataset.pid)));
  });
}

async function selectPatient(pid){
  cur = pid;
  const p = (state.patients || []).find(x => x.patient_id === pid);
  if(p) fillHeader(p);
  $('emptyMain').style.display = 'none';
  $('patientView').style.display = '';
  renderPatients();
  await loadDetail();
  if(view === 'audit') loadAudit();
}

function fillHeader(p){
  $('pavatar').textContent = initials(p.name);
  $('pname').textContent = p.name || '—';
  $('pcode').textContent = 'P' + String(p.patient_id).padStart(3, '0');
  $('pbed').textContent = (p.ward_no || '-') + ' 房 ' + (p.bed_no || '-') + ' 床';
  $('pdoc').textContent = '主治 ' + (p.doctor || '—');
  $('pstatus').textContent = p.status ? '在院' : '已出院';
  const diag = $('pdiag');
  diag.textContent = p.diagnosis || '';
  diag.style.display = p.diagnosis ? '' : 'none';
  $('btnDis').style.display = CAN_WRITE ? '' : 'none';
  $('btnTh').style.display = CAN_WRITE ? '' : 'none';
}

function tmapOf(){
  const t = {};
  ((detail && detail.thresholds) || []).forEach(x => { t[x.metric_type] = x; });
  return t;
}
function statusOf(metric, val){
  const t = tmapOf()[metric];
  if(val == null || !t) return {cls:'muted', text:'无数据'};
  if(val < t.lower_bound) return {cls:'warn', text:'过低'};
  if(val > t.upper_bound) return {cls:'danger', text:'过高'};
  return {cls:'ok', text:'正常'};
}
function spark(series, color){
  const pts = (series || []).filter(v => v != null && !isNaN(Number(v))).slice(-24).map(Number);
  if(pts.length < 2) return '<svg class="spark" viewBox="0 0 120 36"></svg>';
  const lo = Math.min.apply(null, pts), hi = Math.max.apply(null, pts);
  const span = (hi - lo) || 1, step = 120 / (pts.length - 1);
  const d = pts.map((v, i) => (i ? 'L' : 'M') + (i * step).toFixed(1) + ',' +
    (33 - ((v - lo) / span) * 29).toFixed(1)).join(' ');
  return '<svg class="spark" viewBox="0 0 120 36" preserveAspectRatio="none" aria-hidden="true">' +
    '<path d="' + d + '" fill="none" stroke="' + color + '" stroke-width="2" ' +
    'stroke-linecap="round" stroke-linejoin="round"/></svg>';
}

function kpiCard(m, label, unit, valueText, color, rangeText){
  const raw = m === 'bp' ? null : Number(((detail.latest || [])[0] || {})[m]);
  const st = m === 'bp' ? bpStatus() : statusOf(m, raw);
  const t = tmapOf()[m];
  const range = rangeText || (t ? ('参考 ' + t.lower_bound + ' ~ ' + t.upper_bound + ' ' + unit) : '未设置阈值');
  const series = m === 'bp'
    ? ((detail.history || []).map(x => x.systolic_bp))
    : ((detail.history || []).map(x => x[m]));
  return '<article class="kpi" style="--kc:' + color + '">' +
    '<div class="kpi-top"><span class="kpi-label">' + label + '</span>' +
    '<span class="pill ' + st.cls + '">' + st.text + '</span></div>' +
    '<div class="kpi-value"><b>' + valueText + '</b><small>' + unit + '</small></div>' +
    '<div class="kpi-range">' + range + '</div>' + spark(series, color) + '</article>';
}
function bpStatus(){
  const l = (detail.latest || [])[0] || {};
  const a = statusOf('systolic_bp', l.systolic_bp), b = statusOf('diastolic_bp', l.diastolic_bp);
  if(a.cls === 'danger' || b.cls === 'danger') return {cls:'danger', text:'过高'};
  if(a.cls === 'warn' || b.cls === 'warn') return {cls:'warn', text:'过低'};
  if(a.cls === 'ok' && b.cls === 'ok') return {cls:'ok', text:'正常'};
  return {cls:'muted', text:'无数据'};
}

function renderKpis(){
  const l = (detail.latest || [])[0] || {};
  const bp = num(l.systolic_bp) + '/' + num(l.diastolic_bp);
  const ts = tmapOf();
  const bpRange = (ts.systolic_bp && ts.diastolic_bp)
    ? '参考 ' + ts.systolic_bp.lower_bound + '~' + ts.systolic_bp.upper_bound + ' / ' +
      ts.diastolic_bp.lower_bound + '~' + ts.diastolic_bp.upper_bound + ' mmHg'
    : '未设置阈值';
  $('kpis').innerHTML =
    kpiCard('pulse', '脉搏', '次/分', num(l.pulse), 'var(--m-pulse)') +
    kpiCard('temperature', '体温', '℃', num(l.temperature, 1), 'var(--m-temp)') +
    kpiCard('bp', '血压', 'mmHg', bp, 'var(--m-bp)', bpRange) +
    kpiCard('heart_rate', '心率', '次/分', num(l.heart_rate), 'var(--m-hr)');
}

function rowStatus(l){
  const t = tmapOf();
  let cls = 'ok';
  ORDER.forEach(m => {
    if(l[m] == null || !t[m]) return;
    if(l[m] < t[m].lower_bound || l[m] > t[m].upper_bound) cls = 'danger';
  });
  return cls === 'ok' ? '<span class="pill ok">正常</span>' : '<span class="pill danger">超限</span>';
}

async function loadDetail(){
  if(!cur) return;
  const d = await api('/api/detail?pid=' + cur);
  if(d.error){ toast('加载失败：' + d.error, 'err'); return; }
  detail = d;
  if(d.patient) fillHeader(d.patient);
  renderKpis();
  const latest = (d.latest || []);
  $('ltab').innerHTML = latest.length ? latest.map(l =>
    '<tr><td class="dim">' + esc(shortTime(l.record_time)) + '</td>' +
    '<td class="num">' + num(l.pulse) + '</td><td class="num">' + num(l.temperature, 1) + '</td>' +
    '<td class="num">' + num(l.systolic_bp) + '</td><td class="num">' + num(l.diastolic_bp) + '</td>' +
    '<td class="num">' + num(l.heart_rate) + '</td><td class="dim">' + esc(l.ecg_summary || '') + '</td>' +
    '<td>' + rowStatus(l) + '</td></tr>').join('')
    : '<tr><td colspan="8" class="empty-cell">暂无数据，点击右上角「立即采集」</td></tr>';
  const hist = (d.history || []);
  $('htab').innerHTML = hist.length ? hist.slice().reverse().map(l =>
    '<tr><td class="dim">' + esc(l.record_time) + '</td><td class="num">' + num(l.pulse) + '</td>' +
    '<td class="num">' + num(l.temperature, 1) + '</td><td class="num">' + num(l.systolic_bp) + '</td>' +
    '<td class="num">' + num(l.diastolic_bp) + '</td><td class="num">' + num(l.heart_rate) + '</td>' +
    '<td class="dim">' + esc(l.ecg_summary || '') + '</td></tr>').join('')
    : '<tr><td colspan="7" class="empty-cell">暂无历史日志</td></tr>';
}

/* ---------- 报警 ---------- */
function renderAlarms(){
  const list = state.alarms || [];
  const b = $('ab');
  b.textContent = list.length;
  b.className = 'badge' + (list.length ? '' : ' zero');
  if(!list.length){
    $('alarmList').innerHTML = '<div class="empty-cell" style="border:1px dashed var(--line);border-radius:12px">当前没有待处理报警</div>';
    return;
  }
  $('alarmList').innerHTML = list.map(a => {
    const m = M[a.metric_type] || {name:a.metric_type, unit:''};
    const high = a.violation_type !== 'low';
    return '<div class="alarm-card ' + (high ? 'sev-high' : 'sev-low') + '">' +
      '<div class="alarm-main"><b>' + esc(a.patient_name) + '</b>' +
      '<span class="dim" style="color:var(--muted);font-size:12px;margin-left:8px">' +
      esc((a.ward_no || '-') + '-' + (a.bed_no || '-')) + ' · ' + esc(shortTime(a.alarm_time)) + '</span>' +
      '<div>' + esc(m.name) + ' 超出安全范围 ' + a.threshold_lower + ' ~ ' + a.threshold_upper + ' ' + esc(m.unit) + '</div></div>' +
      '<span class="pill ' + (high ? 'danger' : 'warn') + '">' + esc(VN[a.violation_type] || '异常') + '</span>' +
      '<span class="alarm-val">' + a.current_value + ' <small style="color:var(--muted);font-weight:400">' + esc(m.unit) + '</small></span>' +
      '<button class="btn sm" onclick="confirmAlarm(' + a.alarm_id + ')">处理</button></div>';
  }).join('');
}
function checkNewAlarms(){
  const ids = new Set((state.alarms || []).map(a => a.alarm_id));
  if(known === null){ known = ids; return; }
  const fresh = (state.alarms || []).filter(a => !known.has(a.alarm_id));
  fresh.forEach(a => {
    const m = M[a.metric_type] || {name:a.metric_type, unit:''};
    toast(a.patient_name + ' · ' + m.name + ' ' + a.current_value + m.unit + '（' + (VN[a.violation_type] || '异常') + '）', 'warn');
  });
  known = ids;
}
async function confirmAlarm(id){
  const r = await api('/api/alarm/' + id, {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
  toast(r.ok ? (r.msg || '已处理') : (r.error || '处理失败'), r.ok ? 'ok' : 'err');
  refresh();
}

/* ---------- 审计 ---------- */
async function loadAudit(){
  const r = await api('/api/audit?limit=200');
  if(!r.ok){ $('utab').innerHTML = '<tr><td colspan="7" class="empty-cell">' + esc(r.error || '无权限') + '</td></tr>'; return; }
  $('utab').innerHTML = (r.items || []).length ? r.items.map(a =>
    '<tr><td class="dim">' + esc(a.created_at) + '</td><td>' + esc(a.username) + '</td>' +
    '<td class="dim">' + esc(a.role) + '</td><td>' + esc(a.action_label) + '</td>' +
    '<td class="dim">' + esc(a.target || '') + '</td><td class="dim">' + esc(a.detail || '') + '</td>' +
    '<td class="dim">' + esc(a.ip || '') + '</td></tr>').join('')
    : '<tr><td colspan="7" class="empty-cell">暂无审计记录</td></tr>';
}

/* ---------- 视图切换 ---------- */
function switchView(v){
  view = v;
  Array.prototype.forEach.call($('seg').querySelectorAll('button'), b =>
    b.classList.toggle('active', b.dataset.v === v));
  ['live','alarms','history','audit'].forEach(k => {
    $('v' + k.charAt(0).toUpperCase() + k.slice(1)).hidden = (k !== v);
  });
  if(v === 'audit') loadAudit();
}

/* ---------- 操作 ---------- */
function openAdd(){
  ['a_name','a_age','a_ward','a_bed','a_doctor','a_diag'].forEach(i => { $(i).value = ''; });
  $('a_gender').value = '男';
  openModal('mAdd');
  setTimeout(() => $('a_name').focus(), 50);
}
async function addPatient(){
  if(!$('a_name').value.trim()){ toast('姓名必填', 'err'); return; }
  const body = JSON.stringify({
    name:$('a_name').value, gender:$('a_gender').value, age:$('a_age').value,
    ward_no:$('a_ward').value, bed_no:$('a_bed').value,
    doctor:$('a_doctor').value, diagnosis:$('a_diag').value
  });
  const r = await api('/api/patient', {method:'POST', headers:{'Content-Type':'application/json'}, body:body});
  if(r.ok){ closeModal('mAdd'); toast(r.msg, 'ok'); refresh(); } else { toast(r.msg || r.error, 'err'); }
}
async function discharge(){
  if(!cur) return;
  if(!confirm('确定让该患者办理出院？')) return;
  const r = await api('/api/patient/' + cur + '/discharge', {method:'POST'});
  toast(r.ok ? (r.msg || '已办理出院') : (r.error || '失败'), r.ok ? 'ok' : 'err');
  cur = null; detail = null;
  $('patientView').style.display = 'none';
  $('emptyMain').style.display = '';
  refresh();
}
function openTh(){
  if(!cur || !detail) return;
  $('thName').textContent = detail.patient.name;
  const t = tmapOf();
  $('thForm').innerHTML = ORDER.map(m =>
    '<div class="throw"><span class="nm">' + esc(M[m].name) + '</span>' +
    '<input id="th_' + m + '_lo" type="number" step="0.1" value="' + (t[m] ? t[m].lower_bound : '') + '">' +
    '<input id="th_' + m + '_hi" type="number" step="0.1" value="' + (t[m] ? t[m].upper_bound : '') + '">' +
    '<span class="u">' + esc(M[m].unit) + '</span></div>').join('');
  openModal('mTh');
}
async function saveTh(){
  if(!cur) return;
  const body = {};
  for(const m of ORDER){
    const lo = $('th_' + m + '_lo').value, hi = $('th_' + m + '_hi').value;
    if(lo !== '' && hi !== ''){
      if(Number(lo) >= Number(hi)){ toast(M[m].name + '：下限必须小于上限', 'err'); return; }
      body[m] = {lo:Number(lo), hi:Number(hi)};
    }
  }
  const r = await api('/api/thresholds/' + cur, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  if(r.ok){ closeModal('mTh'); toast(r.msg || '阈值已保存', 'ok'); loadDetail(); } else { toast(r.msg || r.error, 'err'); }
}
async function showReport(){
  if(!cur) return;
  const r = await fetch('/api/report/' + cur);
  const text = await r.text();
  $('repBody').textContent = text;
  openModal('mRep');
}
function downloadReport(){
  if(!cur) return;
  fetch('/api/report/' + cur).then(r => r.text()).then(t => {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([t], {type:'text/plain;charset=utf-8'}));
    a.download = 'report_P' + String(cur).padStart(3, '0') + '.txt';
    a.click();
  });
}
async function printReport(){
  closeModal('mRep');
  if(!cur) return;
  const r = await api('/api/printers');
  if(!r.ok){ toast(r.error || '无法获取打印机', 'err'); return; }
  const sel = $('prSel');
  sel.innerHTML = '<option value="">系统默认打印机</option>' + (r.printers || []).map(p =>
    '<option value="' + esc(p.name) + '"' + (p.default ? ' selected' : '') + '>' + esc(p.name) +
    (p.status ? '（' + esc(p.status) + '）' : '') + '</option>').join('');
  if((r.printers || []).length){
    $('prGo').disabled = false;
    $('prTip').textContent = '检测到 ' + r.printers.length + ' 台打印机' + (r.default ? '，默认：' + r.default : '，未设置默认打印机');
  } else {
    $('prGo').disabled = true;
    $('prTip').textContent = (!r.backend) ? ('未检测到系统打印命令：' + (r.backend_detail || '') + '，请使用浏览器打印预览')
      : '未查询到打印机队列，可先用浏览器打印预览选择打印机或另存为 PDF';
  }
  openModal('mPrint');
}
async function printToPrinter(){
  if(!cur) return;
  const printer = $('prSel').value || null;
  const r = await api('/api/print/' + cur, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({printer:printer})});
  if(r.ok){ closeModal('mPrint'); toast(r.msg || '已提交打印', 'ok'); } else { toast(r.error || '打印失败', 'err'); }
}
function printPreview(){
  closeModal('mPrint');
  if(cur) window.open('/api/report/' + cur + '/print', '_blank');
}
function openPwd(){
  $('pwdWho').textContent = USER.display_name + '（' + USER.username + '）';
  ['p_old','p_new','p_new2'].forEach(i => { $(i).value = ''; });
  openModal('mPwd');
  setTimeout(() => $('p_old').focus(), 50);
}
async function savePwd(){
  if($('p_new').value !== $('p_new2').value){ toast('两次输入的新密码不一致', 'err'); return; }
  const r = await api('/api/password', {method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({old:$('p_old').value, new:$('p_new').value})});
  if(r.ok){ alert(r.msg || '密码已修改，请重新登录'); location.reload(); }
  else { toast(r.msg || r.error || '修改失败', 'err'); }
}
async function collect(){
  const r = await api('/api/collect', {method:'POST'});
  toast(r.ok ? '采集完成' : (r.error || '采集失败'), r.ok ? 'ok' : 'err');
  refresh();
}
async function logout(){
  await fetch('/api/logout', {method:'POST'});
  location.reload();
}

/* ---------- 轮询 ---------- */
async function refresh(){
  try{
    state = await api('/api/state');
    $('updated').textContent = '最后更新 ' + (state.now || '').slice(11);
    renderPatients(); renderAlarms(); checkNewAlarms();
    if(cur) await loadDetail();
  }catch(e){ /* 服务未就绪时静默 */ }
}

/* ---------- 启动 ---------- */
$('uavatar').textContent = initials(USER.display_name);
$('uname').textContent = USER.display_name;
$('urole').textContent = USER.role_name;
if(USER.role === 'admin') $('tabAudit').style.display = '';
if(!CAN_WRITE){ $('btnAdd').style.display = 'none'; $('btnCollect').style.display = 'none'; }
$('kw').addEventListener('input', renderPatients);
$('btnAdd').addEventListener('click', openAdd);
$('btnCollect').addEventListener('click', collect);
$('btnTheme').addEventListener('click', () => {
  setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
});
$('btnLogout').addEventListener('click', logout);
$('btnPwd').addEventListener('click', openPwd);
$('btnTh').addEventListener('click', openTh);
$('btnRep').addEventListener('click', showReport);
$('btnPrint').addEventListener('click', printReport);
$('btnDis').addEventListener('click', discharge);
Array.prototype.forEach.call($('seg').querySelectorAll('button'), b =>
  b.addEventListener('click', () => switchView(b.dataset.v)));
document.addEventListener('keydown', e => {
  if(e.key === 'Escape') Array.prototype.forEach.call(document.querySelectorAll('.modal.show'), m => m.classList.remove('show'));
  if(e.key === '/' && document.activeElement.tagName !== 'INPUT' && document.activeElement.tagName !== 'SELECT'){
    e.preventDefault(); $('kw').focus();
  }
});
refresh();
setInterval(refresh, 3000);
</script>
</body>
</html>
'''


# ═══════════════════════════ 登录页 ═══════════════════════════

LOGIN_HTML = r'''<!DOCTYPE html>
<html lang="zh" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>登录 · 患者监护系统</title>
<script>
try {
  var t0 = localStorage.getItem('pms-theme') ||
    (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  document.documentElement.dataset.theme = t0;
} catch(e) {}
</script>
<style>
:root{
  --font:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei","PingFang SC","Noto Sans CJK SC",sans-serif;
  --bg:#eef2fa; --surface:#ffffff; --surface-2:#f6f8fc; --line:#e3e8f2;
  --text:#0f172a; --muted:#64748b; --accent:#2563eb; --accent-2:#1d4ed8;
  --shadow:0 1px 2px rgba(15,23,42,.05),0 24px 60px -24px rgba(15,23,42,.35);
}
html[data-theme="dark"]{
  --bg:#0a1120; --surface:#111a2e; --surface-2:#0f1830; --line:#22304d;
  --text:#e7eefc; --muted:#8fa1bd; --accent:#60a5fa; --accent-2:#93c5fd;
  --shadow:0 1px 2px rgba(0,0,0,.4),0 24px 60px -20px rgba(0,0,0,.8);
}
*{box-sizing:border-box;margin:0;padding:0}
html,body{height:100%}
body{font-family:var(--font);color:var(--text);background:var(--bg);display:grid;place-items:center;padding:20px;overflow:hidden}
body::before,body::after{content:"";position:fixed;border-radius:50%;filter:blur(80px);opacity:.5;pointer-events:none}
body::before{width:520px;height:520px;background:radial-gradient(circle,#2563eb55,transparent 70%);top:-180px;left:-120px}
body::after{width:460px;height:460px;background:radial-gradient(circle,#06b6d455,transparent 70%);bottom:-180px;right:-120px}
html[data-theme="dark"] body::before{background:radial-gradient(circle,#2563eb33,transparent 70%)}
html[data-theme="dark"] body::after{background:radial-gradient(circle,#06b6d433,transparent 70%)}
.card{position:relative;z-index:1;width:min(392px,100%);background:var(--surface);border:1px solid var(--line);
  border-radius:22px;padding:26px;box-shadow:var(--shadow);backdrop-filter:blur(8px)}
.brand{display:flex;align-items:center;gap:11px;margin-bottom:20px}
.logo{width:42px;height:42px;border-radius:13px;background:linear-gradient(135deg,#2563eb,#06b6d4);display:grid;place-items:center;
  box-shadow:0 10px 22px -10px rgba(37,99,235,.9)}
.logo svg{width:24px;height:24px}
.brand b{display:block;font-size:16px;letter-spacing:.3px}
.brand small{display:block;font-size:11px;color:var(--muted);letter-spacing:1px;text-transform:uppercase}
h1{font-size:17px;font-weight:700;margin-bottom:4px}
.sub{font-size:12.5px;color:var(--muted);margin-bottom:18px}
.field{margin-bottom:12px}
label{display:block;font-size:12px;font-weight:600;color:var(--muted);margin-bottom:6px}
input{width:100%;height:42px;padding:0 12px;border-radius:11px;border:1px solid var(--line);background:var(--surface-2);
  color:var(--text);font-family:inherit;font-size:14px;transition:.15s}
input:focus{outline:none;border-color:var(--accent);background:var(--surface);box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 18%,transparent)}
button{width:100%;height:42px;margin-top:6px;border:none;border-radius:11px;font-family:inherit;font-size:14.5px;font-weight:600;
  color:#fff;background:linear-gradient(180deg,#2563eb,#1d4ed8);cursor:pointer;
  box-shadow:0 10px 22px -12px rgba(37,99,235,.9);transition:.15s}
button:hover{filter:brightness(1.06)}
button:disabled{opacity:.6;cursor:wait}
.err{min-height:20px;font-size:12.5px;color:#dc2626;margin:4px 0 2px}
html[data-theme="dark"] .err{color:#f87171}
.hint{margin-top:16px;padding:11px 12px;border-radius:11px;background:var(--surface-2);border:1px dashed var(--line);
  font-size:11.5px;color:var(--muted);line-height:1.7}
.hint code{font-family:ui-monospace,Consolas,monospace;color:var(--text);background:transparent}
.theme{margin-top:12px;text-align:center}
.theme button{display:inline-block;width:auto;height:auto;margin:0;padding:4px 10px;background:transparent;color:var(--muted);
  box-shadow:none;font-size:12px;font-weight:500;border:1px solid var(--line);border-radius:99px}
.theme button:hover{color:var(--text);filter:none;background:var(--surface-2)}
</style>
</head>
<body>
<form class="card" id="f" autocomplete="off">
  <div class="brand">
    <span class="logo" aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M3 12h4l2.5-6 4 12 2.5-6h5"/>
      </svg>
    </span>
    <div><b>患者监护系统</b><small>Patient Monitoring</small></div>
  </div>
  <h1>欢迎回来</h1>
  <p class="sub">请使用院内账号登录，所有操作将记入审计日志</p>
  <div class="field"><label>账号</label><input id="u" name="username" autofocus placeholder="username"></div>
  <div class="field"><label>密码</label><input id="p" name="password" type="password" placeholder="••••••••"></div>
  <div class="err" id="err"></div>
  <button type="submit" id="go">登 录</button>
  <div class="hint">初始账号：<code>admin</code> / <code>doctor</code> / <code>nurse</code><br>首次登录后请立即修改密码</div>
  <div class="theme"><button type="button" id="btnTheme">切换深色 / 浅色</button></div>
</form>
<script>
document.getElementById('btnTheme').addEventListener('click', function(){
  var t = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem('pms-theme', t); } catch(e) {}
});
document.getElementById('f').addEventListener('submit', async function(e){
  e.preventDefault();
  var err = document.getElementById('err'), go = document.getElementById('go');
  err.textContent = ''; go.disabled = true; go.textContent = '登录中…';
  try {
    var r = await fetch('/api/login', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({username: document.getElementById('u').value.trim(),
                            password: document.getElementById('p').value})
    });
    var d = await r.json().catch(function(){ return {error:'网络异常'}; });
    if(r.ok && d.ok){ location.reload(); return; }
    err.textContent = d.error || '登录失败';
  } catch(ex) {
    err.textContent = '网络异常，请稍后重试';
  }
  go.disabled = false; go.textContent = '登 录';
});
</script>
</body>
</html>
'''


def page_html(user):
    """渲染主页面，把当前用户与指标/违规类型字典注入前端"""
    return (HTML
            .replace('__METRICS__', METRICS_JSON)
            .replace('__VIOLATIONS__', VIOLATIONS_JSON)
            .replace('__USER_JSON__', json.dumps(user, ensure_ascii=False)))


# ═══════════════════════════ 启动 ═══════════════════════════

def _open_browser(url):
    """跨平台打开浏览器：webbrowser → WSL 下 explorer.exe 兜底"""
    try:
        if webbrowser.open(url):
            return
    except Exception:
        pass
    try:
        if sys.platform.startswith('linux') and 'microsoft' in open('/proc/version').read().lower():
            subprocess.Popen(['explorer.exe', url],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass  # 打不开就把 URL 打印给用户


def run_web(host='127.0.0.1', port=8000):
    global MONITOR
    init_database()
    MONITOR = MonitorService(interval=30, on_alarm=lambda vs: None)  # 前端轮询报警表即可
    MONITOR.start()

    server = None
    for p in range(port, port + 20):
        try:
            server = ThreadingHTTPServer((host, p), Handler)
            break
        except OSError:
            continue
    if server is None:
        print(f"❌ 端口 {port}~{port+19} 均被占用")
        return

    url = f"http://{host}:{server.server_address[1]}"
    print("=" * 56)
    print("  🏥 患者监护系统 (Web 模式)")
    print("=" * 56)
    print(f"  访问地址: {url}")
    print(f"  如未自动打开浏览器，请手动复制上方地址到浏览器")
    print(f"  首次使用请用内置账号登录：admin / doctor / nurse（口令见 README）")
    print(f"  停止服务: Ctrl + C")
    print("=" * 56)
    _open_browser(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        MONITOR.stop()
        server.server_close()
        print("\n👋 Web 服务已停止")
