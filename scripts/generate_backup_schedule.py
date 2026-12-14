#!/usr/bin/env python3
r"""打印定时备份模板：launchd / cron / Windows 任务计划程序。

只读生成器：只把配置文本写到 stdout，绝不写入 ``~/Library/LaunchAgents``、
用户 crontab 或任务计划程序，也不含数据库口令、连接串或硬编码的个人目录；
所有路径都来自 ``--project-root`` 与 ``--backup-dir``。

用法::

    python3 scripts/generate_backup_schedule.py --target launchd
    python3 scripts/generate_backup_schedule.py --target cron --hour 3 \
        --backup-dir /Volumes/backup/lwb
    python3 scripts/generate_backup_schedule.py --target windows-task \
        --project-root 'D:\素章' --backup-dir 'E:\lwb-backup'
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shlex
import sys
from xml.sax.saxutils import escape as _xml_escape

LABEL = "local.legal-workbench.scheduled-backup"
TASK_NAME = "LegalWorkbenchDailyBackup"
DEFAULT_HOUR = 2
BACKUP_SUBDIR = ("var", "backups", "scheduled")
LOG_SUBDIR = ("var", "logs")
PS1_SUBDIR = ("var", "schedule")
_WINDOWS_ABS = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None and (sys.platform == "win32" or encoding != "utf8"):
            reconfigure(encoding="utf-8", errors="replace")


def _default_project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _hour(text: str) -> int:
    try:
        value = int(str(text).strip(), 10)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"必须是 0 到 23 之间的整数，收到 {text!r}") from None
    if not 0 <= value <= 23:
        raise argparse.ArgumentTypeError(f"必须在 0..23 之间，收到 {value}")
    return value


def _absolute(raw: str, option: str, parser: argparse.ArgumentParser, *,
              allow_windows: bool) -> Path:
    text = raw.strip()
    if not text:
        parser.error(f"{option} 不能为空")
    if "\x00" in text:
        parser.error(f"{option} 含非法字符")
    if allow_windows and _WINDOWS_ABS.match(text):
        # 在 macOS/Linux 上为 Windows 生成模板时，保留盘符/UNC 原样。
        return Path(text)
    expanded = os.path.expanduser(text)
    if not os.path.isabs(expanded):
        parser.error(f"{option} 必须是绝对路径，收到 {text!r}")
    return Path(os.path.normpath(expanded))


def _posix(value: object) -> str:
    return shlex.quote(str(value))


def _xml(value: str) -> str:
    return _xml_escape(value, {'"': "&quot;"})


def _win(value: object) -> str:
    return str(value).replace("/", "\\")


def _ps(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _cmd(value: str) -> str:
    return '"' + value.replace('"', '\\"') + '"'


def _cron_escape(text: str) -> str:
    """cron 把未转义的 % 当作换行；命令行里的每个 % 都要转义一次。"""
    return text.replace("%", r"\%")


def _is_within(child: Path, parent: Path) -> bool:
    try:
        return os.path.commonpath([str(child), str(parent)]) == str(parent)
    except ValueError:
        return False


def render_launchd(*, project_root: Path, backup_dir: Path, hour: int,
                   python: Path) -> str:
    backend = project_root / "backend"
    log_file = project_root.joinpath(*LOG_SUBDIR) / "backup.log"
    script = (
        f"mkdir -p {_posix(log_file.parent)} && "
        f"cd {_posix(backend)} && "
        f"{_posix(python)} -m legal_workbench.cli backup "
        f'--destination {_posix(backup_dir)}/"$(date +%Y%m%d-%H%M%S)" '
        f">> {_posix(log_file)} 2>&1"
    )
    comments = [
        "素章（法律工作台）每日定时备份；由 scripts/generate_backup_schedule.py 生成。",
        "本生成器只打印模板，不写 ~/Library/LaunchAgents，也不加载任何服务。",
        "安装由操作者手动完成：把整段保存为该目录下的同名 plist，再执行 "
        "launchctl bootstrap gui/$(id -u) 加该 plist 路径。",
        "备份命令在 backend 目录用 .venv 解释器运行 legal_workbench.cli backup；"
        "目标目录按时间戳新建（备份要求目标为空）。",
        "备份需要本机 PostgreSQL 在线（scripts/lwb start）；进程被强杀后先确认无备份在跑，"
        "再执行 legal_workbench.cli clear-maintenance。",
        "恢复演练建议每月一次：backend/.venv/bin/python scripts/rehearse_backup_restore.py"
        "（自建并清理临时库，不触碰正式库）。",
    ]
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">',
        '<plist version="1.0">',
        "<dict>",
    ]
    lines += [f"\t<!-- {text} -->" for text in comments]
    lines += [
        "\t<key>Label</key>",
        f"\t<string>{_xml(LABEL)}</string>",
        "\t<key>ProgramArguments</key>",
        "\t<array>",
        "\t\t<string>/bin/sh</string>",
        "\t\t<string>-c</string>",
        f"\t\t<string>{_xml(script)}</string>",
        "\t</array>",
        "\t<key>WorkingDirectory</key>",
        f"\t<string>{_xml(str(backend))}</string>",
        "\t<key>StartCalendarInterval</key>",
        "\t<dict>",
        "\t\t<key>Hour</key>",
        f"\t\t<integer>{hour}</integer>",
        "\t\t<key>Minute</key>",
        "\t\t<integer>0</integer>",
        "\t</dict>",
        "\t<key>RunAtLoad</key>",
        "\t<false/>",
        "\t<key>ProcessType</key>",
        "\t<string>Background</string>",
        "</dict>",
        "</plist>",
    ]
    return "\n".join(lines) + "\n"


def render_cron(*, project_root: Path, backup_dir: Path, hour: int,
                python: Path) -> str:
    backend = project_root / "backend"
    log_file = project_root.joinpath(*LOG_SUBDIR) / "backup.log"
    stamp = "+%Y%m%d-%H%M%S"
    line = (
        f"0 {hour} * * * mkdir -p {_posix(log_file.parent)} && "
        f"cd {_posix(backend)} && {_posix(python)} -m legal_workbench.cli backup "
        f'--destination {_posix(backup_dir)}/"$(date {stamp})" '
        f">> {_posix(log_file)} 2>&1"
    )
    line = _cron_escape(line)
    comments = [
        "素章（法律工作台）每日定时备份模板（cron，共 5 段：分 时 日 月 周）。",
        "由 scripts/generate_backup_schedule.py 生成；本生成器只打印文本，"
        "不写 crontab、不安装任何任务。",
        "安装由操作者手动完成：crontab -e 后把下面以数字开头的那一行原样粘贴，"
        "百分号前的反斜杠不能删（cron 会把未转义的百分号当换行）。",
        "备份需要本机 PostgreSQL 在线：scripts/lwb start（或 scripts/lwb start-db）；"
        "备份期间会置维护标志，进程被强杀后先确认无备份在跑，"
        "再执行 legal_workbench.cli clear-maintenance。",
        "恢复演练建议每月一次：backend/.venv/bin/python scripts/rehearse_backup_restore.py"
        "（自建并清理临时库，不触碰正式库）。",
    ]
    return "\n".join([f"# {text}" for text in comments] + [line]) + "\n"


def render_windows_task(*, project_root: Path, backup_dir: Path, hour: int,
                        python: Path) -> str:
    backend = _win(project_root / "backend")
    backup = _win(backup_dir)
    log_dir = _win(project_root.joinpath(*LOG_SUBDIR))
    log_file = _win(project_root.joinpath(*LOG_SUBDIR) / "backup.log")
    ps1 = _win(project_root.joinpath(*PS1_SUBDIR) / "run-scheduled-backup.ps1")
    rehearsal = _win(project_root / "scripts" / "rehearse_backup_restore.py")
    ps1_lines = [
        "# 素章（法律工作台）每日定时备份；由 scripts/generate_backup_schedule.py 生成。",
        "$ErrorActionPreference = 'Stop'",
        "$ts = Get-Date -Format 'yyyyMMdd-HHmmss'",
        f"New-Item -ItemType Directory -Force -Path {_ps(log_dir)} | Out-Null",
        f"Set-Location -LiteralPath {_ps(backend)}",
        f"& {_ps(_win(python))} -m legal_workbench.cli backup "
        f"--destination (Join-Path -Path {_ps(backup)} -ChildPath $ts) "
        f"*>> {_ps(log_file)}",
        "exit $LASTEXITCODE",
    ]
    command = 'powershell -NoProfile -ExecutionPolicy Bypass -File ' + f'"{ps1}"'
    lines = [
        "REM 素章（法律工作台）每日定时备份模板（Windows 任务计划程序）",
        "REM 由 scripts/generate_backup_schedule.py 生成；本生成器只打印文本，"
        "不注册任务、不写系统目录。",
        "REM 备份需要本机 PostgreSQL 在线：scripts\\lwb.cmd start"
        "（或 scripts\\lwb.cmd start-db）。",
        "REM 备份期间会置维护标志；进程被强杀后先确认无备份在跑，"
        "再执行 legal_workbench.cli clear-maintenance。",
        f"REM 恢复演练建议每月一次：{_win(python)} {rehearsal}"
        "（自建并清理临时库，不触碰正式库）。",
        "REM",
        f"REM 1) 把标记之间的内容另存为 {ps1}（生成器不写盘，由操作者保存）：",
        "REM ---8<--- PowerShell 脚本开始 ---8<---",
    ]
    lines += ps1_lines
    lines += [
        "REM ---8<--- PowerShell 脚本结束 ---8<---",
        "REM",
        "REM 2) 注册每日任务。/TR 上限 261 字符，所以入口指向上面的脚本；"
        "内层引号用反斜杠转义，供 cmd.exe 解析。",
        f'schtasks /Create /TN "{TASK_NAME}" /SC DAILY /ST {hour:02d}:00 /F '
        f"/TR {_cmd(command)}",
        f'REM 删除任务：schtasks /Delete /TN "{TASK_NAME}" /F',
        f'REM 立即试跑：schtasks /Run /TN "{TASK_NAME}"',
    ]
    return "\n".join(lines) + "\n"


RENDERERS = {
    "launchd": render_launchd,
    "cron": render_cron,
    "windows-task": render_windows_task,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="generate_backup_schedule.py",
        description="打印定时备份模板（launchd / cron / Windows 任务计划程序），"
                    "只输出到 stdout，不安装任何定时任务。",
    )
    parser.add_argument("--target", required=True, choices=tuple(RENDERERS),
                        help="目标平台")
    parser.add_argument("--backup-dir", default=None,
                        help="备份根目录，默认 <project-root>/var/backups/scheduled")
    parser.add_argument("--hour", type=_hour, default=DEFAULT_HOUR,
                        help=f"每天几点执行（0..23），默认 {DEFAULT_HOUR}")
    parser.add_argument("--project-root", default=None,
                        help="工作台根目录，默认按脚本位置推断")
    return parser


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)

    windows = args.target == "windows-task"
    if args.project_root is None:
        project_root = _default_project_root()
    else:
        project_root = _absolute(args.project_root, "--project-root", parser,
                                 allow_windows=windows)
    if args.backup_dir is None:
        backup_dir = project_root.joinpath(*BACKUP_SUBDIR)
    else:
        backup_dir = _absolute(args.backup_dir, "--backup-dir", parser,
                               allow_windows=windows)

    data_root = project_root / "var" / "data"
    if _is_within(backup_dir, data_root):
        parser.error("--backup-dir 不能位于 DATA_ROOT（<project-root>/var/data）内")

    python = (project_root / "backend" / ".venv" / "Scripts" / "python.exe"
              if windows else project_root / "backend" / ".venv" / "bin" / "python")
    text = RENDERERS[args.target](project_root=project_root, backup_dir=backup_dir,
                                  hour=args.hour, python=python)
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
