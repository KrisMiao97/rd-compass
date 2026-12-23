"""Validate public report series and render calendar-aware tables and charts."""

import math
import re
from calendar import monthrange
from copy import deepcopy
from datetime import date
from decimal import (
    ROUND_CEILING,
    ROUND_FLOOR,
    ROUND_HALF_UP,
    Context,
    Decimal,
    InvalidOperation,
    localcontext,
)
from itertools import pairwise
from typing import NamedTuple

from core import esc

UNITS = {
    'patent_records': {'label': '公开件', 'is_count': True, 'allow_negative': False},
    'docdb_families': {'label': 'DOCDB 同族', 'is_count': True, 'allow_negative': False},
    'applications': {'label': '申请件', 'is_count': True, 'allow_negative': False},
    'patents_per_year': {'label': '件/年', 'is_count': True, 'allow_negative': False},
    'percent': {'label': '%', 'is_count': False, 'allow_negative': True},
    'celsius': {'label': '℃', 'is_count': False, 'allow_negative': True},
    'ratio_index': {'label': '指数', 'is_count': False, 'allow_negative': True},
    'wh_per_kg': {'label': 'Wh/kg', 'is_count': False, 'allow_negative': False},
    'watts': {'label': 'W', 'is_count': False, 'allow_negative': False},
    'grams': {'label': 'g', 'is_count': False, 'allow_negative': False},
    'minutes': {'label': '分钟', 'is_count': False, 'allow_negative': False},
    'hours': {'label': '小时', 'is_count': False, 'allow_negative': False},
    'decibels': {'label': 'dB', 'is_count': False, 'allow_negative': False},
    'meters_per_sec': {'label': 'm/s', 'is_count': False, 'allow_negative': False},
    'millimeters': {'label': 'mm', 'is_count': False, 'allow_negative': False},
}

DIRECTIONS = ('rising', 'falling', 'peak_then_fall', 'trough_then_rise', 'flat', 'mixed')
DIRECTION_LABELS = {
    'rising': '上升', 'falling': '下降', 'peak_then_fall': '先升后降',
    'trough_then_rise': '先降后升', 'flat': '持平', 'mixed': '多次转向',
}
TRACK_STYLES = (
    ('#0C6B5E', '', 'circle'),
    ('#1D5B8C', '6 3', 'square'),
    ('#B45309', '2 3', 'diamond'),
    ('#7C3A5E', '8 3 2 3', 'triangle'),
    ('#475569', '4 2', 'ring'),
    ('#5A6B2F', '10 3 2 3 2 3', 'cross'),
)

_PERIOD = re.compile(r'([0-9]{4})(?:-([0-9]{2})(?:-([0-9]{2}))?)?')
_SERIES_KEYS = {
    'id', 'label', 'direction_id', 'metric', 'unit', 'date_basis', 'evidence', 'points',
    'direction', 'summary', 'claim_check', 'total_value', 'total_unit', 'total_label',
}
_TOTAL_KEYS = {'total_value', 'total_unit', 'total_label'}
_POINT_KEYS = {'period', 'value', 'incomplete', 'note'}
_CLAIM_KEYS = {'from_period', 'to_period', 'change_pct', 'ratio', 'strict_change'}
_MACRO_KEYS = {'title', 'subtitle', 'publication_lag_note', 'total_note', 'series', 'totals_table', 'signals'}
_ROW_KEYS = {'label', 'direction_id', 'value', 'unit', 'scope', 'period_range', 'evidence', 'note'}
_SIGNAL_KEYS = {'text', 'series_id', 'from_period', 'to_period', 'evidence'}
_MAX_ABS_VALUE = 10**12
_SHAPES = {'+': 'rising', '-': 'falling', '+-': 'peak_then_fall', '-+': 'trough_then_rise', '': 'flat'}


class Period(NamedTuple):
    granularity: str
    start_day: date
    end_day: date
    ordinal_key: int


class SeriesPoint(NamedTuple):
    period: str
    parsed: Period
    value: Decimal
    incomplete: bool
    note: str


def parse_period(period: str, *, path: str = 'period') -> Period:
    """Return the calendar boundaries and the ordinal within its granularity."""
    match = _PERIOD.fullmatch(period) if isinstance(period, str) else None
    if not match:
        raise ValueError(f'{path}: 期间须为 YYYY、YYYY-MM 或 YYYY-MM-DD')
    year_text, month_text, day_text = match.groups()
    year = int(year_text)
    try:
        if day_text is not None:
            day = date.fromisoformat(period)
            return Period('day', day, day, day.toordinal())
        if month_text is not None:
            month = int(month_text)
            start = date(year, month, 1)
            end = date(year, month, monthrange(year, month)[1])
            return Period('month', start, end, year * 12 + month - 1)
        return Period('year', date(year, 1, 1), date(year, 12, 31), year)
    except ValueError as error:
        raise ValueError(f'{path}: 无效的公历期间 {period}') from error


def is_next_period(prev_parsed: Period, cur_parsed: Period) -> bool:
    return (
        prev_parsed.granularity == cur_parsed.granularity
        and cur_parsed.ordinal_key == prev_parsed.ordinal_key + 1
    )


def _parse_finite_decimal(raw, *, is_count: bool, allow_negative: bool, path: str) -> Decimal:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f'{path}: 须为有限数值')  # noqa: TRY004 - validation contract
    if abs(raw) > _MAX_ABS_VALUE or (isinstance(raw, float) and not math.isfinite(raw)):
        raise ValueError(f'{path}: 须为绝对值不超过 10^12 的有限数值')
    if is_count and (not isinstance(raw, int) or raw < 0):
        raise ValueError(f'{path}: 计数单位只接受非负整数')
    value = Decimal(str(raw))
    if not allow_negative and value < 0:
        raise ValueError(f'{path}: 该单位不接受负值')
    return value


def _object(value, keys: set[str], path: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f'{path}: 须为对象')  # noqa: TRY004 - validation contract
    unknown = value.keys() - keys
    if unknown:
        key = min(str(k) for k in unknown)
        raise ValueError(f'{path}.{key}: 未支持的字段')
    return value


def _items(value, path: str, *, minimum: int = 1) -> list:
    if not isinstance(value, list) or len(value) < minimum:
        raise ValueError(f'{path}: 须为至少包含 {minimum} 项的列表')
    return value


def _text(row: dict, key: str, path: str, *, allow_empty: bool = False) -> str:
    value = row.get(key)
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        requirement = '字符串' if allow_empty else '非空字符串'
        raise ValueError(f'{path}.{key}: 须为{requirement}')
    return value


def _evidence(row: dict, evidence_ids: set[str], path: str) -> None:
    seen = set()
    field = f'{path}.evidence'
    for index, evidence_id in enumerate(_items(row.get('evidence'), field)):
        if not isinstance(evidence_id, str) or not evidence_id.strip() or evidence_id not in evidence_ids:
            raise ValueError(f'{field}[{index}]: 证据须为已登记的非空 ID')
        if evidence_id in seen:
            raise ValueError(f'{field}[{index}]: 证据 ID 重复')
        seen.add(evidence_id)


def _unit(unit, path: str) -> dict:
    if not isinstance(unit, str) or unit not in UNITS:
        raise ValueError(f'{path}: 未支持的单位')
    return UNITS[unit]


def _number(raw, rules: dict, path: str) -> Decimal:
    return _parse_finite_decimal(
        raw, is_count=rules['is_count'], allow_negative=rules['allow_negative'], path=path,
    )


def _direction_id(row: dict, direction_ids: set[str] | None, path: str) -> None:
    if 'direction_id' in row:
        direction_id = _text(row, 'direction_id', path)
        if direction_ids is not None and direction_id not in direction_ids:
            raise ValueError(f'{path}.direction_id: 未登记的方向 ID')


def _parse_points(series: dict, cutoff: date, path: str) -> tuple[SeriesPoint, ...]:
    points: list[SeriesPoint] = []
    rules = _unit(series.get('unit'), f'{path}.unit')
    for index, raw in enumerate(_items(series.get('points'), f'{path}.points', minimum=2)):
        field = f'{path}.points[{index}]'
        row = _object(raw, _POINT_KEYS, field)
        period = _text(row, 'period', field)
        parsed = parse_period(period, path=f'{field}.period')
        if points:
            prev = points[-1].parsed
            if parsed.granularity != prev.granularity:
                raise ValueError(f'{field}.period: 期间粒度须一致')
            if parsed.ordinal_key <= prev.ordinal_key:
                raise ValueError(f'{field}.period: 期间须严格递增且不得重复')
        if parsed.start_day > cutoff:
            raise ValueError(f'{field}.period: 期间晚于资料截止日')
        incomplete = row.get('incomplete', False)
        if not isinstance(incomplete, bool):
            raise ValueError(f'{field}.incomplete: 须为布尔值')  # noqa: TRY004 - validation contract
        if parsed.start_day <= cutoff < parsed.end_day and not incomplete:
            raise ValueError(f'{field}.incomplete: 跨越资料截止日的期间须标记为不完整')
        if not points and incomplete:
            raise ValueError(f'{field}.incomplete: 首点须为完整期间')
        if points and points[-1].incomplete and not incomplete:
            raise ValueError(f'{field}.incomplete: 不完整期间只允许出现在末尾')
        note = _text(row, 'note', field, allow_empty=not incomplete) if 'note' in row or incomplete else ''
        value = _number(row.get('value'), rules, f'{field}.value')
        points.append(SeriesPoint(period, parsed, value, incomplete, note))
    return tuple(points)


def _changes(points: tuple[SeriesPoint, ...]) -> list[tuple[str, str]]:
    runs: list[tuple[str, str]] = []
    for before, after in pairwise(points):
        if before.value == after.value:
            continue
        sign = '+' if after.value > before.value else '-'
        if not runs or sign != runs[-1][0]:
            runs.append((sign, f'{before.period} 至 {after.period}'))
    return runs


def _check_shape(expected, actual: str, runs: list[tuple[str, str]], path: str) -> None:
    if expected not in DIRECTIONS:
        raise ValueError(f'{path}: 未支持的形态')
    if expected == actual:
        return
    if expected == 'mixed':
        detail = '缺少至少两次方向交替'
    else:
        pattern = next(signs for signs, direction in _SHAPES.items() if direction == expected)
        detail = f'缺少{DIRECTION_LABELS[expected]}所需的变化'
        for index, (sign, interval) in enumerate(runs):
            if index >= len(pattern) or sign != pattern[index]:
                detail = f'首个反向区间为 {interval}'
                break
        else:
            if len(pattern) == 2:
                detail = '缺少由升转降的转折' if pattern == '+-' else '缺少由降转升的转折'
    raise ValueError(f'{path}: 实际形态为{DIRECTION_LABELS[actual]}，{detail}')


def _period_index(row: dict, key: str, indices: dict[str, int], path: str) -> int:
    period = _text(row, key, path)
    if period not in indices:
        raise ValueError(f'{path}.{key}: 须引用该序列内可用的期间')
    return indices[period]


def _strict_change(points: tuple[SeriesPoint, ...], trend, path: str) -> str:
    if trend not in ('rising', 'falling'):
        raise ValueError(f'{path}: 须为 rising 或 falling')
    for before, after in pairwise(points):
        interval = f'{before.period} 至 {after.period}'
        if not is_next_period(before.parsed, after.parsed):
            raise ValueError(f'{path}: {interval} 存在缺期')
        if before.value == after.value:
            raise ValueError(f'{path}: {interval} 存在平台')
        if (after.value > before.value) != (trend == 'rising'):
            raise ValueError(f'{path}: {interval} 变化方向相反')
    return f'逐期严格{DIRECTION_LABELS[trend]}'


def _verify_claim(raw, points: tuple[SeriesPoint, ...], path: str) -> str:
    claim = _object(raw, _CLAIM_KEYS, path)
    indices = {point.period: index for index, point in enumerate(points)}
    start = _period_index(claim, 'from_period', indices, path)
    end = _period_index(claim, 'to_period', indices, path)
    if start >= end:
        raise ValueError(f'{path}.to_period: 须晚于 from_period')
    if not {'change_pct', 'ratio', 'strict_change'}.intersection(claim):
        raise ValueError(f'{path}: 须至少提供 change_pct、ratio 或 strict_change 之一')
    first, last = points[start], points[end]
    verified = []
    with localcontext(Context(prec=28, rounding=ROUND_HALF_UP)):
        for key, places, label, suffix in (('change_pct', 1, '变化率', '%'), ('ratio', 2, '期末与期初之比', '')):
            if key not in claim:
                continue
            field = f'{path}.{key}'
            if first.value <= 0:
                raise ValueError(f'{field}: 起值须大于 0')
            declared = _parse_finite_decimal(
                claim[key], is_count=False, allow_negative=key == 'change_pct', path=field,
            )
            quantum = Decimal(1).scaleb(-places)
            exponent = declared.as_tuple().exponent
            if isinstance(exponent, int) and exponent < -places:
                raise ValueError(f'{field}: 最多允许 {places} 位小数')
            exact = (
                (last.value - first.value) / first.value * Decimal(100)
                if key == 'change_pct' else last.value / first.value
            )
            try:
                calculated = exact.quantize(quantum)
            except InvalidOperation as error:
                raise ValueError(f'{field}: 计算结果超出支持的精度范围') from error
            if calculated != declared:
                raise ValueError(f'{field}: 计算结果为 {calculated}，与声明值 {declared} 不符')
            verified.append(f'{label} {calculated}{suffix}')
    if 'strict_change' in claim:
        verified.append(_strict_change(points[start:end + 1], claim['strict_change'], f'{path}.strict_change'))
    return f'已核验 {first.period} 至 {last.period}：' + '，'.join(verified)


def validate_series_list(
    series_list, *, cutoff: date, evidence_ids: set[str], direction_ids: set[str] | None = None,
    path_prefix: str = 'series', require_unique_ids: bool = False,
) -> list[dict]:
    """Return detached records with data, parsed points, complete_points, shape,
    granularity, peak_value, peak_points and claim_summary for read-only consumers.
    The original JSON fields are available under data. Point sequences are immutable.
    """
    validated = []
    seen_ids = set()
    for index, raw in enumerate(_items(series_list, path_prefix)):
        path = f'{path_prefix}[{index}]'
        data = _object(raw, _SERIES_KEYS, path)
        for key in ('metric', 'date_basis'):
            _text(data, key, path)
        if 'id' in data or require_unique_ids:
            series_id = _text(data, 'id', path)
            if series_id in seen_ids:
                raise ValueError(f'{path}.id: 序列 ID 重复')
            seen_ids.add(series_id)
        if 'label' in data:
            _text(data, 'label', path)
        _direction_id(data, direction_ids, path)
        _evidence(data, evidence_ids, path)
        if 'summary' in data:
            _text(data, 'summary', path, allow_empty=True)
        if _TOTAL_KEYS.intersection(data):
            rules = _unit(data.get('total_unit'), f'{path}.total_unit')
            _number(data.get('total_value'), rules, f'{path}.total_value')
            if 'total_label' in data:
                _text(data, 'total_label', path)

        points = _parse_points(data, cutoff, path)
        complete = tuple(point for point in points if not point.incomplete)
        shape = peak = None
        peaks = ()
        claim_summary = ''
        if len(complete) >= 2:
            runs = _changes(complete)
            shape = _SHAPES.get(''.join(sign for sign, _ in runs), 'mixed')
            if 'direction' in data:
                _check_shape(data['direction'], shape, runs, f'{path}.direction')
            if 'claim_check' in data:
                claim_summary = _verify_claim(data['claim_check'], complete, f'{path}.claim_check')
            peak = max(point.value for point in complete)
            peaks = tuple(point for point in complete if point.value == peak)
        else:
            for key in ('direction', 'claim_check'):
                if key in data:
                    raise ValueError(f'{path}.{key}: 须至少有两个完整期间')
        validated.append({
            'data': deepcopy(data), 'points': points, 'complete_points': complete,
            'granularity': points[0].parsed.granularity, 'shape': shape,
            'peak_value': peak, 'peak_points': peaks, 'claim_summary': claim_summary,
        })
    return validated


def validate_macro_trends(
    macro, *, cutoff: date, evidence_ids: set[str], direction_ids: set[str],
    path_prefix: str = 'foresight.macro_trends',
) -> dict:
    """Return a detached macro block with its optional series normalized."""
    data = _object(macro, _MACRO_KEYS, path_prefix)
    for key in ('title', 'subtitle', 'publication_lag_note', 'total_note'):
        if key in data:
            _text(data, key, path_prefix, allow_empty=True)
    if 'series' not in data and 'totals_table' not in data:
        raise ValueError(f'{path_prefix}: 须提供 series 或 totals_table')
    series = []
    if 'series' in data:
        series = validate_series_list(
            data['series'], cutoff=cutoff, evidence_ids=evidence_ids, direction_ids=direction_ids,
            path_prefix=f'{path_prefix}.series', require_unique_ids=True,
        )
    if 'totals_table' in data:
        field = f'{path_prefix}.totals_table'
        for index, raw in enumerate(_items(data['totals_table'], field)):
            path = f'{field}[{index}]'
            row = _object(raw, _ROW_KEYS, path)
            for key in ('label', 'scope', 'period_range'):
                _text(row, key, path)
            rules = _unit(row.get('unit'), f'{path}.unit')
            _number(row.get('value'), rules, f'{path}.value')
            _direction_id(row, direction_ids, path)
            _evidence(row, evidence_ids, path)
            if 'note' in row:
                _text(row, 'note', path, allow_empty=True)
    if 'signals' in data:
        _validate_signals(data['signals'], series, evidence_ids, f'{path_prefix}.signals')
    validated = {key: deepcopy(value) for key, value in data.items() if key != 'series'}
    if series:
        validated['series'] = series
    return validated


def _validate_signals(signals, series: list[dict], evidence_ids: set[str], field: str) -> None:
    if not series:
        raise ValueError(f'{field}: 须先提供 series')
    index_by_series = {
        item['data']['id']: {point.period: index for index, point in enumerate(item['points'])}
        for item in series
    }
    for index, raw in enumerate(_items(signals, field)):
        path = f'{field}[{index}]'
        row = _object(raw, _SIGNAL_KEYS, path)
        _text(row, 'text', path)
        series_id = _text(row, 'series_id', path)
        if series_id not in index_by_series:
            raise ValueError(f'{path}.series_id: 须引用已校验的序列 ID')
        indices = index_by_series[series_id]
        start = _period_index(row, 'from_period', indices, path) if 'from_period' in row else -1
        end = _period_index(row, 'to_period', indices, path) if 'to_period' in row else len(indices)
        if start >= end:
            raise ValueError(f'{path}.to_period: 须晚于 from_period')
        _evidence(row, evidence_ids, path)


def _axis_key(item: dict) -> tuple[str, str, str, str]:
    data = item['data']
    return data['unit'], data['date_basis'], item['granularity'], data['metric']


def group_comparable_series(validated_series: list[dict]) -> list[list[dict]]:
    groups: dict[tuple[str, str, str, str], list[dict]] = {}
    for item in validated_series:
        groups.setdefault(_axis_key(item), []).append(item)
    return list(groups.values())


def _value_text(value: Decimal) -> str:
    if not value:
        return '0'
    if value.adjusted() < -6:
        coefficient, exponent = format(value, 'E').split('E')
        if '.' in coefficient:
            coefficient = coefficient.rstrip('0').rstrip('.')
        return f'{coefficient}e{exponent}'
    text = format(value, 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def render_series_table(validated_series_item: dict, link_fn) -> str:
    """Render a longitudinal table; link_fn renders trusted evidence-link HTML."""
    item = validated_series_item
    data = item['data']
    title = data['metric']
    if data.get('label') and data['label'] != title:
        title = f'{data["label"]} · {title}'
    unit = UNITS[data['unit']]['label']
    result = [
        '<div class="table-wrap series-table"><table>',
        f'<caption>{esc(title)}（{esc(unit)}） · 日期口径：{esc(data["date_basis"])}</caption>',
        (
            '<thead><tr><th scope="col">期间</th><th scope="col">数值</th>'
            '<th scope="col">完整性与说明</th></tr></thead><tbody>'
        ),
    ]
    for point in item['points']:
        status = f'数据不完整：{point.note}' if point.incomplete else '完整'
        if not point.incomplete and point.note:
            status += f'：{point.note}'
        result.append(
            f'<tr><th scope="row">{esc(point.period)}</th><td>{esc(_value_text(point.value))}</td>'
            f'<td>{esc(status)}</td></tr>',
        )
    result.extend(('</tbody></table>', f'<p>统计来源：{link_fn(list(data["evidence"]))}</p>'))
    if 'total_value' in data:
        label = data.get('total_label', '汇总值')
        total_unit = UNITS[data['total_unit']]['label']
        result.append(f'<p>{esc(label)}：{esc(data["total_value"])} {esc(total_unit)}</p>')
    for text in (data.get('summary'), item['claim_summary']):
        if text:
            result.append(f'<p>{esc(text)}</p>')
    return ''.join(result) + '</div>'


def _ticks(values: list[Decimal], is_count: bool) -> list[Decimal]:
    low, high = min(values), max(values)
    if low == high:
        nonnegative = low >= 0
        margin = Decimal(1) if is_count or not low else abs(low) / 10
        if is_count:
            margin = max(margin, abs(low) / 10)
        low, high = low - margin, high + margin
        if nonnegative:
            low = max(low, Decimal(0))
    raw_step = (high - low) / 5
    scale = Decimal(1).scaleb(raw_step.adjusted())
    step = next(scale * n for n in (1, 2, 5, 10) if scale * n >= raw_step)
    if is_count:
        step = max(step, Decimal(1))
    first = (low / step).to_integral_value(rounding=ROUND_FLOOR)
    last = (high / step).to_integral_value(rounding=ROUND_CEILING)
    return [step * (first + index) for index in range(int(last - first) + 1)]


def _track_style(index: int) -> tuple[str, str, str]:
    cycle, position = divmod(index, len(TRACK_STYLES))
    color, dash, marker = TRACK_STYLES[position]
    if cycle:
        dash = TRACK_STYLES[(position + cycle) % len(TRACK_STYLES)][1]
        marker = TRACK_STYLES[(position + cycle // len(TRACK_STYLES)) % len(TRACK_STYLES)][2]
    return color, dash, marker


def _marker(kind: str, color: str, *, hollow: bool = False) -> str:
    attrs = f'fill="{"#fff" if hollow or kind == "ring" else color}" stroke="{color}" stroke-width="1.6"'
    if hollow:
        attrs += ' stroke-dasharray="2 1"'
    if kind in ('circle', 'ring'):
        return f'<circle r="4.5" {attrs}/>'
    if kind == 'square':
        return f'<rect x="-4" y="-4" width="8" height="8" {attrs}/>'
    if kind == 'diamond':
        return f'<path d="M 0 -5 L 5 0 L 0 5 L -5 0 Z" {attrs}/>'
    if kind == 'triangle':
        return f'<path d="M 0 -5 L 5 4 L -5 4 Z" {attrs}/>'
    return f'<path d="M -4 -1.4 H -1.4 V -4 H 1.4 V -1.4 H 4 V 1.4 H 1.4 V 4 H -1.4 V 1.4 H -4 Z" {attrs}/>'


def _shared_tail(group: list[dict]) -> tuple[Period, ...]:
    tails = [tuple(p.parsed for p in item['points'] if p.incomplete) for item in group]
    tail = tails[0]
    if all(other == tail for other in tails) and all(is_next_period(a, b) for a, b in pairwise(tail)):
        return tail
    return ()


def _coordinates(positions: dict[str, tuple[float, float]], point: SeriesPoint) -> str:
    x, y = positions[point.period]
    return f'{x:.3f} {y:.3f}'


def _track_html(item: dict, positions: dict[str, tuple[float, float]], style, *, active: bool) -> str:
    data = item['data']
    color, dash, kind = style
    width = 3.4 if active else 2.1
    lines: dict[bool, list[str]] = {False: [], True: []}
    markers = []
    previous = None
    for point in item['points']:
        xy = _coordinates(positions, point)
        line = lines[point.incomplete]
        if previous is None or not is_next_period(previous.parsed, point.parsed):
            line.append(f'M {xy}')
        else:
            if point.incomplete and not previous.incomplete:
                line.append(f'M {_coordinates(positions, previous)}')
            line.append(f'L {xy}')
        previous = point
        detail = f'{point.period}：{_value_text(point.value)}'
        if point.incomplete:
            detail += f' · 数据不完整：{point.note}'
        elif point.note:
            detail += f' · {point.note}'
        peak = not point.incomplete and point.value == item['peak_value']
        halo = f'<circle r="7" fill="none" stroke="{color}" class="series-peak"/>' if peak else ''
        markers.append(
            f'<g transform="translate({xy})"><title>{esc(detail)}</title>'
            f'{halo}{_marker(kind, color, hollow=point.incomplete)}</g>',
        )
    opening = (
        f'<g class="series-track" data-series-id="{esc(data.get("id", ""))}" '
        f'data-direction-id="{esc(data.get("direction_id", ""))}">'
    )
    result = [opening]
    for incomplete, commands in lines.items():
        if commands:
            style_dash = '3 3' if incomplete else dash
            result.append(
                f'<path class="series-line{" series-tail" if incomplete else ""}" '
                f'd="{" ".join(commands)}" fill="none" stroke="{color}" '
                f'stroke-width="{width}" stroke-dasharray="{style_dash}"/>',
            )
    return ''.join(result + markers) + '</g>'


def render_series_svg(
    series_group: list[dict], *, instance_id: str, compact: bool = False,
    active_direction_id: str | None = None, title: str = '', lag_note: str = '',
) -> str:
    """Render a single comparable group. One-complete-point tracks use the table."""
    if len(group_comparable_series(series_group)) > 1:
        raise ValueError('series_group: 同轴序列须具有相同指标、单位、日期口径与期间粒度')
    group = [item for item in series_group if len(item['complete_points']) >= 2]
    if not group:
        return ''
    # Reserve the encoded prefix so an unsafe caller-supplied ID cannot alias a safe ID.
    prefix = instance_id
    if not re.fullmatch(r'[A-Za-z0-9_-]+', prefix) or prefix.startswith('encoded-'):
        prefix = 'encoded-' + instance_id.encode('utf-8', errors='surrogatepass').hex()
    return _render_chart(group, prefix, compact, active_direction_id, title, lag_note, _shared_tail(series_group))


def _basis_label(group, title):
    unit, basis, _, metric = _axis_key(group[0])
    label = f'{metric}（{UNITS[unit]["label"]}） · 日期口径：{basis}'
    return f'{title} · {label}' if title and title != metric else label


def _track_description(item, index, size):
    data = item['data']
    metric = data['metric']
    name = data.get('label') or data.get('id') or data.get('direction_id') or (
        metric if size == 1 else f'{metric}（序列 {index + 1}）'
    )
    notes = []
    if item['peak_points']:
        dates = '、'.join(point.period for point in item['peak_points'])
        notes.append(f'完整期间峰值 {_value_text(item["peak_value"])}：{dates}')
    notes.extend(f'{point.period} 数据不完整：{point.note}' for point in item['points'] if point.incomplete)
    return name, notes


def render_series_caption(series_group, *, title='', lag_note=''):
    group = [item for item in series_group if len(item['complete_points']) >= 2]
    items = []
    for index, item in enumerate(group):
        data = item['data']
        name, notes = _track_description(item, index, len(group))
        color, dash, kind = _track_style(index)
        symbol = (f'<svg aria-hidden="true" width="30" height="14" viewBox="0 0 30 14">'
                  f'<path d="M 1 7 H 29" stroke="{color}" stroke-width="2" stroke-dasharray="{dash}"/>'
                  f'<g transform="translate(15 7)">{_marker(kind, color)}</g></svg>')
        details = ''.join(f'<span class="series-detail">{esc(note)}</span>' for note in notes)
        items.append(f'<li class="series-legend" data-series-id="{esc(data.get("id", ""))}" '
                     f'data-direction-id="{esc(data.get("direction_id", ""))}">'
                     f'{symbol}<div><strong class="series-label">{esc(name)}</strong>{details}</div></li>')
    note = f'<p class="series-lag">{esc(lag_note)}</p>' if lag_note else ''
    return (f'<figcaption class="series-caption"><p class="series-heading">{esc(_basis_label(group, title))}</p>'
            f'<ul class="series-key">{"".join(items)}</ul>{note}</figcaption>')


def _render_chart(
    group: list[dict], prefix: str, compact: bool, active_direction_id: str | None,
    title: str, lag_note: str, tail: tuple[Period, ...],
) -> str:
    unit = UNITS[group[0]['data']['unit']]
    all_points = [point for item in group for point in item['points']]
    dates = {point.period: point.parsed for point in all_points}
    periods = sorted(dates, key=lambda label: dates[label].ordinal_key)
    start = dates[periods[0]].start_day.toordinal()
    end = dates[periods[-1]].end_day.toordinal() + 1
    with localcontext(Context(prec=64)):
        ticks = _ticks([point.value for point in all_points], bool(unit['is_count']))
        y_fractions = {point.value: float((point.value - ticks[0]) / (ticks[-1] - ticks[0])) for point in all_points}
        tick_fractions = [float((tick - ticks[0]) / (ticks[-1] - ticks[0])) for tick in ticks]
    labels = [_value_text(tick) for tick in ticks]
    width = 320 if compact else 360
    right = width - 42
    left = max(46, 13 + 9 * max(len(label) for label in labels))
    top, plot_height = 18, 118 if compact else 144
    bottom = top + plot_height

    def x_at(ordinal: int) -> float:
        return left + (ordinal - start) * (right - left) / (end - start)

    xs = {period: x_at(parsed.start_day.toordinal()) for period, parsed in dates.items()}
    grid = []
    for label, fraction in zip(labels, tick_fractions):
        y = bottom - plot_height * fraction
        grid.append(
            f'<path d="M {left} {y:.3f} H {right}" stroke="#cbd5e1"/>'
            f'<text x="{left - 8}" y="{y + 4:.3f}" text-anchor="end">{esc(label)}</text>',
        )
    label_width = 83
    previous_x = -label_width
    for period in periods:
        x = xs[period]
        if (x - previous_x < label_width or xs[periods[-1]] - x < label_width) and period != periods[-1]:
            continue
        grid.append(f'<text x="{x:.3f}" y="{bottom + 18}" text-anchor="middle">{esc(period)}</text>')
        previous_x = x

    shading = ''
    if tail:
        x = max(left, x_at(tail[0].start_day.toordinal()))
        tail_end = min(right, x_at(tail[-1].end_day.toordinal() + 1))
        shading = (
            f'<rect class="series-incomplete-band" x="{x:.3f}" y="{top}" '
            f'width="{tail_end - x:.3f}" height="{plot_height}" fill="#e8eef2"/>'
        )

    tracks = []
    descriptions = []
    basis_label = _basis_label(group, title)
    for index, item in enumerate(group):
        data = item['data']
        active = active_direction_id is not None and data.get('direction_id') == active_direction_id
        positions = {p.period: (xs[p.period], bottom - plot_height * y_fractions[p.value]) for p in item['points']}
        tracks.append(_track_html(item, positions, _track_style(index), active=active))
        name, notes = _track_description(item, index, len(group))
        description = '；'.join([name, *notes])
        descriptions.append(f'<g class="series-legend"><desc>{esc(description)}</desc></g>')
    clip_id = f'{prefix}-plot'
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" class="series-svg" viewBox="0 0 {width} {bottom + 26}" '
        f'style="max-width:100%;height:auto" role="img" aria-labelledby="{prefix}-title {prefix}-desc" '
        'font-family="system-ui, sans-serif" font-size="15" fill="#4d5761">'
        f'<title id="{prefix}-title">{esc(basis_label)}</title>'
        f'<desc id="{prefix}-desc">缺失期间保留断线；空心点表示不完整；峰值取完整期间。{esc(lag_note)}</desc>'
        f'<defs><clipPath id="{clip_id}"><rect x="{left}" y="{top}" width="{right - left}" '
        f'height="{plot_height}"/></clipPath></defs>'
        f'<g clip-path="url(#{clip_id})">{shading}</g>'
        + ''.join(grid + tracks + descriptions) + '</svg>'
    )
