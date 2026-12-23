"""Regression tests for the public series contract and standalone rendering."""

import ast
import importlib
import math
import sys
import unittest
from copy import deepcopy
from datetime import date
from decimal import ROUND_DOWN, Decimal, localcontext
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
sm = importlib.import_module('series_model')

_SVG = {'svg': 'http://www.w3.org/2000/svg'}


def series(values=(10, 20), *, periods=None, **fields):
    if periods is None:
        periods = [str(2015 + index) for index in range(len(values))]
    return {
        'metric': '样本数', 'unit': 'patent_records', 'date_basis': '公开日', 'evidence': ['E02'],
        'points': [{'period': period, 'value': value} for period, value in zip(periods, values)],
        **fields,
    }


def validate(*items, cutoff=date(2026, 12, 31)):
    return sm.validate_series_list(list(items), cutoff=cutoff, evidence_ids={'E02', 'E2'})


def claim(**fields):
    return {'from_period': '2015', 'to_period': '2016', **fields}


def mark_incomplete(item, *indices, note='资料仍在补录'):
    for index in indices:
        item['points'][index].update(incomplete=True, note=note)


def macro(payload):
    return sm.validate_macro_trends(
        payload, cutoff=date(2026, 12, 31), evidence_ids={'E02', 'E2'}, direction_ids={'D1'},
    )


class PeriodTests(unittest.TestCase):
    def test_calendar_boundaries_and_ascii_format(self):
        self.assertEqual(sm.parse_period('2024'), ('year', date(2024, 1, 1), date(2024, 12, 31), 2024))
        month = sm.parse_period('2024-02')
        self.assertEqual((month.start_day, month.end_day), (date(2024, 2, 1), date(2024, 2, 29)))
        leap_day = sm.parse_period('2024-02-29')
        self.assertEqual(leap_day.start_day, leap_day.end_day)
        for bad in ('2025-02-29', '0000', '2024-13', '2024-04-31', '２０２４', '2024-2', '2024\n', 2024):
            with self.subTest(period=bad), self.assertRaisesRegex(ValueError, r'custom\.period'):
                sm.parse_period(bad, path='custom.period')

    def test_calendar_adjacency(self):
        for first, second in [
            ('2024', '2025'), ('2024-12', '2025-01'), ('2024-02-28', '2024-02-29'),
            ('2024-02-29', '2024-03-01'), ('2024-12-31', '2025-01-01'),
        ]:
            with self.subTest(first=first, second=second):
                self.assertTrue(sm.is_next_period(sm.parse_period(first), sm.parse_period(second)))
        for first, second in [('2024', '2026'), ('2024', '2024-02'), ('2024-02-28', '2024-03-01')]:
            with self.subTest(first=first, second=second):
                self.assertFalse(sm.is_next_period(sm.parse_period(first), sm.parse_period(second)))


class SeriesValidationTests(unittest.TestCase):
    def test_all_six_shapes_and_plateaus(self):
        examples = {
            'rising': (1, 1, 2, 4, 4),
            'falling': (4, 3, 3, 1),
            'peak_then_fall': (1, 3, 3, 2),
            'trough_then_rise': (4, 2, 2, 4),
            'flat': (0, 0, 0),
            'mixed': (1, 3, 3, 2, 4, 3),
        }
        self.assertEqual(set(examples), set(sm.DIRECTIONS))
        for shape, values in examples.items():
            with self.subTest(shape=shape):
                normalized = validate(series(values, direction=shape))[0]
                self.assertEqual(normalized['shape'], shape)
                self.assertEqual(normalized['peak_value'], max(values))

    def test_shape_errors_identify_first_reversal_or_missing_turn(self):
        checks = [
            ((1, 2, 2, 1, 3), 'rising', r'首个反向区间.*2017 至 2018'),
            ((4, 2, 1, 2), 'falling', r'首个反向区间.*2017 至 2018'),
            ((1, 2, 3), 'peak_then_fall', '缺少由升转降的转折'),
            ((3, 2, 1), 'trough_then_rise', '缺少由降转升的转折'),
            ((1, 2, 1), 'mixed', '缺少至少两次方向交替'),
        ]
        for values, expected, message in checks:
            with self.subTest(expected=expected), self.assertRaisesRegex(
                ValueError, r'series\[0\]\.direction.*' + message,
            ):
                validate(series(values, direction=expected))

    def test_cutoff_and_complete_prefix(self):
        item = series((30, 25, 500), periods=('2024-02', '2024-03', '2024-04'), direction='falling')
        mark_incomplete(item, 2)
        data = validate(item, cutoff=date(2024, 4, 15))[0]
        self.assertEqual([p.period for p in data['complete_points']], ['2024-02', '2024-03'])
        self.assertEqual(data['peak_value'], Decimal(30))
        self.assertEqual(data['shape'], 'falling')
        day = series(periods=('2024-02-28', '2024-02-29'))
        self.assertFalse(validate(day, cutoff=date(2024, 2, 29))[0]['points'][1].incomplete)
        expected = series(periods=('2024-01', '2024-02'))
        self.assertFalse(validate(expected, cutoff=date(2024, 2, 29))[0]['points'][1].incomplete)
        with self.assertRaisesRegex(ValueError, r'points\[1\]\.incomplete.*跨越'):
            validate(expected, cutoff=date(2024, 2, 28))
        with self.assertRaisesRegex(ValueError, r'points\[1\]\.period.*晚于'):
            validate(expected, cutoff=date(2024, 1, 31))

    def test_invalid_tail_flags_and_notes(self):
        for indices, field, message in (
            ((0,), 0, '首点'), ((0, 1, 2), 0, '首点'), ((1,), 2, '末尾'),
        ):
            item = series((1, 2, 3))
            mark_incomplete(item, *indices)
            with self.subTest(indices=indices), self.assertRaisesRegex(
                ValueError, rf'points\[{field}\]\.incomplete.*{message}',
            ):
                validate(item)
        item = series()
        item['points'][1]['incomplete'] = 1
        with self.assertRaisesRegex(ValueError, r'points\[1\]\.incomplete'):
            validate(item)
        mark_incomplete(item, 1, note=' ')
        with self.assertRaisesRegex(ValueError, r'points\[1\]\.note'):
            validate(item)

    def test_single_complete_point_is_table_only(self):
        item = series((3, 5, 7))
        mark_incomplete(item, 1, 2)
        normalized = validate(item)
        self.assertIsNone(normalized[0]['shape'])
        self.assertIsNone(normalized[0]['peak_value'])
        self.assertEqual(normalized[0]['peak_points'], ())
        self.assertEqual(sm.render_series_svg(normalized, instance_id='single'), '')
        for fields in ({'direction': 'rising'}, {'claim_check': claim(ratio=1.66)}):
            key = next(iter(fields))
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, rf'series\[0\]\.{key}'):
                validate(item | fields)

    def test_whitelist_and_order_errors_have_complete_paths(self):
        for invalid in (None, {}, [], 'series'):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, r'^custom\.series:'):
                sm.validate_series_list(invalid, cutoff=date.today(), evidence_ids=set(), path_prefix='custom.series')
        for fields, message in (
            ({'unknown': 5}, r'series\[0\]\.unknown'),
            ({'unit': 'rpm'}, r'series\[0\]\.unit.*未支持的单位'),
            ({'points': [1, 2]}, r'series\[0\]\.points\[0\]'),
            ({'points': [{'period': '2015', 'value': 1, 'unit': 'grams'}, {}]}, r'points\[0\]\.unit'),
            ({'evidence': ['E02', 'E02']}, r'evidence\[1\].*重复'),
            ({'evidence': ['E3']}, r'evidence\[0\].*已登记'),
            ({'summary': None}, r'series\[0\]\.summary'),
            ({'id': ' '}, r'series\[0\]\.id'),
        ):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, message):
                validate(series(**fields))
        for periods in [('2016', '2015'), ('2016', '2016'), ('2016', '2016-01')]:
            with self.subTest(periods=periods), self.assertRaisesRegex(ValueError, r'points\[1\]\.period'):
                validate(series(periods=periods))
        with self.assertRaisesRegex(ValueError, r'series\[1\]\.id.*重复'):
            validate(series(id='s'), series(id='s'))

    def test_finite_values_units_and_totals(self):
        for bad in (True, '4', None, math.nan, math.inf, -math.inf, 10**500, 1.1e12):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, r'points\[1\]\.value'):
                validate(series((0, bad), unit='celsius'))
        for bad in (-1, 1.0):
            with self.subTest(count=bad), self.assertRaisesRegex(ValueError, '非负整数'):
                validate(series((0, bad)))
        for unit in ('percent', 'celsius', 'ratio_index'):
            self.assertEqual(validate(series((-1.5, 0), unit=unit))[0]['points'][0].value, Decimal('-1.5'))
        with self.assertRaisesRegex(ValueError, '不接受负值'):
            validate(series((0, -1), unit='watts'))
        validate(series(total_value=4, total_unit='docdb_families', total_label='全期同族'))
        for fields, field in (
            ({'total_unit': 'grams'}, 'total_value'), ({'total_value': 4}, 'total_unit'),
            ({'total_label': '全期'}, 'total_unit'),
            ({'total_value': 1.5, 'total_unit': 'applications'}, 'total_value'),
        ):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, rf'series\[0\]\.{field}'):
                validate(series(**fields))

    def test_detached_input_and_unrestricted_summary(self):
        item = series(summary='并非连续四年下滑', evidence=['E02', 'E2'], claim_check=claim(ratio=2))
        before = deepcopy(item)
        normalized = validate(item)[0]
        self.assertEqual(item, before)
        self.assertIsNot(normalized['data'], item)
        item['points'][0]['value'] = 999
        item['evidence'].clear()
        self.assertEqual(normalized['data'], before)
        self.assertEqual(normalized['points'][0].value, 10)
        self.assertIn('并非连续四年下滑', sm.render_series_table(normalized, lambda evidence: ', '.join(evidence)))


class ClaimTests(unittest.TestCase):
    def test_decimal_half_up_ignores_caller_context(self):
        for values, pct, ratio in [((2000, 2011), 0.6, 1.01), ((2000, 1989), -0.6, 0.99)]:
            with self.subTest(values=values), localcontext() as context:
                context.prec = 3
                context.rounding = ROUND_DOWN
                item = series(values, claim_check=claim(change_pct=pct, ratio=ratio))
                self.assertIn(f'变化率 {pct}%', validate(item)[0]['claim_summary'])

    def test_claims_reject_bad_endpoints_precision_zero_and_mismatch(self):
        checks = [
            ((10, 20), claim(change_pct=12.34), r'change_pct.*最多允许 1 位'),
            ((10, 20), claim(ratio=1.234), r'ratio.*最多允许 2 位'),
            ((0, 20), claim(change_pct=1), r'change_pct.*起值'),
            ((0, 20), claim(ratio=1), r'ratio.*起值'),
            ((10, 20), claim(ratio=-1), r'ratio.*负值'),
            ((10, 20), claim(ratio=1.95), r'ratio.*计算结果为 2.00'),
            ((10, 20), claim(), '至少提供'),
            ((10, 20), claim(from_period='2016', ratio=2), r'to_period.*晚于'),
            ((10, 20), claim(from_period='2013', ratio=2), 'from_period'),
        ]
        for values, assertion, message in checks:
            with self.subTest(assertion=assertion), self.assertRaisesRegex(ValueError, message):
                validate(series(values, claim_check=assertion))
        item = series((10, 20, 40), claim_check=claim(to_period='2017', ratio=4))
        mark_incomplete(item, 2)
        with self.assertRaisesRegex(ValueError, r'claim_check\.to_period'):
            validate(item)

    def test_out_of_precision_calculation_is_a_field_error(self):
        for field in ('ratio', 'change_pct'):
            item = series((5e-324, 1e12), unit='ratio_index', claim_check=claim(**{field: 1}))
            with self.subTest(field=field), self.assertRaisesRegex(
                ValueError, rf'claim_check\.{field}.*超出支持的精度范围',
            ):
                validate(item)

    def test_strict_change_requires_calendar_continuity_and_no_plateau(self):
        for periods in [('2020', '2022'), ('2024-12', '2025-02'), ('2024-02-28', '2024-03-01')]:
            assertion = claim(from_period=periods[0], to_period=periods[1], strict_change='rising')
            with self.subTest(periods=periods), self.assertRaisesRegex(ValueError, r'strict_change.*存在缺期'):
                validate(series(periods=periods, claim_check=assertion))
        with self.assertRaisesRegex(ValueError, r'strict_change.*存在平台'):
            validate(series((2, 2), claim_check=claim(strict_change='rising')))
        with self.assertRaisesRegex(ValueError, r'strict_change.*方向相反'):
            validate(series((3, 2), claim_check=claim(strict_change='rising')))
        periods = ['2024-02-28', '2024-02-29', '2024-03-01']
        assertion = claim(from_period=periods[0], to_period=periods[-1], strict_change='falling')
        self.assertIn('逐期严格下降', validate(series((5, 4, 3), periods=periods, claim_check=assertion))[0]['claim_summary'])


class MacroTests(unittest.TestCase):
    def test_totals_only_block(self):
        totals = [{
            'label': '全期同族', 'value': 17, 'unit': 'docdb_families',
            'scope': '两个样本组', 'period_range': '2015–2017', 'evidence': ['E02', 'E2'], 'direction_id': 'D1',
        }]
        raw = {'title': '汇总', 'totals_table': totals}
        result = macro(raw)
        self.assertEqual(result, raw)
        self.assertIsNot(result['totals_table'][0], totals[0])
        for bad in (None, [], {}, [totals[0] | {'direction_id': 'bad'}], [totals[0] | {'period_range': ''}]):
            with self.subTest(totals=bad), self.assertRaisesRegex(ValueError, r'foresight\.macro_trends\.totals_table'):
                macro({'totals_table': bad})
        with self.assertRaisesRegex(ValueError, r'macro_trends\.signals'):
            macro(raw | {'signals': []})

    def test_signals_match_original_ids_and_registered_periods(self):
        signal = {'text': '资料覆盖范围扩大', 'series_id': 's', 'evidence': ['E2']}
        item = series(id='s', direction_id='D1')
        source = {'series': [item], 'signals': [signal | {'from_period': '2015', 'to_period': '2016'}]}
        before = deepcopy(source)
        normalized = macro(source)
        self.assertEqual(normalized['series'][0]['data'], item)
        self.assertEqual(normalized['signals'], source['signals'])
        self.assertEqual(source, before)
        for fields, path in [
            ({'series_id': 'S'}, 'series_id'), ({'to_period': '2030'}, 'to_period'),
            ({'from_period': '2016', 'to_period': '2015'}, 'to_period'),
            ({'evidence': ['E002']}, 'evidence'), ({'unknown': 1}, 'unknown'),
        ]:
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, rf'signals\[0\]\.{path}'):
                macro({'series': [item], 'signals': [signal | fields]})
        for field in ('from_period', 'to_period'):
            macro({'series': [item], 'signals': [signal | {field: '2015'}]})
        with self.assertRaisesRegex(ValueError, r'series\[0\]\.id'):
            macro({'series': [series()]})
        with self.assertRaisesRegex(ValueError, r'series\[1\]\.id'):
            macro({'series': [item, item]})


class RenderingTests(unittest.TestCase):
    def test_regression_checks_still_fail_in_optimized_python(self):
        methods = {'test_gaps_restart_paths_at_real_calendar_positions',
                   'test_y_scale_for_zero_constants_signed_and_tiny_differences',
                   'test_svg_unique_ids_usable_without_js_and_safe_html_escaping'}
        tree = ast.parse(Path(__file__).read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name in methods:
                with self.subTest(method=node.name):
                    self.assertFalse(any(isinstance(item, ast.Assert) for item in ast.walk(node)))
                    self.assertTrue(any(isinstance(item, ast.Attribute) and item.attr == 'fail'
                                        for item in ast.walk(node)))

    def test_macro_id_and_chapter_order_are_documented(self):
        refs = Path(__file__).resolve().parents[1] / 'references'
        self.assertIn('`macro_trends.series[]` 必填唯一 `id`',
                      (refs / 'foresight-format.md').read_text(encoding='utf-8'))
        self.assertIn('下表沿用填写簿及 v1/v2 章序', (refs / 'foresight-method.md').read_text(encoding='utf-8'))

    def test_grouping_requires_same_unit_basis_granularity_and_metric(self):
        items = validate(
            series(id='a'), series(id='b', unit='grams'), series(id='c', date_basis='申请日'),
            series(id='d'), series(id='e', periods=('2015-01', '2015-02')), series(id='f', metric='另一指标'),
        )
        groups = sm.group_comparable_series(items)
        self.assertEqual([[i['data']['id'] for i in g] for g in groups], [['a', 'd'], ['b'], ['c'], ['e'], ['f']])
        with self.assertRaisesRegex(ValueError, 'series_group'):
            sm.render_series_svg(items, instance_id='mixed')

    def test_gaps_restart_paths_at_real_calendar_positions(self):
        item = series((2, 3, 4, 5), periods=('2016', '2017', '2019', '2020'))
        svg = ET.fromstring(sm.render_series_svg(validate(item), instance_id='gap'))
        path = svg.find('.//svg:path[@class="series-line"]', _SVG)
        if path is None:
            self.fail('Missing line for the gapped series')
        commands = path.attrib['d'].split()
        self.assertEqual(commands[::3], ['M', 'L', 'M', 'L'])
        x1, x2, x3, x4 = map(float, commands[1::3])
        self.assertGreater(x3 - x2, 1.9 * (x2 - x1))
        self.assertAlmostEqual(x4 - x3, x2 - x1, delta=0.8)

    def test_y_scale_for_zero_constants_signed_and_tiny_differences(self):
        cases = [
            (0, 0), (5, 5), (-3, -3), (-3, -1), (-3, 4),
            (1, 1.0000000000000002), (1e-12, 1.0001e-12), (5e-324, 1e-323),
        ]
        for values in cases:
            with self.subTest(values=values):
                chart = sm.render_series_svg(validate(series(values, unit='celsius')), instance_id='axis')
                svg = ET.fromstring(chart)
                path = svg.find('.//svg:path[@class="series-line"]', _SVG)
                if path is None:
                    self.fail('Missing line for the axis test')
                ys = [float(y) for y in path.attrib['d'].split()[2::3]]
                self.assertTrue(all(math.isfinite(y) for y in ys))
                self.assertEqual(ys[0] == ys[1], values[0] == values[1])

    def test_shading_requires_identical_contiguous_tails_and_peaks_ignore_them(self):
        a = series((1, 4, 4, 90, 99), id='a')
        b = series((4, 1, 3, 100, 80), id='b')
        mark_incomplete(a, 3, 4, note='逐件补录')
        mark_incomplete(b, 3, 4, note='统计期未结束')
        shared = sm.render_series_svg(validate(a, b), instance_id='shared')
        self.assertEqual(shared.count('class="series-incomplete-band"'), 1)
        self.assertEqual(shared.count('class="series-peak"'), 3)
        self.assertIn('完整期间峰值 4：2016、2017', shared)
        self.assertIn('数据不完整：统计期未结束', shared)
        self.assertIn('class="series-line series-tail"', shared)
        mark_incomplete(b, 2, note='另有缺项')
        staggered = sm.render_series_svg(validate(a, b), instance_id='staggered')
        self.assertNotIn('series-incomplete-band', staggered)
        self.assertIn('数据不完整：另有缺项', staggered)
        self.assertIn('stroke-dasharray="2 1"', staggered)
        gapped = series((1, 3, 6, 7), periods=('2015', '2016', '2018', '2020'))
        mark_incomplete(gapped, 2, 3)
        result = sm.render_series_svg(validate(gapped), instance_id='gapped-tail')
        self.assertNotIn('series-incomplete-band', result)

    def test_svg_unique_ids_usable_without_js_and_safe_html_escaping(self):
        hostile = '<script onload="go()">x</script>'
        item = series((1, 3, 2), id=hostile, direction_id=hostile, label=hostile, metric=hostile,
                      date_basis=hostile, summary=hostile)
        mark_incomplete(item, 2, note=hostile)
        normalized = validate(item)
        ids = []
        for prefix in ('hero', 'ch04', hostile):
            chart = sm.render_series_svg(normalized, instance_id=prefix, title=hostile, lag_note=hostile)
            self.assertNotIn('<script', chart)
            self.assertIn('&lt;script', chart)
            svg = ET.fromstring(chart)
            chart_ids = [el.attrib['id'] for el in svg.iter() if 'id' in el.attrib]
            ids.extend(chart_ids)
            self.assertTrue(set(svg.attrib['aria-labelledby'].split()) <= set(chart_ids))
            track = svg.find('.//svg:g[@class="series-track"]', _SVG)
            if track is None:
                self.fail('Missing escaped series track')
            self.assertEqual(track.attrib['data-series-id'], hostile)
        self.assertEqual(len(ids), len(set(ids)))
        table = sm.render_series_table(normalized[0], lambda evidence: f'<a href="#proof-E02">{evidence[0]}</a>')
        self.assertEqual(table.count('scope="col"'), 3)
        self.assertIn('class="table-wrap series-table"', table)
        self.assertIn('<a href="#proof-E02">E02</a>', table)
        self.assertIn('数据不完整：&lt;script', table)
        self.assertNotIn('<script', table)

    def test_track_styles_and_direction_highlight(self):
        items = [series(id=f'S{index}', label=f'序列 {index}', direction_id=f'D{index}') for index in range(8)]
        chart = sm.render_series_svg(validate(*items), instance_id='tracks', active_direction_id='D2', compact=True)
        svg = ET.fromstring(chart)
        paths = svg.findall('.//svg:path[@class="series-line"]', _SVG)
        self.assertEqual(len(paths), 8)
        self.assertEqual([node.attrib['stroke'] for node in paths[:6]], [style[0] for style in sm.TRACK_STYLES])
        self.assertEqual(len({node.attrib['stroke-dasharray'] for node in paths[:6]}), 6)
        self.assertEqual(paths[2].attrib['stroke-width'], '3.4')
        self.assertEqual(paths[1].attrib['stroke-width'], '2.1')
        self.assertEqual(len(svg.findall('.//svg:g[@class="series-legend"]', _SVG)), 8)


if __name__ == '__main__':
    unittest.main()
