"""Standard-library helpers shared by report schemas."""
from base64 import b64decode
from binascii import Error as Base64Error
import hashlib
import html
import json
import re
from xml.parsers import expat

DATES = {'publication': '专利公开', 'grant': '授权公告', 'product_release': '产品发布', 'source_date': '资料日期', 'unknown': '日期类型未知'}


def evidence_anchor(identifier):
    if not isinstance(identifier, str) or not identifier.strip():
        raise ValueError('Evidence ID must be nonempty text')
    if re.fullmatch(r'[A-Za-z0-9_.-]+', identifier):
        return identifier
    try:
        return '~' + identifier.encode('utf-8').hex()
    except UnicodeEncodeError as exc:
        raise ValueError('Evidence ID must be valid Unicode') from exc


def esc(value):
    return html.escape(str(value), quote=True)

def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'))

def fingerprint(data):
    return hashlib.sha256(canonical(data).encode('utf-8')).hexdigest()

def require_text(obj, keys):
    if not isinstance(obj, dict):
        raise ValueError('Expected an object with text fields: ' + ', '.join(keys))
    for key in keys:
        if not isinstance(obj.get(key), str) or not obj[key].strip():
            raise ValueError('Missing text: ' + key)

def unique(rows, label):
    if not isinstance(rows, list): raise ValueError(label + ' must be a list')
    found = set()
    for row in rows:
        require_text(row, ['id'])
        if row['id'] in found or (label != 'evidence' and not re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]*', row['id'])):
            raise ValueError('Duplicate or invalid ' + label + ' ID')
        if label == 'evidence': evidence_anchor(row['id'])
        found.add(row['id'])
    return found

def references(values, allowed, label):
    if (not isinstance(values, list) or any(not isinstance(x, str) or x not in allowed for x in values)
            or len(values) != len(set(values))):
        raise ValueError('Unresolved or duplicate ' + label + ' reference')

def rows(obj, key, *, optional=False):
    result = obj.get(key, [] if optional else None)
    if not isinstance(result, list) or any(not isinstance(row, dict) for row in result):
        raise ValueError(key + ' must be a list of objects')
    return result


def para(value):
    return '<p>' + esc(value) + '</p>'


def chips(ids):
    return ''.join(f'<a class="e-link" href="#e-{evidence_anchor(x)}">{esc(x)} 证据</a>' for x in ids)

def section(key, title, body, note=''):
    return f'<section id="{key}"><div class="section-head"><h2>{esc(title)}</h2><p>{esc(note)}</p></div>{body}</section>'

IMAGE_HEADERS = {'png': b'\x89PNG\r\n\x1a\n', 'jpeg': b'\xff\xd8\xff', 'webp': b'RIFF'}
_BASE64 = re.compile(r'[A-Za-z0-9+/]+={0,2}')
_IMAGE_URI = re.compile(r'data:image/([a-z+]+);base64')
_LAYOUT_WHITESPACE = str.maketrans('', '', ' \t\r\n')


def validate_image(uri, allowed, *, allow_layout_whitespace=False):
    """Validate an offline image intended for an img src attribute."""
    if not isinstance(uri, str):
        raise ValueError('Figures must be embedded image data')
    header, _, encoded = uri.partition(',')
    match = _IMAGE_URI.fullmatch(header)
    if not match or match[1] not in allowed:
        raise ValueError('Figures must be embedded image data of an allowed type')
    kind = match[1]
    if allow_layout_whitespace:
        encoded = encoded.translate(_LAYOUT_WHITESPACE)
    if len(encoded) % 4 or not _BASE64.fullmatch(encoded):
        raise ValueError('Invalid image encoding')
    try:
        payload = b64decode(encoded, validate=True)
    except Base64Error as error:
        raise ValueError('Invalid image encoding') from error
    if kind == 'svg+xml':
        _validate_svg(payload)
    elif not payload.startswith(IMAGE_HEADERS[kind]) or (kind == 'webp' and payload[8:12] != b'WEBP'):
        raise ValueError('Illustration type does not match its contents')


def _validate_svg(payload):
    """Check historical SVGs without expanding a DTD or building a document tree."""
    parser = expat.ParserCreate(namespace_separator='}')
    first = True

    def reject(*_):
        raise ValueError('SVG figures must not contain active content or document types')

    def element(name, attrs):
        nonlocal first
        local = name.rsplit('}', 1)[-1].lower()
        if first and local != 'svg':
            raise ValueError('Illustration type does not match its contents')
        first = False
        if local == 'script':
            reject()
        for key, value in attrs.items():
            key = key.rsplit('}', 1)[-1].lower()
            if key.startswith('on') or (key == 'href' and re.sub(r'\s+', '', value).lower().startswith('javascript:')):
                reject()

    parser.StartDoctypeDeclHandler = reject
    parser.ProcessingInstructionHandler = reject
    parser.StartElementHandler = element
    try:
        parser.Parse(payload, True)
    except (expat.ExpatError, LookupError) as error:
        raise ValueError('Invalid SVG figure') from error
