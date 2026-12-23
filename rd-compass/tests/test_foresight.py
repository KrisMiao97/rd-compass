import copy
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from foresight_report import counts, export_template, window
from render_report import render, validate
from research_model import check_bundle, write_bundle


class FutureStudy(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / 'assets/foresight/steam-oven.example.json').read_text(encoding='utf8'))
        self.study = self.data['foresight']
        self.review = self.study['direction_reviews'][0]
        self.member = self.review['members'][0]

    def invalid(self, pattern):
        with self.assertRaisesRegex(ValueError, pattern):
            validate(self.data)

    def test_roadmap_month_bounds_include_first_and_last_days(self):
        for bounds, as_of, expected in (
            ({'from': '2024-02'}, date(2024, 1, 31), '未来观察窗口'),
            ({'from': '2024-02'}, date(2024, 2, 1), '当前或开放窗口'),
            ({'to': '2024-02'}, date(2024, 2, 29), '当前或开放窗口'),
            ({'to': '2024-02'}, date(2024, 3, 1), '观察窗口已过，请复核'),
            ({'from': '2025-02-28', 'to': '2025-02'}, date(2025, 2, 28), '当前或开放窗口'),
            ({'from': '2024-12', 'to': '2025-01'}, date(2025, 1, 31), '当前或开放窗口'),
        ):
            with self.subTest(bounds=bounds, as_of=as_of):
                self.assertEqual(window(bounds, as_of), expected)
        for bounds in ({'from': '2025-02-29'}, {'to': '2025-13'}, {'from': '0000-02'},
                       {'from': '2025-03', 'to': '2025-02'}):
            with self.subTest(bounds=bounds), self.assertRaises(ValueError):
                window(bounds, date(2025, 2, 28))

    def test_chinese_adjustment_deduplicates_ignoring_embedded_spaces(self):
        rec = next(r for r in self.data['recommendations'] if r['action_kind'] == 'engineering_validation')
        rec['elimination'] = {'trigger': '出现异常  振动，', 'action': '暂停试验。'}
        rec['change_condition'] = '出现异常振动，\u3000暂停试验。'

        def chapter():
            return render(self.data).split('id="s09"', 1)[1].split('</section>', 1)[0]

        self.assertNotIn('什么情况改变安排', chapter().split('对照 · ', 1)[0])
        self.assertIn('出现异常  振动，', chapter())
        rec['change_condition'] = '出现异常振动，暂停复核。'
        self.assertIn(rec['change_condition'], chapter())

    def test_history_compares_date_values_using_the_runtime_iso_parser(self):
        latest = self.data['timeline'][-1]
        latest['date'] = latest['date'].replace('-', '')
        try:
            latest_date = date.fromisoformat(latest['date'])
        except ValueError:
            # Python 3.10 accepts ISO dates in extended form only.
            self.invalid('Invalid isoformat')
            return
        self.data['reader_contract']['as_of'] = latest_date.isoformat()
        self.data['cutoff'] = self.data['reader_contract']['as_of']
        self.assertIn(latest['title'], render(self.data))

    def test_real_report_chapters_links_and_evidence(self):
        page = render(self.data)
        self.assertEqual(re.findall(r'<section class="chapter" id="(s\d\d)"', page),
                         [f's{i:02}' for i in range(1,14)])
        history = page.split('<section class="chapter" id="s04"')[1].split('</section>')[0]
        for event, evidence in zip(self.data['timeline'],self.data['evidence']):
            article = next(a for a in history.split('</article>') if event['date'] in a)
            self.assertIn(evidence['documents'][0]['url'],article)
            self.assertIn(event['attribution'],article)
            self.assertIn(event['locator'],article)
        self.assertIn('id="proof-E2"',page)
        self.assertIn('id="proof-E02"',page)
        self.assertIn('尚待全文复核',page)
        self.assertIn('<dt>相关同族</dt><dd>未统计</dd>',page)

    def test_engineering_condition_is_shown_once_and_distinct_rules_survive(self):
        rec = next(r for r in self.data['recommendations'] if r['action_kind'] == 'engineering_validation')
        rec['elimination'] = {'trigger': '若观察到样件异常', 'action': '暂停当前样件。'}
        rec['change_condition'] = '若观察到样件异常  暂停当前样件。'
        def chapter():
            return render(self.data).split('id="s09"', 1)[1].split('</section>', 1)[0]
        self.assertEqual(chapter().count('若观察到样件异常'), 1)
        rec['change_condition'] = '若任一组丢失参照，暂停两组。'
        self.assertIn(rec['change_condition'], chapter())
        self.assertIn(rec['elimination']['action'], chapter())

    def test_direction_conclusion_precedes_counts(self):
        section = render(self.data).split('id="s08"', 1)[1].split('</section>', 1)[0]
        conclusion = self.review['conclusion']
        self.assertEqual(section.count(conclusion), 1)
        self.assertLess(section.index(conclusion), section.index('相关同族</dt>'))

    def test_approved_workbook_exact_and_export_is_nondestructive(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'guide'
            export_template(target)
            for filename, digest in {
                'index.html':'bb2772044d3293a24c198e21dfe800f8f2fa71d8b34f2776d98b6868f0352c8c',
                '填写模板.md':'5dd63e55aaf90ab5be23ae72c69d308d881712ac58ba1e14d377fb9812d6d45f'
            }.items():
                self.assertEqual(hashlib.sha256((target/filename).read_bytes()).hexdigest(),digest)
            (target/'私人笔记').write_text('x')
            with self.assertRaisesRegex(ValueError,'empty'):
                export_template(target)
            self.assertEqual((target/'私人笔记').read_text(),'x')

    def test_first_mention_shows_decision_before_closed_method_notes(self):
        page = render(self.data)
        intro, rest = page.split('<section class="chapter" id="s01"', 1)
        summary = rest.split('</section>', 1)[0]
        visible, details = summary.split('<details class="research-scope">', 1)
        self.assertNotIn(self.study['scope_note'], intro)
        self.assertIn(self.study['scope_note'], details)
        self.assertNotIn(self.data['boundary'], intro)
        self.assertIn(self.data['boundary'], details)
        for point in self.study['finding_points']:
            self.assertIn(point['label'], visible)
        for rec in self.data['recommendations']:
            for text in rec['first_read'].values():
                self.assertIn(text, visible)
        candidates = rest.split('<section class="chapter" id="s06"', 1)[1].split('</section>', 1)[0]
        self.assertIn(self.data['recommendations'][0]['first_read']['comparison'], candidates)

    def test_current_limit_and_timeline_sources_are_separate(self):
        horizon = self.study['horizons'][0]
        horizon['reader_limit'] = '当前决定取决于独立参照。'
        page = render(self.data)
        section = page.split('id="s01"', 1)[1].split('</section>', 1)[0]
        self.assertIn(horizon['reader_limit'], section.split('<details')[0])
        history = page.split('id="s04"', 1)[1].split('</section>', 1)[0]
        self.assertIn(self.study['history_boundary'], history.split('日期与收录说明</summary>',1)[1])
        self.assertNotIn(self.study['history_boundary'], history.split('日期与收录说明</summary>',1)[0])

    def test_unregistered_figure_is_rejected(self):
        self.study['figures'] = [dict(title='位置',caption='关系',alt='位置',locator='图1',
                                      image='data:image/png;base64,AA==',evidence_id='missing')]
        self.invalid('illustration needs')

    def test_first_read_rejects_missing_comparison_and_unregistered_source(self):
        rec = self.data['recommendations'][0]
        comparison = rec['first_read'].pop('comparison')
        self.invalid('comparison')
        rec['first_read']['comparison'] = comparison
        self.study['finding_points'][0]['evidence'] = ['unregistered']
        self.invalid('foresight evidence')

    def test_old_previews_do_not_require_new_fields_or_invent_new_copy(self):
        self.study['version'] = 1
        del self.study['scope_note'], self.study['finding_points']
        for rec in self.data['recommendations']:
            del rec['first_read']
        page = render(self.data)
        self.assertNotIn('<div class="first-read">', page)
        self.assertIn(self.data['boundary'], page)
        self.assertIn(self.data['reader_contract']['questions'][0]['answer'], page)

    def test_bundle_checks_and_invalid_input_preserves_output(self):
        with tempfile.TemporaryDirectory() as folder:
            folder=Path(folder)
            write_bundle(self.data,folder,render)
            check_bundle(folder)
            before={p.name:p.read_bytes() for p in folder.iterdir()}
            self.review['closest']['evidence_id']='bad'
            with self.assertRaises(ValueError):
                write_bundle(self.data,folder,render)
            self.assertEqual(before,{p.name:p.read_bytes() for p in folder.iterdir()})

    def test_cannot_lower_schema_to_skip_checks(self):
        self.data['schema_version']=3
        self.invalid('uture|oresight')

    def test_requires_both_horizons_in_full_study(self):
        self.study['horizons'].pop()
        self.invalid('both near and reserve')

    def test_one_window_when_scope_explicitly_limited(self):
        self.study['scope']='limited'
        self.study['horizons'].pop()
        self.data['recommendations'].pop()
        self.study['roadmap'].pop()
        self.data['reader_contract']['questions'].pop()
        self.assertIn('本次限定任务未约定这一视野',render(self.data))

    def test_empty_recommendation_not_complete_coverage(self):
        self.study['horizons'][0]['recommendation_ids']=[]
        self.invalid('coverage')

    def test_no_recommendation_can_be_declared(self):
        self.data['recommendations'].pop()
        h=self.study['horizons'][1]
        h.update(recommendation_ids=[],status='insufficient')
        self.data['reader_contract']['questions'][1].update(status='insufficient',answer='尚无适用资料。')
        self.assertIn('证据不足',render(self.data))

    def test_duplicate_action_in_one_horizon(self):
        self.data['recommendations'].append(dict(self.data['recommendations'][1],id='A3'))
        self.invalid('Duplicate recommendation')

    def test_conflicting_stance_needs_scope(self):
        self.data['recommendations'][1]['stance']='hold'
        self.invalid('scope_explanation')

    def test_action_kind_controls_baseline_not_time_horizon(self):
        self.data['recommendations'][1]['action_kind']='engineering_validation'
        self.invalid('comparator')

    def test_stored_capability_needs_review_trigger(self):
        del self.data['recommendations'][1]['review_trigger']
        self.invalid('review_trigger')

    def test_nonmechanical_narrative_is_not_empty(self):
        for block in self.data['directions'][0]['narrative']:
            block['evidence']=[]
        self.invalid('sourced narrative')

    def test_unknown_maturity_when_no_evidence(self):
        self.study['readiness'][0]['dimensions']['production']['status']='supported'
        self.invalid('maturity')

    def test_requires_all_readiness_dimensions(self):
        del self.study['readiness'][0]['dimensions']['durability']
        self.invalid('four dimensions')

    def test_history_cannot_use_a_different_source_location(self):
        self.data['timeline'][0]['locator']=self.data['timeline'][1]['locator']
        self.invalid('location')

    def test_future_date_is_not_history(self):
        self.data['timeline'][1]['date']='2030-01-01'
        self.invalid('Future events')

    def test_closest_requires_same_version(self):
        self.review['closest']['document_id']='EP4579134B1'
        self.invalid('candidate record')

    def test_tied_sources_keep_original_and_locator_together(self):
        self.review['equally_close']=[dict(self.review['closest'],document_id='EP1975516A1',evidence_id='E02',
                                          locator=self.data['evidence'][0]['location'])]
        page=render(self.data).split('<section class="chapter" id="s08"')[1].split('</section>')[0]
        self.assertEqual(page.count('尚待全文复核</h3>'),2)
        self.assertIn('EP1975516NWA1',page)

    def test_targeted_claim_visible_without_family_credit(self):
        page=render(self.data).split('<section class="chapter" id="s08"')[1].split('</section>')[0]
        self.assertIn('本方向的基本组合已经公开',page)
        self.assertIn('不适用（尚无全文复核样本）',page)
        self.assertIn('<dt>全文复核覆盖的同族</dt><dd>0 族</dd>',page)

    def test_localized_fact_must_match_a_specific_document(self):
        self.review['members'][1]['located_finding']['evidence_id']='E02'
        self.invalid('Located finding')

    def test_targeted_reading_does_not_count_as_full_text(self):
        self.member['direct']=True
        self.invalid('full-text')

    def test_direct_disclosure_must_reference_registered_location(self):
        self.data['records'][0]['reading']='complete'
        self.member.update(direct=True,locator='another place')
        self.invalid('reviewed publication')

    def test_count_families_independently_of_document_count(self):
        del self.review['uncounted_reason']
        for idx, m in enumerate(self.review['members']):
            m.update(family_id='F',family_basis='仅用于测试的优先权组',direct=bool(idx),
                     locator=self.data['evidence'][idx]['location'])
            self.data['records'][idx]['reading']='complete'
        validate(self.data)
        records={r['id']:r for r in self.data['records']}
        self.assertEqual(counts(self.review,records),(1,2,1,1))
        self.review['members'][1]['direct']=None
        self.assertEqual(counts(self.review,records),(1,2,1,None))

    def test_duplicate_document_not_counted_twice(self):
        extra=copy.deepcopy(self.data['records'][0])
        extra['id']='P3'
        self.data['records'].append(extra)
        self.review['members'].append(dict(self.member,record_id='P3'))
        self.invalid('publication version')

    def test_roadmap_dependency_cycle(self):
        self.study['roadmap'][0]['requires']=['N2']
        self.invalid('Cyclic')

    def test_reversed_window_is_invalid(self):
        self.study['roadmap'][0].update({'from':'2029','to':'2027'})
        self.invalid('Reversed')

    def test_elapsed_window_is_not_a_verified_outcome(self):
        self.study['roadmap'][0].update({'to':'2022'})
        self.assertIn('观察窗口已过，请复核',render(self.data))
        self.study['roadmap'][0]['outcome']='achieved'
        self.invalid('follow-up evidence')

    def test_progress_is_visible(self):
        self.data['method_support']['research_check']['status']='in_progress'
        self.assertIn('研究进行中',render(self.data))


class VersionThree(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / 'assets/foresight/steam-oven.v3.example.json').read_text(encoding='utf-8'))

    def test_figure_launcher_carries_escaped_display_metadata(self):
        study = self.data['foresight']
        figure = study['figures'][0]
        figure.update(title='图 "甲" <上方> & 左侧', caption='旧版 "图注" & 说明',
                      plain_caption='原图 "图注" <关系> & 说明', locator='旧版 "图号" & 位置',
                      figure_locator='同件 "图号" <位置> & 图框')
        card = next(row for row in self.data['evidence'] if row['id'] == figure['evidence_id'])
        document = next(row for row in card['documents'] if row['number'] == figure['document_id'])
        document['locations'].append({'locator': figure['figure_locator'], 'statement': '转义测试位置。'})
        cases = (
            (3, 's05', '原图 &quot;图注&quot; &lt;关系&gt; &amp; 说明', '同件 &quot;图号&quot; &lt;位置&gt; &amp; 图框'),
            (2, 's03', '旧版 &quot;图注&quot; &amp; 说明', '旧版 &quot;图号&quot; &amp; 位置'),
        )
        for version, anchor, caption, location in cases:
            with self.subTest(version=version):
                study['version'] = version
                chapter = render(self.data).split(f'id="{anchor}"', 1)[1].split('</section>', 1)[0]
                attributes = re.findall(r'<button[^>]+class="figure-open js-only"([^>]*)>', chapter)[0]
                self.assertIn('data-title="图 &quot;甲&quot; &lt;上方&gt; &amp; 左侧"', attributes)
                self.assertIn(f'data-plain="{caption}"', attributes)
                self.assertIn(f'data-location="{location}"', attributes)

    def test_figure_dialog_includes_metadata_and_clears_it_on_close(self):
        script = (ROOT / 'assets/foresight/reading.js').read_text(encoding='utf-8')
        self.assertIn('<div class="figure-dialog-meta"><strong data-dialog-title></strong>', script)
        self.assertIn('<p data-dialog-plain></p><small data-dialog-location></small>', script)
        close = script.split("dialog.addEventListener('close', () => {", 1)[1].split("stage.addEventListener('keydown'", 1)[0]
        self.assertIn('stage.replaceChildren();', close)
        self.assertIn('launcher?.focus({preventScroll:true});', close)
        for field in ('title', 'plain', 'location'):
            self.assertIn(f'{field}.textContent = button.dataset.{field}', script)
            self.assertIn(f"{field}.textContent = '';", close)

    def test_v3_inherits_required_fields_and_checks_nested_types(self):
        mutations = (
            ('foresight.version', lambda d: d['foresight'].update(version=True)),
            ('foresight.scope_note', lambda d: d['foresight'].pop('scope_note')),
            ('foresight.finding_points', lambda d: d['foresight'].update(finding_points=[])),
            (r'directions\[1\].first_read', lambda d: d['directions'][1].pop('first_read')),
            (r'foresight.readiness\[0\].dimensions', lambda d: d['foresight']['readiness'][0].update(dimensions=[])),
            (r'recommendations\[0\].change_condition', lambda d: d['recommendations'][0].update(change_condition={'rule': 'invalid'})),
            (r'foresight.panorama\[0\].unknown', lambda d: d['foresight']['panorama'][0].update(unknown='x')),
            (r'foresight.figures\[0\].crop', lambda d: d['foresight']['figures'][0].update(crop={'x': 0.8, 'y': 0, 'w': 0.8, 'h': 1})),
            (r'foresight.figures\[0\].figure_locator', lambda d: d['foresight']['figures'][0].update(figure_locator='wrong')),
            (r'foresight.measurements\[0\].source_url', lambda d: d['foresight']['measurements'][0].update(source_url='bad layer')),
            (r'foresight.products\[0\].source_basis', lambda d: d['foresight']['products'][0].update(source_basis='approved_market_search')),
            (r'role_guides.rd.chapters', lambda d: d['reader_contract']['role_guides']['rd'].update(chapters=['portfolio', 's02'])),
            (r'role_guides.rd.chapters', lambda d: d['reader_contract']['role_guides']['rd'].update(chapters=['chapter-02'])),
            ('macro_trends', lambda d: d.update(macro_trends={})),
        )
        for field, mutate in mutations:
            with self.subTest(field=field):
                data = copy.deepcopy(self.data)
                mutate(data)
                with self.assertRaisesRegex(ValueError, field):
                    validate(data)

    def test_v3_matrix_has_dynamic_groups_and_canonical_horizon_targets(self):
        page = render(self.data)
        self.assertEqual(re.findall(r'<section class="chapter" id="(s\d\d)"', page), [f's{i:02}' for i in range(1, 14)])
        chapters = {f's{i:02}': page.split(f'id="s{i:02}"', 1)[1].split('</section>', 1)[0] for i in range(1, 14)}
        self.assertIn('<h1>', chapters['s01'])
        self.assertIn('角色', chapters['s12'])
        for role in ('管理导读', '研发导读', 'IP 核查'):
            self.assertIn(role, chapters['s02'])
        self.assertIn('class="series-svg"', chapters['s04'])
        self.assertIn('专项总量', chapters['s04'])
        self.assertIn('blueprint--crop', chapters['s05'])
        self.assertIn('合成计数上升不能证明性能改善。', chapters['s05'])
        comparison = chapters['s06']
        self.assertEqual(comparison.count('colspan="3"'), 2)
        self.assertEqual(comparison.count('class="cell-state"'), 12)
        self.assertIn('尚不能判断', comparison)
        self.assertIn('证据不足', comparison)
        self.assertIn('同工况读数偏差不能修正。', comparison)
        self.assertIn('证据状态', comparison)
        self.assertIn('决策阶段', comparison)
        self.assertEqual(page.count('id="act-A1"'), 1)
        self.assertGreaterEqual(chapters['s09'].count('href="#act-A1"'), 2)
        self.assertIn('id="horizon-near"', chapters['s09'])
        self.assertIn('id="horizon-reserve"', chapters['s09'])
        self.assertIn('建议阈值', chapters['s09'])
        self.assertIn('至少满足一项', chapters['s10'])

    def test_comparison_uses_each_canonical_state_and_basis_label(self):
        matrix = self.data['method_support']['comparison']
        choices = (('unknown', 'unknown', '尚不能判断', '证据不足'),
                   ('meets', 'measurement', '支持满足', '实测'),
                   ('fails', 'model', '支持不满足', '模型'),
                   ('meets', 'inference', '支持满足', '工程推断'),
                   ('unknown', 'disclosure', '尚不能判断', '原文披露'))
        for index, (status, basis, _, _) in enumerate(choices):
            matrix['cells'][index].update(status=status, basis_type=basis, reason=f'第 {index} 格专用理由', evidence=['E2'])
        matrix['cells'].reverse()
        page = render(self.data)
        for index, (_, _, status, basis) in enumerate(choices):
            self.assertIn(f'{status}</span><small>{basis}</small><p>第 {index} 格专用理由</p>', page)

    def test_empty_limited_study_keeps_every_chapter(self):
        self.data['modes'].remove('opportunity')
        self.data['directions'].clear()
        for card in self.data['evidence']:
            card['directions'] = []
        self.data['recommendations'].clear()
        self.data['method_support'].pop('comparison')
        f = self.data['foresight']
        for key in ('macro_trends', 'panorama', 'portfolio_rows', 'revisit_triggers', 'figures'):
            f.pop(key)
        f.update(scope='limited', readiness=[], direction_reviews=[], roadmap=[], trends=[],
                 trend_gap='趋势需要补证。', candidate_gap='本次没有候选方向。', roadmap_gap='尚缺路线节点。')
        h = f['horizons'][0]
        f['horizons'] = [h]
        h.update(status='insufficient', recommendation_ids=[])
        self.data['reader_contract']['questions'][0].update(status='insufficient', answer='现有材料不足。')
        page = render(self.data)
        self.assertEqual(len(re.findall(r'<section class="chapter" id="s\d\d"', page)), 13)
        for phrase in ('workspace--single', '本次没有候选方向。', '暂无已登记', '本次限定任务未约定这一视野',
                       '本次材料没有可嵌入的附图。', '没有形成可按共同情境和判据逐项核对的比较矩阵'):
            self.assertIn(phrase, page if phrase != '暂无已登记' else render(self.data | {'timeline': []}))

    def test_measured_tier_requires_matching_third_party_measurement(self):
        study = self.data['foresight']
        performance = study['readiness'][0]['dimensions']['performance']
        performance.update(status='supported', tier='measured', tier_basis='说明文字不能代替工况记录。')
        recorded = study['measurements'].pop()
        study.pop('measurements')
        field = r'readiness\[0\]\.dimensions\.performance\.tier_basis'
        with self.assertRaisesRegex(ValueError, field):
            validate(self.data)
        study['measurements'] = [recorded]
        # This registered locator belongs to the dimension's evidence.
        recorded.update(evidence_id='E2', locator='权利要求 1')
        with self.assertRaisesRegex(ValueError, field):
            validate(self.data)
        recorded.update(data_basis='third_party_measured', evidence_id='样机设定',
                        locator='合成样机说明，温控面板设定栏')
        with self.assertRaisesRegex(ValueError, field):
            validate(self.data)
        recorded.update(evidence_id='E2', locator='权利要求 1')
        self.assertIn('maturity-scale tier-measured', render(self.data))

    def test_v3_unknown_keys_and_invalid_source_urls_fail_at_the_field(self):
        rows = (
            ('series', lambda d: d.update(series=[])),
            ('annual_trends', lambda d: d.update(annual_trends=[])),
            (r'recommendations\[0\]\.gate', lambda d: d['recommendations'][0].update(gate={})),
            (r'records\[0\]\.soruce_url', lambda d: d['records'][0].update(soruce_url='https://example.org/')),
            (r'foresight\.trends\[0\]\.serie', lambda d: d['foresight']['trends'][0].update(serie=[])),
            (r'foresight\.readiness\[0\]\.tiers', lambda d: d['foresight']['readiness'][0].update(tiers=[])),
            (r'foresight\.roadmap\[0\]\.require_any', lambda d: d['foresight']['roadmap'][0].update(require_any=[])),
        )
        for field, mutate in rows:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                data = copy.deepcopy(self.data)
                mutate(data)
                validate(data)
        for url in ('file:' + '///example.pdf', 'https://example.org:99999/page', 'https://example.invalid/',
                    'https://localhost.example.org/', 'http://127.0.0.1/', 'https://x@y.example.org/',
                    'https://example.org/\x07path', 'https://foo.internal/', 'blob:https://example.org/s'):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, r'records\[0\]\.source_url'):
                self.data['records'][0]['source_url'] = url
                validate(self.data)
        self.data['foresight']['version'] = 2
        self.data['records'][0]['source_url'] = 'https://example.invalid/'
        with tempfile.TemporaryDirectory() as directory:
            write_bundle(self.data, directory, render)
            html = (Path(directory) / 'catalog.html').read_text(encoding='utf-8')
            self.assertIn('legacy-source">https://example.invalid/</span>', html)
            self.assertNotIn('href="https://example.invalid/"', html)

    def test_v3_rejects_nested_fields_at_the_root_and_role_guide_typos(self):
        fields = ('branches', 'requires_any', 'gates', 'gate', 'tier', 'tier_basis', 'crop', 'key_verification',
                  'chapters', 'chapter', 'totals_table', 'signals', 'series', 'annual_trends', 'macro_trends',
                  'panorama', 'products', 'measurements', 'portfolio_rows', 'decisions', 'blind_spots',
                  'revisit_triggers', 'requires', 'threshold_basis', 'publication_lag_note', 'claim_check', 'target_ids')
        for field in fields:
            with self.subTest(field=field), self.assertRaisesRegex(
                ValueError, f'^Unexpected top-level key in foresight v3: {field}$',
            ):
                validate({**self.data, field: []})
        guides = self.data['reader_contract']['role_guides']
        guides['rd']['chapter'] = guides['rd'].pop('chapters')
        with self.assertRaisesRegex(ValueError, r'reader_contract\.role_guides\.rd\.chapter:'):
            validate(self.data)
        for version in (1, 2):
            with self.subTest(version=version):
                self.data['foresight']['version'] = version
                validate({**self.data, 'branches': []})

    def test_v3_rejects_moved_series_fields_and_unrecognized_root_names(self):
        for field in ('summary', 'ratio', 'direction', 'unrecognized_field', 'as_of', 'purpose', 'opportunity'):
            with self.subTest(field=field):
                data = copy.deepcopy(self.data)
                series = data['foresight']['trends'][0]['series'][0]
                if field == 'summary':
                    data[field] = series.pop(field)
                elif field == 'ratio':
                    data[field] = series['claim_check'].pop(field)
                elif field == 'direction':
                    series['claim_check'][field] = 'rising'
                    data[field] = series['claim_check'].pop(field)
                else:
                    data[field] = 'wrong level'
                with self.assertRaisesRegex(ValueError, f'^Unexpected top-level key in foresight v3: {field}$'):
                    validate(data)

    def test_v3_accepts_optional_fields_from_the_shared_research_contract(self):
        data = copy.deepcopy(self.data)
        data['cutoff'] = '2026-11-17'
        data['cutoff_scope'] = '后次仅回查同件文献。'
        data['modes'].append('decision')
        data['decision_context'] = '比较同工况下的验证方案。'
        data['plan'] = [{'title': '后续验证', 'text': '按同一工况复测。'}]
        data['plan_requested'] = True
        data['appendix'] = ['补证记录。']
        data['references'] = [{'title': '公开来源', 'url': 'https://example.org/' + 'home/guide'}]
        data['worklog'] = [{'question': '核对什么', 'action': '回查', 'finding': '一项已核实', 'remaining': '未实测'}]
        data['decision_boundary'] = '限于当前条件。'
        validate(data)

    def test_v3_nested_whitelists_reject_other_misspellings(self):
        study = self.data['foresight']
        cases = (
            (study, 'branch', r'foresight\.branch'),
            (study['roadmap'][0], 'branch', r'foresight\.roadmap\[0\]\.branch'),
            (study['figures'][0], 'crops', r'foresight\.figures\[0\]\.crops'),
            (study['readiness'][0]['dimensions']['performance'], 'tiers',
             r'foresight\.readiness\[0\]\.dimensions\.performance\.tiers'),
        )
        for row, key, path in cases:
            row[key] = {}
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, path + ':'):
                validate(self.data)
            del row[key]

    def test_bad_embedded_source_rejected_in_v3_but_legacy_bundle_keeps_plain_text(self):
        unsafe = (
            'https://example.org../',
            'https://example.org/lookup?source=' + 'file:' + '///Volumes/External/demo.pdf',
            'https://example.org/lookup?path=%252FUsers%252Fdemo%252Fsecret.pdf',
            'https://example.org/lookup#path=../draft.pdf',
            'https://example.org/lookup?path=report.html',
            'https://example.org/lookup?path=c%3A%5Cdemo%5Cdraft.pdf',
            'https://example.org/lookup#path=%255C%255Cserver%255Cshare',
            'https://example.org/lookup#path=blob%3Ahttps%3A%2F%2Fexample.org%2Fdraft',
            'https://example.org/%2Fprivate%2Fvar%2Fdemo',
        )
        study = self.data['foresight']
        for url in unsafe:
            study['version'] = 3
            self.data['records'][0]['source_url'] = url
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, r'records\[0\]\.source_url:'):
                validate(self.data)
            study['version'] = 2
            with self.subTest(legacy_url=url), tempfile.TemporaryDirectory() as directory:
                write_bundle(self.data, directory, render)
                check_bundle(directory)
                html = (Path(directory) / 'catalog.html').read_text(encoding='utf-8')
                self.assertIn('legacy-source">' + url + '</span>', html)
                self.assertNotIn('href="' + url + '"', html)
        study['version'] = 3
        for url in ('https://example.org/home' + '/guide', 'https://example.org/report.html', 'https://example.org./'):
            self.data['records'][0]['source_url'] = url
            validate(self.data)

    def test_catalog_source_rejects_local_paths_in_queries_and_fragments(self):
        from urllib.parse import quote

        prefix = 'https://example.org/lookup'
        slash = '\\'
        paths = ('/' + 'home/demo/secret.pdf', '/tmp/demo/secret.pdf', '/var/tmp/demo/secret.pdf',
                 '/root/demo.pdf', '/etc/demo.pdf', '/mnt/demo.pdf', '/media/demo.pdf', 'manifest.json',
                 './draft.pdf', 'D:' + slash + r'demo\secret.pdf', slash * 2 + r'server\share\demo.pdf')
        for path in paths:
            encoded = path
            for depth in range(6):
                for delimiter in ('?path=', '#path='):
                    with self.subTest(path=path, depth=depth, delimiter=delimiter):
                        self.data['records'][0]['source_url'] = prefix + delimiter + encoded
                        with self.assertRaisesRegex(ValueError, r'records\[0\]\.source_url:'):
                            validate(self.data)
                encoded = quote(encoded, safe='')

    def test_catalog_rejects_windows_paths_adjacent_to_chinese_and_keeps_legacy_bundles_readable(self):
        from importlib import import_module
        from urllib.parse import quote

        public_url = import_module('reading_catalog').public_url
        prefix = 'https://example.org/lookup'
        slash = '\\'
        paths = ('详见' + slash * 2 + r'fileserver\share\report.pdf',
                 '详见C:' + slash + r'demo\source.pdf', '详见C:' + '/demo/source.pdf')
        for path in paths:
            encoded = quote(path, safe='')
            for depth, payload in enumerate((encoded, quote(encoded, safe='')), start=1):
                for delimiter in ('?note=', '#note='):
                    with self.subTest(path=path, depth=depth, delimiter=delimiter):
                        url = prefix + delimiter + payload
                        self.assertFalse(public_url(url))
                        self.data['records'][0]['source_url'] = url
                        self.data['foresight']['version'] = 3
                        with self.assertRaisesRegex(ValueError, r'records\[0\]\.source_url:'):
                            validate(self.data)
                        self.data['foresight']['version'] = 2
                        with tempfile.TemporaryDirectory() as directory:
                            write_bundle(self.data, directory, render)
                            check_bundle(directory)
                            catalog = (Path(directory) / 'catalog.html').read_text(encoding='utf-8')
                            self.assertIn(f'legacy-source">{url}</span>', catalog)
                            self.assertNotIn(f'href="{url}"', catalog)

    def test_windows_drive_boundary_does_not_mark_public_url_syntax_as_a_path(self):
        from importlib import import_module

        catalog = import_module('reading_catalog')
        for url in ('https://example.org/' + 'home/guide', 'https://example.org/report.html',
                    'https://example.org/lookup?note=foo1:/'):
            with self.subTest(url=url):
                self.assertTrue(catalog.public_url(url))
        self.assertFalse(catalog.has_local_path_marker('https://example.org/guide'))

    def test_double_slash_requires_valid_public_protocol_for_catalog_links(self):
        from importlib import import_module
        from urllib.parse import quote

        public_url = import_module('reading_catalog').public_url
        share = '/' * 2 + 'fileserver/share/report.pdf'
        outer = 'https://example.org/lookup'
        paths = ('来源：' + share, '来源:' + share)
        unsafe = [*paths, 'smb:' + share, 'ftp:' + share, 'foohttp:' + share,
                  '/' + share, ':' + share, outer + '?next=http://127.0.0.1/secret.pdf']
        for payload in paths:
            for _ in range(4):
                unsafe.extend((outer + '?note=' + payload, outer + '#note=' + payload))
                payload = quote(payload, safe='')
        for url in unsafe:
            with self.subTest(url=url):
                self.assertFalse(public_url(url))
                self.data['records'][0]['source_url'] = url
                self.data['foresight']['version'] = 3
                with self.assertRaisesRegex(ValueError, r'records\[0\]\.source_url:'):
                    validate(self.data)
                self.data['foresight']['version'] = 2
                with tempfile.TemporaryDirectory() as directory:
                    write_bundle(self.data, directory, render)
                    check_bundle(directory)
                    catalog = (Path(directory) / 'catalog.html').read_text(encoding='utf-8')
                    self.assertIn(f'legacy-source">{url}</span>', catalog)
                    self.assertNotIn(f'href="{url}"', catalog)

    def test_double_slash_allows_public_protocol_and_limits_nested_urls(self):
        from importlib import import_module

        catalog = import_module('reading_catalog')
        self.assertFalse(catalog.has_local_path_marker('来源：https://example.org/guide'))
        self.assertFalse(catalog.has_local_path_marker('详见https://example.org/guide'))
        report = 'https://example.org/report.html'
        self.assertEqual(catalog.TEXT_HTTP_URL.findall('来源：' + report), [report])
        self.assertTrue(catalog.public_url(report))
        safe = 'https://example.org/lookup?next=https://other.org/doc'
        self.assertTrue(catalog.public_url(safe))
        self.data['records'][0]['source_url'] = safe
        validate(self.data)
        nested = 'https://example.org/lookup?next='
        self.assertTrue(catalog.public_url(nested * 2 + 'https://other.org/doc'))
        self.assertFalse(catalog.public_url(nested * 3 + 'https://other.org/doc'))

    def test_malformed_matrix_fields_are_rejected_in_every_foresight_version(self):
        study = self.data['foresight']
        cell = self.data['method_support']['comparison']['cells'][0]
        for version in (1, 2, 3):
            study['version'] = version
            for field in ('status', 'basis_type'):
                previous = cell[field]
                cell[field] = []
                with self.subTest(version=version, field=field), self.assertRaisesRegex(
                    ValueError, r'method_support\.comparison\.cells\[0\]\.' + field + ':',
                ):
                    validate(self.data)
                cell[field] = previous

    def test_legacy_and_v3_member_shapes_fail_cleanly(self):
        for version in (1, 2, 3):
            data = copy.deepcopy(self.data)
            study = data['foresight']
            study['version'] = version
            horizon = study['horizons'][0]
            status = horizon['status']
            horizon['status'] = []
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, r'foresight\.horizons\[0\]\.status'):
                validate(data)
            horizon['status'] = status
            member = study['direction_reviews'][0]['members'][0]
            for name, value in (('family_basis', {}), ('family_id', []), ('document_id', 1),
                                ('direct_basis', False), ('located_finding', [])):
                original = member.pop(name, None)
                member[name] = value
                with self.subTest(version=version, name=name), self.assertRaisesRegex(
                    ValueError, r'foresight\.direction_reviews\[0\]\.members\[0\]\.' + name,
                ):
                    validate(data)
                member[name] = original
            self.assertIn('同族待核', render(data))

    def test_v3_chapter_targets_are_valid_and_unique_after_resolution(self):
        guide = self.data['reader_contract']['role_guides']['rd']
        guide['chapters'] = ['triage']
        validate(self.data)
        for wrong in ('s01', ['s02', 'portfolio'], ['s02', 'triage']):
            with self.subTest(chapters=wrong), self.assertRaisesRegex(ValueError, r'role_guides\.rd\.chapters'):
                guide['chapters'] = wrong
                validate(self.data)

    def test_v3_does_not_infer_an_index_target_from_an_ambiguous_id(self):
        study = self.data['foresight']
        original_id = study['roadmap'][0]['id']
        study['roadmap'][0]['id'] = 'A1'
        for node in study['roadmap']:
            for deps in (node['requires'], node.get('requires_any', []),
                         *(branch['requires'] for branch in node.get('branches', []))):
                deps[:] = ['A1' if dep == original_id else dep for dep in deps]
        for row in study['portfolio_rows']:
            row['target_ids'] = list(dict.fromkeys('A1' if dep == original_id else dep for dep in row['target_ids']))
        with self.assertRaisesRegex(ValueError, r'foresight\.roadmap\[0\]\.id.*A1'):
            validate(self.data)

    def test_v3_direction_and_action_ids_cannot_overlap(self):
        data = self.data
        rec = data['recommendations'][0]
        old = rec['id']
        direction_id = data['directions'][0]['id']
        rec['id'] = direction_id
        study = data['foresight']
        for horizon in study['horizons']:
            horizon['recommendation_ids'] = [direction_id if item == old else item for item in horizon['recommendation_ids']]
        for row in study['portfolio_rows'] + study['revisit_triggers']:
            if 'target_ids' in row:
                row['target_ids'] = [direction_id if item == old else item for item in row['target_ids']]
        for node in study['roadmap']:
            for branch in node.get('branches', []):
                if branch['action_id'] == old:
                    branch['action_id'] = direction_id
        with self.assertRaisesRegex(ValueError, r'recommendations\[0\]\.id.*' + direction_id):
            validate(data)

    def test_orphan_comparison_uncertainty_is_visible_in_chapter_six(self):
        comparison = self.data['method_support']['comparison']
        comparison['uncertainties'].append({
            'id': 'UX', 'name': '跨情境测量缺口', 'range': '所有样机', 'basis': '当前未覆盖完整工况。',
            'evidence': ['E2'],
        })
        chapter = render(self.data).split('id="s06"', 1)[1].split('</section>', 1)[0]
        self.assertIn('全局/未分情境不确定因素', chapter)
        self.assertEqual(chapter.count('跨情境测量缺口'), 1)
        self.assertIn('当前未覆盖完整工况。', chapter)

    def test_tiers_are_explicit_and_gate_data_does_not_replace_requirements(self):
        dims = self.data['foresight']['readiness'][0]['dimensions']
        page = render(self.data)
        self.assertEqual(page.count('class="maturity-scale tier-'), 1)
        del dims['performance']['tier'], dims['performance']['tier_basis']
        self.assertNotIn('class="maturity-scale tier-', render(self.data))
        dims['production']['tier'] = 'measured'
        with self.assertRaisesRegex(ValueError, r'\.production\.tier'):
            validate(self.data)
        del dims['production']['tier']
        rec = self.data['recommendations'][0]
        rec['gates']['threshold_basis'] = False
        with self.assertRaisesRegex(ValueError, r'\.gates\.threshold_basis'):
            validate(self.data)
        rec['gates']['threshold_basis'] = 'verified'
        rec.pop('comparator')
        with self.assertRaisesRegex(ValueError, 'comparator'):
            validate(self.data)

    def test_or_and_branch_only_cycles_are_rejected(self):
        for extra in ({'requires_any': ['N3']},
                      {'branches': [{'action_id': 'A2', 'requires': ['N3'], 'trigger': '复查', 'gate': '需测量'}]}):
            with self.subTest(extra=extra):
                candidate = copy.deepcopy(self.data)
                candidate['foresight']['roadmap'][0].update(extra)
                with self.assertRaisesRegex(ValueError, 'Cyclic'):
                    validate(candidate)
        branch = self.data['foresight']['roadmap'][-1]['branches'][0]
        branch['action_id'] = 'N2'
        with self.assertRaisesRegex(ValueError, r'\.branches\[0\].action_id'):
            validate(self.data)

    def test_old_versions_ignore_v3_blocks_but_validate_explicit_series(self):
        for version in (1, 2):
            with self.subTest(version=version):
                candidate = copy.deepcopy(self.data)
                candidate['foresight'].update(version=version, panorama='legacy extension', products=[])
                page = render(candidate)
                self.assertNotIn('class="maturity-scale tier-', page)
                self.assertIn('近期预研课题', page)
                self.assertIn('合成计数上升不能证明性能改善。', page)
                candidate['foresight']['trends'][0]['series'] = None
                with self.assertRaisesRegex(ValueError, r'foresight\.trends\[0\]\.series'):
                    validate(candidate)

    def test_totals_only_has_table_without_chart(self):
        macro = self.data['foresight']['macro_trends']
        del macro['series'], macro['signals']
        history = render(self.data).split('id="s04"', 1)[1].split('</section>', 1)[0]
        self.assertIn('专项总量', history)
        self.assertNotIn('<svg', history)

    def test_embedded_json_matches_bundle_bytes(self):
        self.data['title'] = '测试 < ~l </script> \u2028 \u2029'
        single = render(self.data, bundle_mode=False)
        for name in ('catalog.html', 'reading.csv', 'research-data.json'):
            self.assertNotIn(f'href="./{name}', single)
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            write_bundle(self.data, folder, render)
            check_bundle(folder)
            restore = {'~t':'~', '~l':'<', '~8':'\u2028', '~9':'\u2029'}
            for page in (single, (folder / 'report.html').read_text(encoding='utf-8')):
                payload = page.split('<script type="text/plain" id="research-data-payload">')[1].split('</script>', 1)[0]
                self.assertNotIn('<', payload)
                self.assertEqual(re.sub(r'~[tl89]', lambda m: restore[m[0]], payload).encode('utf-8'),
                                 (folder / 'research-data.json').read_bytes())

    def test_eight_review_count_combinations(self):
        def row(direct, family_id='F1'):
            return {'record_id': 'P1', 'family_id': family_id, 'direct': direct}

        records = {
            'P1': {'reading':'complete','review':'self_checked','document_id':'P1'},
            'P2': {'reading':'complete','review':'independent','document_id':'P2'},
        }
        cases = (
            ([], True, (None, 0, 0, None)),
            ([row(None)], True, (None, 1, None, None)),
            ([], False, (0, 0, 0, 0)),
            ([row(None, 'F2') | {'record_id':'P3'}], False, (1, 0, 0, None)),
            ([row(None)], False, (1, 1, 1, None)),
            ([row(False)], False, (1, 1, 1, 0)),
            ([row(True)], False, (1, 1, 1, 1)),
            ([row(True), row(None) | {'record_id':'P2'}], False, (1, 2, 1, 1)),
        )
        records['P3'] = {'reading':'targeted','review':'self_checked','document_id':'P3'}
        for members, uncounted, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(counts({'members': members, 'uncounted_reason': uncounted}, records), expected)


class WorkBuddyLayout(unittest.TestCase):
    def test_flat_layout_cli_isolated_from_standard_tree(self):
        import os
        import shutil
        import subprocess

        runner = '''
from pathlib import Path
import runpy
import sys

skill, source = (Path(value).resolve() for value in sys.argv[1:3])
scripts = skill / 'scripts'
sys.path[:] = [str(scripts), *(entry for entry in sys.path
                              if entry and not Path(entry).resolve().is_relative_to(source))]

import foresight_report
import render_report

for module in (foresight_report, render_report):
    expected = scripts / (module.__name__ + '.py')
    if Path(module.__file__).resolve() != expected:
        raise RuntimeError(f'Loaded {module.__file__} instead of {expected}')

sys.argv = [str(scripts / 'render_report.py'), *sys.argv[3:]]
runpy.run_path(sys.argv[0], run_name='__main__')
'''
        environment = os.environ.copy()
        environment.pop('PYTHONPATH', None)
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
            flat = workspace / 'workbuddy'
            scripts = flat / 'scripts'
            assets = flat / 'assets'
            outputs = workspace / 'outputs'
            scripts.mkdir(parents=True)
            assets.mkdir()
            outputs.mkdir()
            for source in (ROOT / 'scripts').glob('*.py'):
                shutil.copyfile(source, scripts / source.name)
            for name in ('report.html', 'report-data.example.json', 'report-data.v2.example.json',
                         'report-data.methods.example.json'):
                shutil.copyfile(ROOT / 'assets' / name, assets / name)
            standard = ROOT / 'assets' / 'foresight'
            for name in ('reading.css', 'reading.js', 'template.html', '填写模板.md',
                         'steam-oven.example.json', 'steam-oven.v3.example.json'):
                shutil.copyfile(standard / name, assets / f'foresight--{name}')
            self.assertFalse((assets / 'foresight').exists())

            def cli(skill, *arguments):
                result = subprocess.run(
                    [sys.executable, '-B', '-I', '-S', '-c', runner, str(skill), str(ROOT),
                     *(str(argument) for argument in arguments)],
                    cwd=workspace, env=environment, check=False, capture_output=True, encoding='utf-8',
                    errors='replace', timeout=30,
                )
                self.assertEqual(result.returncode, 0, f'{arguments}\n{result.stdout}\n{result.stderr}')

            methods = json.loads((assets / 'report-data.methods.example.json').read_bytes())
            methods.update(schema_version=3, recommendations=[])
            del methods['opportunity'], methods['judgment']
            schema_three = workspace / 'schema-three.json'
            schema_three.write_text(json.dumps(methods, ensure_ascii=False), encoding='utf-8')

            for label, fixture, schema, version in (
                ('schema-one', assets / 'report-data.example.json', 1, None),
                ('schema-two', assets / 'report-data.v2.example.json', 2, None),
                ('schema-three', schema_three, 3, None),
                ('foresight-v2', assets / 'foresight--steam-oven.example.json', 4, 2),
                ('foresight-v3', assets / 'foresight--steam-oven.v3.example.json', 4, 3),
            ):
                with self.subTest(report=label):
                    single = outputs / f'{label}.html'
                    cli(flat, fixture, '--output', single)
                    page = single.read_bytes()
                    self.assertTrue(page.startswith(b'<!doctype html>'))
                    if version is not None:
                        self.assertIn(f'data-foresight-version="{version}"'.encode('ascii'), page)
                    if schema >= 2:
                        bundle = outputs / label
                        cli(flat, fixture, '--bundle', bundle)
                        cli(flat, '--check-bundle', bundle)
                        data = json.loads((bundle / 'research-data.json').read_bytes())
                        self.assertEqual(data['schema_version'], schema)
                        if schema == 3:
                            self.assertEqual(data['method_support'], methods['method_support'])
                        if version is not None:
                            self.assertEqual(data['foresight']['version'], version)

            workbook = outputs / 'workbook'
            cli(flat, '--foresight-template', workbook)
            for source, output in (('template.html', 'index.html'), ('填写模板.md', '填写模板.md')):
                original = (standard / source).read_bytes()
                exported = (workbook / output).read_bytes()
                self.assertEqual(hashlib.sha256(exported).hexdigest(), hashlib.sha256(original).hexdigest())
                self.assertEqual(exported, original)

            standard_report = outputs / 'standard-v3.html'
            cli(ROOT, standard / 'steam-oven.v3.example.json', '--output', standard_report)
            self.assertEqual((outputs / 'foresight-v3.html').read_bytes(), standard_report.read_bytes())


class ForesightAssetResolution(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.assets = self.root / 'assets'
        self.standard = self.assets / 'foresight'
        self.standard.mkdir(parents=True)
        self.module = sys.modules[export_template.__module__]
        self.foresight_asset = self.module.foresight_asset
        location = patch.object(self.module, '__file__', str(self.root / 'scripts' / 'foresight_report.py'))
        location.start()
        self.addCleanup(location.stop)

    def test_complete_standard_directory_takes_priority(self):
        for name in ('template.html', '填写模板.md', 'reading.css', 'reading.js'):
            (self.standard / name).write_bytes(b'standard asset')
        (self.assets / 'foresight--reading.css').write_bytes(b'modified flat CSS')
        path = self.foresight_asset('reading.css')
        self.assertEqual(path, self.standard / 'reading.css')
        self.assertEqual(path.read_bytes(), b'standard asset')

    def test_incomplete_standard_directory_cannot_use_flat_assets(self):
        (self.standard / 'reading.css').write_bytes(b'standard CSS')
        (self.assets / 'foresight--reading.js').write_bytes(b'flat JavaScript')
        with self.assertRaisesRegex(FileNotFoundError, r'reading\.js'):
            self.foresight_asset('reading.js')

    def test_non_directory_standard_path_cannot_use_flat_assets(self):
        self.standard.rmdir()
        self.standard.touch()
        (self.assets / 'foresight--reading.css').touch()
        with self.assertRaisesRegex(ValueError, 'foresight.*real directory'):
            self.foresight_asset('reading.css')

    def test_standard_lstat_permission_error_cannot_use_flat_assets(self):
        import os
        from unittest.mock import patch

        (self.assets / 'foresight--reading.css').touch()

        def deny_standard(path):
            if path == self.standard:
                raise PermissionError('standard directory is inaccessible')
            return os.lstat(path)

        with patch.object(self.module, 'os', wraps=os) as filesystem:
            filesystem.lstat.side_effect = deny_standard
            with self.assertRaisesRegex(PermissionError, 'standard directory is inaccessible'):
                self.foresight_asset('reading.css')

    def test_unknown_asset_names_are_rejected(self):
        class UnhashableName(str):
            def __hash__(self) -> int:
                raise TypeError('Hash is unavailable')

        for name in ('../report.html', 'steam-oven.v3.example.json', 'evil.css', '', None, 1, b'reading.css', [],
                     UnhashableName('unlisted.css')):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'Unknown foresight runtime asset'):
                self.foresight_asset(name)

    def test_directory_cannot_stand_in_for_asset_file(self):
        (self.standard / 'reading.css').mkdir()
        with self.assertRaisesRegex(ValueError, 'real regular file'):
            self.foresight_asset('reading.css')

    def test_asset_file_symlink_is_rejected(self):
        target = self.root / 'elsewhere.css'
        target.touch()
        (self.standard / 'reading.css').symlink_to(target)
        with self.assertRaisesRegex(ValueError, 'real regular file'):
            self.foresight_asset('reading.css')

    def test_standard_directory_symlink_cannot_use_flat_assets(self):
        self.standard.rmdir()
        self.standard.symlink_to(self.root / 'missing', target_is_directory=True)
        (self.assets / 'foresight--reading.css').touch()
        with self.assertRaisesRegex(ValueError, 'foresight.*real directory'):
            self.foresight_asset('reading.css')

    def test_assets_directory_symlink_is_rejected(self):
        (self.standard / 'reading.css').touch()
        actual_assets = self.assets.rename(self.root / 'other-assets')
        self.assets.symlink_to(actual_assets, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'assets.*real directory'):
            self.foresight_asset('reading.css')

    def test_asset_file_case_alias_is_rejected(self):
        (self.standard / 'Reading.css').touch()
        if (self.standard / 'reading.css').exists():
            with self.assertRaisesRegex(ValueError, 'name must match exactly'):
                self.foresight_asset('reading.css')
        else:
            with self.assertRaisesRegex(FileNotFoundError, r'reading\.css'):
                self.foresight_asset('reading.css')

    def test_reparse_points_are_rejected_at_each_level(self):
        import os
        import stat
        from types import SimpleNamespace
        from unittest.mock import patch

        leaf = self.standard / 'reading.css'
        leaf.touch()
        for entry in (self.assets, self.standard, leaf):
            with self.subTest(entry=entry.name), patch.object(self.module, 'os', wraps=os) as filesystem:
                def reparse_point(path, marked=entry):
                    info = os.lstat(path)
                    if path == marked:
                        return SimpleNamespace(st_mode=info.st_mode,
                                               st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                    return info

                filesystem.lstat.side_effect = reparse_point
                with self.assertRaisesRegex(ValueError, 'Invalid foresight asset path'):
                    self.foresight_asset('reading.css')

    def test_missing_assets_preserve_existing_export_destination(self):
        self.standard.rmdir()
        with self.assertRaisesRegex(FileNotFoundError, r'reading\.css'):
            self.foresight_asset('reading.css')

        (self.assets / 'foresight--template.html').write_bytes(b'first workbook file')
        target = self.root / 'workbook'
        target.mkdir()
        inode = target.stat().st_ino
        with self.assertRaisesRegex(FileNotFoundError, r'填写模板\.md'):
            export_template(target)
        self.assertEqual(target.stat().st_ino, inode)
        self.assertEqual(list(target.iterdir()), [])
        self.assertEqual(set(self.root.iterdir()), {self.assets, target})
