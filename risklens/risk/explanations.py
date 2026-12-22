from __future__ import annotations
from ..analyzers.languages import change_language

def explain(semantic_changes, code_changes, total_lines, touched_symbols,
            symbols_added, symbols_removed, impacted, configurations, changes) -> list[str]:
    kinds = {change_language(item) for item in code_changes}
    label = "Python-файлов" if kinds == {"Python"} else "файлов кода"
    reasons: list[str] = []
    if semantic_changes:
        if kinds == {"Python"}:
            reasons.append(f"Изменено {label} с отличиями в AST: {len(semantic_changes)}, строк добавлено/удалено: {total_lines}.")
        else:
            reasons.append(f"Потенциально значимые изменения затронули {len(semantic_changes)} файлов кода. Суммарно добавлено и удалено строк — {total_lines}.")
    cosmetic_count = len(code_changes) - len(semantic_changes)
    if cosmetic_count:
        noun = "Python-файл(ах)" if kinds == {"Python"} else "файл(ах) кода"
        reasons.append(f"В {cosmetic_count} {noun} изменены только комментарии или форматирование; это не увеличивает оценку риска.")
    if touched_symbols:
        reasons.append(f"Изменено структурных элементов: {touched_symbols} (добавлено {len(symbols_added)}, удалено {len(symbols_removed)}).")
    if impacted:
        reasons.append(f"От изменённых модулей потенциально зависят ещё {len(impacted)} модулей.")
    if configurations:
        reasons.append(f"Затронуты конфигурационные файлы: {len(configurations)}.")
    if changes and not reasons:
        reasons.append('В выбранных коммитах есть изменения вне области анализа.')
    if not reasons:
        reasons.append("Отличий между выбранными коммитами не обнаружено.")
    return reasons
