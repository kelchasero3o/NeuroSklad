"""Проверка среды разработки без изменения файлов проекта."""

import importlib
import sys


def main() -> int:
    print(f"Python: {sys.version.split()[0]}")
    ok = sys.version_info[:2] == (3, 12)
    if not ok:
        print("Требуется Python 3.12")

    for package in ("numpy", "scipy", "sklearn", "joblib", "PySide6", "matplotlib"):
        try:
            module = importlib.import_module(package)
        except ImportError as exc:
            print(f"{package}: не установлен ({exc})")
            ok = False
        else:
            print(f"{package}: {getattr(module, '__version__', 'установлен')}")

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
