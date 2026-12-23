"""Historical schema 1 validation and shared report components."""
from datetime import date
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from core import chips, esc, evidence_anchor, para, require_text, rows, section, validate_image

ROLES = ['材料披露', '方案差异', '可能能力', '成立条件', '尚存假设']


def validate_legacy(data):
    if not isinstance(data, dict) or type(data.get('schema_version')) is not int or data['schema_version'] != 1:
        raise ValueError('schema_version must be 1')
    if 'report_contract_version' in data and type(data['report_contract_version']) is not int:
        raise ValueError('report_contract_version must be an integer')
    if 'foresight' in data or data.get('report_contract_version') == 3:
        raise ValueError('Future reports require schema_version 4')
    require_text(data, ['title', 'cutoff', 'finding', 'opportunity', 'judgment', 'boundary'])
    date.fromisoformat(data['cutoff'])
    directions = rows(data, 'directions')
    evidence = rows(data, 'evidence')

    def ids(items, prefix):
        found = set()
        for row in items:
            require_text(row, ['id'])
            value = row['id']
            if prefix == 'E':
                evidence_anchor(value)
            if value in found or (prefix == 'D' and not re.fullmatch(r'D[1-9]\d*', value)):
                raise ValueError('Duplicate or invalid ' + prefix + ' IDs')
            found.add(value)
        return found

    direction_ids, evidence_ids = ids(directions, 'D'), ids(evidence, 'E')

    def links(values, allowed, label):
        # Schema 1 historically allowed the same reference more than once.
        if not isinstance(values, list) or any(not isinstance(x, str) or x not in allowed for x in values):
            raise ValueError('Unresolved ' + label + ' reference')

    for d in directions:
        require_text(d, ['name', 'benefit', 'tradeoff', 'judgment', 'evidence_state', 'decision_state'])
        steps = rows(d, 'reasoning')
        if len(steps) != 5:
            raise ValueError(d['id'] + ': requires five reasoning steps')
        for step in steps:
            if not step.get('title') or not step.get('text'):
                raise ValueError('Incomplete reasoning step')
            links(step.get('evidence', []), evidence_ids, 'evidence')
        conditions = rows(d, 'conditions')
        if not conditions or any(not c.get('if') or not c.get('then') for c in conditions):
            raise ValueError('Missing conditional judgment')
        if d.get('figure') not in (None, ''):
            validate_image(d['figure'], {'svg+xml', 'png', 'jpeg'}, allow_layout_whitespace=True)
            if not d.get('caption'):
                raise ValueError('Figure requires an explanatory caption')
    for e in evidence:
        require_text(e, ['title', 'summary', 'source_role', 'location', 'disclosure', 'limitation'])
        if not isinstance(e.get('in_sample'), bool):
            raise ValueError('in_sample must explicitly be true or false')
        links(e.get('directions', []), direction_ids, 'direction')
        for doc in rows(e, 'documents') if 'documents' in e else []:
            require_text(doc, ['number', 'url'])
            validate_public_url(doc['url'], 'Invalid public source URL')

    previous = None
    for node in rows(data, 'timeline') if 'timeline' in data else []:
        require_text(node, ['date', 'title', 'change'])
        current = date.fromisoformat(node['date'])
        if previous is not None and current < previous:
            raise ValueError('Timeline must be sorted by publication date')
        previous = current
        links(node.get('evidence', []), evidence_ids, 'evidence')
    for row in rows(data, 'periods') if 'periods' in data else []:
        if not row.get('conclusion') or not row.get('basis'):
            raise ValueError('Period needs a conclusion and basis')
        if 'label' not in row:
            raise ValueError('Period needs a label')
    for log in rows(data, 'worklog') if 'worklog' in data else []:
        if not all(log.get(x) for x in ['question', 'action', 'finding', 'remaining']):
            raise ValueError('Incomplete evidence work log')
    for source in rows(data, 'references') if 'references' in data else []:
        require_text(source, ['url'])
        if not source.get('title'):
            raise ValueError('Invalid reference source')
        validate_public_url(source['url'], 'Invalid reference source')


def validate_public_url(value, error_message):
    try:
        url = urlsplit(value)
    except ValueError:
        raise ValueError(error_message) from None
    if url.scheme not in ('http', 'https') or not url.netloc:
        raise ValueError(error_message)


def report_document(title, body, payload, *, style='', script=''):
    template = (Path(__file__).resolve().parents[1] / 'assets/report.html').read_text(encoding='utf-8')
    if style:
        template = template.replace('</head>', '<style>' + style + '</style></head>', 1)
    if script:
        template = template.replace('</body>', '<script>' + script + '</script></body>', 1)
    payload = payload.replace('<', '\\u003c').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    return (template.replace('__REPORT_DATA__', payload, 1)
            .replace('<title>研发罗盘</title>', f'<title>{esc(title)}</title>', 1)
            .replace('<!-- REPORT_BODY -->', body, 1))


def section_content(markup):
    """Retain the old utility for callers with pre-rendered sections."""
    match = re.fullmatch(r'<section id="[^"]+"><div class="section-head">.*?</div>(.*)</section>', markup, re.S)
    if not match: raise ValueError('Cannot preserve inherited report section')
    return match[1]

def comparison_body(dirs):
    parts = []
    if dirs:
        fields=['可能形成的产品能力','主要取舍','当前判断']
        parts.append('<label class="compare-control">比较项<select id="compare-field">'+''.join(f'<option value="{i}" {"selected" if i==2 else ""}>{x}</option>' for i,x in enumerate(fields))+'</select></label><div class="table-wrap"><table class="comparison" data-field="2"><thead><tr><th>候选方向</th>'+''.join(f'<th data-column="{i}">{x}</th>' for i,x in enumerate(fields))+'</tr></thead><tbody>')
        for d in dirs:parts.append(f'<tr><th scope="row"><a href="#r-{d["id"]}">{d["id"]} {esc(d["name"])}</a></th>'+''.join(f'<td data-column="{i}">{esc(d[k])}</td>' for i,k in enumerate(['benefit','tradeoff','judgment']))+'</tr>')
        parts.append('</tbody></table></div>')
    else:parts.append('<p class="empty">当前资料尚不足以形成具体方向；已知发现与覆盖边界见上方。</p>')
    return ''.join(parts)


def evidence_body(dirs, ev, *, include_locations=False):
    unit = '张详细证据卡' if include_locations else '个条目'
    parts = []
    parts.append('<div class="filter"><input id="e-search" type="search" aria-label="搜索证据" placeholder="搜索编号、标题或结构"><select id="e-filter" aria-label="按方向筛选"><option value="">全部方向</option>'+''.join(f'<option value="{d["id"]}">{d["id"]} {esc(d["name"])}</option>' for d in dirs)+f'</select><button class="btn" id="e-reset">重置筛选</button><output id="e-count" aria-live="polite">{len(ev)} {unit}</output></div><div class="evidence-list">')
    for e in ev:
        meta=e['source_role']+' · '+('计入主样本' if e['in_sample'] else '未计入主样本')
        docs=' · '.join(f'<a href="{esc(d["url"])}" rel="noopener">{esc(d["number"])}</a>' for d in e.get('documents',[]))
        locations = ''
        if include_locations:
            locations = ''.join(
                f'<p><strong>{esc(doc["number"])}：</strong>{esc(loc["statement"])} · {esc(loc["locator"])}</p>'
                for doc in e.get('documents', []) for loc in doc.get('locations', [])
            )
        parts.append(f'<details class="evidence-item" id="e-{evidence_anchor(e["id"])}" data-routes="{esc(" ".join(e.get("directions",[])))}"><summary><strong>{esc(e["id"])} {esc(e["title"])}</strong><span class="e-summary">{esc(e["summary"])}</span><span class="e-meta">{esc(meta)}</span></summary><div class="e-detail">{para(e.get("publication",""))}<p>{docs}</p><p><strong>原文位置：</strong>{esc(e["location"])}</p>{locations}{para(e["disclosure"])}<p><strong>判断边界：</strong>{esc(e["limitation"])}</p></div></details>')
    parts.append(f'</div><p class="empty" id="e-empty" {"hidden" if ev else ""}>没有匹配的证据，可更换关键词或重置筛选。</p>')
    return ''.join(parts)


def followup_body(data):
    parts = []
    parts.append('<ol class="worklog">'+''.join(f'<li><h3>{esc(n["question"])}</h3><p><strong>已完成：</strong>{esc(n["action"])}</p><p><strong>判断变化：</strong>{esc(n["finding"])}</p><p><strong>剩余未知：</strong>{esc(n["remaining"])}</p></li>' for n in data.get('worklog',[]))+'</ol>')
    parts.append('<p class="judgment">'+esc(data.get('decision_boundary',data['boundary']))+'</p>')
    if data.get('appendix') or data.get('references'):
        parts.append('<details class="appendix"><summary>检索记录、方法与完整边界</summary><div class="appendix-body">'+''.join(para(p) for p in data.get('appendix',[])))
        if data.get('references'):parts.append('<p><strong>补充来源与方法：</strong></p><ul>'+''.join(f'<li><a href="{esc(s["url"])}" rel="noopener">{esc(s["title"])}</a></li>' for s in data['references'])+'</ul>')
        parts.append('</div></details>')
    return ''.join(parts)


def render_legacy(data):
    validate_legacy(data)
    heading=lambda id,title,desc: f'<section id="{id}"><div class="section-head"><h2>{esc(title)}</h2><p>{esc(desc)}</p></div>'
    dirs=data['directions'];ev=data['evidence']; parts=[]
    nav=[('summary','研究结论'),('compare','方向比较'),('routes','结构与依据')]
    if data.get('timeline') or data.get('periods'):nav.append(('timeline','时间与变化'))
    nav.extend([('evidence','证据索引'),('next','补证与边界')])
    parts.append('<header class="top"><div class="wrap"><span class="brand">研发罗盘</span><nav aria-label="报告目录">'+''.join(f'<a href="#{a}">{b}</a>' for a,b in nav)+'</nav></div></header><main class="wrap">')
    parts.append(f'<div id="summary"><p class="meta">研发方向预研 · 资料截至 {esc(data["cutoff"])}</p><h1>{esc(data["title"])}</h1><div class="executive">')
    for k,label in [('finding','研究发现'),('opportunity','产品机会'),('judgment','当前判断')]:parts.append(f'<p><strong>{label}：</strong>{esc(data[k])}</p>')
    parts.append('</div>'+para(data['boundary']).replace('<p>','<p class="boundary">'))
    parts.append('<div class="scope">'+''.join(f'<span>{esc(x)}</span>' for x in data.get('scope',[]))+'</div><p class="key">D 为方向编号，E 为证据编号；编号不表示优先级。披露、推断与实测分别说明。</p><div class="toolbar"><a class="btn" id="data-download" download="research-data.json">下载研究数据</a><button class="btn" id="print">打印完整报告</button></div></div>')
    parts.append(section('compare', '机会在哪里，什么条件下更合适', comparison_body(dirs),
                         '同一列比较全部方向；具体结构和依据在下方展开。'))
    parts.append(heading('routes','结构差异怎样形成产品机会','材料披露说明来源事实；可能能力是比较推断；尚存假设保留待验证部分。'))
    for d in dirs:
        parts.append(f'<article class="route" id="r-{d["id"]}"><h3>{d["id"]} {esc(d["name"])}</h3><p class="judgment">{esc(d["judgment"])}</p><div class="states"><span>证据状态：{esc(d["evidence_state"])}</span><span>决策阶段：{esc(d["decision_state"])}</span></div><div class="route-grid {"" if d.get("figure") else "no-figure"}">')
        if d.get('figure'):parts.append(f'<figure><div class="figure-scroll" tabindex="0" role="region" aria-label="{d["id"]} 结构图，可横向滚动查看"><img src="{esc(d["figure"])}" alt="{esc(d["caption"])}"></div><figcaption><span class="figure-hint">结构图可左右滑动查看。</span>{esc(d["caption"])}</figcaption></figure>')
        parts.append('<ol class="steps">')
        for role,step in zip(ROLES,d['reasoning']):parts.append(f'<li><span class="step-role">{role}</span><h4>{esc(step["title"])}</h4>{para(step["text"])}{chips(step.get("evidence",[]))}</li>')
        parts.append('</ol></div><div class="conditions"><h4>哪些条件会改变取舍</h4><dl>'+''.join(f'<dt>{esc(c["if"])}</dt><dd>{esc(c["then"])}</dd>' for c in d['conditions'])+'</dl></div></article>')
    parts.append('</section>')
    if data.get('timeline') or data.get('periods'):
        parts.append(heading('timeline','公开时间与技术变化','按公开时间展示并行做法；时间先后不代表继承、上市或行业采用。'))
        parts.append('<ol class="timeline">'+''.join(f'<li><time datetime="{n["date"]}">{n["date"]}</time><h3>{esc(n["title"])}</h3>{para(n["change"])}{chips(n.get("evidence",[]))}</li>' for n in data.get('timeline',[]))+'</ol>')
        parts.append('<div class="periods">'+''.join(f'<article class="period"><span class="meta">{esc(n["label"])}</span><h3>{esc(n["conclusion"])}</h3>{para(n["basis"])}</article>' for n in data.get('periods',[]))+'</div></section>')
    parts.append(section('evidence', '逐条看了哪些证据', evidence_body(dirs, ev),
                         '每条先显示披露要点，再展开原文位置、来源与限制。'))
    parts.append(section('next', '已完成的补证与当前边界', followup_body(data),
                         '先说明已经解决了什么，再说明哪份新资料会改变判断。'))
    parts.append('<footer>研发罗盘 · 证据支撑的条件判断</footer></main>')
    return report_document(data['title'], ''.join(parts), json.dumps(data, ensure_ascii=False))
