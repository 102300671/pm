"""
数据库工具模块 - SQLite 连接管理 & 表初始化
"""
import sqlite3
import os
import sys

from src.utils.security import hash_password

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 首次初始化时创建的内置账号（口令可在登录后通过「修改密码」更新）
DEFAULT_USERS = [
    ('admin',  'admin@123',  'admin',  '系统管理员'),
    ('doctor', 'doctor@123', 'doctor', '张医生'),
    ('nurse',  'nurse@123',  'nurse',  '李护士'),
]


def _default_db_path():
    """按运行环境自动选择数据库目录：
    - Windows Python（含通过 \\wsl$ 路径运行本项目的情况）:
      SQLite 文件锁在 9P 网络文件系统上不可靠（会报 "database is locked"），
      因此使用 %LOCALAPPDATA% 下的本地 NTFS 路径。
    - Linux / WSL / macOS: 使用项目目录下的 data/。
    - 环境变量 PMS_DB_PATH 优先级最高，可覆盖以上两者。
    """
    if sys.platform == 'win32':
        base = (os.environ.get('LOCALAPPDATA') or os.environ.get('TEMP')
                or os.path.expanduser('~'))
        return os.path.join(base, 'patient-monitor', 'patient_monitor.db')
    return os.path.join(_PROJECT_ROOT, 'data', 'patient_monitor.db')


DB_PATH = os.environ.get('PMS_DB_PATH', _default_db_path())

# 确保 data 目录存在
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)


def get_connection():
    """获取数据库连接"""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_database():
    """首次启动时创建所有表和示例数据"""
    conn = get_connection()
    cursor = conn.cursor()

    # ---- 创建患者表 ----
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS patient (
            patient_id   INTEGER PRIMARY KEY AUTOINCREMENT,
            name         VARCHAR(50) NOT NULL,
            gender       VARCHAR(10) NOT NULL,
            age          INTEGER,
            ward_no      VARCHAR(20),
            bed_no       VARCHAR(10),
            doctor       VARCHAR(50),
            diagnosis    TEXT,
            admit_time   DATETIME NOT NULL DEFAULT (datetime('now','localtime')),
            discharge_time DATETIME,
            status       INTEGER NOT NULL DEFAULT 1
        )
    """)

    # ---- 创建阈值设置表 ----
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS threshold (
            threshold_id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id   INTEGER NOT NULL,
            metric_type  VARCHAR(30) NOT NULL,
            lower_bound  FLOAT NOT NULL,
            upper_bound  FLOAT NOT NULL,
            setter       VARCHAR(50),
            set_time     DATETIME NOT NULL DEFAULT (datetime('now','localtime')),
            FOREIGN KEY (patient_id) REFERENCES patient(patient_id),
            UNIQUE(patient_id, metric_type)
        )
    """)

    # ---- 创建日志表 ----
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS log (
            log_id        INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id    INTEGER NOT NULL,
            record_time   DATETIME NOT NULL DEFAULT (datetime('now','localtime')),
            pulse         FLOAT,
            temperature   FLOAT,
            systolic_bp   FLOAT,
            diastolic_bp  FLOAT,
            heart_rate    FLOAT,
            ecg_summary   VARCHAR(50),
            FOREIGN KEY (patient_id) REFERENCES patient(patient_id)
        )
    """)

    # ---- 创建报警记录表 ----
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS alarm (
            alarm_id         INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id       INTEGER NOT NULL,
            metric_type      VARCHAR(30) NOT NULL,
            current_value    FLOAT NOT NULL,
            threshold_lower  FLOAT,
            threshold_upper  FLOAT,
            violation_type   VARCHAR(10),
            alarm_time       DATETIME NOT NULL DEFAULT (datetime('now','localtime')),
            status           VARCHAR(20) NOT NULL DEFAULT 'pending',
            handler          VARCHAR(50),
            handle_note      TEXT,
            handle_time      DATETIME,
            FOREIGN KEY (patient_id) REFERENCES patient(patient_id)
        )
    """)

    # ---- 创建用户表（身份认证） ----
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sys_user (
            user_id       INTEGER PRIMARY KEY AUTOINCREMENT,
            username      VARCHAR(50) NOT NULL UNIQUE,
            password_hash VARCHAR(128) NOT NULL,
            salt          VARCHAR(64) NOT NULL,
            role          VARCHAR(20) NOT NULL,
            display_name  VARCHAR(50),
            status        INTEGER NOT NULL DEFAULT 1,
            created_at    DATETIME NOT NULL DEFAULT (datetime('now','localtime')),
            last_login    DATETIME
        )
    """)

    # ---- 创建操作审计表（审查能力） ----
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS audit_log (
            audit_id   INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER,
            username   VARCHAR(50),
            role       VARCHAR(20),
            action     VARCHAR(50) NOT NULL,
            target     VARCHAR(100),
            detail     TEXT,
            ip         VARCHAR(45),
            created_at DATETIME NOT NULL DEFAULT (datetime('now','localtime'))
        )
    """)

    # ---- 创建索引 ----
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_patient_status ON patient(status)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_threshold_patient ON threshold(patient_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_log_patient_time ON log(patient_id, record_time DESC)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_alarm_status ON alarm(status)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_log(created_at DESC)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_log(username)")

    conn.commit()

    # ---- 旧库升级：补 alarm.violation_type 等字段 ----
    _migrate_schema(conn)

    # ---- 检查是否已有数据，无则插入示例 ----
    cursor.execute("SELECT COUNT(*) FROM patient")
    if cursor.fetchone()[0] == 0:
        _insert_sample_data(conn)

    # ---- 检查是否已有账号，无则插入内置账号 ----
    cursor.execute("SELECT COUNT(*) FROM sys_user")
    if cursor.fetchone()[0] == 0:
        _insert_default_users(conn)

    conn.close()

    # ---- 数据文件权限收紧（仅限 Unix） ----
    _harden_database_file()

    print(f"[DB] 数据库初始化完成: {DB_PATH}")


def _insert_sample_data(conn):
    """插入示例患者 + 默认阈值"""
    cursor = conn.cursor()

    sample_patients = [
        ('张三', '男', 58, '301', 'A1', '李医生', '急性肺炎恢复期'),
        ('李四', '女', 72, '301', 'B2', '王医生', '高血压观察'),
        ('王五', '男', 45, '302', 'C1', '张医生', '术后恢复'),
        ('赵六', '女', 35, '302', 'D2', '李医生', '常规检查'),
    ]

    cursor.executemany("""
        INSERT INTO patient (name, gender, age, ward_no, bed_no, doctor, diagnosis)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, sample_patients)

    # 默认阈值 (min, max)
    default_thresholds = [
        ('pulse',        60.0, 100.0),
        ('temperature',  36.0, 37.3),
        ('systolic_bp',  90.0, 140.0),
        ('diastolic_bp', 60.0, 90.0),
        ('heart_rate',   60.0, 100.0),
    ]

    # 为每位患者创建默认阈值
    for pid in range(1, len(sample_patients) + 1):
        for metric, lo, hi in default_thresholds:
            cursor.execute("""
                INSERT INTO threshold (patient_id, metric_type, lower_bound, upper_bound, setter)
                VALUES (?, ?, ?, ?, '系统默认')
            """, (pid, metric, lo, hi))

    conn.commit()
    print(f"[DB] 已插入 {len(sample_patients)} 名示例患者")


def _insert_default_users(conn):
    """插入内置账号（admin / doctor / nurse），口令散列后存储"""
    cursor = conn.cursor()
    for username, plain, role, display in DEFAULT_USERS:
        pwd_hash, salt = hash_password(plain)
        cursor.execute("""
            INSERT INTO sys_user (username, password_hash, salt, role, display_name)
            VALUES (?, ?, ?, ?, ?)
        """, (username, pwd_hash, salt, role, display))
    conn.commit()
    print("[DB] 已创建内置账号: admin / doctor / nurse（初始口令见 README，建议登录后修改）")


def _migrate_schema(conn):
    """对早期版本创建的数据库做增量升级（保持已有数据可用）"""
    cursor = conn.cursor()

    # alarm 表补充「违规类型」列，并按当前值回填过高/过低
    cols = {row[1] for row in cursor.execute("PRAGMA table_info(alarm)").fetchall()}
    if 'violation_type' not in cols:
        cursor.execute("ALTER TABLE alarm ADD COLUMN violation_type VARCHAR(10)")
        cursor.execute("""
            UPDATE alarm
               SET violation_type = CASE
                     WHEN threshold_upper IS NOT NULL AND current_value > threshold_upper THEN 'high'
                     ELSE 'low' END
             WHERE violation_type IS NULL
        """)
        print("[DB] 迁移完成: alarm 表新增 violation_type（违规类型）并回填历史数据")

    # 体温默认上限与设计文档（37.3℃）对齐：仅改系统默认值，医生自定义的保持原样
    changed = cursor.execute("""
        UPDATE threshold SET upper_bound = 37.3
         WHERE metric_type = 'temperature' AND upper_bound = 37.5
           AND setter IN ('系统默认', '系统')
    """).rowcount
    if changed:
        print(f"[DB] 迁移完成: {changed} 条系统默认体温上限由 37.5 调整为 37.3")

    conn.commit()


def _harden_database_file():
    """数据库文件仅属主可读写，防止同机其他用户直接读取/篡改"""
    if os.name == 'nt':
        return
    try:
        os.chmod(os.path.dirname(DB_PATH), 0o700)
        for path in (DB_PATH, DB_PATH + '-journal', DB_PATH + '-wal', DB_PATH + '-shm'):
            if os.path.exists(path):
                os.chmod(path, 0o600)
    except OSError as e:
        print(f"[DB] 警告: 无法设置数据库文件权限: {e}")


# 指标类型中文名映射
METRIC_NAMES = {
    'pulse':        '脉搏',
    'temperature':  '体温',
    'systolic_bp':  '收缩压',
    'diastolic_bp': '舒张压',
    'heart_rate':   '心率',
}

METRIC_UNITS = {
    'pulse':        '次/分',
    'temperature':  '℃',
    'systolic_bp':  'mmHg',
    'diastolic_bp': 'mmHg',
    'heart_rate':   '次/分',
}

# 违规类型：生理指标偏离安全阈值的两个方向
VIOLATION_NAMES = {
    'high': '过高',
    'low':  '过低',
}
