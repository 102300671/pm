"""
身份认证 / 角色授权 / 操作审计（零外部依赖）

- 账号：sys_user 表，口令以 PBKDF2 散列存储；
- 会话：内存令牌（8 小时有效），Web 端放在 HttpOnly Cookie 中；
- 授权：按角色（管理员 / 医生 / 护士）划分敏感操作；
- 审计：所有登录、敏感操作与越权尝试写入 audit_log，可追溯「谁、何时、做了什么」。
"""
import threading
import time

from src.utils.db import get_connection
from src.utils.security import hash_password, verify_password, new_token

SESSION_TTL = 8 * 3600          # 会话有效期：8 小时
MAX_FAILS = 5                   # 同一账号+来源连续失败次数上限
FAIL_WINDOW = 300               # 失败计数窗口（秒）
LOCK_SECONDS = 120              # 触发上限后的锁定时长（秒）
MIN_PASSWORD_LEN = 6

ROLE_NAMES = {
    'admin':  '管理员',
    'doctor': '医生',
    'nurse':  '护士',
}

# 角色 → 允许执行的动作
PERMISSIONS = {
    'admin':  {'view', 'patient.write', 'threshold.write', 'alarm.confirm',
               'report.view', 'collect.manual', 'audit.view', 'password.change'},
    'doctor': {'view', 'patient.write', 'threshold.write', 'alarm.confirm',
               'report.view', 'collect.manual', 'password.change'},
    'nurse':  {'view', 'alarm.confirm', 'report.view', 'password.change'},
}

# 动作 → 中文名（审计记录展示用）
ACTION_LABELS = {
    'login':            '登录成功',
    'login.fail':       '登录失败',
    'logout':           '退出登录',
    'access.denied':    '越权访问被拒绝',
    'patient.add':      '新增患者',
    'patient.discharge': '患者出院',
    'threshold.update': '修改安全阈值',
    'alarm.confirm':    '确认报警',
    'report.view':      '查看病情报告',
    'report.print':     '打印病情报告',
    'collect.manual':   '手动触发采集',
    'password.change':  '修改口令',
    'audit.view':       '查看审计日志',
}

_sessions = {}                  # token -> {'user': {...}, 'expires': float}
_fails = {}                     # (username, ip) -> [失败时间戳]
_lock = threading.Lock()


class AuthError(Exception):
    """认证/授权失败，消息可直接展示给使用者"""


# ═══════════════════════════ 账号 ═══════════════════════════

def _fetch_user(username):
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM sys_user WHERE username = ?", (username,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _public_user(row):
    """对外暴露的用户信息（不含散列与盐）"""
    return {
        'user_id': row['user_id'],
        'username': row['username'],
        'display_name': row['display_name'] or row['username'],
        'role': row['role'],
        'role_name': ROLE_NAMES.get(row['role'], row['role']),
    }


def login(username, password, ip='local'):
    """
    校验账号口令并建立会话。
    :return: {'token': str, 'user': dict}
    :raises AuthError: 账号锁定 / 账号密码错误
    """
    username = (username or '').strip()
    key = (username, ip or 'local')

    with _lock:
        now = time.time()
        recent = [t for t in _fails.get(key, []) if now - t < FAIL_WINDOW]
        _fails[key] = recent
        if len(recent) >= MAX_FAILS:
            wait = int(LOCK_SECONDS - (now - recent[-1]))
            if wait > 0:
                _audit(None, 'login.fail', target=username,
                       detail='连续失败次数过多，临时锁定', ip=ip)
                raise AuthError(f'连续登录失败次数过多，请 {wait} 秒后再试')

    row = _fetch_user(username)
    if not row or not row['status']:
        with _lock:
            _fails.setdefault(key, []).append(time.time())
        _audit(None, 'login.fail', target=username, detail='账号不存在或已停用', ip=ip)
        raise AuthError('账号或口令错误')

    if not verify_password(password, row['password_hash'], row['salt']):
        with _lock:
            _fails.setdefault(key, []).append(time.time())
        _audit(None, 'login.fail', target=username, detail='口令错误', ip=ip)
        raise AuthError('账号或口令错误')

    user = _public_user(row)
    token = new_token()
    with _lock:
        _sessions[token] = {'user': user, 'expires': time.time() + SESSION_TTL}
        _fails.pop(key, None)

    conn = get_connection()
    try:
        conn.execute("UPDATE sys_user SET last_login = datetime('now','localtime') WHERE user_id = ?",
                     (row['user_id'],))
        conn.commit()
    finally:
        conn.close()

    _audit(user, 'login', detail=f"角色 {user['role_name']}", ip=ip)
    return {'token': token, 'user': user}


def logout(token, ip='local'):
    with _lock:
        session = _sessions.pop(token, None)
    if session:
        _audit(session['user'], 'logout', ip=ip)


def user_of(token):
    """由会话令牌取当前用户；过期或不存在返回 None"""
    if not token:
        return None
    with _lock:
        session = _sessions.get(token)
        if not session:
            return None
        if session['expires'] < time.time():
            _sessions.pop(token, None)
            return None
        return dict(session['user'])


# ═══════════════════════════ 授权 ═══════════════════════════

def can(user, action):
    if not user:
        return False
    return action in PERMISSIONS.get(user.get('role'), set())


def require(user, action, target='', ip='local'):
    """校验权限，不足则记审计并抛出 AuthError"""
    if can(user, action):
        return True
    _audit(user, 'access.denied', target=target or action,
           detail=f'动作 {action}（{ACTION_LABELS.get(action, action)}）', ip=ip)
    raise AuthError('权限不足：当前角色不能执行该操作')


def change_password(user, old_password, new_password, ip='local'):
    """修改当前账号口令，成功后要求重新登录"""
    if not user:
        raise AuthError('请先登录')
    if len(new_password or '') < MIN_PASSWORD_LEN:
        raise AuthError(f'新口令至少 {MIN_PASSWORD_LEN} 位')
    if new_password == old_password:
        raise AuthError('新口令不能与旧口令相同')

    row = _fetch_user(user['username'])
    if not row or not verify_password(old_password, row['password_hash'], row['salt']):
        raise AuthError('原口令不正确')

    pwd_hash, salt = hash_password(new_password)
    conn = get_connection()
    try:
        conn.execute("UPDATE sys_user SET password_hash = ?, salt = ? WHERE user_id = ?",
                     (pwd_hash, salt, row['user_id']))
        conn.commit()
    finally:
        conn.close()

    # 口令变更后强制该账号所有会话重新登录
    with _lock:
        for token, sess in list(_sessions.items()):
            if sess['user']['username'] == user['username']:
                _sessions.pop(token, None)

    _audit(user, 'password.change', target=user['username'], detail='口令已更新', ip=ip)
    return True


# ═══════════════════════════ 审计 ═══════════════════════════

def _audit(user, action, target='', detail='', ip='local'):
    """写入审计记录；审计失败不影响主流程，仅在控制台告警"""
    try:
        conn = get_connection()
        try:
            conn.execute("""
                INSERT INTO audit_log (user_id, username, role, action, target, detail, ip, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now','localtime'))
            """, (
                (user or {}).get('user_id'),
                (user or {}).get('username') or '匿名',
                (user or {}).get('role') or '-',
                action, target, detail, ip or 'local'))
            conn.commit()
        finally:
            conn.close()
    except Exception as e:  # 审计是旁路能力，不阻断业务
        print(f"[Audit] 写入失败: {e}")


def audit(user, action, target='', detail='', ip='local'):
    """供业务层调用的审计写入入口"""
    _audit(user, action, target=target, detail=detail, ip=ip)


def list_audit(limit=100, username=None):
    """查询审计记录（管理员查看），按时间倒序"""
    conn = get_connection()
    try:
        if username:
            rows = conn.execute("""
                SELECT * FROM audit_log WHERE username = ?
                ORDER BY audit_id DESC LIMIT ?
            """, (username, limit)).fetchall()
        else:
            rows = conn.execute("""
                SELECT * FROM audit_log ORDER BY audit_id DESC LIMIT ?
            """, (limit,)).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d['action_label'] = ACTION_LABELS.get(d['action'], d['action'])
            result.append(d)
        return result
    finally:
        conn.close()