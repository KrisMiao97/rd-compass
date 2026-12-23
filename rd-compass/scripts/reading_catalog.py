"""Reading ledger shared by the report formats."""
import ipaddress
import re
import unicodedata
from urllib.parse import unquote, urlsplit

from core import esc, evidence_anchor, fingerprint

READING = {'not_started': '未开始', 'screened': '初筛', 'targeted': '定点补读', 'complete': '完整阅读'}
REVIEW = {'not_reviewed': '未复核', 'self_checked': '原分析者回查', 'independent': '独立复核'}


def catalog_rows(data):
    for r in data['records']:
        cards = [e['id'] for e in data['evidence'] if r['id'] in e.get('record_ids',[])]
        yield [r['id'],r['document_id'],'主样本' if r['in_sample'] else '补充',READING[r['reading']],r['read_scope'],REVIEW[r['review']],', '.join(cards),data['data_version']]

HEADERS = ['记录ID','文献及版本','来源范围','阅读状态','实际阅读范围','复核状态','关联证据卡','数据版本']

_PATH_MARKERS = {
    'local-uri': re.compile(r'(?i)(?<![a-z0-9_])file\s*:'),
    'unsafe-scheme': re.compile(r'(?i)(?<![a-z0-9_])(?:data|blob|javascript)\s*:'),
    'local-path': re.compile(
        r"""(?i)/(?:users|volumes|private|var/folders|var/tmp|tmp|root|etc|mnt|media)(?=/|$|[?#&\s"'<>])"""
        r"""|(?<![a-z0-9_])[a-z]:[/\\]""",
    ),
    'unc-path': re.compile(r'(?<!\\)\\\\[^\\\s/]+\\[^\\\s/]+'),
    'relative-path': re.compile(r'(?i)(?<![a-z0-9_.])\.\.[/\\]|/\.\.$'),
}
_WEB_PATH_EXCEPTIONS = (
    ('local-path', re.compile(r"""(?i)/(?:home|var)(?=/|$|[?#&\s"'<>])""")),
    ('relative-path', re.compile(
        r"""(?i)(?<![a-z0-9_.])(?:\.|~)[/\\]|(?<![a-z0-9_.-])"""
        r"""(?:report\.html|catalog\.html|reading\.csv|research-data\.json|manifest\.json)(?![a-z0-9_.-])""",
    )),
)
_CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f]')
_AUTHORITY = re.compile(r'(?:\[[^\[\]]+\]|[^:\[\]]+)(?::[0-9]+)?')
_DOUBLE_SLASH_PATH = re.compile(r'//[^\s/]+[/\\]')
_HTTP_SCHEME = r'(?<![a-z0-9_])https?:'
_HTTP_PROTOCOL_END = re.compile(_HTTP_SCHEME + r'\Z', re.IGNORECASE)
TEXT_HTTP_URL = re.compile(_HTTP_SCHEME + r"""//[^\s<>"'()\[\]{}]+""", re.IGNORECASE)
URL_END_PUNCTUATION = '。，、；：）》】.,;:)]'


def _decode_variants(text):
    """Yield the literal input and up to five successive percent decodings."""
    yield text
    for _ in range(5):
        decoded = unquote(text)
        if decoded == text:
            break
        yield decoded
        text = decoded


def _has_non_public_double_slash(normalized, *, depth=0) -> bool:
    for match in _DOUBLE_SLASH_PATH.finditer(normalized):
        start = match.start()
        if depth >= 2:
            return True
        # Only the six characters immediately before the slashes can contain the scheme.
        protocol = _HTTP_PROTOCOL_END.search(normalized, max(0, start - len('https:')), start)
        if protocol is None:
            return True
        candidate = TEXT_HTTP_URL.match(normalized, protocol.start())
        if candidate is None or not _public_url(candidate[0].rstrip(URL_END_PUNCTUATION), depth=depth + 1):
            return True
    return False


def local_path_reason(text, *, allow_web_path_segments=False, depth=0):
    """Return the shared diagnostic for a local path or unsafe scheme."""
    patterns = tuple(_PATH_MARKERS.items())
    if not allow_web_path_segments:
        patterns += _WEB_PATH_EXCEPTIONS
    variants = tuple(unicodedata.normalize('NFKC', value).replace('\x00', '') for value in _decode_variants(text))
    for normalized in variants:
        for reason, pattern in patterns:
            if pattern.search(normalized):
                return reason
    if any(_has_non_public_double_slash(normalized, depth=depth) for normalized in variants):
        return 'unc-path'
    return None


def has_local_path_marker(text, *, allow_web_path_segments=False):
    return local_path_reason(text, allow_web_path_segments=allow_web_path_segments) is not None


def public_url(value):
    """Recognize a public HTTP(S) link without any network lookup."""
    return _public_url(value, depth=0)


def _public_url(value, *, depth):
    if not isinstance(value, str) or not re.match(r'(?i)^https?://', value):
        return False
    if re.search(r'[\s\\]', value) or any(_CONTROL.search(form) for form in _decode_variants(value)):
        return False
    try:
        url = urlsplit(value)
        host = url.hostname
        if (not host or url.username is not None or url.password is not None
                or not _AUTHORITY.fullmatch(url.netloc)):
            return False
        if url.port == 0 or '%' in host:
            return False
        if (local_path_reason(url.path, allow_web_path_segments=True, depth=depth)
                or any(local_path_reason(part, depth=depth) for part in (url.query, url.fragment))):
            return False
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if '[' in url.netloc or ']' in url.netloc:
                return False
            labels = host.encode('idna').decode('ascii').removesuffix('.').split('.')
        else:
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
                address = address.ipv4_mapped
            return address.is_global and not address.is_multicast
    except (ValueError, UnicodeError):
        return False
    return (
        2 <= len(labels) and len('.'.join(labels)) <= 253
        and 'localhost' not in labels
        and labels[-1] not in {'local', 'internal', 'home', 'lan', 'test', 'invalid', 'onion'}
        and not re.fullmatch(r'(?:0x[0-9a-f]+|[0-9]+)', labels[-1])
        and all(re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?', label) for label in labels)
    )


def screen_link(href, label):
    text = esc(label)
    return (f'<span class="screen-only"><a href="{esc(href)}">{text}</a></span>'
            f'<span class="print-only">{text}</span>')


def _record_document(record, value):
    document = esc(value)
    title = record.get('title')
    if isinstance(title, str) and title.strip():
        document += f'<br>{esc(title)}'
    url = record.get('source_url')
    if public_url(url):
        document += f'<br><a href="{esc(url)}" target="_blank" rel="noopener noreferrer">查看公开来源</a>'
    elif isinstance(url, str) and url.strip():
        # Show legacy source text on screen without emitting a local URI or path in print.
        document += f'<span class="screen-only legacy-source">{esc(url)}</span>'
    return document


def catalog_table(data, *, standalone=False):
    prefix = 'proof-' if data['schema_version'] == 4 else 'e-'
    cards_by_record = {record['id']: [] for record in data['records']}
    for card in data['evidence']:
        eid = card['id']
        fragment = '#' + prefix + evidence_anchor(eid)
        link = (screen_link('./report.html' + fragment, eid) if standalone else
                f'<a href="{esc(fragment)}">{esc(eid)}</a>')
        for rid in card.get('record_ids', []):
            if rid in cards_by_record:
                cards_by_record[rid].append(link)

    body = []
    for row in data['records']:
        document = _record_document(row, row['document_id']) if standalone else esc(row['document_id'])
        cells = (esc(row['id']), document, '主样本' if row['in_sample'] else '补充',
                 READING[row['reading']], esc(row['read_scope']), REVIEW[row['review']],
                 '、'.join(cards_by_record[row['id']]), esc(data['data_version']))
        body.append('<tr>' + ''.join(f'<td data-label="{label}"><div>{cell}</div></td>'
                                     for label, cell in zip(HEADERS, cells)) + '</tr>')
    head = ''.join(f'<th scope="col">{label}</th>' for label in HEADERS)
    return f'<div class="table-wrap generic"><table><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'


def catalog_document(data, *, report_href='./report.html'):
    if report_href != './report.html':
        raise ValueError('report_href must be ./report.html')
    identity = fingerprint(data)
    version = data['foresight']['version'] if data['schema_version'] == 4 else data['schema_version']
    back = screen_link(report_href + '#catalog', '返回主报告')
    return f'''<!doctype html>
<html class="no-js" lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>逐件阅读与复核记录</title>
<style>{CATALOG_STYLE}</style></head>
<body data-report-key="rdc-v{version}-catalog-{identity[:16]}"><header class="topbar"><span>研发罗盘</span><div>{back}
<button class="js-only" type="button" data-print>打印 A4</button></div></header>
<main><h1>逐件阅读与复核记录</h1><p>数据版本 {esc(data['data_version'])}</p>
{catalog_table(data, standalone=True)}<span hidden data-fingerprint="{identity}">{identity}</span></main>
<script>document.documentElement.classList.replace('no-js', 'js');
document.querySelector('[data-print]').addEventListener('click', () => window.print());</script></body></html>'''


CATALOG_STYLE = '''
:root{color-scheme:light;--paper:#fff;--bench:#f3f5f7;--ink:#101418;--slate:#4d5761;
  --line:#dce1e7;--accent:#0c6b5e;--selected:#e9f5f2}
*{box-sizing:border-box}
body{margin:0;background:var(--bench);color:var(--ink);font:16px/1.6 system-ui,sans-serif}
a{color:var(--accent);text-underline-offset:.18em}
button{font:inherit;color:var(--accent);background:var(--paper);border:1px solid var(--accent);
  border-radius:4px;padding:3px 9px;cursor:pointer}
:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
.topbar{position:sticky;z-index:2;top:0;height:48px;display:flex;align-items:center;
  justify-content:space-between;gap:12px;padding:0 clamp(12px,4vw,48px);
  background:var(--paper);border-bottom:1px solid var(--line);font-size:14px;font-weight:650}
.topbar button{margin-inline-start:8px}
main{max-width:1360px;margin:auto;padding:clamp(12px,4vw,48px)}
h1{font-size:clamp(24px,4vw,40px);line-height:1.25;margin:0}
main>p{color:var(--slate)}
table{width:100%;border-collapse:collapse;background:var(--paper);font-size:14px}
td,th{text-align:left;vertical-align:top;padding:10px;border:1px solid var(--line);overflow-wrap:anywhere}
th{background:var(--selected)}
.print-only,.no-js .js-only{display:none}
.legacy-source{display:block;color:var(--slate)}
@media(min-width:1050px){:is(td,th):is(:nth-child(1),:nth-child(3),:nth-child(4),:nth-child(6)){white-space:nowrap}}
@media screen and (max-width:670px){
  table,tbody{display:block}thead{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
  tr{display:block;margin-bottom:12px;border:1px solid var(--line)}
  td{display:grid;grid-template-columns:76px minmax(0,1fr);column-gap:8px;border:0;
    border-bottom:1px solid var(--line);padding:8px}
  td:last-child{border-bottom:0}
  td:before{content:attr(data-label);grid-column:1;grid-row:1/span 4;color:var(--slate);font-weight:650}
  td>div{min-width:0;grid-column:2}
}
@page{size:A4;margin:13mm}
@media print{
  body{background:white}main{max-width:none;margin:0;padding:0}table{font-size:9pt}
  td,th{padding:4pt}thead{display:table-header-group}tr{break-inside:avoid}
  .screen-only,.topbar,.bench,.bundle-links,.js-only,.return-dock,dialog{display:none!important}
  .print-only{display:inline!important}
}
'''
