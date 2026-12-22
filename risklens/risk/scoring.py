from __future__ import annotations

from typing import Any
from ..analyzers.languages import change_language

INDEX_DESCRIPTION = 'Экспертная оценка риска изменений по шкале от 0 до 100. Вероятность дефекта по ней определить нельзя.'
WEIGHTS = {'code': 0.40, 'dependencies': 0.35, 'configuration': 0.25}


def _row(key: str, title: str, raw: float, cap: float, weight: int) -> dict:
    normalized = min(1.0, max(0.0, raw / cap))
    return {'key': key, 'label': title, 'raw': raw, 'cap': cap,
            'normalized': normalized, 'max_points': weight, 'points': weight * normalized}


def _floor(key: str, title: str, active: bool, value: int) -> dict:
    return {'key': key, 'label': title, 'active': bool(active), 'minimum': value}


def _factor(rows: list[dict], rules: list[dict]) -> dict:
    subtotal = sum(r['points'] for r in rows)
    minimum = max((r['minimum'] for r in rules if r['active']), default=0)
    return {'metrics': rows, 'subtotal': subtotal, 'rules': rules,
            'minimum': minimum, 'score': max(subtotal, minimum)}


def _level(score: int | None) -> tuple[str, str]:
    if score is None:
        return 'Не определён', 'unknown'
    if score < 25:
        return 'Низкий', 'low'
    if score < 50:
        return 'Средний', 'medium'
    if score < 75:
        return 'Высокий', 'high'
    return 'Критический', 'critical'


def score_risk(*, statistics: dict, code_metrics: dict, dependency_metrics: dict,
                   config_metrics: dict, changed_files: list[dict],
                   base_commit: str, head_commit: str) -> dict[str, Any]:
    c = code_metrics['summary']
    d = dependency_metrics['summary']
    k = config_metrics['summary']
    changed_definitions = sum(c[f'{kind}_{action}'] for kind in ('functions', 'methods', 'classes')
                              for action in ('added', 'modified', 'removed'))
    structural_changes = c['inheritance_changes'] + c['decorator_changes'] + c['type_parameter_changes']
    complexity_growth = c['complexity_positive_delta'] + max(0, c['added_complexity'] -
                                                           c['functions_added'] - c['methods_added'])
    code = _factor([
        _row('semantic_churn', 'Строки в потенциально семантических изменениях', statistics['semantic_lines_changed'], 100, 20),
        _row('semantic_files', 'Файлы с изменением структуры кода', statistics.get('semantic_source_files', statistics.get('semantic_python_files', 0)), 5, 15),
        _row('definitions', 'Добавленные, изменённые и удалённые определения', changed_definitions, 10, 15),
        _row('complexity_growth', 'Положительный прирост сложности и сложность новых функций сверх 1', complexity_growth, 5, 15),
        _row('public_interfaces', 'Изменённые публичные интерфейсы', c['public_interface_changes'], 3, 20),
        _row('public_removed', 'Удалённые публичные элементы', c['public_removed'], 2, 10),
        _row('structural_changes', 'Изменения наследования, декораторов и параметров типов', structural_changes, 3, 5),
    ], [
        _floor('public_interface', 'Изменён публичный интерфейс', c['public_interface_changes'] > 0, 55),
        _floor('public_removal', 'Удалён публичный элемент', c['public_removed'] > 0, 75),
        _floor('inheritance', 'Изменено наследование', c['inheritance_changes'] > 0, 60),
    ])
    max_centrality = max((snapshot['in_degree_centrality']
                          for module in dependency_metrics['modules'] if module['role'] == 'changed'
                          for snapshot in (module['before'], module['after']) if snapshot is not None), default=0.0)
    dependencies = _factor([
        _row('affected_count', 'Потенциально затронутые модули', d['all_affected'], 10, 25),
        _row('affected_ratio', 'Доля потенциально затронутых модулей', d['impact_ratio'], 1, 25),
        _row('depth', 'Максимальная глубина влияния', d['max_depth'], 5, 15),
        _row('centrality', 'Максимальная входящая центральность изменённых модулей', max_centrality, 1, 15),
        _row('edge_changes', 'Добавленные и удалённые связи', d['edges_added'] + d['edges_removed'], 5, 10),
        _row('new_cycles', 'Новые составы циклических групп', d['cycles_added'], 2, 10),
    ], [])
    config_rows = [event for file in config_metrics['files'] if file['comparable'] for event in file['changes']]
    relocated = sum(f['status'] == 'R' and f['comparable'] for f in config_metrics['files'])
    config = _factor([
        _row('events', 'Изменения параметров и переносы файлов', k['added']+k['removed']+k['modified']+k['type_changed']+relocated, 8, 20),
        _row('removed', 'Удалённые параметры', k['removed'], 3, 15),
        _row('type_changes', 'Изменения типов', k['type_changed'], 3, 20),
        _row('important', 'Изменения параметров повышенной значимости', k['important_changes'], 3, 25),
        _row('package_changes', 'Изменения объявлений зависимостей', k['dependency_changes'], 5, 10),
        _row('version_changes', 'Изменения ограничений версий', k['version_changes'], 3, 10),
    ], [
        _floor('important', 'Изменён параметр повышенной значимости', k['important_changes'] > 0, 60),
        _floor('important_break', 'Удалён или изменил тип важный параметр', any(
            e['importance'] == 'high' and e['action'] in ('removed', 'type_changed') for e in config_rows), 75),
        _floor('type', 'Изменился тип параметра', k['type_changed'] > 0, 40),
        _floor('removal', 'Удалён параметр', k['removed'] > 0, 30),
        _floor('dependency', 'Изменено объявление зависимости', k['dependency_changes'] > 0, 35),
        _floor('relocation', 'Перенесён конфигурационный файл', relocated > 0, 35),
    ])
    factors = {'code': code, 'dependencies': dependencies, 'configuration': config}
    values = {key: factor['score'] for key, factor in factors.items()}
    weighted = sum(WEIGHTS[key] * value for key, value in values.items())
    dominant = max(values, key=values.get)
    unrounded = 0.5 * weighted + 0.5 * values[dominant]
    score = max(1, round(unrounded)) if unrounded > 0 else 0

    analyzed_configs = {f['path'] for f in config_metrics['files']}
    outside_scope = [f['path'] for f in changed_files if f['path'] not in analyzed_configs
                     and not change_language(f)]
    coverage = {
        'code': code_metrics['coverage']['complete_files'] == code_metrics['coverage']['total_files'],
        'dependencies': dependency_metrics['coverage']['complete'],
        'configuration': config_metrics['coverage']['complete'],
    }
    notes = []
    for key, message in (
        ('code', 'Не все файлы исходного кода удалось полностью сопоставить.'),
        ('dependencies', 'Граф зависимостей разобран не полностью.'),
        ('configuration', 'Не все конфигурации удалось сопоставить.'),
    ):
        if not coverage[key]:
            notes.append(message)
    if outside_scope:
        notes.append(f'Файлы вне поддерживаемой области анализа: {len(outside_scope)}. Их влияние не оценено.')
    complete = not notes
    status = 'complete' if complete else 'partial'
    if changed_files and not complete and score == 0:
        score = None
        status = 'unassessed'
        notes.append('Нет измеренного сигнала, но анализ неполон: нулевой риск не подтверждён.')
    if not changed_files:
        score = 0
        status = 'no_changes'
    label, level_code = _level(score)
    return {
        'score': score,
        'level': label, 'level_code': level_code, 'status': status,
        'commits': {'base': base_commit, 'head': head_commit},
        'factors': values, 'factor_details': factors,
        'calculation': {'weights': dict(WEIGHTS), 'weighted_sum': weighted,
                        'dominant_factor': dominant, 'dominant_value': values[dominant],
                        'unrounded_score': unrounded, 'rounding': 'max(1, round(R)) при R > 0; иначе 0'},
        'coverage': {**coverage, 'complete': complete, 'outside_scope': outside_scope},
        'notes': notes,
        'method': INDEX_DESCRIPTION,
    }
