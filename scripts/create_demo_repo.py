from pathlib import Path
import subprocess


DESTINATION = Path(__file__).resolve().parent.parent / "demo_repository"


def git(*args: str) -> None:
    subprocess.run(["git", "-C", str(DESTINATION), *args], check=True, capture_output=True)


def write(relative: str, content: str) -> None:
    path = DESTINATION / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def commit(message: str) -> None:
    git("add", ".")
    git("commit", "-qm", message)


def main() -> None:
    if DESTINATION.exists():
        print(f"Демо-проект уже существует: {DESTINATION}")
        print("В целях безопасности существующие файлы не перезаписываются.")
        return

    DESTINATION.mkdir()
    git("init", "-q")
    git("config", "user.name", "RiskLens Demo")
    git("config", "user.email", "demo@example.invalid")
    write("shop/__init__.py", "")
    write("shop/database.py", "def connect():\n    return 'sqlite:///:memory:'\n")
    write("shop/orders.py", "from .database import connect\n\ndef create_order(total):\n    return (connect(), total)\n")
    write("shop/api.py", "from .orders import create_order\n\ndef checkout():\n    return create_order(0)\n")
    write("requirements.txt", "fastapi==0.109.0\n")
    write("config.json", '{"database": {"pool_size": 2}, "debug": true}\n')
    commit("Start checkout prototype")

    write("shop/api.py", "from .orders import create_order\n\ndef checkout(total):\n    return create_order(total)\n")
    commit("Pass cart total to checkout")

    write("config.json", '{"database": {"pool_size": 2}, "debug": false}\n')
    write("shop/worker.py", "from .database import connect\n\ndef run():\n    return connect()\n")
    commit("Disable debug mode and add background job")

    write("shop/database.py", "def connect(name='test'):\n    return 'sqlite:///' + name + '.db'\n")
    write("shop/orders.py", "from .database import connect\n\ndef create_order(total):\n    return {'db': connect(), 'total': total}\n")
    write("shop/reports.py", "from .database import connect\n\ndef report():\n    return connect()\n")
    write("requirements.txt", "fastapi==0.110.0\n")
    commit("Persist orders, add reporting and upgrade API dependency")

    write("shop/worker.py", "from .database import connect\n\ndef run(limit=5):\n    return connect(), limit\n")
    commit("Limit background job size")

    write("shop/database.py", "def connect():\n    return 'sqlite:///store.db'\n")
    commit("Use a single store across the application")

    write("config.json", '{"database": {"pool_size": 5}, "debug": false}\n')
    commit("Increase connection pool size")

    git("rm", "-q", "shop/reports.py", "shop/worker.py")
    commit("Remove unused background and reporting modules")

    write("shop/database.py", "def connect(retries=3):\n    if retries < 1:\n        raise ValueError('Invalid retries')\n    return 'sqlite:///store_new.db'\n")
    write("requirements.txt", "fastapi==0.115.0\n")
    write("config.json", '{"database": {"pool_size": 15}, "debug": false}\n')
    commit("Change database integration")
    git("branch", "demo/stable", "HEAD~1")
    git("branch", "demo/checkout", "HEAD~5")
    git("tag", "demo-v1", "HEAD~2")

    print("Демонстрационный репозиторий создан:")
    print(DESTINATION)
    print("Начальная версия: HEAD~1")
    print("Конечная версия: HEAD")


if __name__ == "__main__":
    main()
