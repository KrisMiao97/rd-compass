"""Synthetic behavioral regressions; these do not validate patent facts."""
import copy
import csv
import json
import re
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from render_report import render, render_legacy
from research_model import coverage, render_v2, write_bundle, check_bundle
from test_reader_contract import fixture as reader_fixture

def fixture():
    return json.loads((Path(__file__).resolve().parents[1]/'assets/report-data.v2.example.json').read_text(encoding='utf-8'))

def recommendation_fixture():
    data = fixture()
    data.update(schema_version=3, modes=['opportunity'])
    data.pop('opportunity', None)
    data.pop('judgment', None)
    data['recommendations'] = [{
        'direction_id': data['directions'][0]['id'],
        'evidence': [data['evidence'][0]['id']],
        'conditions': '同一壳体、维护位置和打开空间。',
        'comparator': {'name': '固定盖', 'mechanism': '从同一开口做日常维护。',
                       'basis_type': 'engineering_baseline'},
        'check': '观察两种安装方式能否允许取件。',
        'elimination': {'trigger': '无法在工作空间取出部件。', 'action': '保留固定盖设计。'},
    }]
    return data


def guided_fixture():
    data = recommendation_fixture()
    data.update(report_contract_version=2, reader_contract=reader_fixture(),
                cutoff='2026-11-14', cutoff_scope='前次资料截止；后次仅回查该机构。',
                beginner_context='拿走容器前，先把上面的盖打开。')
    data['directions'][0].update(mechanism_kind='moving', narrative=[
        dict(text='闭合时挡片压住容器。打开盖时挡片向上转，使容器可以抽出。',
             evidence=['E1'], stages=['initial', 'trigger', 'motion', 'result']),
        dict(text='放回容器后再合上盖，挡片压回原位。', evidence=['E1'], stages=['reset']),
    ])
    return data

class ResearchTests(unittest.TestCase):

    def test_report_contract_version_cannot_be_boolean(self):
        data = guided_fixture()
        data['report_contract_version'] = True
        with self.assertRaisesRegex(ValueError, 'report_contract_version'):
            render(data)

    def test_legacy_render_import_and_v2_signature_still_work(self):
        data = fixture()
        self.assertEqual(render_v2(data, legacy_renderer=render_legacy), render(data))

    def test_template_markers_in_user_text_survive(self):
        data = fixture()
        data['title'] = '__REPORT_DATA__'
        data['finding'] = '__REPORT_DATA__ </script>\u2028\u2029'
        output = render(data)
        self.assertIn('<title>__REPORT_DATA__</title>', output)
        self.assertIn('__REPORT_DATA__ &lt;/script&gt;', output)
        payload = output.split('<script id="report-data" type="application/json">', 1)[1].split('</script>', 1)[0]
        self.assertEqual(json.loads(payload), data)

    def test_reading_csv_defangs_formula_prefixes_without_mutating_data(self):
        for prefix in ('=', '+', '-', '@', ' \t\n='):
            data = fixture()
            scope = prefix + 'SAMPLE("test")'
            data['records'][0]['read_scope'] = scope
            with self.subTest(prefix=prefix), tempfile.TemporaryDirectory() as directory:
                folder = Path(directory)
                write_bundle(data, folder, render)
                with (folder / 'reading.csv').open(encoding='utf-8-sig', newline='') as csv_file:
                    rows = list(csv.reader(csv_file))
                self.assertEqual(rows[1][4], "'" + scope)
                persisted = json.loads((folder / 'research-data.json').read_text(encoding='utf-8'))
                self.assertEqual(persisted, data)
                self.assertEqual(data['records'][0]['read_scope'], scope)

    def test_guided_report_requires_closing_the_motion_cycle(self):
        data = guided_fixture()
        narrative = data['directions'][0]['narrative']
        narrative.pop()
        with self.assertRaisesRegex(ValueError, 'result and reset'):
            render(data)
        narrative.append(dict(text='放回后手动锁合。', stages=['reset']))
        with self.assertRaisesRegex(ValueError, 'action block needs stages and evidence'):
            render(data)

    def test_guided_report_distinguishes_cutoff_and_analysis_date(self):
        data = guided_fixture()
        rendered = render(data)
        self.assertIn('基础资料记录截至 2026-11-14', rendered)
        self.assertIn('分析记录日期：2026-11-16', rendered)
        self.assertLess(rendered.index(data['beginner_context']), rendered.index('研究发现：'))
        self.assertIn('<p>放回容器后再合上盖，挡片压回原位。</p>', rendered)
        del data['cutoff_scope']
        with self.assertRaisesRegex(ValueError, 'cutoff_scope'):
            render(data)
        data['reader_contract']['as_of'] = '2026-11-13'
        with self.assertRaisesRegex(ValueError, 'cannot precede'):
            render(data)

    def test_technology_order(self):
        result=render(fixture())
        self.assertLess(result.index('<section id="background"'),result.index('<section id="timeline"'))
        self.assertLess(result.index('<section id="existing"'),result.index('<section id="compare"'))
        self.assertNotIn('决策阶段：',result)
    def test_opportunity_order(self):
        data=fixture();data['modes']=['opportunity'];result=render(data)
        self.assertLess(result.index('<section id="background"'),result.index('<section id="existing"'))
        self.assertLess(result.index('<section id="existing"'),result.index('<section id="routes"'))
        self.assertLess(result.index('<section id="routes"'),result.index('<section id="compare"'))
    def test_static_without_timeline_or_candidates(self):
        data=fixture();data['timeline']=[];data['directions']=[];data['evidence'][0]['directions']=[]
        data['routes'][0]['mechanism']='静态隔热层安装在内外壳之间，不涉及动作触发或复位。'
        result=render(data);self.assertIn('静态隔热层',result)
        self.assertNotIn('<section id="timeline"',result);self.assertNotIn('<section id="compare"',result)
    def test_unknown_date(self):
        data=fixture();data['timeline'][0].update(date=None,date_type='unknown')
        self.assertIn('日期未知',render(data))
    def test_grant_without_a_version_allowed(self):
        data=fixture();data['timeline'][0]['date_type']='grant'
        self.assertIn('授权公告',render(data))
    def test_grant_not_earliest_disclosure(self):
        data=fixture();data['timeline'][0].update(date_type='grant',earliest_verified_disclosure=True)
        with self.assertRaises(ValueError):render(data)
    def test_missing_date_type(self):
        data=fixture();del data['timeline'][0]['date_type']
        with self.assertRaises(ValueError):render(data)
    def test_research_priority_without_measurements(self):
        data=fixture();data['directions'][0]['judgment_kind']='research_priority'
        self.assertIn('优先研究',render(data))
    def test_performance_needs_conditions_and_evidence(self):
        data=fixture();data['directions'][0]['judgment_kind']='performance_comparison'
        with self.assertRaises(ValueError):render(data)
        data['directions'][0].update(comparison_conditions='相同模拟条件',comparison_evidence=['E1'])
        self.assertIn('性能比较',render(data))
    def test_plan_requires_task_intent(self):
        data=fixture();data['plan']=[{'title':'对照观察','text':'同一工况比较，此处为合成计划。'}]
        with self.assertRaises(ValueError):render(data)
        data['plan_requested']=True;self.assertIn('<section id="plan"',render(data))
        del data['plan_requested'];data['modes']=['decision'];data['decision_context']='比较维护可达性，空间固定，成本未知。';self.assertIn('决策阶段：',render(data))

    def test_v2_shared_ids_preserve_references_and_details(self):
        data = fixture()
        before = 'E1'
        after = 'CN123456789A-claim2-e1'
        def replace_ids(value):
            if isinstance(value, list):
                return [replace_ids(item) for item in value]
            if isinstance(value, dict):
                return {key: replace_ids(item) for key, item in value.items()}
            return after if value == before else value
        data = replace_ids(data)
        result = render(data)
        self.assertIn('id="e-' + after + '"', result)
        self.assertIn('href="#e-' + after + '"', result)
        start = result.index('<details class="evidence-item" id="e-' + after + '"')
        self.assertIn('装配排障', result[start:result.index('</details>',start)])
        self.assertIn(after, json.loads(
            re.search(r'<script id="report-data" type="application/json">(.*?)</script>', result, re.S)[1]
        )['evidence'][0]['id'])

    def test_many_to_many_cards(self):
        data=fixture();data['evidence'][0]['record_ids']=['source1','source2']
        other=copy.deepcopy(data['evidence'][0]);other.update(id='E2',record_ids=['source1'])
        data['evidence'].append(other);render(data)
        self.assertEqual(coverage(data)['detailed_cards'],2)
        self.assertEqual(coverage(data)['records_linked_to_cards'],2)
    def test_reading_and_review_separate(self):
        counts=coverage(fixture())
        self.assertEqual(sum(counts['sample_reading'].values()),2)
        self.assertEqual(sum(counts['sample_review'].values()),2)
    def test_independent_review_requires_record(self):
        data=fixture();data['records'][0]['review']='independent'
        with self.assertRaises(ValueError):render(data)
    def test_invalid_record_and_route_links(self):
        data=fixture();data['evidence'][0]['record_ids']=['missing']
        with self.assertRaises(ValueError):render(data)
        data=fixture();data['directions'][0]['route_ids']=['missing']
        with self.assertRaises(ValueError):render(data)
    def test_multiple_source_positions(self):
        result=render(fixture());self.assertIn('清洗说明',result);self.assertIn('装配排障',result)
    def test_locations_stay_in_their_own_card(self):
        data=fixture();other=copy.deepcopy(data['evidence'][0]);other['id']='E2';other['documents'][0]['locations']=[]
        data['evidence'].append(other);result=render(data)
        start=result.index('<details class="evidence-item" id="e-E2"')
        self.assertNotIn('装配排障',result[start:result.index('</details>',start)])
    def test_timeline_document_matches_source(self):
        data=fixture();data['timeline'][0]['document_id']='OTHER'
        with self.assertRaises(ValueError):render(data)
    def test_decision_requires_goal_context(self):
        data=fixture();data['modes']=['decision']
        with self.assertRaises(ValueError):render(data)
    def test_bundle_update_and_stale_csv(self):
        with tempfile.TemporaryDirectory() as folder:
            data=fixture();write_bundle(data,folder,render);old=(Path(folder)/'reading.csv').read_bytes()
            data['records'][1].update(reading='targeted',read_scope='补读实施段，尚未完整阅读');data['data_version']='synthetic-2'
            write_bundle(data,folder,render);check_bundle(folder)
            self.assertIn('定点补读',(Path(folder)/'catalog.html').read_text(encoding='utf-8'))
            (Path(folder)/'reading.csv').write_bytes(old)
            with self.assertRaisesRegex(ValueError,'reading.csv'):check_bundle(folder)
    def test_invalid_input_preserves_bundle(self):
        with tempfile.TemporaryDirectory() as folder:
            write_bundle(fixture(),folder,render);before={p.name:p.read_bytes() for p in Path(folder).iterdir()}
            data=fixture();data['timeline'][0]['date_type']='invalid'
            with self.assertRaises(ValueError):write_bundle(data,folder,render)
            self.assertEqual(before,{p.name:p.read_bytes() for p in Path(folder).iterdir()})
    def test_text_is_escaped(self):
        data=fixture();data['routes'][0]['mechanism']='</script><script>alert(1)</script>'
        self.assertNotIn(data['routes'][0]['mechanism'],render(data))

    def test_current_report_links_summary_to_located_evidence_and_falsifier(self):
        data = recommendation_fixture()
        rendered = render(data)
        direction = data['directions'][0]['id']
        evidence = data['evidence'][0]['id']
        self.assertRegex(rendered, rf'<ul class="summary-recommendations"><li><a href="#r-{direction}">')
        panel = rendered.split(f'id="r-{direction}"', 1)[1].split('</article>', 1)[0]
        for text in [f'href="#e-{evidence}"', '同一壳体', '工程对照设定', '观察两种', '无法在工作空间取出', '保留固定盖']:
            self.assertIn(text, panel)
        card = rendered.split(f'id="e-{evidence}"', 1)[1].split('</details>', 1)[0]
        self.assertIn(data['evidence'][0]['location'], card)
        self.assertIn(data['evidence'][0]['documents'][0]['url'], card)

    def test_current_opportunity_cannot_omit_or_bypass_recommendations(self):
        data = recommendation_fixture()
        del data['recommendations']
        with self.assertRaisesRegex(ValueError, 'Provide recommendations'):
            render(data)
        data['judgment'] = '自由文字建议'
        with self.assertRaisesRegex(ValueError, 'free-text summary'):
            render(data)
        del data['judgment']
        data['recommendations'] = []
        self.assertIn('现有依据尚不足以提出首屏建议。', render(data))
        data['modes'] = ['technology']
        del data['recommendations']
        self.assertNotIn('<h2>研发建议</h2>', render(data))

    def test_current_recommendation_rejects_missing_and_unrelated_inputs(self):
        for key in ('conditions', 'comparator', 'check', 'elimination', 'evidence', 'direction_id'):
            with self.subTest(key=key):
                data = recommendation_fixture()
                del data['recommendations'][0][key]
                with self.assertRaises(ValueError):
                    render(data)
        data = recommendation_fixture()
        row = data['recommendations'][0]
        row['direction_id'] = 'D99'
        with self.assertRaisesRegex(ValueError, 'direction is unresolved'):
            render(data)
        data = recommendation_fixture()
        data['recommendations'][0]['evidence'] = ['E99']
        with self.assertRaisesRegex(ValueError, 'recommendation original evidence'):
            render(data)
        other = copy.deepcopy(data['evidence'][0])
        other.update(id='E99', directions=[data['directions'][0]['id']])
        data['evidence'].append(other)
        data['directions'][0]['reasoning'][1]['evidence'].append('E99')
        with self.assertRaisesRegex(ValueError, 'recommendation direction evidence'):
            render(data)
        data = recommendation_fixture()
        data['evidence'][0]['documents'] = []
        with self.assertRaisesRegex(ValueError, 'recommendation original evidence'):
            render(data)
        data = recommendation_fixture()
        data['recommendations'][0]['comparator']['basis_type'] = 'disclosure'
        with self.assertRaisesRegex(ValueError, 'Disclosed comparator needs'):
            render(data)


class BundleContracts(unittest.TestCase):
    def test_old_bundle_manifest_with_historical_chapters_stays_readable(self):
        import hashlib

        source = Path(__file__).resolve().parents[1] / 'assets/foresight/steam-oven.example.json'
        for schema, version in ((2, None), (3, None), (4, 1), (4, 2)):
            with self.subTest(schema=schema, version=version), tempfile.TemporaryDirectory() as directory:
                data = guided_fixture() if version is None else json.loads(source.read_text(encoding='utf-8'))
                data['schema_version'] = schema
                if version is not None:
                    data['foresight']['version'] = version
                folder = Path(directory)
                write_bundle(data, folder, render)
                data['reader_contract']['role_guides']['rd']['chapters'] = 's01'
                artifact = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
                digest = hashlib.sha256(artifact).hexdigest()
                (folder / 'research-data.json').write_bytes(artifact)
                path = folder / 'manifest.json'
                manifest = json.loads(path.read_text(encoding='utf-8'))
                manifest['files']['research-data.json'] = digest
                manifest['data_fingerprint'] = digest
                path.write_text(json.dumps(manifest), encoding='utf-8')
                check_bundle(folder)
                self.assertIn('<html', render(data))
                self.assertEqual((folder / 'research-data.json').read_bytes(), artifact)

    def test_public_kettle_method_case_remains_readable_in_normal_schemas(self):
        source = Path(__file__).resolve().parents[1] / 'references/kettle-method-case.json'
        for schema in (2, 3):
            data = json.loads(source.read_text(encoding='utf-8'))
            data['schema_version'] = schema
            if schema == 3:
                # The old case's free-text overview is valid only in Schema 2.
                data.pop('opportunity', None)
                data.pop('judgment', None)
                data['recommendations'] = []
            with self.subTest(schema=schema), tempfile.TemporaryDirectory() as directory:
                write_bundle(data, directory, render)
                check_bundle(directory)
                report = (Path(directory) / 'report.html').read_text(encoding='utf-8')
                self.assertIn('id="scenarios"', report)
                self.assertIn('id="scenario-S1"', report)
                cell = data['method_support']['comparison']['cells'][0]
                cell['status'] = {}
                with self.assertRaisesRegex(ValueError, r'method_support\.comparison\.cells\[0\]\.status:'):
                    render(data)

    def test_explicit_null_research_check_fails_before_writing_or_diagnosing(self):
        import subprocess
        from importlib import import_module

        validate = import_module('render_report').validate
        skill = Path(__file__).resolve().parents[1]
        source = skill / 'references/kettle-method-case.json'
        error = r'^method_support\.research_check: Expected object$'
        for schema in (2, 3):
            data = json.loads(source.read_text(encoding='utf-8'))
            data['schema_version'] = schema
            if schema == 3:
                data.pop('opportunity', None)
                data.pop('judgment', None)
                data['recommendations'] = []
            support = data['method_support']
            support.pop('research_check', None)
            with self.subTest(schema=schema), tempfile.TemporaryDirectory() as directory:
                folder = Path(directory)
                bundle = folder / 'bundle'
                validate(data)
                write_bundle(data, bundle, render)
                previous = {p.name: p.read_bytes() for p in bundle.iterdir()}
                support['research_check'] = None
                for entry in (validate, render):
                    with self.assertRaisesRegex(ValueError, error):
                        entry(data)
                with self.assertRaisesRegex(ValueError, error):
                    write_bundle(data, bundle, render)
                self.assertEqual({p.name: p.read_bytes() for p in bundle.iterdir()}, previous)

                fixture_path = folder / 'input.json'
                fixture_path.write_text(json.dumps(data), encoding='utf-8')
                result = subprocess.run(
                    [sys.executable, '-B', str(skill / 'scripts/render_report.py'),
                     str(fixture_path), '--diagnose-legacy'],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn('method_support.research_check: Expected object', result.stderr)
                self.assertNotIn('Traceback', result.stderr)

    def test_renderer_is_called_once_and_receives_only_declared_keywords(self):
        data = fixture()
        calls = []

        def single(value):
            calls.append(value)
            return '<html></html>'

        def failing(value):
            calls.append(value)
            raise TypeError('renderer raised internally')

        def bundle(value, *, bundle_mode=False):
            calls.append((value, bundle_mode))
            return '<html></html>'

        with tempfile.TemporaryDirectory() as folder:
            write_bundle(data, folder, single)
            self.assertEqual(calls, [data])
            with self.assertRaisesRegex(TypeError, 'raised internally'):
                write_bundle(data, folder, failing)
            self.assertEqual(calls, [data, data])
            check_bundle(folder)
            write_bundle(data, folder, bundle)
            self.assertEqual(calls[-1], (data, True))

    def test_target_conflict_preflight_leaves_existing_report(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            existing = folder / 'report.html'
            existing.write_bytes(b'previous report')
            unrelated = folder / 'catalog.html'
            unrelated.mkdir()
            (unrelated / 'notes.txt').write_bytes(b'research notes')
            with self.assertRaisesRegex(ValueError, 'catalog.html'):
                write_bundle(fixture(), folder, render)
            self.assertEqual(existing.read_bytes(), b'previous report')
            self.assertEqual((unrelated / 'notes.txt').read_bytes(), b'research notes')
            self.assertEqual({p.name for p in folder.iterdir()}, {'report.html', 'catalog.html'})

    def test_catalog_preserves_record_ids_plain_text_and_csv_shape(self):
        data = fixture()
        record = data['records'][0]
        record.update(title='公开示例 <标题>', source_url='https://example.org/record?x=1&y=2', read_scope=' =1+1')
        template = data['evidence'][0]
        identifiers = ('E02', 'E2', '参数表', '引用,"核对"')
        for eid in identifiers:
            data['evidence'].append(dict(template, id=eid, record_ids=[record['id']]))
        data['records'][1]['source_url'] = 'https://reader:masked@example.org/old'
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            write_bundle(data, folder, render)
            catalog = (folder / 'catalog.html').read_text(encoding='utf-8')
            main = (folder / 'report.html').read_text(encoding='utf-8')
            self.assertIn('href="./report.html#catalog"', catalog)
            self.assertIn('公开示例 &lt;标题&gt;', catalog)
            self.assertIn('href="https://example.org/record?x=1&amp;y=2" target="_blank" rel="noopener noreferrer"', catalog)
            self.assertIn('class="screen-only legacy-source">https://reader:masked@example.org/old', catalog)
            self.assertNotIn('href="https://reader:', catalog)
            for eid in identifiers:
                suffix = eid if eid in ('E02','E2') else '~' + eid.encode('utf-8').hex()
                self.assertIn(f'href="./report.html#e-{suffix}"', catalog)
                self.assertIn(f'href="#e-{suffix}"', main)
                self.assertNotIn(f'href="./report.html#proof-{suffix}"', catalog)
            with (folder / 'reading.csv').open(encoding='utf-8-sig', newline='') as stream:
                rows = list(csv.reader(stream))
            self.assertTrue(all(len(row) == 8 for row in rows))
            self.assertEqual(rows[1][4], "' =1+1")
            self.assertIn('引用,"核对"', rows[1][6])
            self.assertNotIn(record['title'], str(rows))

    def test_bundle_is_stable_across_key_order_and_json_roundtrip(self):
        def reversed_keys(value):
            if isinstance(value, dict):
                return {k: reversed_keys(v) for k, v in reversed(tuple(value.items()))}
            if isinstance(value, list):
                return [reversed_keys(item) for item in value]
            return value

        def artifacts(folder):
            return {path.name: path.read_bytes() for path in folder.iterdir()}

        assets = Path(__file__).resolve().parents[1] / 'assets' / 'foresight'
        v2 = json.loads((assets / 'steam-oven.example.json').read_text(encoding='utf-8'))
        v1 = copy.deepcopy(v2)
        v1['foresight']['version'] = 1
        v3 = json.loads((assets / 'steam-oven.v3.example.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as directory:
            first, second = Path(directory) / 'a', Path(directory) / 'b'
            for sample in (fixture(), guided_fixture(), v1, v2, v3):
                with self.subTest(schema=sample['schema_version'], foresight=sample.get('foresight', {}).get('version')):
                    baseline = copy.deepcopy(sample)
                    write_bundle(sample, first, render)
                    baseline_files = artifacts(first)
                    self.assertEqual(sample, baseline)
                    variants = [reversed_keys(sample), json.loads(baseline_files['research-data.json'])]
                    if sample is v3:
                        guides = v3['reader_contract']['role_guides']
                        order = ('management', 'rd', 'ip')
                        for index in range(3):
                            for keys in (order[index:] + order[:index], (order[index:] + order[:index])[::-1]):
                                variant = copy.deepcopy(v3)
                                variant['reader_contract']['role_guides'] = {role: guides[role] for role in keys}
                                variants.append(variant)
                    for variant in variants:
                        write_bundle(variant, second, render)
                        check_bundle(second)
                        self.assertEqual(baseline_files, artifacts(second))

if __name__=='__main__':unittest.main()
