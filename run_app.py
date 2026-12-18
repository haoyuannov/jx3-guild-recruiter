"""打包入口：由 PyInstaller 生成独立 exe 时使用。"""
from app.main import main

if __name__ == "__main__":
    raise SystemExit(main())
