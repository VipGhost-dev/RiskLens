from pathlib import Path
from tempfile import TemporaryDirectory
import os
import subprocess

from .analyzer import analyze
from .errors import AnalysisError

BEFORE = {
    "billing/price.py": "def total(qty):\n    return qty * 100\n",
    "billing/invoice.py": "from .price import total\namount = total(3)\n",
    "web/price.js": "export const total = qty => qty * 100;\n",
    "web/cart.js": "import { total } from './price.js';\nexport const amount = total(3);\n",
    "app/Price.java": "package app;\npublic class Price {\n    public static int total(int qty) { return qty * 100; }\n}\n",
    "app/Cart.java": "package app;\nclass Cart { int amount = Price.total(3); }\n",
    "store/Price.cs": "namespace Store;\npublic class Price {\n    public static int Total(int qty) => qty * 100;\n}\n",
    "store/Cart.cs": "using Store;\nclass Cart { int amount = Price.Total(3); }\n",
}

AFTER = {
    "billing/price.py": "def total(qty):\n    if qty >= 10:\n        return qty * 90\n    return qty * 100\n",
    "web/price.js": "export const total = qty => qty >= 10 ? qty * 90 : qty * 100;\n",
    "app/Price.java": "package app;\npublic class Price {\n    public static int total(int qty) {\n        return qty >= 10 ? qty * 90 : qty * 100;\n    }\n}\n",
    "store/Price.cs": "namespace Store;\npublic class Price {\n    public static int Total(int qty) => qty >= 10 ? qty * 90 : qty * 100;\n}\n",
}


def example_report():
    with TemporaryDirectory() as folder:
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_AUTHOR_DATE="2026-12-01T12:00:00+0300", GIT_COMMITTER_DATE="2026-12-01T12:00:00+0300")

        def git(*args):
            try:
                subprocess.run(["git", "-c", "user.name=RiskLens", "-c", "user.email=demo@example.invalid",
                                "-c", "core.autocrlf=false", *args], cwd=folder, env=env,
                               check=True, capture_output=True, timeout=20)
            except (OSError, subprocess.SubprocessError) as exc:
                raise AnalysisError("Не удалось создать учебный репозиторий. Проверьте установку Git.") from exc

        git("init", "-q", "--template=")
        for files, message in [(BEFORE, "Расчёт стоимости заказа"), (AFTER, "Скидка 10% от десяти единиц")]:
            for path, source in files.items():
                name = Path(folder) / path
                name.parent.mkdir(parents=True, exist_ok=True)
                name.write_bytes(source.encode("utf-8"))
            git("add", "--all")
            git("commit", "-qm", message)
        report = analyze(folder)
        report["repository"] = "Пример на четырёх языках"
        return report
