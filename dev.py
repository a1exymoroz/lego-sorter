"""Режим разработки: код изменился — сервер перезапускается сам, страница на телефоне обновляется. Запуск: start-dev.bat"""
import os
import subprocess
import sys
import time
from pathlib import Path

CODE = [Path(__file__).with_name(n) for n in ("server.py", "vision.py")]


def stamp():
    return [p.stat().st_mtime_ns if p.exists() else 0 for p in CODE]


def broken():
    """Недописанный файл не запускаем: пусть пока работает прежняя версия."""
    try:
        for p in CODE:
            compile(p.read_bytes(), p.name, "exec")
    except (SyntaxError, ValueError, OSError) as e:
        return e


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    run = lambda: subprocess.Popen([sys.executable, "-X", "utf8", str(CODE[0])], env={**os.environ, "LEGO_DEV": "1"})
    seen, app = stamp(), run()
    try:
        while True:
            time.sleep(1)
            now = stamp()
            if now == seen:
                continue
            time.sleep(1)
            if stamp() != now:  # файлы ещё пишутся
                continue
            seen = now
            if error := broken():
                print(f"  В коде ошибка, работает прежняя версия: {error}", flush=True)
                continue
            print("  Код изменился, перезапускаю…", flush=True)
            app.terminate()
            app.wait()
            app = run()
    except KeyboardInterrupt:
        pass
    finally:
        app.terminate()


if __name__ == "__main__":
    main()
