# 🏥 患者监护系统 (Patient Monitoring System)

《软件工程》综合实验 —— 选题 14

## 📖 项目简介

目前住院病人主要由护士人工护理，这种方式存在人力资源紧张、响应不及时等问题。
本系统以计算机为中心，实现：

- ✅ **实时监测** — 随时接收每位病人的生理信号（脉搏、体温、血压、心率等）
- ✅ **自动记录** — 定时记录病人情况，形成患者日志
- ✅ **智能报警** — 当生理信号超出医生规定的安全范围时，自动向值班护士发出警告
- ✅ **报告生成** — 护士/医生可按需查询并打印指定病人的病情报告

## 🛠 技术栈

| 分类 | 选型 |
|------|------|
| 语言 | Python 3.6+（Web/CLI 已实测 3.6.15）；桌面端需 3.9+ |
| 数据库 | SQLite 3 |
| 桌面 GUI | **PySide6（Qt 6）**，未安装时自动回退 tkinter |
| 定时任务 | threading 后台线程（30 秒周期） |
| 安全 | PBKDF2 口令散列 + 会话令牌 + 角色授权 + 操作审计 |

**Web / CLI 零外部依赖**，Python 标准库即可运行（3.6+ 也兼容）；桌面模式额外需要 PySide6（见 `requirements.txt`）。
默认已在本项目的 `.venv` 里装好，直接用 `.venv/bin/python main.py --gui` 即可启动（Windows 为 `.venv\Scripts\python`）。

## 🖼 界面预览

| Web 概览（浅色） | Web（深色模式） |
|---|---|
| ![Web 浅色](doc/images/web-dashboard-light.png) | ![Web 深色](doc/images/web-dashboard-dark.png) |

| 桌面端（PySide6，浅色） | 桌面端（PySide6，深色） |
|---|---|
| ![桌面浅色](doc/images/gui-qt-light.png) | ![桌面深色](doc/images/gui-qt-dark.png) |

| 移动端（390px） | tkinter 兜底模式 |
|---|---|
| ![移动端](doc/images/web-mobile.png) | ![tkinter](doc/images/gui-desktop.png) |

Web 端为响应式仪表盘：KPI 卡片（含 24 点趋势线）、患者侧栏、报警/历史/审计分段视图、
深色模式、A4 打印页。桌面端基于 PySide6/Qt6：同一套设计令牌（卡片、品牌蓝、KPI 卡、趋势线、
深浅主题），未安装 PySide6 时自动回退到扁平化 tkinter 界面。

## 🚀 快速开始

```bash
# 克隆/进入项目目录
cd patient-monitor

# 默认 Web 模式（推荐）：启动本地服务并自动打开浏览器
python3 main.py

# 桌面模式（PySide6；项目自带 .venv，可直接用；未安装则自动回退 tkinter）
.venv/bin/python main.py --gui          # Windows: .venv\Scripts\python main.py --gui

# 若还没有虚拟环境：
# python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
# python3 main.py --gui  # 没有 PySide6 时会自动回退 tkinter

# 强制使用 tkinter 界面（不装 PySide6 时）
python3 main.py --tk

# 命令行交互模式（可选）
python3 main.py --cli
```

### 🔑 登录账号

首次启动会自动创建三个内置账号（**上线前请务必修改初始口令**）：

| 账号 | 初始口令 | 角色 | 权限 |
|------|---------|------|------|
| admin | `admin@123` | 管理员 | 全部权限 + 用户审计查看 |
| doctor | `doctor@123` | 医生 | 患者维护、阈值设置、报警确认、报告 |
| nurse | `nurse@123` | 护士 | 查看数据、确认报警、查看报告 |

登录后可点「修改密码」（Web 右上角 / GUI「操作 → 修改密码」/ CLI 菜单 9）更新口令。
所有登录、敏感操作与越权尝试都会写入 `audit_log`，管理员可在 Web「🔐 审计日志」页查看。

> Web 模式基于 Python 标准库，零第三方依赖，WSL / Windows / Linux 全平台可用。
> WSL 下若浏览器未自动弹出，请手动访问终端打印的地址（默认 http://127.0.0.1:8000）。

首次启动会自动：
1. 在项目根目录 `data/` 下创建 SQLite 数据库
2. 插入 4 名示例患者和默认阈值
3. 启动定时监控线程（30 秒采集一次）

## 📁 项目结构

```
patient-monitor/
├── main.py                     # 主程序入口 + GUI
├── data/
│   └── patient_monitor.db      # 运行后自动生成
├── src/
│   ├── utils/
│   │   └── db.py               # 数据库连接 + 初始化
│   ├── models/
│   │   ├── patient_dao.py      # 患者数据访问
│   │   ├── threshold_dao.py    # 阈值数据访问
│   │   ├── log_dao.py          # 日志数据访问
│   │   └── alarm_dao.py        # 报警数据访问
│   └── services/
│       ├── patient_service.py  # 患者管理业务
│       ├── monitor_service.py  # 定时采集 + 阈值检测 + 报警
│       └── report_service.py   # 报告生成
├── test/
│   └── test_services.py        # 可执行测试脚本
├── doc/                        # 各阶段设计文档
│   ├── 00_绪论.md
│   ├── 01_可行性研究报告.md
│   ├── 02_软件需求规格说明书.md
│   ├── 03_总体设计说明书.md
│   ├── 04_数据库设计说明书.md
│   ├── 05_详细设计说明书.md
│   ├── 06_测试分析报告.md
│   ├── 07_总结.md
│   ├── 08_参考文献.md
│   └── 09_代码清单.md
└── diagrams/                   # 图表目录
```

## 📦 打包桌面端（exe）

PyInstaller **不能跨平台打包**：Windows 的 `.exe` 必须在 Windows 上构建（或交给 GitHub Actions）。
打包配置在 `packaging/`，入口会自动进入桌面模式（`--version`、`--cli`、`--tk` 仍可用）。

**Windows 本机：**

```bash
pip install -r requirements.txt
pip install -r packaging/requirements-build.txt
python packaging/build_exe.py            # dist/PMS-GUI/PMS-GUI.exe（onedir，推荐）
python packaging/build_exe.py --onefile  # dist/PMS-GUI.exe（单文件）
```

**GitHub Actions（无需 Windows）：** 推送到 `main` 或手动运行 `build-exe` 工作流，
在 Actions 页面下载 `PMS-GUI-windows-onedir` / `PMS-GUI-windows-onefile` 两个 artifact。

**安装包 / Release：** 推送 `v*` 标签（或手动运行 `release` 工作流）会自动构建
`PMS-GUI-Setup-1.0.0.exe` 并发布 Release；资产含安装包、免安装便携 zip 与 SHA256 校验和。
安装包按用户安装（无需管理员），可选桌面快捷方式；安装界面为英文（Inno Setup 默认语言）。

**Linux / macOS：** 同样执行 `python packaging/build_exe.py`，产物为对应平台的可执行文件
（本机已验证 Linux aarch64：`dist/PMS-GUI/` 约 187MB，`--version` 与桌面启动正常）。

> 打包内含 PySide6、tkinter 兜底与 Web/CLI 代码；数据库在首次运行时写入用户目录，不随包分发。

## 🧪 运行测试

```bash
python3 test/test_services.py
```

## 📋 功能清单

| 模块 | 功能 |
|------|------|
| 患者管理 | 新增 / 出院 / 列表查询 / 搜索 |
| 阈值管理 | 5 项生理指标上下限设置 |
| 实时监测 | 30 秒周期采集，异常自动报警弹窗 |
| 报警处理 | 待处理报警列表 / 一键确认 |
| 历史日志 | 时间轴记录查询 / 范围过滤 |
| 报告生成 | 单人完整病情报告（含统计、违规类型）/ 保存为文件 |
| 报告打印 | A4 排版打印，可选打印机（Web/GUI/CLI 均有选择器），含阈值、统计、报警明细、日志 |
| 现代界面 | Web 响应式仪表盘；桌面端 PySide6 原生窗口（KPI 卡片 + 趋势线 + 深色模式），tkinter 兜底 |
| 身份认证 | 账号口令登录（PBKDF2 散列），连续失败锁定 |
| 权限控制 | 管理员 / 医生 / 护士三级角色，敏感操作按角色放行 |
| 操作审计 | 登录、改阈值、出院、确认报警、越权等全程留痕 |

## 📊 数据库表

| 表名 | 说明 |
|------|------|
| patient | 患者基本信息 |
| threshold | 每项指标的安全阈值 |
| log | 生理信号定时采集日志 |
| alarm | 超限报警记录（含违规类型：过高 / 过低） |
| sys_user | 登录账号（口令以 PBKDF2 散列存储，不存明文） |
| audit_log | 操作审计日志（账号、角色、动作、对象、来源、时间） |

## 📝 许可

本项目采用 [MIT License](LICENSE) 开源。

Copyright (c) 2026 102300671
