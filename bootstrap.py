"""一键启动引导：检查 Python、创建虚拟环境、安装依赖、启动程序。"""
from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
VENV_PY = VENV / "Scripts" / "python.exe"
REQ = ROOT / "requirements.txt"
MARKER = VENV / ".deps_hash"
MIRRORS = [
    "https://mirrors.aliyun.com/pypi/simple/",
    "https://pypi.tuna.tsinghua.edu.cn/simple",
]


def info(message: str) -> None:
    print(f"[启动] {message}", flush=True)


def fail(message: str) -> int:
    print(f"[错误] {message}", flush=True)
    return 1


def run(cmd: list[str], **kwargs) -> int:
    return subprocess.call(cmd, cwd=str(ROOT), **kwargs)


def requirements_hash() -> str:
    return hashlib.sha256(REQ.read_bytes()).hexdigest() if REQ.exists() else ""


def _venv_works() -> bool:
    if not VENV_PY.exists():
        return False
    try:
        return subprocess.call(
            [str(VENV_PY), "-c", "import sys"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        ) == 0
    except OSError:
        return False


def ensure_venv() -> bool:
    if _venv_works():
        info("已存在项目虚拟环境")
        return True
    if VENV.exists():
        info("检测到失效的虚拟环境，正在重建 ...")
        import shutil

        shutil.rmtree(VENV, ignore_errors=True)
    info("正在创建虚拟环境 .venv ...")
    return run([sys.executable, "-m", "venv", str(VENV)]) == 0 and _venv_works()


def ensure_deps() -> bool:
    wanted = requirements_hash()
    current = MARKER.read_text(encoding="utf-8").strip() if MARKER.exists() else ""
    if current == wanted:
        info("依赖已就绪")
        return True

    info("正在安装依赖（首次运行或依赖清单有变化，请稍候）...")
    base = [str(VENV_PY), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(REQ)]
    code = run(base)
    for mirror in MIRRORS if code != 0 else []:
        info(f"默认源安装失败，尝试镜像 {mirror} ...")
        code = run(base + ["-i", mirror])
        if code == 0:
            break
    if code != 0:
        return False
    MARKER.write_text(wanted, encoding="utf-8")
    return True


def main() -> int:
    if sys.version_info < (3, 10):
        return fail(f"需要 Python 3.10 及以上，当前为 {sys.version.split()[0]}")

    if not REQ.exists():
        return fail(f"依赖清单缺失：{REQ}")

    if not ensure_venv():
        return fail("虚拟环境创建失败，请确认 Python 安装完整")

    if not ensure_deps():
        return fail("依赖安装失败：请检查网络或代理设置，然后重新双击一键运行.bat")

    info("启动帮会收人助手 ...")
    return run([str(VENV_PY), "-m", "app.main", *sys.argv[1:]])


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
    except Exception as exc:
        raise SystemExit(fail(f"引导程序异常：{exc}"))
