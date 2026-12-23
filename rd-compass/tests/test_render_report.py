"""Check report integrity and portable input handling; not patent fact validation."""
from base64 import b64encode
import copy
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from render_report import render, validate, validate_legacy, write_report

def fixture(count=1):
    return {'schema_version':1,'title':'测试报告','cutoff':'2026-11-10',
            'finding':'测试数据，无研究结论','opportunity':'未验证的产品机会',
            'judgment':'保留条件判断','boundary':'仅用于格式测试',
            'directions':[{'id':f'D{i+1}','name':f'方向{i+1}','benefit':'可能能力','tradeoff':'代价',
                           'judgment':'条件取舍','evidence_state':'待复核','decision_state':'探索',
                           'reasoning':[{'title':'具体判断','text':'原文与推断分别说明','evidence':['E1']} for _ in range(5)],
                           'conditions':[{'if':'出现条件','then':'改变判断'}]} for i in range(count)],
            'evidence':[{'id':'E1','title':'原始资料','summary':'结构披露','source_role':'直接披露','in_sample':False,
                         'location':'第 1 页','disclosure':'具体结构','limitation':'尚无实测',
                         'documents':[{'number':'文件 1','url':'https://example.org/source'}]}]}

class ReportTests(unittest.TestCase):

    def test_schema_version_must_be_an_actual_integer(self):
        for value in (True, False, 1.0, 2.0, 3.0, 4.0):
            data = fixture()
            data['schema_version'] = value
            for entry in (validate_legacy, validate, render):
                with self.subTest(version=value, entry=entry.__name__), self.assertRaisesRegex(ValueError, 'schema_version'):
                    entry(data)

    def test_legacy_missing_or_invalid_document_fields(self):
        for doc in ({'url': 'https://example.org'}, {'number': 'E1'}, {'number': ' ', 'url': 'https://example.org'},
                    {'number': 'E1', 'url': 123}, 'not an object'):
            data = fixture()
            data['evidence'][0]['documents'] = [doc]
            with self.subTest(doc=doc), self.assertRaises(ValueError):
                validate_legacy(data)
        for key in ('directions', 'evidence'):
            data = fixture()
            data[key] = ['not an object']
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_legacy(data)

    def test_legacy_embedded_images_validate_type_and_base64(self):
        data = fixture()
        direction = data['directions'][0]
        direction['caption'] = '附图'
        png = b64encode(b'\x89PNG\r\n\x1a\n').decode('ascii')
        direction['figure'] = 'data:image/png;base64,' + png[:4] + '\n' + png[4:]
        validate_legacy(data)
        for value in ('AA===', 'A===', 'AA==AA==', '%41%41==', 'AA\u00a0==', 'AA', 'AA=='):
            direction['figure'] = 'data:image/png;base64,' + value
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_legacy(data)

    def test_legacy_svg_rejects_active_content_and_accepts_static_img(self):
        data = fixture()
        direction = data['directions'][0]
        direction['caption'] = '附图'

        def embed(text, encoding='utf-8'):
            return 'data:image/svg+xml;base64,' + b64encode(text.encode(encoding)).decode('ascii')

        direction['figure'] = embed('<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0"/></svg>')
        self.assertIn('<img src="' + direction['figure'] + '"', render(data))
        for svg, encoding in (
            ('<svg><script/></svg>', 'utf-8'),
            ('<svg xmlns:s="http://www.w3.org/2000/svg"><s:script/></svg>', 'utf-16'),
            ('<svg ONLOAD ="alert(1)"/>', 'utf-8'),
            ('<svg><a href="&#106;avascript:alert(1)"/></svg>', 'utf-8'),
            ('<!DOCTYPE svg [<!ENTITY e "data">]><svg>&e;</svg>', 'utf-8'),
        ):
            direction['figure'] = embed(svg, encoding)
            with self.subTest(svg=svg), self.assertRaisesRegex(ValueError, 'SVG'):
                validate_legacy(data)

    def test_each_script_imports_in_a_fresh_interpreter(self):
        scripts = Path(__file__).resolve().parents[1] / 'scripts'
        for module in sorted(scripts.glob('*.py')):
            with self.subTest(module=module.stem):
                code = (
                    'import importlib, sys; '
                    'sys.path.insert(0, sys.argv[1]); '
                    'module = importlib.import_module(sys.argv[2]); '
                    'assert module.__file__ == sys.argv[3]'
                )
                result = subprocess.run(
                    [sys.executable, '-I', '-B', '-c', code, str(scripts), module.stem, str(module)],
                    capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_variable_direction_counts(self):
        for n in [0,1,5]:
            with self.subTest(n=n):
                output=render(fixture(n))
                self.assertEqual(output.count('<article class="route"'),n)
                self.assertEqual(output.count('class="step-role"'),n*5)
    def test_empty_evidence_is_explicit(self):
        data=fixture(0);data['evidence']=[]
        self.assertIn('0 个条目',render(data))
    def test_duplicate_ids_rejected(self):
        data=fixture();data['evidence'].append(copy.deepcopy(data['evidence'][0]))
        with self.assertRaises(ValueError):render(data)

    def test_evidence_ids_keep_exact_values_and_safe_anchors(self):
        data = fixture()
        data['evidence'][0]['id'] = 'E02'
        other = copy.deepcopy(data['evidence'][0])
        other['id'] = 'E2'
        special = copy.deepcopy(other)
        special['id'] = '证据 A/1#"'
        data['evidence'].extend([other, special])
        for step in data['directions'][0]['reasoning']:
            step['evidence'] = ['E02', 'E2', special['id']]
        output = render(data)
        self.assertIn('id="e-E02"', output)
        self.assertIn('href="#e-E02"', output)
        self.assertIn('id="e-E2"', output)
        anchor = '~' + special['id'].encode('utf-8').hex()
        self.assertIn('id="e-' + anchor + '"', output)
        self.assertIn('href="#e-' + anchor + '"', output)
        self.assertIn('证据 A/1#&quot;', output)
        payload = re.search(r'<script id="report-data" type="application/json">(.*?)</script>', output, re.S)[1]
        self.assertEqual([e['id'] for e in json.loads(payload)['evidence']], ['E02', 'E2', special['id']])

    def test_evidence_ids_reject_duplicate_and_empty(self):
        for identifier in ['', ' ', 'E02']:
            data = fixture()
            data['evidence'][0]['id'] = 'E02'
            other = copy.deepcopy(data['evidence'][0])
            other['id'] = identifier
            data['evidence'].append(other)
            for step in data['directions'][0]['reasoning']:
                step['evidence'] = ['E02']
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                render(data)

    def test_direction_ids_still_require_original_number_format(self):
        data = fixture()
        data['directions'][0]['id'] = 'D01'
        with self.assertRaises(ValueError):
            render(data)

    def test_unresolved_evidence_rejected(self):
        data=fixture();data['directions'][0]['reasoning'][0]['evidence']=['E99']
        with self.assertRaises(ValueError):render(data)
    def test_incomplete_reasoning_rejected(self):
        data=fixture();data['directions'][0]['reasoning'].pop()
        with self.assertRaises(ValueError):render(data)
    def test_missing_condition_rejected(self):
        data=fixture();data['directions'][0]['conditions']=[]
        with self.assertRaises(ValueError):render(data)
    def test_bad_date_and_time_order_rejected(self):
        data=fixture();data['cutoff']='2026-02-30'
        with self.assertRaises(ValueError):render(data)
        data=fixture();data['timeline']=[{'date':d,'title':'节点','change':'结构变化','evidence':['E1']} for d in ['2026-11-10','2026-11-09']]
        with self.assertRaises(ValueError):render(data)
    def test_unsafe_source_links_rejected(self):
        for url in ['javascript:alert(1)','file:///secret','data:text/html,test']:
            data=fixture();data['evidence'][0]['documents'][0]['url']=url
            with self.assertRaises(ValueError):render(data)
    def test_external_figure_rejected(self):
        data=fixture();data['directions'][0]['figure']='https://example.org/image.png'
        with self.assertRaises(ValueError):render(data)
    def test_text_cannot_close_data_script(self):
        data=fixture();data['finding']='</script><script>alert("x")</script>'
        output=render(data)
        self.assertNotIn(data['finding'],output)
        payload=re.search(r'<script id="report-data" type="application/json">(.*?)</script>',output,re.S)[1]
        self.assertEqual(json.loads(payload)['finding'],data['finding'])
    def test_invalid_input_preserves_previous_report(self):
        with tempfile.TemporaryDirectory() as folder:
            output=Path(folder)/'report.html';output.write_text('previous',encoding='utf-8')
            data=fixture();data['evidence']=[]
            with self.assertRaises(ValueError):write_report(data,output)
            self.assertEqual(output.read_text(encoding='utf-8'),'previous')
            write_report(fixture(),output)
            self.assertIn('测试报告',output.read_text(encoding='utf-8'))
            self.assertEqual(len(list(Path(folder).iterdir())),1)


class ReportModeTests(unittest.TestCase):
    def test_real_cli_single_bundle_and_check_bundle(self):
        root = Path(__file__).resolve().parents[1]
        fixture_path = root / 'assets/foresight/steam-oven.v3.example.json'
        cli = [sys.executable, '-B', str(root / 'scripts/render_report.py')]
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            single = folder / 'single.html'
            bundle = folder / 'bundle'
            subprocess.run([*cli, str(fixture_path), '--output', str(single)], check=True, capture_output=True)
            subprocess.run([*cli, str(fixture_path), '--bundle', str(bundle)], check=True, capture_output=True)
            subprocess.run([*cli, '--check-bundle', str(bundle)], check=True, capture_output=True)
            self.assertNotIn('href="./catalog.html"', single.read_text(encoding='utf-8'))
            self.assertIn('href="./catalog.html"', (bundle / 'report.html').read_text(encoding='utf-8'))
            catalog = (bundle / 'catalog.html').read_text(encoding='utf-8')
            for suffix in ('E02', 'E2', '~' + '参数表'.encode().hex()):
                self.assertIn(f'href="./report.html#proof-{suffix}"', catalog)
            self.assertNotIn('href="./report.html#e-', catalog)

if __name__=='__main__':unittest.main()
