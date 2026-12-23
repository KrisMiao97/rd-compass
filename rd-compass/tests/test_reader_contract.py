"""Contract safety tests use synthetic evidence, not patent-effect assertions."""
import copy
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import reader_contract as rc

def fixture():
    return {'version':1,'purpose':'解释机构','scope':'仅一件文献','as_of':'2026-11-16',
        'primary_role':'rd','common_boundary':'目标效果未验证',
        'market_search':{'permission':'not_requested','performed':False,'statement':'未开展市场搜索'},
        'role_guides':{'rd':{'question':'如何动作','answer':'沿导向移动','focus':'阅读原文','evidence_ids':['E1']}},
        'questions':[{'id':'Q1','question':'如何工作','answer':'沿导向移动','boundary':'仅结构记载','status':'answered','evidence_ids':['E1']}]}

class ReaderContractTests(unittest.TestCase):

    def test_version_and_iso_as_of_are_validated(self):
        data = fixture()
        for value in (True, 1.0):
            data['version'] = value
            with self.subTest(version=value), self.assertRaisesRegex(ValueError, 'version'):
                rc.validate(data, {'E1'})
        data['version'] = 1
        for value in ('2025-02-29', '2026-11', 'November 16, 2026'):
            data['as_of'] = value
            with self.subTest(as_of=value), self.assertRaisesRegex(ValueError, 'as_of'):
                rc.validate(data, {'E1'})

    def test_no_market_confirmation_blocks_performed_search(self):
        d=fixture();d['market_search']['performed']=True
        with self.assertRaisesRegex(ValueError,'confirmation'):rc.validate(d,['E1'])
    def test_approval_needs_scope_and_user_record(self):
        d=fixture();d['market_search']['permission']='approved'
        with self.assertRaises(ValueError):rc.validate(d,['E1'])
        d['market_search'].update(confirmation='user message 1',scope={k:'明确范围' for k in ('question','objects','regions','period','sources','depth')},performed=True)
        rc.validate(d,['E1'])
    def test_cannot_drop_promised_question_without_confirmation(self):
        d=fixture();d['questions'][0]['status']='scope_changed'
        with self.assertRaisesRegex(ValueError,'user_confirmation'):rc.validate(d,['E1'])
    def test_unknown_original_evidence_is_rejected(self):
        d=fixture();d['role_guides']['rd']['evidence_ids']=['invented']
        with self.assertRaisesRegex(ValueError,'unknown evidence'):rc.validate(d,['E1'])
    def test_patent_alone_does_not_support_adoption_stage(self):
        d=fixture();d['assessments']=[dict(kind='lifecycle',status='supported',subject='滤网',conclusion='增长',reasoning='数量增加',boundary='样本',review_trigger='新资料',evidence_ids=['E1'],comparison_basis='早期样本',alternative_explanation='重复申请')]
        with self.assertRaisesRegex(ValueError,'external evidence'):rc.validate(d,['E1'])
        d['assessments'][0].update(status='undetermined',conclusion='阶段未定')
        rc.validate(d,['E1'])
    def test_reading_steps_survive_and_are_escaped(self):
        result=rc.blocks_html([{'heading':'动作','text':'部件位置','steps':['压回','<script>not executable</script>']}])
        self.assertIn('<ol',result);self.assertIn('&lt;script&gt;',result);self.assertNotIn('<script>',result)
    def test_all_roles_share_visible_boundary(self):
        d=fixture();d['role_guides']['ip']=copy.deepcopy(d['role_guides']['rd'])
        rc.validate(d,['E1']);result=rc.render(d)
        self.assertEqual(result.count('目标效果未验证'),1)
        self.assertLess(result.index('目标效果未验证'),result.index('data-reader-guide'))

    def test_many_source_links_fold_without_hiding_boundary(self):
        d=fixture();d['role_guides']['rd']['evidence_ids']=['E1','E2','E3','E4']
        rc.validate(d,['E1','E2','E3','E4']);result=rc.render(d)
        self.assertIn('<details class="reader-source-list">',result)
        self.assertNotIn('<details class="reader-source-list" open',result)
        self.assertLess(result.index('reader-boundary'),result.index('reader-source-list'))
        self.assertEqual(result.count('data-reader-source='),4)


    def test_role_order_is_identical_across_key_permutations(self):
        from itertools import permutations

        d = fixture()
        registered = ('management', 'rd', 'ip')
        guides = {role: copy.deepcopy(d['role_guides']['rd']) for role in registered}
        for role, guide in guides.items():
            guide['question'] = role
        for subset in (registered, ('rd', 'ip'), ('management', 'ip'), ('ip',)):
            for primary in subset:
                d['primary_role'] = primary
                expected = (primary,) + tuple(role for role in subset if role != primary)
                d['role_guides'] = {role: guides[role] for role in expected}
                canonical = rc.render(d).encode('utf-8')
                for ordering in permutations(subset):
                    with self.subTest(primary=primary, ordering=ordering):
                        d['role_guides'] = {role: guides[role] for role in ordering}
                        rc.validate(d, {'E1'})
                        self.assertEqual(rc.ordered_roles(d['role_guides'], primary), expected)
                        self.assertEqual(rc.render(d).encode('utf-8'), canonical)
                html = canonical.decode('utf-8')
                for attribute in ('data-guide-role', 'data-reader-guide'):
                    positions = [html.index(f'{attribute}="{role}"') for role in expected]
                    self.assertEqual(positions, sorted(positions))
                self.assertIn(f'data-guide-role="{primary}" aria-pressed="true"', html)
                self.assertNotIn(f'data-reader-guide="{primary}" hidden', html)
                for role in expected[1:]:
                    self.assertIn(f'data-guide-role="{role}" aria-pressed="false"', html)
                    self.assertIn(f'data-reader-guide="{role}" hidden', html)

    def test_ordering_ignores_unregistered_roles_without_relaxing_validation(self):
        d = fixture()
        d['role_guides']['invented'] = d['role_guides']['rd']
        self.assertEqual(rc.ordered_roles(d['role_guides'], 'invented'), ('rd',))
        self.assertEqual(rc.ordered_roles(d['role_guides']), ('rd',))
        with self.assertRaisesRegex(ValueError, 'primary role'):
            rc.validate(d, {'E1'})

    def test_legacy_input_can_ignore_untyped_chapters(self):
        data = fixture()
        data['role_guides']['rd']['chapters'] = 's01'
        rc.validate(data, {'E1'}, validate_chapters=False)
        self.assertEqual(data['role_guides']['rd']['chapters'], 's01')
        with self.assertRaisesRegex(ValueError, 'chapters'):
            rc.validate(data, {'E1'})

    def test_optional_chapters_are_validated_without_changing_legacy_rendering(self):
        d = fixture()
        guide = d['role_guides']['rd']
        rc.validate(d, {'E1'})
        legacy_html = rc.render(d)
        guide['chapters'] = ['s03', 'macro_trends', 's01']
        rc.validate(d, {'E1'})
        self.assertEqual(rc.render(d), legacy_html)
        self.assertEqual(guide['chapters'], ['s03', 'macro_trends', 's01'])
        for bad in (None, [], 's01', ['  '], ['s01', 's01'], ['s01', 3], [{}]):
            with self.subTest(chapters=bad), self.assertRaisesRegex(
                ValueError, r'role_guides\.rd\.chapters',
            ):
                guide['chapters'] = bad
                rc.validate(d, {'E1'})

if __name__=='__main__':unittest.main()
