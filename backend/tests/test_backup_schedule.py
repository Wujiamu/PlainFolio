"""定时备份模板生成器（scripts/generate_backup_schedule.py）的纯标准库测试。

这些用例只运行生成器子进程并检查 stdout / stderr，不连接 PostgreSQL，
也不读写任何系统调度目录。
"""
from __future__ import annotations

import ast
import os
from pathlib import Path
import plistlib
import re
import shlex
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "generate_backup_schedule.py"

# 虚构路径：既不属于本机用户目录，也不属于仓库，用来证明生成内容不含个人绝对路径。
if os.name == "nt":  # pragma: no cover - 仅在 Windows 上取分支
    FAKE_PROJECT = Path("C:/lwb-fixture/project")
    FAKE_BACKUP = Path("D:/lwb-fixture/backups")
else:
    FAKE_PROJECT = Path("/srv/lwb-fixture/project")
    FAKE_BACKUP = Path("/mnt/lwb-fixture/backups")

WIN_PROJECT = "C:/lwb-fixture/project"
WIN_BACKUP = "D:/lwb-fixture/backups"


def run_cli(*args: object, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *[str(arg) for arg in args]],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(cwd) if cwd is not None else None,
    )


def assert_no_secret_or_personal_path(text: str) -> None:
    lowered = text.lower()
    assert str(Path.home()) not in text
    assert str(REPO_ROOT) not in text
    assert "/users/" not in lowered
    assert "postgresql://" not in lowered
    assert "postgres://" not in lowered
    assert "password" not in lowered
    assert "database_url" not in lowered
    assert "pgpassword" not in lowered


# --- launchd ---------------------------------------------------------------

def test_launchd_output_is_valid_plist() -> None:
    result = run_cli("--target", "launchd", "--project-root", FAKE_PROJECT,
                     "--backup-dir", FAKE_BACKUP, "--hour", "5")
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    out = result.stdout

    assert out.startswith("<?xml")
    assert "<key>StartCalendarInterval</key>" in out
    assert "<key>Hour</key>" in out
    assert "<key>Minute</key>" in out
    assert "<plist version=\"1.0\">" in out

    # 合法的 plist XML：能被 plistlib 解析，且结构符合 launchd 日历任务。
    data = plistlib.loads(out.encode("utf-8"))
    assert data["Label"]
    assert data["StartCalendarInterval"] == {"Hour": 5, "Minute": 0}
    assert data["RunAtLoad"] is False
    assert data["WorkingDirectory"] == str(FAKE_PROJECT / "backend")

    argv = data["ProgramArguments"]
    assert isinstance(argv, list) and len(argv) >= 3
    assert all(isinstance(item, str) for item in argv)
    assert argv[:2] == ["/bin/sh", "-c"]
    command = argv[2]
    assert "legal_workbench.cli" in command
    assert "backup" in command
    assert "--destination" in command
    assert str(FAKE_BACKUP) in command
    assert "$(date +%Y%m%d-%H%M%S)" in command

    # 调用指引：工作台生命周期入口与定期恢复演练提醒。
    assert "scripts/lwb" in out
    assert "rehearse_backup_restore.py" in out
    assert_no_secret_or_personal_path(out)


def test_launchd_hour_is_rendered_as_integer_not_string() -> None:
    out = run_cli("--target", "launchd", "--project-root", FAKE_PROJECT,
                  "--backup-dir", FAKE_BACKUP, "--hour", "0").stdout
    data = plistlib.loads(out.encode("utf-8"))
    assert data["StartCalendarInterval"] == {"Hour": 0, "Minute": 0}
    assert "<integer>0</integer>" in out


# --- cron ------------------------------------------------------------------

@pytest.mark.parametrize("hour", [0, 3, 23])
def test_cron_output_has_valid_five_field_expression(hour: int) -> None:
    result = run_cli("--target", "cron", "--project-root", FAKE_PROJECT,
                     "--backup-dir", FAKE_BACKUP, "--hour", str(hour))
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    out = result.stdout

    lines = [line for line in out.splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    assert len(lines) == 1, out
    fields = lines[0].split()
    assert len(fields) >= 6

    minute, hour_field, dom, month, dow = fields[:5]
    assert minute == "0"
    assert hour_field == str(hour)
    assert (dom, month, dow) == ("*", "*", "*")
    assert 0 <= int(minute) <= 59
    assert 0 <= int(hour_field) <= 23

    command = " ".join(fields[5:])
    assert "legal_workbench.cli" in command
    assert "backup" in command
    assert "--destination" in command
    assert str(FAKE_BACKUP) in command
    assert ">>" in command  # 追加到日志，避免覆盖上一次输出

    assert "scripts/lwb" in out
    assert "rehearse_backup_restore.py" in out
    assert_no_secret_or_personal_path(out)


def test_cron_escapes_percent_for_crontab() -> None:
    out = run_cli("--target", "cron", "--project-root", FAKE_PROJECT,
                  "--backup-dir", FAKE_BACKUP).stdout
    line = next(line for line in out.splitlines()
                if line.strip() and not line.lstrip().startswith("#"))
    # crontab 把未转义的百分号当换行，因此 date 的格式串必须写成 \%Y 等。
    assert re.search(r"(?<!\\)%", line) is None, line
    assert r"\%Y\%m\%d-\%H\%M\%S" in line


def test_cron_escapes_percent_in_paths_without_double_escaping() -> None:
    backup_dir = Path('/mnt/lwb-fixture/备份 100% "案卷"')
    out = run_cli("--target", "cron", "--project-root", FAKE_PROJECT,
                  "--backup-dir", str(backup_dir)).stdout
    line = next(line for line in out.splitlines()
                if line.strip() and not line.lstrip().startswith("#"))

    # 路径里的 % 也必须转义，否则 cron 会把命令行截断。
    assert re.search(r"(?<!\\)%", line) is None, line
    # 已有的 date 格式只转义一层，不能出现 \\% 双重转义。
    assert r"\%Y\%m\%d-\%H\%M\%S" in line
    assert r"\\%" not in line

    # 模拟 cron：先把 \% 还原成 %，再按 shell 规则拆参数。
    command = " ".join(line.split()[5:]).replace(r"\%", "%")
    tokens = shlex.split(command)
    destination = tokens[tokens.index("--destination") + 1]
    assert destination == f'{backup_dir}/$(date +%Y%m%d-%H%M%S)'


# --- windows-task ----------------------------------------------------------

def test_windows_task_output_has_schtasks_command() -> None:
    result = run_cli("--target", "windows-task", "--project-root", WIN_PROJECT,
                     "--backup-dir", WIN_BACKUP, "--hour", "4")
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    out = result.stdout

    assert "schtasks /Create" in out
    assert '/TN "LegalWorkbenchDailyBackup"' in out
    assert "/SC DAILY" in out
    assert "/ST 04:00" in out
    assert "/F" in out

    # 入口脚本 + 备份命令：Windows 用 .venv\\Scripts\\python.exe 调 cli.py。
    assert "run-scheduled-backup.ps1" in out
    assert ".venv\\Scripts\\python.exe" in out
    assert "legal_workbench.cli" in out
    assert "backup" in out
    assert "--destination" in out
    assert "D:\\lwb-fixture\\backups" in out
    assert "C:\\lwb-fixture\\project\\backend" in out
    assert "Get-Date -Format" in out
    assert "schtasks /Delete" in out

    assert "scripts\\lwb.cmd" in out
    assert "rehearse_backup_restore.py" in out
    assert_no_secret_or_personal_path(out)


def test_windows_task_start_time_matches_hour() -> None:
    out = run_cli("--target", "windows-task", "--project-root", WIN_PROJECT,
                  "--backup-dir", WIN_BACKUP, "--hour", "23").stdout
    assert "/ST 23:00" in out


# --- 默认值与参数校验 --------------------------------------------------------

def test_default_backup_dir_and_hour() -> None:
    result = run_cli("--target", "cron", "--project-root", FAKE_PROJECT)
    assert result.returncode == 0, result.stderr
    assert str(FAKE_PROJECT / "var" / "backups" / "scheduled") in result.stdout
    line = next(line for line in result.stdout.splitlines()
                if line.strip() and not line.lstrip().startswith("#"))
    assert line.split()[1] == "2"


def test_default_project_root_is_inferred_from_script_location() -> None:
    result = run_cli("--target", "cron", "--backup-dir", FAKE_BACKUP)
    assert result.returncode == 0, result.stderr
    assert str(REPO_ROOT) in result.stdout
    assert str(REPO_ROOT / "backend") in result.stdout


@pytest.mark.parametrize("bad_hour", ["-1", "24", "abc", "2.5", ""])
def test_invalid_hour_exits_nonzero_with_stderr(bad_hour: str) -> None:
    result = run_cli("--target", "cron", "--project-root", FAKE_PROJECT,
                     "--hour", bad_hour)
    assert result.returncode != 0
    assert result.stderr.strip()
    assert result.stdout == ""


def test_missing_target_is_rejected() -> None:
    result = run_cli("--project-root", FAKE_PROJECT)
    assert result.returncode != 0
    assert result.stderr.strip()
    assert result.stdout == ""


def test_unknown_target_is_rejected() -> None:
    result = run_cli("--target", "systemd")
    assert result.returncode != 0
    assert result.stderr.strip()
    assert result.stdout == ""


def test_backup_dir_inside_data_root_is_rejected() -> None:
    result = run_cli("--target", "cron", "--project-root", FAKE_PROJECT,
                     "--backup-dir", str(FAKE_PROJECT / "var" / "data" / "backups"))
    assert result.returncode != 0
    assert "DATA_ROOT" in result.stderr
    assert result.stdout == ""


# --- 只读保证 ---------------------------------------------------------------

def test_generator_writes_nothing_to_disk(tmp_path: Path) -> None:
    launcher = (Path.home() / "Library" / "LaunchAgents"
                / "local.legal-workbench.scheduled-backup.plist")
    existed_before = launcher.exists()

    for target in ("launchd", "cron", "windows-task"):
        result = run_cli("--target", target, "--project-root", FAKE_PROJECT,
                         "--backup-dir", FAKE_BACKUP, cwd=tmp_path)
        assert result.returncode == 0, result.stderr

    assert list(tmp_path.iterdir()) == []
    assert launcher.exists() == existed_before


def test_script_is_read_only_by_construction() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(source)

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= {"__future__", "argparse", "os", "pathlib", "re", "shlex",
                        "sys", "xml"}
    assert "subprocess" not in imported
    assert "shutil" not in imported

    calls: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name):
            calls.add(node.func.id)
        elif isinstance(node.func, ast.Attribute):
            calls.add(node.func.attr)
    assert "open" not in calls
    assert not calls & {"write_text", "write_bytes", "mkdir", "makedirs", "unlink",
                        "touch", "symlink_to", "remove", "rename", "rmtree",
                        "system", "popen", "run", "Popen", "check_output",
                        "check_call"}

    # 不得硬编码本机个人目录。
    assert "/Users/" not in source
    assert str(Path.home()) not in source
