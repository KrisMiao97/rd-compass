"""The approved workbook and the evidence-backed future-study report are distinct outputs."""
import os
import re
import shutil
import stat
import struct
import tempfile
from base64 import b64decode
from calendar import monthrange
from datetime import date
from pathlib import Path

from core import (
    DATES,
    canonical,
    esc,
    evidence_anchor,
    fingerprint,
    references,
    require_text,
    rows,
    unique,
    validate_image,
)
from method_support import BASES, STATES
from reader_contract import ROLES, ordered_roles
from reading_catalog import READING, REVIEW, catalog_table, public_url, screen_link
from series_model import (
    UNITS,
    group_comparable_series,
    render_series_caption,
    render_series_svg,
    render_series_table,
    validate_macro_trends,
    validate_series_list,
)

ASSETS = Path(__file__).resolve().parents[1] / 'assets' / 'foresight'
RUNTIME_ASSETS = frozenset({'template.html', '填写模板.md', 'reading.css', 'reading.js'})
DIMENSIONS = {'performance': '机理与性能', 'integration': '系统集成', 'production': '制造与供应', 'durability': '长期使用与安全'}
HORIZONS = {'near': '近期预研', 'reserve': '中长期储备'}
ACTIONS = {'engineering_validation': '工程验证', 'capability_reserve': '能力储备', 'watch': '观察线索'}
STANCES = {'advance': '推进', 'hold': '暂缓', 'stop': '停止'}
OUTCOMES = {'assessed_with_recommendations': '有条件的行动建议', 'assessed_no_recommendation': '本轮未形成建议',
            'insufficient': '证据不足', 'out_of_scope': '经确认调整范围'}
QUESTION_STATUS = dict(zip(OUTCOMES, ('answered', 'answered', 'insufficient', 'scope_changed')))
FIRST_READ = {'mechanism': '怎样起作用', 'comparison': '怎样对照', 'decision': '什么结果会改变决定'}


def _validate_asset_entry(path: Path, info: os.stat_result, *, directory: bool) -> None:
    expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    if (not expected_type(info.st_mode) or stat.S_ISLNK(info.st_mode)
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        expected = 'directory' if directory else 'regular file'
        raise ValueError(f'Invalid foresight asset path {path}: expected a real {expected}')
    if path.name not in os.listdir(path.parent):
        raise ValueError(f'Invalid foresight asset path {path}: name must match exactly')


def foresight_asset(name: str) -> Path:
    """Resolve a runtime asset using the standard or flattened WorkBuddy layout."""
    # Use the built-in string value for both the whitelist and the path.
    asset_name = str.__str__(name) if isinstance(name, str) else None
    if asset_name is None or asset_name not in RUNTIME_ASSETS:
        raise ValueError(f'Unknown foresight runtime asset: {asset_name!r}')

    skill_root = Path(__file__).resolve().parents[1]
    assets_dir = skill_root / 'assets'
    standard_dir = assets_dir / 'foresight'
    try:
        _validate_asset_entry(assets_dir, os.lstat(assets_dir), directory=True)
        try:
            standard_info = os.lstat(standard_dir)
        except FileNotFoundError:
            allowed_dir = assets_dir
            path = allowed_dir / f'foresight--{asset_name}'
        else:
            _validate_asset_entry(standard_dir, standard_info, directory=True)
            allowed_dir = standard_dir
            path = allowed_dir / asset_name
        _validate_asset_entry(path, os.lstat(path), directory=False)
        if not path.resolve(strict=True).is_relative_to(allowed_dir.resolve(strict=True)):
            raise ValueError(f'Invalid foresight asset path {path}: outside {allowed_dir}')
    except FileNotFoundError as exc:
        raise FileNotFoundError(f'Foresight asset {asset_name!r} is missing: {exc.filename or exc}') from exc
    return path


def export_template(destination):
    destination = Path(destination)
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise ValueError('Export the blank workbook to a new or empty directory')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        staged = Path(temp) / 'workbook'
        staged.mkdir()
        shutil.copyfile(foresight_asset('template.html'), staged / 'index.html')
        shutil.copyfile(foresight_asset('填写模板.md'), staged / '填写模板.md')
        if destination.exists():
            destination.rmdir()  # Only succeeds for the still-empty destination.
        staged.rename(destination)

CHAPTERS_V2 = (
    ('overview', '决策摘要'), ('scope', '研究范围与时间视野'),
    ('baseline', '需求变化与现有技术基线'), ('history', '专利技术路线与历史演进'),
    ('trends', '多种来源支持的趋势假设与反证'), ('comparison', '候选路线与替代方案比较'),
    ('readiness', '从四方面判断技术成熟度'), ('patent_boundary', '专利约束与可研究空间'),
    ('near', '近期预研课题'), ('reserve', '中长期能力储备'), ('roadmap', '不同条件下的未来路线图'),
    ('portfolio', '课题组合与资源取舍'), ('sources', '证据索引与后续复核'),
)
CHAPTERS_V3 = (
    ('overview', '行业全景与技术方向'), ('portfolio', '先做什么与怎么选'),
    ('baseline', '现有技术基线与产品参数'), ('history', '专利走势与技术演进'),
    ('trends', '专利附图、测量与趋势判断'), ('comparison', '情境对比矩阵与候选路线'),
    ('readiness', '量产成熟度与关键瓶颈'), ('patent_boundary', '专利边界与复核覆盖'),
    ('experiments', '实验规程与预研课题'), ('roadmap', '里程碑门禁与分阶段路线图'),
    ('scope', '研究范围与取样边界'), ('decisions', '立项待定项与复审触发'),
    ('sources', '证据索引与逐件台账'),
)
CHAPTER_MAP = {
    version: {key: (f's{index:02}', title) for index, (key, title) in enumerate(chapters, 1)}
    for version, chapters in ((1, CHAPTERS_V2), (2, CHAPTERS_V2), (3, CHAPTERS_V3))
}
TIER_STATUS = {'unknown': ('pending',), 'partial': ('disclosed', 'pending'),
               'supported': ('production', 'measured', 'disclosed')}
TIER_LABELS = {'pending': '待验证', 'disclosed': '结构披露', 'measured': '局部实测', 'production': '量产参照'}
GATE_LABELS = {'pass_gate': '通过条件', 'gray_zone': '灰区处置', 'stop_gate': '停止条件', 'fallback': '备选方案'}
PRODUCT_BASES = {'supplied': '供稿材料', 'approved_market_search': '获准市场检索', 'public_spec': '公开规格'}
MEASUREMENT_BASES = {'patent_disclosed': '专利内数据', 'vendor_claim': '厂商声称', 'third_party_measured': '第三方实测'}
DECISION_STATES = {'open': '待决定', 'needs_evidence': '待补证'}
FIGURE_FIELDS = {'title', 'caption', 'alt', 'locator', 'image', 'evidence_id',
                 'document_id', 'figure_locator', 'plain_caption', 'crop'}
ROADMAP_FIELDS = {'id', 'title', 'condition', 'action', 'fallback', 'time_basis', 'requires',
                  'horizon_ids', 'from', 'to', 'evidence', 'outcome', 'outcome_evidence', 'requires_any', 'branches'}
RECOMMENDATION_FIELDS = {
    'id', 'direction_id', 'conditions', 'check', 'evidence', 'horizon_ids', 'action_kind', 'stance',
    'change_condition', 'scope_explanation', 'first_read', 'gates', 'comparator', 'elimination',
    'alternative', 'review_trigger',
}
RECORD_FIELDS = {
    'id', 'document_id', 'in_sample', 'reading', 'read_scope', 'review', 'reviewer', 'review_scope',
    'title', 'source_url', 'application_id', 'family_id', 'source_reader', 'source_record_id',
    'source_snapshot', 'row_number', 'row_number_basis',
}
V3_BLOCKS = {
    'panorama': (('direction_id', 'pain', 'reference', 'constraint', 'next_test'), ('evidence',)),
    'portfolio_rows': (('step', 'brief', 'method', 'gate'), ('target_ids', 'evidence')),
    'products': (('name', 'model', 'region', 'as_of', 'source_basis', 'scope_note', 'specs', 'limits'), ('evidence',)),
    'measurements': (('fact_id', 'metric', 'value_text', 'unit', 'condition', 'reference',
                      'data_basis', 'evidence_id', 'locator'), ()),
    'decisions': (('id', 'question', 'options_summary'), ('owner', 'evidence', 'status')),
    'blind_spots': (('id', 'description', 'impact'), ('evidence',)),
    'revisit_triggers': (('id', 'trigger', 'action'), ('target_ids', 'evidence')),
}
FORESIGHT_FIELDS = set(V3_BLOCKS) | {
    'version', 'scope', 'search_scope', 'family_rule', 'history_boundary', 'portfolio', 'update_note', 'revisit',
    'resource_boundary', 'scope_note', 'finding_points', 'figures', 'horizons', 'trends', 'readiness',
    'direction_reviews', 'roadmap', 'route_gap', 'candidate_gap', 'trend_gap', 'roadmap_gap', 'macro_trends',
}
ROLE_GUIDE_FIELDS = {'question', 'answer', 'focus', 'evidence_ids', 'chapters'}
V3_TOP_LEVEL_KEYS = frozenset({
    'schema_version', 'report_contract_version', 'data_version',
    'title', 'cutoff', 'cutoff_scope', 'finding', 'boundary', 'modes', 'beginner_context',
    'background', 'current_landscape', 'decision_context',
    'timeline', 'routes', 'directions', 'evidence', 'records', 'recommendations',
    'plan', 'plan_requested', 'reader_contract', 'method_support', 'foresight',
    # Shared research data consumed by research_model.legacy_data().
    'worklog', 'appendix', 'references', 'decision_boundary',
})


def validate_v3_top_level(data):
    version = data['foresight'].get('version')
    if type(version) is int and version == 3:
        unknown = data.keys() - V3_TOP_LEVEL_KEYS
        if unknown:
            raise ValueError(f'Unexpected top-level key in foresight v3: {min(unknown, key=str)}')


def object_keys(value, keys, path):
    if not isinstance(value, dict):
        raise ValueError(f'{path}: expected an object')  # noqa: TRY004 - validation API
    unknown = value.keys() - keys
    if unknown:
        raise ValueError(f'{path}.{min(unknown, key=str)}: unknown field')


def object_list(value, path, *, nonempty=True):
    if not isinstance(value, list) or (nonempty and not value):
        raise ValueError(f'{path}: expected a list of objects' + (' with at least one item' if nonempty else ''))
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise ValueError(f'{path}[{index}]: expected an object')  # noqa: TRY004 - validation API
    return value


def text_fields(value, keys, path):
    if not isinstance(value, dict):
        raise ValueError(f'{path}: expected an object')  # noqa: TRY004 - validation API
    for key in keys:
        if not isinstance(value.get(key), str) or not value[key].strip():
            raise ValueError(f'{path}.{key}: expected nonempty text')


def enum_field(value, key, allowed, path):
    if not isinstance(value.get(key), str) or value[key] not in allowed:
        raise ValueError(f'{path}.{key}: unknown or unresolved value')


def ref_list(value, key, allowed, path):
    refs = value.get(key)
    references(refs, allowed, f'{path}.{key}')
    if not refs:
        raise ValueError(f'{path}.{key}: expected at least one reference')


def _document_has_location(document, locator):
    return any(loc['locator'] == locator for loc in document.get('locations', []))


def chapter_lookup(version):
    chapters = CHAPTER_MAP[version]
    aliases = {'triage': chapters['portfolio']} if version == 3 else {}
    return chapters | aliases | {anchor: (anchor, title) for anchor, title in chapters.values()}


def validate_target_ids(directions, recommendations, roadmap):
    seen = {}
    for key, rows_ in (('directions', directions), ('recommendations', recommendations), ('foresight.roadmap', roadmap)):
        for index, row in enumerate(rows_):
            path = f'{key}[{index}]'
            text_fields(row, ('id',), path)
            target = row['id']
            if target in seen and seen[target] != key:
                raise ValueError(f'{path}.id: {target} also identifies a target in {seen[target]}')
            seen[target] = key


def validate_v3_blocks(data, evidence):
    f = data['foresight']
    object_keys(f, FORESIGHT_FIELDS, 'foresight')
    recommendations = data['recommendations']
    roadmap = object_list(f.get('roadmap'), 'foresight.roadmap', nonempty=False)
    validate_target_ids(data['directions'], recommendations, roadmap)
    actions = {r['id'] for r in recommendations}
    nodes = unique(roadmap, 'roadmap node')
    directions = {d['id'] for d in data['directions']}
    for key, (required, other) in V3_BLOCKS.items():
        if key not in f:
            continue
        path = f'foresight.{key}'
        entries = object_list(f[key], path)
        seen = set()
        for index, row in enumerate(entries):
            field = f'{path}[{index}]'
            object_keys(row, set(required + other), field)
            text_fields(row, required, field)
            for identity in ('direction_id', 'fact_id', 'id'):
                if identity in row:
                    if row[identity] in seen:
                        raise ValueError(f'{field}.{identity}: duplicate ID')
                    seen.add(row[identity])
            if key in ('panorama', 'products'):
                ref_list(row, 'evidence', evidence, field)
            elif 'evidence' in row:
                references(row['evidence'], evidence, f'{field}.evidence')
            if key == 'panorama':
                enum_field(row, 'direction_id', directions, field)
            if key == 'portfolio_rows' or (key == 'revisit_triggers' and 'target_ids' in row):
                ref_list(row, 'target_ids', actions | (nodes if key == 'portfolio_rows' else directions), field)
            if key == 'products':
                enum_field(row, 'source_basis', PRODUCT_BASES, field)
                try:
                    date.fromisoformat(row['as_of'])
                except ValueError as error:
                    raise ValueError(f'{field}.as_of: expected ISO date') from error
                market = data['reader_contract']['market_search']
                if row['source_basis'] == 'approved_market_search' and (
                    market['permission'] != 'approved' or not market['performed']
                ):
                    raise ValueError(f'{field}.source_basis: market search needs permission and recorded execution')
            if key == 'measurements':
                enum_field(row, 'data_basis', MEASUREMENT_BASES, field)
                enum_field(row, 'evidence_id', evidence, field)
                docs = evidence[row['evidence_id']].get('documents', [])
                if docs and not any(_document_has_location(doc, row['locator']) for doc in docs):
                    raise ValueError(f'{field}.locator: location must match the cited source')
            if key == 'decisions':
                if 'owner' in row:
                    text_fields(row, ('owner',), field)
                if 'status' in row:
                    enum_field(row, 'status', DECISION_STATES, field)
    for index, row in enumerate(data['records']):
        path = f'records[{index}]'
        object_keys(row, RECORD_FIELDS, path)
        if 'title' in row:
            text_fields(row, ('title',), path)
        if 'source_url' in row and not public_url(row['source_url']):
            raise ValueError(f'{path}.source_url: expected a public HTTP(S) URL')
    chapter_ids = chapter_lookup(3)
    for role, guide in data['reader_contract']['role_guides'].items():
        path = f'reader_contract.role_guides.{role}'
        object_keys(guide, ROLE_GUIDE_FIELDS, path)
        if 'chapters' in guide:
            ref_list(guide, 'chapters', chapter_ids, path)
            anchors = {chapter_ids[key][0] for key in guide['chapters']}
            if len(anchors) != len(guide['chapters']):
                raise ValueError(f'{path}.chapters: duplicate chapter target')


def series_data(data):
    f = data['foresight']
    context = {'cutoff': date.fromisoformat(data['cutoff']),
               'evidence_ids': {e['id'] for e in data['evidence']},
               'direction_ids': {d['id'] for d in data['directions']}}
    macro = validate_macro_trends(f['macro_trends'], **context) if f['version'] == 3 and 'macro_trends' in f else {}
    trends = []
    ids = {item['data']['id'] for item in macro.get('series', [])}
    for index, row in enumerate(f['trends']):
        path = f'foresight.trends[{index}].series'
        tracks = validate_series_list(row['series'], path_prefix=path, **context) if 'series' in row else []
        for track_index, item in enumerate(tracks):
            series_id = item['data'].get('id')
            if series_id is not None:
                if series_id in ids:
                    raise ValueError(f'{path}[{track_index}].id: duplicate series ID')
                ids.add(series_id)
        trends.append(tracks)
    return macro, trends


def validate_tier(item, f, path):
    object_keys(item, {'status', 'judgment', 'gap', 'evidence', 'tier', 'tier_basis'}, path)
    if 'tier_basis' in item:
        text_fields(item, ('tier', 'tier_basis'), path)
    if 'tier' not in item:
        return
    enum_field(item, 'tier', TIER_STATUS[item['status']], path)
    source_ids = set(item.get('evidence', []))
    if item['tier'] == 'production' and not item.get('tier_basis') and not any(
        source_ids.intersection(product['evidence']) for product in f.get('products', [])
    ):
        raise ValueError(f'{path}.tier_basis: production tier needs product or adoption evidence')
    if item['tier'] == 'measured' and not any(
        m['data_basis'] == 'third_party_measured' and m['evidence_id'] in source_ids for m in f.get('measurements', [])
    ):
        raise ValueError(f'{path}.tier_basis: measured tier needs evidence of measurement conditions')


def image_size(uri):
    """Read raster dimensions from validated PNG, JPEG or WebP image bytes."""
    header, _, encoded = uri.partition(',')
    image = b64decode(encoded)
    if header.startswith('data:image/png') and len(image) >= 33 and image[8:16] == b'\x00\x00\x00\rIHDR':
        return struct.unpack_from('>II', image, 16)
    if header.startswith('data:image/jpeg'):
        start = 2
        frame_markers = {0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf}
        while start + 3 < len(image) and image[start] == 0xff:
            marker = image[start + 1]
            if marker == 0xff:
                start += 1
                continue
            length = int.from_bytes(image[start + 2:start + 4], 'big')
            if length < 2 or start + 2 + length > len(image) or marker in (0xd9, 0xda):
                break
            if marker in frame_markers and length >= 8:
                height, width = struct.unpack_from('>HH', image, start + 5)
                return width, height
            start += 2 + length
    if header.startswith('data:image/webp') and len(image) >= 25:
        kind = image[12:16]
        if kind == b'VP8X' and len(image) >= 30:
            return int.from_bytes(image[24:27], 'little') + 1, int.from_bytes(image[27:30], 'little') + 1
        if kind == b'VP8L' and image[20] == 0x2f:
            dims = int.from_bytes(image[21:25], 'little')
            return (dims & 0x3fff) + 1, ((dims >> 14) & 0x3fff) + 1
        if kind == b'VP8 ' and len(image) >= 30 and image[23:26] == b'\x9d\x01\x2a':
            width, height = struct.unpack_from('<HH', image, 26)
            return width & 0x3fff, height & 0x3fff
    raise ValueError('embedded image has no readable dimensions')


def validate_figure_v3(figure, card, path):
    try:
        width, height = image_size(figure['image'])
    except ValueError as error:
        raise ValueError(f'{path}.image: {error}') from error
    if not 0 < width <= 65535 or not 0 < height <= 65535:
        raise ValueError(f'{path}.image: invalid image dimensions')
    docs = card.get('documents', [])
    if len(docs) > 1 or 'document_id' in figure or 'figure_locator' in figure:
        text_fields(figure, ('document_id', 'figure_locator'), path)
        if not any(doc['number'] == figure['document_id']
                   and _document_has_location(doc, figure['figure_locator']) for doc in docs):
            raise ValueError(f'{path}.figure_locator: must match the cited document_id and location')
    if 'plain_caption' in figure:
        text_fields(figure, ('plain_caption',), path)
    if 'crop' in figure:
        crop = figure['crop']
        object_keys(crop, {'x', 'y', 'w', 'h'}, f'{path}.crop')
        for key, minimum, maximum in (('x', 0, 1), ('y', 0, 1), ('w', 0.1, 1), ('h', 0.1, 1)):
            value = crop.get(key)
            if type(value) not in (int, float) or not minimum <= value <= maximum:
                raise ValueError(f'{path}.crop.{key}: invalid normalized coordinate')
        if crop['x'] + crop['w'] > 1 or crop['y'] + crop['h'] > 1:
            raise ValueError(f'{path}.crop: rectangle extends outside image')


def cited(item, allowed, required=False):
    ids = item.get('evidence', [])
    references(ids, allowed, 'foresight evidence')
    if required and not ids:
        raise ValueError('A supported finding needs located evidence')

def window(row, as_of):
    def bound(value, upper):
        if value is None: return None
        if not isinstance(value, str):
            raise ValueError('Invalid roadmap date')
        if re.fullmatch(r'[0-9]{4}', value):
            return date.fromisoformat(value + ('-12-31' if upper else '-01-01'))
        if re.fullmatch(r'[0-9]{4}-[0-9]{2}', value):
            first = date.fromisoformat(value + '-01')
            return first.replace(day=monthrange(first.year, first.month)[1]) if upper else first
        return date.fromisoformat(value)
    start, end = bound(row.get('from'), False), bound(row.get('to'), True)
    if start and end and start > end: raise ValueError('Reversed roadmap window')
    if end and end < as_of: return '观察窗口已过，请复核'
    if start and start > as_of: return '未来观察窗口'
    if not end and not start: return '待条件满足后评估'
    return '当前或开放窗口'

def counts(review, records):
    """Do not turn targeted reading, unknown family membership or an unspecified search into zero."""
    members = review['members']
    read = [m for m in members if records[m['record_id']]['reading'] == 'complete'
            and records[m['record_id']]['review'] != 'not_reviewed']
    docs = {records[m['record_id']]['document_id'] for m in read}
    if review.get('uncounted_reason'):
        return None, len(docs), None if docs else 0, None
    families = {m['family_id'] for m in members}
    checked = {m['family_id'] for m in read}
    direct = {m['family_id'] for m in read if m['direct']}
    undecided = {m['family_id'] for m in read if m['direct'] is None} - direct
    direct_count = len(direct) if not undecided and (checked or not families) else None
    return len(families), len(docs), len(checked), direct_count

def validate_foresight(data):
    f = data['foresight']
    if type(f.get('version')) is not int or f['version'] not in (1, 2, 3):
        raise ValueError('foresight.version: expected integer 1, 2 or 3')
    validate_v3_top_level(data)
    if f.get('scope') not in ('full', 'limited'):
        raise ValueError('foresight.scope: expected full or limited')
    required_modes = {'technology','foresight'} | ({'opportunity'} if f['scope']=='full' else set())
    if not required_modes <= set(data['modes']) or not isinstance(data.get('recommendations'), list):
        raise ValueError('Incomplete future-report modes or recommendations')
    if not isinstance(data.get('method_support',{}).get('research_check'),dict):
        raise ValueError('Foresight requires method_support.research_check')
    text_fields(f, ('search_scope', 'family_rule', 'history_boundary', 'portfolio', 'update_note', 'revisit', 'resource_boundary'), 'foresight')
    evidence = {e['id']: e for e in data['evidence']}
    if f['version'] == 3:
        validate_v3_blocks(data, evidence)
    validate_figures(f, evidence)
    questions = {q['id']: q for q in data['reader_contract']['questions']}
    directions = {d['id']: d for d in data['directions']}
    records = {r['id']: r for r in data['records']}
    as_of = date.fromisoformat(data['reader_contract']['as_of'])
    horizon_ids = validate_horizons(data, f, directions, questions, evidence)
    validate_history(data.get('timeline', []), as_of, evidence)
    validate_trends(f, evidence)
    series_data(data)
    validate_candidate_coverage(f, directions, evidence)
    validate_direction_reviews(f, evidence, records)
    validate_roadmap(f, horizon_ids, as_of, evidence, {r['id'] for r in data['recommendations']})
    for key, reason in [('routes','route_gap'),('directions','candidate_gap')]:
        if not data[key]: require_text(f,[reason])


def validate_figures(f, evidence):
    figures = object_list(f.get('figures', []), 'foresight.figures', nonempty=False)
    for index, figure in enumerate(figures):
        path = f'foresight.figures[{index}]'
        if f['version'] == 3:
            object_keys(figure, FIGURE_FIELDS, path)
        text_fields(figure, ('title', 'caption', 'alt', 'locator', 'image', 'evidence_id'), path)
        if figure['evidence_id'] not in evidence:
            raise ValueError(f'{path}.evidence_id: An illustration needs a registered evidence source')
        try:
            validate_image(figure['image'], {'png', 'jpeg', 'webp'})
        except ValueError as error:
            raise ValueError(f'{path}.image: {error}') from error
        if f['version'] == 3:
            validate_figure_v3(figure, evidence[figure['evidence_id']], path)
    for item in evidence.values():
        require_text(item, ['origin','kind'])
        for doc in item.get('documents',[]):
            require_text(doc,['number'])
            if not doc.get('locations'): raise ValueError('An original document needs a specific location')


def validate_horizons(data, f, directions, questions, evidence):
    horizons = object_list(f.get('horizons'), 'foresight.horizons')
    if any('reader_limit' in h and not isinstance(h['reader_limit'],str) for h in horizons):
        raise ValueError('reader_limit must be text')
    hids = unique(horizons, 'horizon')
    if not hids or not hids <= HORIZONS.keys() or (f['scope']=='full' and hids != HORIZONS.keys()):
        raise ValueError('Full future study needs both near and reserve')
    recommendations = rows(data,'recommendations')
    rec_ids = unique(recommendations,'recommendation')
    if f['version'] >= 2:
        text_fields(f, ('scope_note',), 'foresight')
        for index, point in enumerate(object_list(f.get('finding_points'), 'foresight.finding_points')):
            path = f'foresight.finding_points[{index}]'
            if f['version'] == 3:
                object_keys(point, {'label', 'text', 'evidence'}, path)
            text_fields(point, ('label', 'text'), path)
            references(point.get('evidence', []), evidence, f'{path}.evidence (foresight evidence)')
        covered = {r['direction_id'] for r in recommendations}
        for key, items in (('recommendations', recommendations), ('directions', data['directions'])):
            for index, item in enumerate(items):
                if key == 'directions' and item['id'] in covered and (f['version'] < 3 or 'first_read' not in item):
                    continue
                path = f'{key}[{index}].first_read'
                first = item.get('first_read')
                text_fields(first, FIRST_READ, path)
                if f['version'] == 3:
                    object_keys(first, set(FIRST_READ) | {'title'}, path)
                if 'title' in first:
                    text_fields(first, ('title',), path)
    occupied = set()
    for index, rec in enumerate(recommendations):
        path = f'recommendations[{index}]'
        if f['version'] == 3:
            object_keys(rec, RECOMMENDATION_FIELDS, path)
        enum_field(rec, 'action_kind', ACTIONS, path)
        enum_field(rec, 'stance', STANCES, path)
        ref_list(rec, 'horizon_ids', hids, path)
        text_fields(rec, ('change_condition',), path)
        if f['version'] == 3 and 'gates' in rec:
            gates = rec['gates']
            object_keys(gates, set(GATE_LABELS) | {'threshold_basis'}, f'{path}.gates')
            text_fields(gates, GATE_LABELS, f'{path}.gates')
            enum_field(gates, 'threshold_basis', ('suggested', 'verified'), f'{path}.gates')
        for h in rec['horizon_ids']:
            key = (rec['direction_id'], rec['action_kind'], h)
            if key in occupied: raise ValueError('Duplicate recommendation action within horizon')
            occupied.add(key)
        if any(other['direction_id']==rec['direction_id'] and other['stance']!=rec['stance'] for other in recommendations):
            require_text(rec,['scope_explanation'])
    for index, h in enumerate(horizons):
        path = f'foresight.horizons[{index}]'
        text_fields(h, ('window', 'reason', 'question_id'), path)
        enum_field(h, 'status', OUTCOMES, path)
        q = questions.get(h['question_id'])
        if not q or q['status'] != QUESTION_STATUS[h['status']]:
            raise ValueError(f'{path}.status: Horizon outcome must match its research question')
        references(h.get('recommendation_ids'), rec_ids, 'coverage recommendation')
        linked = {r['id'] for r in recommendations if h['id'] in r['horizon_ids']}
        if linked != set(h['recommendation_ids']) or bool(linked) != (h['status']=='assessed_with_recommendations'):
            raise ValueError('Horizon coverage must match actual recommendations')
    if len({h['question_id'] for h in horizons}) != len(horizons):
        raise ValueError('Each horizon needs its own question and answer')
    return hids


def validate_history(timeline, as_of, evidence):
    for node in timeline:
        if node.get('date') and date.fromisoformat(node['date']) > as_of:
            raise ValueError('Future events cannot appear on the historical timeline')
        require_text(node,['locator','attribution'])
        if not any(doc['number']==node['document_id'] and node['locator'] in
                   [loc['locator'] for loc in doc.get('locations',[])]
                   for eid in node['evidence'] for doc in evidence[eid].get('documents',[])):
            raise ValueError('Timeline location must match a registered location in the cited publication')


def validate_trends(f, evidence):
    trends = object_list(f.get('trends'), 'foresight.trends', nonempty=False)
    fields = ('title', 'observation', 'hypothesis', 'independence', 'alternative', 'condition', 'review_trigger')
    for index, t in enumerate(trends):
        path = f'foresight.trends[{index}]'
        text_fields(t, fields, path)
        if f['version'] == 3:
            object_keys(t, set(fields) | {'evidence', 'series'}, path)
        ref_list(t, 'evidence', evidence, path)
    if not trends:
        text_fields(f, ('trend_gap',), 'foresight')


def validate_candidate_coverage(f, directions, evidence):
    for key in ('readiness','direction_reviews'):
        entries = object_list(f.get(key), f'foresight.{key}', nonempty=False)
        for index, row in enumerate(entries):
            text_fields(row, ('direction_id',), f'foresight.{key}[{index}]')
        ids = [r['direction_id'] for r in entries]
        if len(set(ids)) != len(ids) or set(ids) != set(directions):
            raise ValueError(key+' must cover each candidate direction once')
    for index, row in enumerate(f['readiness']):
        path = f'foresight.readiness[{index}]'
        text_fields(row, ('bottleneck',), path)
        dims = row.get('dimensions')
        if not isinstance(dims, dict) or dims.keys() != DIMENSIONS.keys():
            raise ValueError(f'{path}.dimensions: Readiness requires four dimensions')
        if f['version'] == 3:
            object_keys(row, {'direction_id', 'bottleneck', 'dimensions', 'key_verification'}, path)
            if 'key_verification' in row:
                text_fields(row, ('key_verification',), path)
        for dim in DIMENSIONS:
            item = dims[dim]
            field = f'{path}.dimensions.{dim}'
            text_fields(item, ('judgment', 'gap'), field)
            references(item.get('evidence', []), evidence, f'{field}.evidence')
            enum_field(item, 'status', TIER_STATUS, field)
            if not item.get('evidence') and item['status'] != 'unknown':
                raise ValueError(f'{field}.status: Unsupported maturity must be unknown')
            if f['version'] == 3:
                validate_tier(item, f, field)


def validate_direction_reviews(f, evidence, records):
    for index, review in enumerate(f['direction_reviews']):
        path = f'foresight.direction_reviews[{index}]'
        text_fields(review, ('target', 'search_log', 'structure_gap', 'performance_gap',
                             'next_step', 'completion', 'conclusion'), path)
        if review.get('uncounted_reason') is not None and not isinstance(review['uncounted_reason'], str):
            raise ValueError(f'{path}.uncounted_reason: expected text or null')
        entries = object_list(review.get('members'), f'{path}.members', nonempty=False)
        refs=[m.get('record_id') for m in entries]
        references(refs, records, f'{path}.members (searched record)')
        if len({records[k]['document_id'] for k in refs}) != len(refs):
            raise ValueError('List each publication version only once per candidate')
        for member_index, m in enumerate(entries):
            field = f'{path}.members[{member_index}]'
            for key in ('family_id', 'family_basis', 'direct_basis', 'document_id', 'locator'):
                if m.get(key) is not None and not isinstance(m[key], str):
                    raise ValueError(f'{field}.{key}: expected text or null')
            if not review.get('uncounted_reason'):
                text_fields(m, ('family_id', 'family_basis'), field)
            if 'direct' not in m or (m['direct'] is not None and type(m['direct']) is not bool):
                raise ValueError(f'{field}.direct: Direct disclosure must be true, false or null')
            if (local := m.get('located_finding')) is not None:
                text_fields(local, ('evidence_id', 'locator', 'text'), f'{field}.located_finding')
                e=evidence.get(local['evidence_id'])
                record=records[m['record_id']]
                if (not e or m['record_id'] not in e.get('record_ids',[]) or
                    not any(doc['number']==record['document_id'] and
                            any(loc['locator']==local['locator'] for loc in doc.get('locations',[]))
                            for doc in e.get('documents',[]))):
                    raise ValueError(f'{field}.located_finding: Located finding must match the reviewed original and position')
            if m['direct'] is not None:
                r=records[m['record_id']]
                if r['reading']!='complete' or r['review']=='not_reviewed':
                    raise ValueError('Cannot count direct disclosure without full-text review')
                text_fields(m, ('locator',), field)
                if not any(m['record_id'] in e.get('record_ids',[]) and
                           any(doc['number']==r['document_id'] and
                               any(loc['locator']==m['locator'] for loc in doc.get('locations',[]))
                               for doc in e.get('documents',[])) for e in evidence.values()):
                    raise ValueError('Disclosure judgment needs a registered location in the reviewed publication')
        nearest = review.get('closest')
        if nearest is None:
            text_fields(review, ('closest_gap',), path)
        ties = object_list(review.get('equally_close', []), f'{path}.equally_close', nonempty=False)
        if ties and not nearest: raise ValueError('Tied publications need a primary closest record')
        seen_documents = set()
        candidates = ([(f'{path}.closest', nearest)] if nearest is not None else [])
        candidates.extend((f'{path}.equally_close[{i}]', tie) for i, tie in enumerate(ties))
        for field, nearest in candidates:
            text_fields(nearest, ('evidence_id', 'document_id', 'locator', 'match', 'difference'), field)
            if nearest['document_id'] in seen_documents: raise ValueError('Duplicate closest publication')
            seen_documents.add(nearest['document_id'])
            e=evidence.get(nearest['evidence_id'])
            if not e or not any(records[rid]['document_id']==nearest['document_id']
                                for rid in set(e.get('record_ids',[])) & set(refs)):
                raise ValueError('Closest disclosure must come from a candidate record')
            if not any(nearest['locator']==loc['locator'] for d in e['documents'] if d['number']==nearest['document_id']
                       for loc in d.get('locations',[])):
                raise ValueError('Closest disclosure must cite a registered original location')


def validate_roadmap(f, hids, as_of, evidence, actions):
    roadmap = rows(f,'roadmap')
    nodes = unique(roadmap,'roadmap node')
    dependencies = {}
    for index, n in enumerate(roadmap):
        path = f'foresight.roadmap[{index}]'
        text_fields(n, ('title', 'condition', 'action', 'fallback', 'time_basis'), path)
        references(n.get('requires'), nodes, f'{path}.requires')
        if f['version'] == 3:
            object_keys(n, ROADMAP_FIELDS, path)
        references(n.get('horizon_ids'),hids,'roadmap horizon')
        if not n['horizon_ids']: raise ValueError('Roadmap needs a horizon')
        try:
            window(n, as_of)
        except ValueError as error:
            raise ValueError(f'{path}.from/to: {error}') from error
        cited(n,evidence)
        state = n.get('outcome','unknown')
        if state not in ('unknown','achieved','not_achieved'): raise ValueError('Unknown roadmap outcome')
        references(n.get('outcome_evidence',[]),evidence,'roadmap outcome')
        if state != 'unknown' and not n.get('outcome_evidence'):
            raise ValueError('A verified outcome needs follow-up evidence')
        edges = set(n['requires'])
        if f['version'] == 3:
            if 'requires_any' in n:
                ref_list(n, 'requires_any', nodes, path)
                if edges.intersection(n['requires_any']):
                    raise ValueError(f'{path}.requires_any: duplicated mandatory dependency')
                edges.update(n['requires_any'])
            if 'branches' in n:
                for index, branch in enumerate(object_list(n['branches'], f'{path}.branches')):
                    field = f'{path}.branches[{index}]'
                    object_keys(branch, {'action_id', 'requires', 'trigger', 'gate'}, field)
                    text_fields(branch, ('trigger', 'gate'), field)
                    enum_field(branch, 'action_id', actions, field)
                    ref_list(branch, 'requires', nodes, field)
                    edges.update(branch['requires'])
        dependencies[n['id']] = edges
    completed=set()
    while len(completed)<len(dependencies):
        next_nodes={k for k,v in dependencies.items() if v<=completed}-completed
        if not next_nodes: raise ValueError('foresight.roadmap: Cyclic roadmap prerequisites')
        completed.update(next_nodes)
    if not roadmap: text_fields(f, ('roadmap_gap',), 'foresight')


def _without_whitespace(value):
    return re.sub(r'\s+', '', value)


def _event_date(node):
    return date.fromisoformat(node['date']) if node.get('date') else None


def link(target, label, css=''):
    return f'<a class="{esc(css)}" href="#{esc(target)}">{esc(label)}</a>'


def facts(pairs, css='study-facts'):
    return f'<dl class="{css}">' + ''.join(f'<div><dt>{esc(key)}</dt><dd>{esc(value)}</dd></div>'
                                           for key, value in pairs) + '</dl>'


def fold(label, content, *, css='source-notes', anchor=''):
    if not content:
        return ''
    identity = f' id="{esc(anchor)}"' if anchor else ''
    return f'<details class="{css}"{identity}><summary>{esc(label)}</summary><div class="detail-body">{content}</div></details>'


def article(title, text, body='', *, label='', anchor='', css='study-block'):
    identity = f' id="{esc(anchor)}"' if anchor else ''
    badge = f'<span class="kind">{esc(label)}</span>' if label else ''
    return f'<article class="{css}"{identity}>{badge}<h3>{esc(title)}</h3><p>{esc(text)}</p>{body}</article>'


def table(headers, rows_html, *, css=''):
    head = ''.join(f'<th scope="col">{esc(label)}</th>' for label in headers)
    body = ''.join('<tr>' + ''.join(f'<td>{value}</td>' for value in row) + '</tr>' for row in rows_html)
    return (f'<div class="table-wrap" tabindex="0" role="region" aria-label="表格，可横向滚动">'
            f'<table class="{esc(css)}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>')


class _StudyChapters:
    def __init__(self, data, *, bundle_mode):
        self.data = data
        self.f = data['foresight']
        self.v3 = self.f['version'] == 3
        self.chapters = CHAPTER_MAP[self.f['version']]
        self.bundle_mode = bundle_mode
        self.reader = data['reader_contract']
        self.evidence = {item['id']: item for item in data['evidence']}
        self.directions = {item['id']: item for item in data['directions']}
        self.records = {item['id']: item for item in data['records']}
        self.questions = {item['id']: item for item in self.reader['questions']}
        self.recs = {item['id']: item for item in data['recommendations']}
        self.horizons = {item['id']: item for item in self.f['horizons']}
        self.nodes = {item['id']: item for item in self.f['roadmap']}
        self.macro, self.trend_series = series_data(data)

    def chapter_link(self, key, label):
        return link(self.chapters[key][0], label)

    def proof(self, eid):
        return link('proof-' + evidence_anchor(eid), eid, 'proof')

    def proofs(self, ids):
        return ' '.join(self.proof(eid) for eid in ids)

    def cited(self, item, field='evidence'):
        values = item.get(field, [])
        return '<div class="proofs">' + self.proofs(values) + '</div>' if values else ''

    def originals(self, e, number=None):
        return ' '.join(f'<a class="proof" href="{esc(d["url"])}" target="_blank" rel="noopener noreferrer">'
                        f'查看原文 · {esc(d["number"])}</a>' for d in e.get('documents', [])
                        if (number is None or d['number'] == number) and public_url(d['url']))

    def role_guides(self):
        groups = self.reader['role_guides']
        chapter_ids = chapter_lookup(self.f['version'])
        cards = []
        for role in ordered_roles(groups, self.reader['primary_role']):
            guide = groups[role]
            chapters = ''
            if self.v3 and guide.get('chapters'):
                chapters = '<div class="chips">' + ''.join(link(*chapter_ids[key]) for key in guide['chapters']) + '</div>'
            cards.append(article(guide['question'], guide['answer'],
                                 '<p>' + esc(guide['focus']) + '</p>' + self.cited(guide, 'evidence_ids') + chapters,
                                 label=ROLES[role]))
        return '<div class="role-grid">' + ''.join(cards) + '</div>'

    def direction_link(self, did):
        return link('dir-' + did, did + ' · ' + self.directions[did]['name'])

    def action_link(self, aid):
        rec = self.recs[aid]
        return link('act-' + aid, aid + ' · ' + self.directions[rec['direction_id']]['name'])

    def node_link(self, nid):
        return link('node-' + nid, nid + ' · ' + self.nodes[nid]['title'])

    def figure(self, fig, *, hero=False):
        image = f'<img src="{esc(fig["image"])}" alt="{esc(fig["alt"])}">'
        if self.v3 and 'crop' in fig and not hero:
            width, height = image_size(fig['image'])
            c = fig['crop']
            variables = (f'--ratio:{width / height * c["w"] / c["h"]:.10g};'
                         f'--native-width:{100 / c["w"]:.10g}%;--native-height:{100 / c["h"]:.10g}%;'
                         f'--offset-x:{-100 * c["x"] / c["w"]:.10g}%;--offset-y:{-100 * c["y"] / c["h"]:.10g}%')
            image = f'<div class="blueprint blueprint--crop" style="{variables}">{image}</div>'
        else:
            image = f'<div class="blueprint">{image}</div>'
        caption = fig.get('plain_caption', fig['caption']) if self.v3 else fig['caption']
        location = fig.get('figure_locator', fig['locator']) if self.v3 else fig['locator']
        return (f'<figure class="figure-card">{image}<figcaption><strong>{esc(fig["title"])}</strong>'
                f'<p>{esc(caption)}</p><small>{esc(location)} · {self.proof(fig["evidence_id"])}</small></figcaption>'
                f'<button type="button" class="figure-open js-only" aria-label="放大原图 · {esc(fig["title"])}" '
                f'data-title="{esc(fig["title"])}" data-plain="{esc(caption)}" data-location="{esc(location)}">'
                '放大原图</button></figure>')

    def _charts(self, tracks, instance, *, compact=False):
        views = []
        for index, group in enumerate(group_comparable_series(tracks)):
            prefix = instance if index == 0 else f'{instance}-{index + 1}'
            lag_note = self.macro.get('publication_lag_note', '') if instance == 'ch04-chart' else ''
            chart = render_series_svg(group, instance_id=prefix, compact=compact, lag_note=lag_note)
            if chart:
                css = ' series-chart--compact' if compact else ''
                chart = (f'<figure class="series-chart{css}"><div class="series-plot" tabindex="0" '
                         f'role="region" aria-label="走势坐标图">{chart}</div>'
                         f'{render_series_caption(group, lag_note=lag_note)}</figure>')
            labels = []
            for item in group:
                row = item['data']
                if not compact and chart and row.get('id') and len(item['complete_points']) >= 2:
                    labels.append(f'<button type="button" data-focus-series="{esc(row["id"])}" aria-pressed="false">'
                                  f'{esc(row.get("label", row["id"]))}</button>')
            buttons = '<div class="chart-legend js-only">' + ''.join(labels) + '</div>' if labels else ''
            tables = ''.join(render_series_table(item, self.proofs) for item in group) if not compact or not chart else ''
            views.append(f'<div class="series-view">{chart}{buttons}{tables}</div>')
        return ''.join(views)

    def hero(self):
        tracks = self.macro.get('series', []) or [item for group in self.trend_series for item in group]
        chart = self._charts(tracks, 'hero-chart', compact=True)
        figures = self.f.get('figures', [])
        options = []
        fallbacks = []
        images = []
        directions_with_image = set()
        for d in self.directions.values():
            did = d['id']
            options.append(f'<button class="direction-choice js-only" data-hero-direction="{esc(did)}" '
                           f'aria-pressed="false"><span>{esc(did)}</span><span>{esc(d["name"])}</span></button>')
            fallbacks.append(self.direction_link(did))
        for fig in sorted(figures, key=lambda fig: len(self.evidence[fig['evidence_id']].get('directions', []))):
            card = self.evidence[fig['evidence_id']]
            for did in card.get('directions', []):
                if did in self.directions and did not in directions_with_image:
                    directions_with_image.add(did)
                    images.append(f'<div class="hero-figure" data-for-direction="{esc(did)}" hidden>{self.figure(fig, hero=True)}</div>')
        prop = ('<div class="direction-list">' + ''.join(options) + '</div><noscript><p class="chips">'
                + ' '.join(fallbacks) + '</p></noscript>') if options else '<p>' + esc(self.f['candidate_gap']) + '</p>'
        preview = ''
        if chart or figures:
            image_area = (f'<div class="hero-figure" data-default-figure>{self.figure(figures[0], hero=True)}</div>'
                          + ''.join(images)) if figures else ''
            status = '<p class="chart-status js-only" data-hero-status aria-live="polite"></p>' if tracks else ''
            preview = ('<aside class="workspace-preview" aria-label="走势与原图预览">' + chart + status + image_area
                       + self.chapter_link('history', '查看时间线与统计口径')
                       + (' · ' + self.chapter_link('trends', '查看图件与来源') if figures else '') + '</aside>')
        return (f'<div class="workspace{" workspace--single" if not preview else ""}"><div class="workspace-brief">'
                f'<h1>{esc(self.data["title"])}</h1><p>{esc(self.reader["purpose"])}</p>'
                f'<p class="judgment">{esc(self.data["finding"])}</p>{prop}'
                f'<p class="hero-links">{self.chapter_link("comparison", "查看方向与适用条件")}</p></div>{preview}</div>')

    def first_read(self, item, title=''):
        first = item.get('first_read') if self.f['version'] >= 2 else None
        if first is None:
            return ''
        heading = '<h4>' + esc(first.get('title') or title) + '</h4>' if title else ''
        sources = self.cited(item) if title else ''
        return ('<div class="first-read">' + heading
                + facts([(label, first[key]) for key, label in FIRST_READ.items()]) + sources + '</div>')

    def selected(self, horizon):
        if self.f['version'] >= 2:
            return [self.recs[aid] for aid in horizon['recommendation_ids']]
        return [row for aid, row in self.recs.items() if aid in horizon['recommendation_ids']]

    def overview(self):
        output = [self.hero()] if self.v3 else [f'<p class="study-line">{esc(self.data["finding"])}</p>']
        for h in self.f['horizons']:
            q = self.questions[h['question_id']]
            selected = self.selected(h)
            status = '仅形成观察线索' if selected and all(r['action_kind'] == 'watch' for r in selected) else OUTCOMES[h['status']]
            previews = ''.join(self.first_read(r, r['id'] + ' · ' + self.directions[r['direction_id']]['name'])
                               for r in selected)
            body = previews + (self.cited(q, 'evidence_ids') if self.f['version'] == 1 else '')
            output.append(article(HORIZONS[h['id']] + ' · ' + h['window'], q['answer'], body, label=status))
            limit = h.get('reader_limit', q['boundary'])
            if limit:
                output.append(f'<p class="study-line">{esc(limit)}</p>')
        if self.f['version'] >= 2:
            points = ''.join(f'<li><strong>{esc(p["label"])}</strong><p>{esc(p["text"])}</p>{self.cited(p)}</li>'
                             for p in self.f['finding_points'])
            sources = ''.join(f'<p>{esc(HORIZONS[h["id"]])} · {self.proofs(self.questions[h["question_id"]].get("evidence_ids", []))}</p>'
                              for h in self.f['horizons'] if self.questions[h['question_id']].get('evidence_ids'))
            output.append(fold('建议依据哪些技术变化？', f'<ul class="finding-points">{points}</ul>' + sources))
        note = f'<p>{esc(self.f["scope_note"])}</p>' if self.f['version'] >= 2 else ''
        output.append('<details class="research-scope"><summary>研究范围与核对限制</summary>' + note
                      + f'<p>{esc(self.data["boundary"])}</p>'
                      + self.chapter_link('scope', '查看研究范围与阅读记录说明') + '</details>')
        if self.v3 and self.f.get('panorama'):
            fields = ('pain', 'reference', 'constraint', 'next_test')
            output.append(table(('方向', '问题', '参照', '限制', '下项验证', '证据'), (
                [self.direction_link(row['direction_id']), *(esc(row[key]) for key in fields), self.proofs(row['evidence'])]
                for row in self.f['panorama']
            )))
        return ''.join(output)

    def scope(self):
        reader = self.reader
        horizon_ids = {h['question_id'] for h in self.f['horizons']}
        top = facts([('研发问题', reader['purpose']), ('研究范围', reader['scope']),
                     *((HORIZONS[h['id']], h['window']) for h in self.f['horizons'])])
        reading = sum(r['reading'] == 'complete' and r['review'] != 'not_reviewed' for r in self.records.values())
        details = facts([('资料截止', self.data['cutoff']), ('分析基准日', reader['as_of']),
                         ('检索与取样', self.f['search_scope']), ('同族归并口径', self.f['family_rule']),
                         ('市场资料范围', reader['market_search']['statement']), ('适用边界', reader['common_boundary']),
                         ('阅读与复核覆盖', f'{len(self.records)} 条阅读记录，{reading} 条已全文复核')])
        details += ''.join(article(q['question'], q['answer'] + ' ' + q['boundary'], self.cited(q, 'evidence_ids'))
                           for q in reader['questions'] if q['id'] not in horizon_ids)
        details += ''.join(article(r['direction_id'] + ' · ' + self.directions[r['direction_id']]['name'], r['search_log'])
                           for r in self.f['direction_reviews'])
        details += '<p>' + link('catalog', '逐件阅读与复核台账') + '</p>'
        return top + (self.role_guides() if not self.v3 else '') + fold('取样、阅读范围与逐方向检索记录', details)

    def baseline(self):
        data = self.data
        body = '<p>' + esc(data['beginner_context']) + '</p><p>' + esc(data['current_landscape']) + '</p>'
        body += ''.join(article(row['title'], row['text'], self.cited(row)) for row in data['background'])
        if self.v3 and self.f.get('products'):
            body += table(('产品与型号', '地区与日期', '来源与范围', '参数', '限制', '证据'), (
                [esc(row['name'] + ' · ' + row['model']), esc(row['region'] + ' · ' + row['as_of']),
                 esc(PRODUCT_BASES[row['source_basis']] + ' · ' + row['scope_note']), esc(row['specs']),
                 esc(row['limits']), self.proofs(row['evidence'])] for row in self.f['products']
            ))
        if not self.v3 and self.f.get('figures'):
            body += '<div class="figures">' + ''.join(self.figure(fig) for fig in self.f['figures']) + '</div>'
        return body

    def history(self):
        macro = self.macro
        parts = []
        if macro:
            if macro.get('title'):
                parts.append(f'<h3>{esc(macro["title"])}</h3>')
            if macro.get('subtitle'):
                parts.append(f'<p>{esc(macro["subtitle"])}</p>')
            parts.append(self._charts(macro.get('series', []), 'ch04-chart'))
            for signal in macro.get('signals', []):
                period = ' — '.join(signal[key] for key in ('from_period', 'to_period') if key in signal)
                parts.append(f'<p>{esc(signal["text"])} · {esc(signal["series_id"])} {esc(period)} '
                             f'{self.proofs(signal["evidence"])}</p>')
            if macro.get('totals_table'):
                parts.append('<h3>专项总量</h3>' + table(('统计对象', '数量', '范围', '期间', '证据'), (
                    [esc(row['label']) + (' · ' + self.direction_link(row['direction_id']) if 'direction_id' in row else ''),
                     esc(f'{row["value"]} {UNITS[row["unit"]]["label"]}'), esc(row['scope']),
                     esc(row['period_range']), self.proofs(row['evidence'])] for row in macro['totals_table']
                )))
            if macro.get('total_note'):
                parts.append(f'<p>{esc(macro["total_note"])}</p>')
        events = sorted(self.data.get('timeline', []), key=lambda n: _event_date(n) or date.max)
        if not events:
            parts.append('<p>暂无已登记并定位原文的历史节点。</p>')
        else:
            route_names = {r['id']: r['name'] for r in self.data['routes']}
            cards = []
            for n in events:
                originals = ' '.join(self.originals(self.evidence[i], n['document_id']) for i in n['evidence'])
                route_links = ' '.join(link('route-' + rid, rid + ' · ' + route_names[rid]) for rid in n.get('route_ids', []))
                label = ' · '.join(v for v in (n.get('date') or '日期待核', DATES[n['date_type']], n['document_id'], n['attribution']) if v)
                cards.append(article(n['title'], n['change'], '<small>' + esc(n['locator']) + '</small>'
                                     + self.cited(n) + originals + ' ' + route_links,
                                     label=label, css='study-block event timeline-card'))
            parts.append('<p>日期对应所列文献事件。时间先后本身不表示技术继承、替代或上市。</p>'
                         '<div class="timeline">' + ''.join(cards) + '</div>')
        omitted = [i for i in self.evidence if not any(i in n['evidence'] for n in events)]
        note = f'<p>{esc(self.f["history_boundary"])}</p>'
        if omitted:
            note += '<p>仅列入证据索引：' + self.proofs(omitted) + '</p>'
        return ''.join(parts) + fold('日期与收录说明', note)

    def trends(self):
        parts = []
        if self.v3:
            figures = self.f.get('figures', [])
            parts.append('<div class="figures">' + ''.join(self.figure(fig) for fig in figures) + '</div>'
                         if figures else '<p>本次材料没有可嵌入的附图。</p>')
            if self.f.get('measurements'):
                parts.append(table(('指标', '数值', '工况与参照', '数据性质', '位置与证据'), (
                    [esc(row['metric']), esc(row['value_text'] + ' ' + row['unit']),
                     esc(row['condition'] + ' · ' + row['reference']), esc(MEASUREMENT_BASES[row['data_basis']]),
                     esc(row['locator']) + ' · ' + self.proof(row['evidence_id'])] for row in self.f['measurements']
                )))
        elif not self.f.get('figures'):
            parts.append('<p>本次材料没有可嵌入的附图。</p>')
        for t, tracks in zip(self.f['trends'], self.trend_series):
            context = facts([('趋势假设', t['hypothesis']), ('其他解释', t['alternative']), ('成立条件', t['condition']),
                             ('什么证据会改变判断', t['review_trigger'])])
            context += ''.join(render_series_table(item, self.proofs) for item in tracks)
            context += fold('核对这项趋势的来源关系', f'<p>{esc(t["independence"])}</p>')
            parts.append(article(t['title'], t['observation'], self.cited(t) + context, label='已观察到的变化'))
        if not self.f['trends']:
            parts.append(f'<p>{esc(self.f["trend_gap"])}</p>')
        for a in self.reader.get('assessments', []):
            ids = list(dict.fromkeys(a.get('evidence_ids', []) + a.get('external_evidence', [])))
            details = facts([('适用边界', a['boundary']), ('重新核查的条件', a['review_trigger'])])
            parts.append(article(a['subject'], a['conclusion'] + ' ' + a['reasoning'], details + self.proofs(ids)))
        return ''.join(parts)

    def scenarios(self, comparison):
        known = {row['id']: row for row in comparison.get('uncertainties', [])}
        associated = {uid for row in comparison['scenarios'] for uid in row.get('uncertainty_ids', [])}

        def uncertainty(uid):
            item = known[uid]
            return article(item['name'], item['range'], f'<p>{esc(item["basis"])}</p>' + self.cited(item))

        parts = []
        for row in comparison['scenarios']:
            unknowns = ''.join(uncertainty(uid) for uid in row.get('uncertainty_ids', []))
            parts.append(article(row['name'], row['judgment'],
                                 facts([('工况', row['conditions']), ('情境依据', row['why_plausible'])])
                                 + fold('这个情境仍待确认的因素', unknowns)))
        global_notes = ''.join(uncertainty(uid) for uid in known if uid not in associated)
        return ('<div class="scenario-grid">' + ''.join(parts) + '</div>'
                + (fold('全局/未分情境不确定因素', global_notes) if global_notes else ''))

    def matrix(self, comparison):
        scenarios = comparison['scenarios']
        criteria = comparison['criteria']
        cells = {(cell['scenario_id'], cell['direction_id'], cell['criterion_id']): cell
                 for cell in comparison['cells']}
        groups = []
        columns = []
        for index, scenario in enumerate(scenarios):
            tint = 'scenario-tint-a' if index % 2 == 0 else 'scenario-tint-b'
            groups.append(f'<th scope="colgroup" class="{tint} scenario-start" colspan="{len(criteria)}">'
                          f'{esc(scenario["name"])}</th>')
            columns.extend((scenario, criterion, tint + (' scenario-start' if i == 0 else ''))
                           for i, criterion in enumerate(criteria))
        criterion_headers = ''.join(f'<th scope="col" class="{css}">{esc(c["name"])}</th>' for _, c, css in columns)
        head = '<thead><tr><th scope="col" rowspan="2">候选方向</th>' + ''.join(groups) + '</tr><tr>' + criterion_headers + '</tr></thead>'
        body = []
        for did in comparison['direction_ids']:
            row = [f'<th scope="row">{self.direction_link(did)}</th>']
            for scenario, criterion, css in columns:
                cell = cells[(scenario['id'], did, criterion['id'])]
                row.append(f'<td class="{css}"><span class="cell-state">{STATES[cell["status"]]}</span>'
                           f'<small>{BASES[cell["basis_type"]]}</small><p>{esc(cell["reason"])}</p>{self.cited(cell)}</td>')
            body.append('<tr>' + ''.join(row) + '</tr>')
        requirements = ''.join(article(c['name'], c['requirement'],
                                        f'<p>{esc(c["basis"])}</p>' + self.cited(c),
                                        label='必须满足' if c['kind'] == 'mandatory' else '偏好条件') for c in criteria)
        matrix = (f'<div class="table-wrap" tabindex="0" role="region" aria-label="情境对比矩阵，可横向滚动">'
                  f'<table class="comparison-table">{head}<tbody>{"".join(body)}</tbody></table></div>')
        return ('<button class="js-only" type="button" data-toggle-matrix aria-controls="scenario-matrix" aria-pressed="false">'
                '展开对比矩阵</button>'
                + fold('逐情境、方向与判据的比较依据', matrix + requirements, anchor='scenario-matrix'))

    def comparison(self):
        f = self.f
        compare = self.data['method_support'].get('comparison')
        parts = []
        if compare:
            parts.extend([facts([('共同任务', compare['scope']), ('简单基准', compare['baseline']),
                                 ('比较深度', compare['depth'])]), self.scenarios(compare)])
            for item in compare.get('vulnerabilities', []):
                targets = ' · '.join(self.direction_link(did) for did in item['direction_ids'])
                scenario_names = {row['id']: row['name'] for row in compare['scenarios']}
                details = (f'<div class="chips">{targets}</div>'
                           + facts([('相关情境', '、'.join(scenario_names[sid] for sid in item['scenario_ids'])),
                                    ('失效原因', item['reason']), ('适配措施', item['adaptation']),
                                    ('切换信号', item['switch_signal'])]) + self.cited(item))
                parts.append(article('失效条件与切换', item['conditions'], details))
            for finding in compare.get('shared_findings', []):
                parts.append(f'<p>{esc(finding["text"])} {self.proofs(finding.get("evidence", []))}</p>')
            parts.append(self.matrix(compare))
        else:
            parts.append('<p>本次研究没有形成可按共同情境和判据逐项核对的比较矩阵。</p>')
        for route in self.data['routes']:
            details = facts([('路线演进', route['development']), ('适用限制', route['limitations'])]) + self.cited(route)
            parts.append(article(route['id'] + ' · ' + route['name'], route['task'] + ' ' + route['mechanism'],
                                 details, anchor='route-' + route['id']))
        if not self.data['routes']:
            parts.append(f'<p>{esc(f["route_gap"])}</p>')
        for d in self.directions.values():
            recs = [r for r in self.recs.values() if r['direction_id'] == d['id']]
            preview = (''.join(self.first_read(r, r['id'] + ' · ' + ACTIONS[r['action_kind']]) for r in recs)
                       if recs else self.first_read(d))
            labels = ['<span class="badge">证据状态 · ' + esc(d['evidence_state']) + '</span>'] if 'evidence_state' in d else []
            if 'decision_state' in d:
                labels.append('<span class="badge">决策阶段 · ' + esc(d['decision_state']) + '</span>')
            steps = d.get('narrative') or d['reasoning']
            process = ''.join(article(b.get('heading') or b.get('title') or '作用过程', b['text'], self.cited(b)) for b in steps)
            if d.get('mechanism_kind') in ('material', 'algorithm', 'process', 'system'):
                process += facts([('输入', d['input']), ('处理过程', d['process']), ('输出', d['output']),
                                  ('适用条件', d['application_conditions'])])
            if f['version'] >= 2:
                process = fold('查看技术过程与逐项出处', process)
            conditions = ''.join(f'<p>{esc(c["if"])} {esc(c["then"])}</p>' for c in d['conditions'])
            parts.append(article(d['id'] + ' · ' + d['name'], d['rationale'],
                                 ''.join(labels) + preview + conditions + process, anchor='dir-' + d['id']))
        if not self.directions:
            parts.append(f'<p>{esc(f["candidate_gap"])}</p>')
        return ''.join(parts)

    def readiness(self):
        f = self.f
        if not f['readiness']:
            return f'<p>{esc(f["candidate_gap"])}</p>'
        states = {'unknown': '未知', 'partial': '部分支持', 'supported': '已支持'}
        cards = []
        used_tier = False
        for row in f['readiness']:
            did = row['direction_id']
            dimensions = []
            for key, title in DIMENSIONS.items():
                item = row['dimensions'][key]
                label = states[item['status']]
                tier = item.get('tier') if self.v3 else None
                scale = ''
                if tier:
                    used_tier = True
                    step = list(TIER_LABELS).index(tier)
                    segments = ''.join('<i class="reached"></i>' if i <= step else '<i></i>' for i in range(4))
                    scale = (f'<div class="maturity-scale tier-{tier}" aria-hidden="true">{segments}</div>'
                             f'<p class="tier-label">{TIER_LABELS[tier]}</p>')
                    if item.get('tier_basis'):
                        scale += f'<p>{esc(item["tier_basis"])}</p>'
                dimensions.append(article(title, item['judgment'],
                                          scale + f'<p>{esc(item["gap"])}</p>' + self.cited(item), label=label))
            key_check = (facts([('关键验证', row['key_verification'])])
                         if self.v3 and 'key_verification' in row else '')
            cards.append(article(did + ' · ' + self.directions[did]['name'], row['bottleneck'],
                                 key_check + '<div class="maturity-grid">' + ''.join(dimensions) + '</div>'))
        legend = '<p class="tier-legend">四档依据　' + ' · '.join(TIER_LABELS.values()) + '</p>' if used_tier else ''
        return legend + ''.join(cards)

    def patent_boundary(self):
        if not self.directions:
            return f'<p>{esc(self.f["candidate_gap"])}</p>'
        parts = [f'<p>{esc(self.reader["common_boundary"])}</p>']
        for r in self.f['direction_reviews']:
            did = r['direction_id']
            name = self.directions[did]['name']
            related, docs, reviewed, direct = counts(r, self.records)
            related_label = '同族未统计' if related is None else f'相关同族 {related} 族'
            if reviewed is None:
                review_label = f'已全文复核 {docs} 份，覆盖同族未统计'
            else:
                review_label = f'已全文复核 {docs} 份、覆盖 {reviewed} 族'
            if related == 0:
                direct_label = '相关集合为空'
            elif not docs:
                direct_label = '尚无全文复核样本'
            elif direct is None:
                direct_label = '复核中直接披露尚待核定'
            else:
                direct_label = f'复核中直接披露 {direct} 族'

            def quantity(number, unit):
                return '未统计' if number is None else f'{number} {unit}'

            parts.append(article(did + ' · ' + name, r['conclusion'], label='方向结论'))
            detail = [facts([('方向与检索范围', r['target'] + ' ' + r['search_log']),
                             ('相关同族', quantity(related, '族')), ('已全文复核的公开文本', quantity(docs, '份')),
                             ('全文复核覆盖的同族', quantity(reviewed, '族')),
                             ('复核范围内直接披露组合的同族',
                              '不适用（尚无全文复核样本）' if docs == 0 and related != 0 else quantity(direct, '族'))])]
            if r.get('uncounted_reason'):
                detail.append(f'<p>{esc(r["uncounted_reason"])}</p>')
            members = []
            for member in r['members']:
                record = self.records[member['record_id']]
                number = record['document_id']
                if (local := member.get('located_finding')) is not None:
                    eid = local['evidence_id']
                    detail.append(article(number + ' · ' + local['locator'], local['text'],
                                          self.proof(eid) + self.originals(self.evidence[eid], number), label='已在原文定位'))
                state = {True: '直接披露', False: '按本次复核范围未找到完整组合', None: '未作整件披露统计'}[member['direct']]
                values = (number, member.get('family_id') or '同族待核', member.get('family_basis', ''),
                          READING[record['reading']], REVIEW[record['review']], record['read_scope'], state, member.get('locator', ''))
                members.append(f'<li>{esc(" · ".join(value for value in values if value))}</li>')
            if members:
                detail.append(fold(f'{did} · 逐件计数依据（{len(members)} 条记录）', '<ul>' + ''.join(members) + '</ul>'))
            original = r.get('closest')
            if original is None:
                detail.append(f'<p>最接近的专利尚未确定。{esc(r["closest_gap"])}</p>')
            for source in ([original] if original else []) + r.get('equally_close', []):
                e = self.evidence[source['evidence_id']]
                number = source['document_id']
                complete = any(self.records[m['record_id']]['document_id'] == number
                               and self.records[m['record_id']]['reading'] == 'complete'
                               and self.records[m['record_id']]['review'] != 'not_reviewed' for m in r['members'])
                heading = '最接近的专利及原文位置' if complete else '限定材料中最接近的原文 · 尚待全文复核'
                text = f'{e["title"]} · {source["locator"]}。{source["match"]} {source["difference"]}'
                detail.append(article(heading, text, self.proof(e['id']) + self.originals(e, number)))
            count_summary = f'{related_label} · {review_label} · {direct_label}'
            parts.append(f'<details class="ip-review" id="ip-{esc(did)}"><summary>'
                         f'<strong>{esc(did)} · {esc(name)}｜出处与复核</strong>'
                         f'<small>{esc(count_summary)}</small>'
                         '</summary><div class="detail-body">' + ''.join(detail) + '</div></details>')
            parts.append(facts([('尚缺的结构证据', r['structure_gap']), ('尚缺的性能证据', r['performance_gap']),
                                ('优先动作', r['next_step']), ('完成条件', r['completion'])]))
        return ''.join(parts)

    def experiment(self, row, *, anchor=''):
        did = row['direction_id']
        details = facts([('现在先做什么', row['check'])])
        if row['action_kind'] == 'engineering_validation':
            comparator = row['comparator']
            elimination = row['elimination']
            trigger, action = elimination['trigger'], elimination['action']
            if _without_whitespace(row['change_condition']) != _without_whitespace(trigger + action):
                details += facts([('什么情况改变安排', row['change_condition'])])
            details += article('对照 · ' + comparator['name'], comparator['mechanism'], self.cited(comparator))
            details += facts([('淘汰或调整候选方案的条件', trigger), ('条件成立时的处理', action)])
        else:
            details += facts([('什么情况改变安排', row['change_condition']), ('替代选择', row['alternative']),
                              ('复审信号', row['review_trigger'])])
        if row.get('scope_explanation'):
            details += f'<p>{esc(row["scope_explanation"])}</p>'
        if self.f['version'] >= 2:
            details = fold('具体安排与复核依据', details)
        gates = row.get('gates') if self.v3 else None
        if gates:
            label = '建议阈值' if gates['threshold_basis'] == 'suggested' else '已核实阈值'
            details = '<p class="gate-basis">' + label + '</p>' + facts(
                [(name, gates[key]) for key, name in GATE_LABELS.items()], 'study-facts experiment-gates') + details
        title = row.get('first_read', {}).get('title') or self.directions[did]['name']
        head = f'{row["id"]} · {did} · {STANCES[row["stance"]]} · {title}'
        return article(head, row['conditions'], self.first_read(row) + self.cited(row) + details,
                       label=ACTIONS[row['action_kind']], anchor=anchor, css='study-block experiment ' + row['action_kind'])

    def horizon(self, hid):
        h = self.horizons.get(hid)
        if not h:
            return '<p>本次限定任务未约定这一视野。</p>'
        q = self.questions[h['question_id']]
        selected = self.selected(h)
        limit = h.get('reader_limit', q['boundary'])
        body = article(q['question'], h['reason'] if selected else q['answer'], self.cited(q, 'evidence_ids'), label=h['window'])
        if limit:
            body += f'<p>{esc(limit)}</p>'
        if q['boundary'] != limit:
            body += fold('这组建议的资料范围', f'<p>{esc(q["boundary"])}</p>')
        if self.v3:
            return body + '<div class="chips">' + ''.join(self.action_link(r['id']) for r in selected) + '</div>'
        return body + ''.join(self.experiment(r) for r in selected)

    def experiments(self):
        indexes = ''.join(f'<div class="horizon-index" id="horizon-{hid}"><h3>{name}</h3>{self.horizon(hid)}</div>'
                            for hid, name in HORIZONS.items())
        ordered = dict.fromkeys(r['id'] for hid in HORIZONS if hid in self.horizons for r in self.selected(self.horizons[hid]))
        return indexes + ''.join(self.experiment(self.recs[aid], anchor='act-' + aid) for aid in ordered)

    def roadmap(self):
        parts = []
        as_of = date.fromisoformat(self.reader['as_of'])
        for node in self.nodes.values():
            bounds = ' — '.join(value for value in (node.get('from'), node.get('to')) if value)
            timing = ' · '.join(value for value in (bounds, window(node, as_of)) if value)
            details = facts([('时间依据', node['time_basis']), ('条件满足后', node['action']),
                             ('条件不成立时', node['fallback'])])
            if node['requires']:
                details += '<p>全部前置 · ' + '、'.join(self.node_link(nid) for nid in node['requires']) + '</p>'
            else:
                details += '<p>无必需前置节点。</p>'
            if self.v3 and node.get('requires_any'):
                details += '<p>至少满足一项 · ' + '、'.join(self.node_link(nid) for nid in node['requires_any']) + '</p>'
            if self.v3:
                for branch in node.get('branches', []):
                    details += ('<div class="route-branch"><p>' + self.action_link(branch['action_id'])
                                + ' · ' + esc(branch['trigger']) + '</p><p>分支前置 · '
                                + '、'.join(self.node_link(nid) for nid in branch['requires'])
                                + f'</p><p>分支门禁 · {esc(branch["gate"])}</p></div>')
            outcome = {'unknown': '尚未证实', 'achieved': '后续证据显示已兑现', 'not_achieved': '后续证据显示未兑现'}
            details += f'<p>兑现情况 · {outcome[node.get("outcome", "unknown")]} {self.proofs(node.get("outcome_evidence", []))}</p>'
            parts.append(article(node['id'] + ' · ' + node['title'], node['condition'], details + self.cited(node),
                                 label=timing, anchor='node-' + node['id']))
        return ''.join(parts) if parts else '<p>' + esc(self.f['roadmap_gap']) + '</p>'

    def portfolio(self):
        body = ''.join(f'<p>{esc(value)}</p>' for value in (
            self.f['portfolio'], self.f['resource_boundary'], self.data.get('decision_context', '')
        ) if value)
        if self.v3:
            body = self.role_guides() + body
            if self.f.get('portfolio_rows'):
                body += table(('步骤', '安排', '方法', '门禁', '去哪里核对'), (
                    [*(esc(row[key]) for key in ('step', 'brief', 'method', 'gate')),
                     ' · '.join(self.action_link(i) if i in self.recs else self.node_link(i) for i in row['target_ids'])
                     + self.cited(row)] for row in self.f['portfolio_rows']
                ))
            compare = self.data['method_support'].get('comparison')
            if compare:
                body += self.scenarios(compare) + self.chapter_link('comparison', '查看完整情境矩阵')
            body += '<div class="chips">' + ' '.join(self.action_link(aid) for aid in self.recs) + '</div>'
        return body + ''.join(article(plan['title'], plan['text']) for plan in self.data.get('plan', []))

    def decisions(self):
        parts = []
        for item in self.reader.get('decision_summary', []):
            parts.append(article(item['action'], item['basis'], facts([('关键未知', item['uncertainty']),
                                  ('改变判断时', item['if_reversed'])]) + self.cited(item, 'evidence_ids')))
        for row in self.f.get('decisions', []):
            parts.append(article(row['id'] + ' · ' + row['question'], row['options_summary'],
                                 (facts([('负责角色', row['owner'])]) if 'owner' in row else '') + self.cited(row),
                                 label=DECISION_STATES.get(row.get('status'), '待决定')))
        for row in self.f.get('blind_spots', []):
            parts.append(article(row['id'] + ' · ' + row['description'], row['impact'], self.cited(row),
                                 label='研究盲点' if row.get('evidence') else '待核查盲点'))
        for row in self.f.get('revisit_triggers', []):
            targets = ' '.join(self.action_link(i) if i in self.recs else self.direction_link(i) for i in row.get('target_ids', []))
            parts.append(article(row['id'] + ' · ' + row['trigger'], row['action'], targets + self.cited(row), label='复审触发'))
        for row in self.data['method_support'].get('evidence_actions', []):
            parts.append(article(row['id'] + ' · ' + row['question'], row['decision'],
                                 facts([('已知资料', row['known']), ('补证方法', row['approach']),
                                        ('停止条件', row['stop_rule']), ('无结论时', row['inconclusive'])]) + self.cited(row),
                                 label='补证行动'))
        return ''.join(parts) + f'<p>{esc(self.f["revisit"])}</p>'

    def sources(self):
        check = self.data['method_support']['research_check']
        note = f'<p>{esc(self.f["update_note"])} {esc(self.f["revisit"])}</p>' + facts(
            [('内容核对', check['content_review']), ('阅读复核', check['reading_review'])])
        body = [fold('本版的核对与更新记录', note)]
        bundle = ''
        if self.bundle_mode:
            bundle = '<div class="bundle-links">' + ' · '.join(screen_link('./' + file, label) for file, label in (
                ('catalog.html', '打开独立台账'), ('reading.csv', '下载阅读 CSV'), ('research-data.json', '打开研究 JSON')
            )) + '</div>'
        offline = ('<noscript><p>本页内嵌研究数据。启用脚本可下载 JSON。</p></noscript>' if not self.bundle_mode else '')
        body.append(bundle + '<button type="button" class="js-only" data-download-json>下载完整研究 JSON</button>'
                    '<p>本页内嵌完整研究数据和附图。外发前请确认输入已脱敏。</p>' + offline)
        for eid, e in self.evidence.items():
            badge = '主样本' if e['in_sample'] else '补充'
            records = []
            for rid in e.get('record_ids', []):
                r = self.records[rid]
                group = '主样本' if r['in_sample'] else '补充'
                records.append(f'<li>{esc(rid)} · {esc(r["document_id"])} '
                               f'<span class="badge">{group} · {READING[r["reading"]]} · {REVIEW[r["review"]]}</span></li>')
            reading = '<ul class="record-badges">' + ''.join(records) + '</ul>' if records else '<p>无关联阅读记录。</p>'
            detail = (f'<p>{esc(e["disclosure"])}</p><p>{esc(e["location"])}</p><p>{esc(e["limitation"])}</p>'
                      f'<p>来源性质与出处 · {esc(e["kind"])} · {esc(e["origin"])}</p>'
                      f'{self.originals(e)}<h4>关联记录的阅读与复核</h4>{reading}'
                      '<button type="button" class="return js-only" data-return hidden>返回原位</button>')
            body.append(f'<details class="evidence-note" id="proof-{evidence_anchor(eid)}">'
                        f'<summary>{esc(eid)} · {esc(e["title"])} <span class="badge">{badge}</span></summary>'
                        f'<div class="detail-body">{detail}</div></details>')
        return ''.join(body) + fold('逐件阅读与复核记录', catalog_table(self.data), anchor='catalog')


def render_foresight(data, *, bundle_mode=False):
    study = _StudyChapters(data, bundle_mode=bundle_mode)
    handlers = {'overview': study.overview, 'scope': study.scope, 'baseline': study.baseline, 'history': study.history,
                'trends': study.trends, 'comparison': study.comparison, 'readiness': study.readiness,
                'patent_boundary': study.patent_boundary, 'near': lambda: study.horizon('near'),
                'reserve': lambda: study.horizon('reserve'), 'experiments': study.experiments,
                'roadmap': study.roadmap, 'portfolio': study.portfolio, 'decisions': study.decisions, 'sources': study.sources}
    sections = []
    nav = []
    for key, (cid, title) in study.chapters.items():
        sections.append(f'<section class="chapter" id="{cid}"><header class="chapter-header">'
                        f'<span class="chapter-num">{cid[1:]}</span><h2>{esc(title)}</h2></header>{handlers[key]()}</section>')
        nav.append(link(cid, f'{cid[1:]} {title}'))
    title = esc(data['title'])
    fver = study.f['version']
    identity = fingerprint(data)
    css = foresight_asset('reading.css').read_text(encoding='utf-8')
    js = foresight_asset('reading.js').read_text(encoding='utf-8')
    payload = canonical(data).translate(str.maketrans({'~': '~t', '<': '~l', '\u2028': '~8', '\u2029': '~9'}))
    status = ('研究进行中' if data['method_support']['research_check']['status'] == 'in_progress' else '范围内研究已完成')
    intro = (f'<header class="study-intro"><h1>{title}</h1><p>{esc(study.reader["purpose"])}</p>'
             f'<small>{status} · 资料截止 {esc(data["cutoff"])} · 分析基准日 {esc(study.reader["as_of"])}</small></header>')
    if study.v3:
        intro = (f'<p class="study-meta">{status} · 资料截止 {esc(data["cutoff"])} '
                 f'· 分析基准日 {esc(study.reader["as_of"])}</p>')
    return f'''<!doctype html><html class="no-js" lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<style>{css}</style></head>
<body class="study" data-report-key="rdc-v{fver}-report-{identity[:16]}" data-foresight-version="{fver}" id="top">
<header class="topbar"><div class="topline"><a class="brand" href="#top">研发罗盘</a>
<div class="desk-tools"><button id="read-all" type="button" class="js-only" aria-pressed="false">展开全文</button>
<button type="button" class="js-only" data-print>打印 A4</button></div>
<details class="mobile-fallback"><summary>目录与工具</summary><div class="drawer">
<div class="drawer-tools"><button type="button" class="js-only" data-toggle-all aria-pressed="false">展开全文</button>
<button type="button" class="js-only" data-print>打印 A4</button></div>
<nav class="drawer-nav" aria-label="移动章节导航">{"".join(nav)}</nav></div></details></div>
<nav class="toc" aria-label="章节导航">{"".join(nav)}</nav></header>
<main>{intro}{"".join(sections)}</main>
<button class="return-dock js-only" type="button" data-return hidden>返回原位</button>
<script type="text/plain" id="research-data-payload">{payload}</script><script>{js}</script></body></html>'''
