"""Behavioral checks for research links; synthetic data do not verify patent facts."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from render_report import render, write_report
from research_model import write_bundle, check_bundle

ROOT = Path(__file__).resolve().parents[1]
def fixture():
    return json.loads((ROOT/'assets/report-data.methods.example.json').read_text(encoding='utf-8'))

class MethodTests(unittest.TestCase):

    def test_optional_fields_distinguish_absence_from_invalid_values(self):
        from importlib import import_module

        validate_support = import_module('method_support').validate_support
        for field, kind in (('research_check', 'object'), ('opportunities', 'list'),
                            ('evidence_actions', 'list'), ('method_notes', 'list')):
            for value in (None, 'invalid', 1, [] if kind == 'object' else {}):
                with self.subTest(field=field, value=value):
                    data = fixture()
                    data['method_support'][field] = value
                    with self.assertRaisesRegex(ValueError, rf'^method_support\.{field}: Expected {kind}$'):
                        validate_support(data)
        data = fixture()
        data['method_support'] = {'version': 1, 'comparison': None}
        validate_support(data)
        self.assertNotIn('id="scenarios"', render(data))

    def test_malformed_method_fields_report_exact_paths_in_direct_calls(self):
        from importlib import import_module

        validate_support = import_module('method_support').validate_support
        cases = (
            (('method_support', 'comparison', 'cells', 0, 'status'), []),
            (('method_support', 'comparison', 'cells', 0, 'basis_type'), []),
            (('method_support', 'comparison', 'criteria', 0, 'kind'), []),
            (('method_support', 'comparison', 'criteria', 0, 'id'), {}),
            (('method_support', 'comparison', 'scenarios', 0, 'uncertainty_ids', 0), False),
            (('method_support', 'comparison', 'cells', 0), []),
            (('method_support', 'comparison', 'cells'), {}),
            (('method_support', 'evidence_actions', 0, 'status'), False),
            (('method_support', 'evidence_actions', 0, 'attempts'), 1),
            (('method_support', 'evidence_actions', 0, 'direction_ids'), 'D1'),
            (('method_support', 'evidence_actions', 0, 'direction_ids', 0), {}),
            (('method_support', 'evidence_actions', 0, 'outcomes', 0, 'id'), True),
            (('method_support', 'opportunities', 0, 'capability'), 12),
            (('method_support', 'method_notes', 0, 'method'), []),
            (('method_support', 'research_check'), []),
            (('directions', 0, 'id'), {}),
            (('evidence', 0), []),
            (('modes', 0), True),
        )
        for keys, invalid in cases:
            data = fixture()
            parent = data
            for key in keys[:-1]:
                parent = parent[key]
            parent[keys[-1]] = invalid
            path = ''.join(f'[{key}]' if isinstance(key, int) else '.' + key for key in keys).lstrip('.')
            with self.subTest(path=path):
                with self.assertRaises(ValueError) as error:
                    validate_support(data)
                self.assertIn(path + ':', str(error.exception))

    def test_completed_result_and_research_check_reject_nonstring_fields(self):
        from importlib import import_module

        validate_support = import_module('method_support').validate_support
        data = fixture()
        support = data['method_support']
        action = support['evidence_actions'][0]
        action.update(status='completed', result={
            'observed': '样例结果', 'decision_change': '保留', 'update_note': '复查摘要', 'evidence': ['E1'],
            'outcome_id': [],
        })
        with self.assertRaisesRegex(ValueError, r'method_support\.evidence_actions\[0\]\.result\.outcome_id'):
            validate_support(data)
        action['result']['outcome_id'] = 'inconclusive'
        support['research_check'] = {'status': {}, 'data_version': data['data_version'],
                                     'content_review': '已核对', 'reading_review': '已核对'}
        with self.assertRaisesRegex(ValueError, r'method_support\.research_check\.status'):
            validate_support(data)
        support['research_check']['status'] = 'ready'
        validate_support(data)

    def test_method_version_cannot_be_boolean_or_float(self):
        data = fixture()
        for value in (True, 1.0):
            data['method_support']['version'] = value
            with self.subTest(version=value), self.assertRaisesRegex(ValueError, 'method_support.version'):
                render(data)

    def test_old_reports_do_not_gain_claimed_methods(self):
        data=fixture();del data['method_support']
        result=render(data)
        self.assertNotIn('id="scenarios"', result)
        self.assertNotIn('id="opportunities"', result)

    def test_views_are_connected_and_complete(self):
        result=render(fixture())
        for key in ['op-O1','r-D1','scenario-S1','scenario-S2','criterion-C1','action-A1']:
            self.assertIn('id="'+key+'"', result)
        self.assertIn('尚不能判断', result)
        self.assertIn('仍不能区分时', result)

    def test_evidence_action_can_stand_without_comparison(self):
        data=fixture();support=data['method_support'];support['comparison']=None
        support['evidence_actions'][0]['scenario_ids']=[]
        support['evidence_actions'][0]['criterion_ids']=[]
        result=render(data)
        self.assertIn('id="action-A1"', result)
        self.assertNotIn('id="scenarios"', result)

    def test_missing_or_duplicate_cell_rejected(self):
        for duplicate in [False,True]:
            data=fixture();cells=data['method_support']['comparison']['cells']
            if duplicate: cells.append(copy.deepcopy(cells[0]))
            else: cells.pop()
            with self.assertRaises(ValueError): render(data)

    def test_unknown_cannot_assert_meets(self):
        data=fixture();cell=data['method_support']['comparison']['cells'][1]
        cell.update(status='meets',basis_type='unknown')
        with self.assertRaisesRegex(ValueError,'Unknown basis'): render(data)

    def test_measured_claim_needs_source(self):
        data=fixture();cell=data['method_support']['comparison']['cells'][0]
        cell.update(basis_type='measurement',evidence=[])
        with self.assertRaises(ValueError): render(data)

    def test_observed_need_requires_distinct_source_reference(self):
        data=fixture();op=data['method_support']['opportunities'][0]
        op['need_state']='observed'
        with self.assertRaises(ValueError): render(data)
        op['need_evidence']=['E1'];render(data) # Semantic fitness still needs content review.

    def test_broken_links_rejected_across_views(self):
        for key in ['direction_ids','opportunity_ids','scenario_ids','criterion_ids','evidence']:
            data=fixture();data['method_support']['evidence_actions'][0][key]=['missing']
            with self.subTest(key=key),self.assertRaises(ValueError): render(data)

    def test_real_tests_require_task_intent(self):
        data=fixture();data['method_support']['evidence_actions'][0]['kind']='test'
        with self.assertRaises(ValueError): render(data)
        data['plan_requested']=True;render(data)

    def test_doe_is_not_silently_enabled(self):
        data=fixture();data['method_support']['method_notes'][0]['method']='doe'
        with self.assertRaises(ValueError): render(data)

    def test_action_requires_contrasting_outcomes(self):
        data=fixture();data['method_support']['evidence_actions'][0]['outcomes'].pop()
        with self.assertRaises(ValueError): render(data)

    def test_completed_action_requires_actual_result(self):
        data=fixture();a=data['method_support']['evidence_actions'][0];a['status']='completed'
        with self.assertRaises(ValueError): render(data)
        a['result']=dict(observed='合成记录证实可取出空间。',decision_change='保持候选。',update_note='合成示例关联内容已回查。',evidence=['E1'],outcome_id='B1')
        self.assertIn('合成记录证实可取出空间。',render(data))
        a['result']['outcome_id']='wrong'
        with self.assertRaises(ValueError): render(data)
        a['result']['outcome_id']='inconclusive';render(data)
        a['status']='proposed'
        with self.assertRaises(ValueError): render(data)

    def test_user_content_escaped_in_each_view(self):
        data=fixture();bad='</script><img src=x onerror=alert(1)>'
        s=data['method_support'];s['opportunities'][0]['need']=bad
        s['comparison']['scenarios'][0]['judgment']=bad
        s['evidence_actions'][0]['outcomes'][0]['decision_change']=bad
        s['method_notes'][0]['result']=bad
        result=render(data);self.assertNotIn(bad,result);self.assertIn('&lt;img',result)

    def test_bad_support_preserves_existing_output(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'report.html';write_report(fixture(),path);before=path.read_bytes()
            data=fixture();data['method_support']['comparison']['cells'].pop()
            with self.assertRaises(ValueError): write_report(data,path)
            self.assertEqual(before,path.read_bytes())

    def test_case_bundle_retains_links_and_rejects_stale_artifacts(self):
        data=json.loads((ROOT/'references/kettle-method-case.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as folder:
            write_bundle(data,folder,render);check_bundle(folder)
            saved=json.loads((Path(folder)/'research-data.json').read_text(encoding='utf-8'))
            self.assertEqual(data['method_support'],saved['method_support'])
            path=Path(folder)/'report.html';path.write_text('stale',encoding='utf-8')
            with self.assertRaises(ValueError):check_bundle(folder)

if __name__=='__main__':unittest.main()
