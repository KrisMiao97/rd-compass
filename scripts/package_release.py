"""Build and verify the checked-out R&D Compass release with Python 3.10+."""
import argparse
from contextlib import contextmanager
import hashlib
from io import BytesIO
from html import unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import shlex
import shutil
import signal
import stat
import struct
import subprocess
import sys
import unicodedata
from urllib.parse import unquote, urlsplit
import zipfile
import zlib


ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.8.0"
DOWNLOAD = f"downloads/rd-compass-v{VERSION}.zip"
WORKBUDDY = f"workbuddy/rd-compass-workbuddy-{VERSION}.zip"
DEMO = "docs/rd-compass-synthetic-demo.zip"
INDEX = "docs/index.html"
MANIFEST = "workbuddy/package-manifest.json"
DATA_OUTPUTS = (DOWNLOAD, WORKBUDDY, DEMO, INDEX)
OUTPUTS = (*DATA_OUTPUTS, MANIFEST)

STAMP = (1980, 1, 1, 0, 0, 0)
FILE_ATTR = 0o100644 << 16
UTF8_FLAG = 0x800
LOCAL_HEADER = struct.Struct("<4s5H3L2H")
CENTRAL_HEADER = struct.Struct("<4s6H3L5H2L")
END_RECORD = struct.Struct("<4s4H2LH")
MAX_ARCHIVE_BYTES = 8 * 1024 * 1024
MAX_MEMBER_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
MAX_MEMBERS = 64
MAX_EXPANSION = 256
SOURCE_FILE_COUNT = 53
MAX_GIT_LISTING_BYTES = 256 * 1024
GIT_OID = rb"[0-9a-f]{40}"
WINDOWS_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])", re.I)

FORESIGHT = {
    f"assets/foresight/{name}": f"assets/foresight--{name}"
    for name in (
        "reading.css", "reading.js", "steam-oven.example.json",
        "steam-oven.v3.example.json", "template.html", "填写模板.md",
    )
}
WORKBUDDY_HEADER = {
    "name": "rd-compass",
    "version": VERSION,
    "author": "KrisMiao97",
    "description": "研发罗盘。解释技术演进、比较路线，生成可追溯的预研报告或模板。",
    "display_name": "研发罗盘",
    "display_name_en": "R&D Compass",
    "description_zh": "解释产品技术演进、比较研发路线，输出覆盖近期预研与中长期储备的离线互动报告与独立台账。",
    "description_en": "Explain technical evolution, compare R&D routes, and generate traceable offline foresight reports with interactive reading catalogs.",
}
MAX_SKILL_BYTES = 7936
LINK = re.compile(
    r"(?<!\\)!?\[(?:\\.|[^\]\\])*\]\(\s*"
    r"(?:<([^>\n]+)>|((?:\\.|[^\s()\\]|\((?:\\.|[^\s()\\])*\))*))"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*\)"
)
LINK_DEFINITION = re.compile(r"^ {0,3}\[[^]]+\]:\s*(?:<([^>]+)>|(\S+))")
INLINE_CODE = re.compile(r"(?<!\x60)(\x60+)(?!\x60)(.*?)(?<!\x60)\1(?!\x60)")
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")
COMMAND = re.compile(
    r"\bpython(?:3(?:\.\d+)?)?\s+(?:-[A-Za-z]+\s+)*"
    r"(?:-m\s+unittest\b|[\"']?(?=\S*[./])\S+\.py\b)[^\x60\r\n]*"
)
HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+?)(?:[ \t]+#+[ \t]*)?$")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(content):
    return hashlib.sha256(content).hexdigest()


def hashes(files):
    return {name: digest(data) for name, data in sorted(files.items())}


def checked_paths(names, *, max_depth):
    """Reject unsafe names, aliases at every prefix, and file/dir collisions."""
    seen = set()
    spellings = {}
    count = 0
    for name in names:
        count += 1
        parts = name.split("/")
        require(count <= MAX_MEMBERS and len(parts) - 1 <= max_depth, f"Path limit: {name!r}")
        for part in parts:
            require(
                part and part not in (".", "..") and not part.endswith((".", " "))
                and not re.search(r'[<>:"\\|?*\x00-\x1f\x7f]', part)
                and not any(unicodedata.category(char) == "Cc" for char in part)
                and not WINDOWS_DEVICE.fullmatch(part.split(".", 1)[0].rstrip(" ")),
                f"Unsafe archive path: {name!r}",
            )
        require(name not in seen and name == unicodedata.normalize("NFC", name), f"Duplicate/non-NFC path: {name!r}")
        seen.add(name)
        for index in range(1, len(parts) + 1):
            prefix = "/".join(parts[:index])
            key = unicodedata.normalize("NFC", prefix.casefold())
            spelling = (prefix, index == len(parts))
            require(spellings.setdefault(key, spelling) == spelling, f"Conflicting path: {name!r}")


def file_kind(path):
    try:
        mode = path.lstat()
    except FileNotFoundError:
        return None
    require(
        not getattr(mode, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
        f"Reparse point is not allowed: {path}",
    )
    return stat.S_IFMT(mode.st_mode)


def check_source_paths(names):
    require(len(names) == SOURCE_FILE_COUNT, "Expected exactly 53 public skill files")
    checked_paths(names, max_depth=2)
    for name in names:
        parts = name.casefold().split("/")
        require(not {".git", "__pycache__"}.intersection(parts)
                and not parts[-1].startswith(".") and not parts[-1].endswith(".pyc"),
                f"Unexpected source path: {name!r}")


def source_files(skill):
    require(file_kind(skill) == stat.S_IFDIR, "Expected a regular skill directory")
    paths = []
    total = 0
    for directory, dirs, files in os.walk(skill, onerror=raise_error):
        for name in dirs:
            child = Path(directory) / name
            require(name.casefold() not in {".git", "__pycache__"} and file_kind(child) == stat.S_IFDIR,
                    f"Unexpected source directory: {child}")
        for name in files:
            child = Path(directory) / name
            require(file_kind(child) == stat.S_IFREG, f"Unexpected source file: {child}")
            paths.append(child)
            require(len(paths) <= SOURCE_FILE_COUNT, "Expected exactly 53 public skill files")
    names = [path.relative_to(skill).as_posix() for path in paths]
    check_source_paths(names)
    payloads = {}
    for name, path in zip(names, paths):
        with path.open("rb") as handle:
            require(stat.S_ISREG(os.fstat(handle.fileno()).st_mode), f"Source changed type: {name}")
            payload = handle.read(MAX_MEMBER_BYTES + 1)
        total += len(payload)
        require(len(payload) <= MAX_MEMBER_BYTES and total <= MAX_TOTAL_BYTES, "Source size limit exceeded")
        payloads[name] = payload
    return payloads


def raise_error(error):
    raise error


@contextmanager
def git_reader(*args, batch=False):
    # Use the checkout's own object database. Disable object replacements and
    # lazy fetching, including in a partial clone with missing objects.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0",
               GIT_OPTIONAL_LOCKS="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    command = ["git", "--no-replace-objects", "-C", str(ROOT), *args]
    with subprocess.Popen(command, stdin=subprocess.PIPE if batch else subprocess.DEVNULL,
                          stdout=subprocess.PIPE, env=env, bufsize=0 if batch else -1) as process:
        try:
            yield process
            if batch:
                process.stdin.close()
            require(process.wait() == 0, f"Git {args[0]} failed")
        finally:
            if process.poll() is None:
                process.kill()


def git_output(*args, limit):
    with git_reader(*args) as process:
        data = process.stdout.read(limit + 1)
        require(len(data) <= limit, f"Git {args[0]} output exceeds its size limit")
    return data


def git_oid(spec):
    output = git_output("rev-parse", "--verify", "--end-of-options", spec, limit=42)
    require(re.fullmatch(GIT_OID + rb"\r?\n", output), "Expected a 40-character Git object ID")
    return output.strip().decode("ascii")


def git_tree_entries(tree_sha, *, directories=False):
    options = ("-d",) if directories else ()
    data = git_output("ls-tree", "-r", "-z", *options, tree_sha, limit=MAX_GIT_LISTING_BYTES)
    if not data:
        return []
    require(data.endswith(b"\0"), "Incomplete Git tree listing")
    shape = (rb"040000 tree " if directories else rb"(?:100644|100755) blob ") + b"(" + GIT_OID + b")"
    entries = []
    for record in data.split(b"\0")[:-1]:
        header, separator, name = record.partition(b"\t")
        match = re.fullmatch(shape, header)
        require(separator and match, f"Unsupported Git tree entry: {name!r}")
        entries.append((name.decode("utf-8"), match[1]))
    return entries


def read_git_blob(stream, size, name):
    content = bytearray()
    while len(content) < size:
        chunk = stream.read(min(128 * 1024, size - len(content)))
        require(chunk, f"Truncated Git blob: {name!r}")
        content.extend(chunk)
    require(stream.read(1) == b"\n", f"Missing Git blob terminator: {name!r}")
    return bytes(content)


def git_source_files(spec):
    require(spec.strip(), "Expected a Git tree or revision")
    # Git consumes the rest of a rev:path argument as the pathname. Resolve it
    # first, then use ^{tree} to enforce the type on the resulting immutable ID.
    revision = git_oid(spec) if ":" in spec else spec
    tree_sha = git_oid(revision + "^{tree}")
    entries = git_tree_entries(tree_sha)
    names = [name for name, _ in entries]
    check_source_paths(names)
    # Recursive file listings omit empty trees. Check that every directory in
    # the object is represented by the validated paths, including cache names.
    prefixes = {str(parent) for name in names for parent in PurePosixPath(name).parents if str(parent) != "."}
    require(sorted(name for name, _ in git_tree_entries(tree_sha, directories=True)) == sorted(prefixes),
            "Unexpected directory in Git source tree")
    payloads = {}
    total = 0
    with git_reader("cat-file", "--batch", batch=True) as process:
        for name, oid in entries:
            request = oid + b"\n"
            require(process.stdin.write(request) == len(request), "Could not request Git blob")
            header = process.stdout.readline(128)
            match = re.fullmatch(oid + rb" blob ([0-9]{1,20})\n", header)
            require(match, f"Missing or invalid Git blob header: {name!r}")
            size = int(match[1])
            total += size
            require(size <= MAX_MEMBER_BYTES and total <= MAX_TOTAL_BYTES, f"Source size limit exceeded: {name!r}")
            payloads[name] = read_git_blob(process.stdout, size, name)
    return tree_sha, payloads


def zip_bytes(path, files, *, max_depth):
    checked_paths(files, max_depth=max_depth)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "x", allowZip64=False) as archive:
        for name, content in sorted(files.items()):
            info = zipfile.ZipInfo(name, date_time=STAMP)
            info.create_system = 3
            info.external_attr = FILE_ATTR
            archive.writestr(info, content, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    verify_zip(path, files, max_depth=max_depth)


def verify_zip(path, expected, *, max_depth):
    with path.open("rb") as handle:
        raw = handle.read(MAX_ARCHIVE_BYTES + 1)
    require(END_RECORD.size <= len(raw) <= MAX_ARCHIVE_BYTES, "Archive size limit exceeded")
    end = len(raw) - END_RECORD.size
    signature, disk, start_disk, disk_count, count, central_size, central_offset, comment = END_RECORD.unpack_from(raw, end)
    require(
        signature == b"PK\x05\x06" and disk == start_disk == comment == 0
        and disk_count == count == len(expected) <= MAX_MEMBERS
        and central_offset + central_size == end,
        "Invalid end of ZIP central directory",
    )

    # Inspect both serialized headers before opening any compressed member.
    central = central_offset
    local = total = 0
    for name, payload in sorted(expected.items()):
        require(central + CENTRAL_HEADER.size <= end and local + LOCAL_HEADER.size <= central_offset,
                "ZIP header extends beyond its directory")
        (signature, made, needed, flags, method, time, date, crc, packed, unpacked,
         name_len, extra_len, note_len, disk, internal, external, offset) = CENTRAL_HEADER.unpack_from(raw, central)
        encoded = name.encode("utf-8")
        expected_flags = 0 if name.isascii() else UTF8_FLAG
        name_start = central + CENTRAL_HEADER.size
        name_end = name_start + name_len
        require(
            signature == b"PK\x01\x02" and made == (3 << 8 | 20) and needed == 20
            and flags == expected_flags and method == zipfile.ZIP_DEFLATED and (time, date) == (0, 33)
            and extra_len == note_len == disk == internal == 0 and external == FILE_ATTR and offset == local
            and name_end <= end and raw[name_start:name_end] == encoded,
            f"Invalid ZIP central header: {name}",
        )
        require(
            unpacked == len(payload) <= MAX_MEMBER_BYTES and 0 < packed
            and unpacked <= MAX_EXPANSION * packed,
            f"ZIP member size limit or mismatch: {name}",
        )
        total += unpacked
        require(total <= MAX_TOTAL_BYTES, "ZIP total expansion limit exceeded")
        local_tuple = LOCAL_HEADER.unpack_from(raw, offset)
        local_name = offset + LOCAL_HEADER.size
        next_local = local_name + name_len + packed
        require(
            local_tuple == (b"PK\x03\x04", needed, flags, method, time, date, crc, packed, unpacked, name_len, 0)
            and next_local <= central_offset and raw[local_name:local_name + name_len] == encoded,
            f"Invalid ZIP local header: {name}",
        )
        local, central = next_local, name_end
    require(local == central_offset and central == end, "Unexpected ZIP data between headers")

    with zipfile.ZipFile(BytesIO(raw)) as archive:
        entries = archive.infolist()
        names = [entry.orig_filename for entry in entries]
        checked_paths(names, max_depth=max_depth)
        require(names == sorted(expected), "Archive member set differs from the build plan")
        for entry in entries:
            payload = expected[entry.filename]
            with archive.open(entry) as member:
                expanded = member.read(len(payload) + 1)
            require(expanded == payload, f"ZIP member content mismatch: {entry.filename}")


def split_header(data):
    header = re.match(rb"\A---\r?\n(.*?)^---\r?\n", data, re.M | re.S)
    require(header is not None, "Missing or unterminated SKILL.md frontmatter")
    return header[1], data[header.end():]


def verify_workbuddy_header(data):
    require(len(data) <= MAX_SKILL_BYTES, f"WorkBuddy SKILL.md exceeds {MAX_SKILL_BYTES} bytes")
    header, body = split_header(data)
    fields = {}
    for line in header.decode("utf-8").splitlines():
        match = re.fullmatch(r'([a-z_]+): (".*")', line)
        require(match is not None, "WorkBuddy frontmatter requires top-level quoted strings")
        key, literal = match.groups()
        value = json.loads(literal)
        require(key not in fields and isinstance(value, str) and value.strip(), "Duplicate or empty WorkBuddy field")
        fields[key] = value
    require(fields == WORKBUDDY_HEADER, "WorkBuddy frontmatter differs from the eight-field release contract")
    require(re.match(rb"\A(?:\r?\n)?# " + "研发罗盘".encode() + rb"\r?\n", body),
            "Expected the R&D Compass title immediately after frontmatter")


def adapt_skill(data):
    header, body = split_header(data)
    require(re.findall(rb'^  version: "([^"]+)"\r?$', header, re.M) == [VERSION.encode()],
            f"Expected public skill version {VERSION}")
    title = "# 研发罗盘".encode()
    match = re.match(rb"\A(?:\r?\n)?" + title + rb"(\r?\n)", body)
    require(match is not None, "Unexpected position of the R&D Compass title")
    newline = match[1]
    entry = (
        b"\n" + "## WorkBuddy 使用入口\n\n"
        "以技能为根，写入任务目录。见 [说明](README_WORKBUDDY.md) 和 [演示](demo/index.html)。\n".encode()
    ).replace(b"\n", newline)
    frontmatter = "---\n" + "".join(
        f"{key}: {json.dumps(value, ensure_ascii=False)}\n" for key, value in WORKBUDDY_HEADER.items()
    ) + "---\n"
    result = frontmatter.encode() + body[:match.end()] + entry + body[match.end():]
    verify_workbuddy_header(result)
    return result


def target_path(document, raw, *, command=False):
    raw = unescape(re.sub(r"\\([() ])", r"\1", raw))
    link = urlsplit(raw)
    if link.scheme in ("https", "http", "mailto"):
        require(not command, f"Expected a packaged script in {document}")
        return None, ""
    name = unquote(link.path, errors="strict")
    require(not link.scheme and not link.netloc and not raw.startswith(("/", "\\")),
            f"Unsafe local target in {document}: {raw!r}")
    require(not name.startswith("/") and "\\" not in name and ":" not in name
            and not any(unicodedata.category(char) == "Cc" for char in name),
            f"Unsafe local target in {document}: {raw!r}")
    base = "" if command else posixpath.dirname(document)
    resolved = posixpath.normpath(posixpath.join(base, name)) if name else document
    require(resolved != ".." and not resolved.startswith("../"), f"Target escapes package in {document}: {raw!r}")
    return resolved, unquote(link.fragment, errors="strict")


PATH_REWRITES = {
    "README.md": {7: ("assets/foresight/template.html",),
                  11: ("assets/foresight/steam-oven.v3.example.json",),
                  15: ("assets/foresight/steam-oven.v3.example.json",)},
    "DESIGN.md": {18: ("assets/foresight/reading.css", "assets/foresight/reading.js")},
    "references/foresight-format.md": {7: ("assets/foresight/steam-oven.v3.example.json",),
                                     12: ("../assets/foresight/steam-oven.v3.example.json",)},
    "references/foresight-method.md": {19: ("../assets/foresight/template.html",)},
    "assets/report-outline.md": {3: ("foresight/填写模板.md",)},
}
TEST_NOTE = "完整单元测试随 GitHub 通用安装包提供。WorkBuddy 包可直接生成和校验报告。"
TEST_COMMAND = "python -m unittest discover -s tests -v"
TEST_REWRITES = {
    "README.md": (22, TEST_COMMAND, "# " + TEST_NOTE),
    "references/output-format.md": (13, TEST_COMMAND, "# " + TEST_NOTE),
    "references/output-format-v1.md": (
        60, "修改生成器后运行 " + chr(96) + TEST_COMMAND + chr(96) + "，",
        TEST_NOTE + "修改生成器时应",
    ),
    "references/reader-review.md": (47, "自动测试见 tests，", TEST_NOTE),
}
# Each document can be run in the same task directory, including the repeated
# exercises for standard, foresight, and template output.
OUTPUT_REWRITES = {
    "README.md": {
        10: ("--foresight-template", "填写模板", "readme/templates"),
        11: ("--bundle", "预研报告示例", "readme/foresight"),
        12: ("--check-bundle", "预研报告示例", "readme/foresight"),
        20: ("--bundle", "demo", "readme/standard"),
        21: ("--check-bundle", "demo", "readme/standard"),
        36: ("--bundle", "methods-demo", "readme/methods"),
        37: ("--bundle", "kettle-case", "readme/kettle"),
    },
    "references/foresight-format.md": {
        6: ("--foresight-template", "我的填写模板", "foresight-format/templates"),
        7: ("--bundle", "蒸汽烤箱示例", "foresight-format/foresight"),
        8: ("--check-bundle", "蒸汽烤箱示例", "foresight-format/foresight"),
        9: ("--output", "项目报告.html", "foresight-format/foresight-single.html"),
    },
    "references/output-format.md": {
        10: ("--bundle", "demo", "output-format/standard"),
        11: ("--check-bundle", "demo", "output-format/standard"),
        12: ("--output", "report.html", "output-format/standard-single.html"),
    },
    "references/output-format-v1.md": {
        10: ("--output", "report.html", "legacy-single.html"),
    },
}


def replace_once(line, old, new, location):
    require(line.count(old) == 1, f"Expected one adaptation at {location}: {old!r}")
    return line.replace(old, new, 1)


def adapt_document(name, data):
    lines = data.decode("utf-8").splitlines(keepends=True)
    for number, targets in PATH_REWRITES.get(name, {}).items():
        line = lines[number - 1]
        for raw in targets:
            command = line.startswith("python ")
            resolved, _ = target_path(name, raw, command=command)
            replacement = posixpath.relpath(FORESIGHT[resolved], "." if command else posixpath.dirname(name) or ".")
            if command:
                line = replace_once(line, f" {raw} ", f" {replacement} ", f"{name}:{number}")
            else:
                line = replace_once(line, f"]({raw})", f"]({replacement})", f"{name}:{number}")
        lines[number - 1] = line

    if name in TEST_REWRITES:
        number, old, new = TEST_REWRITES[name]
        lines[number - 1] = replace_once(lines[number - 1], old, new, f"{name}:{number}")
    for number, (flag, old, new) in OUTPUT_REWRITES.get(name, {}).items():
        line = lines[number - 1]
        original = f" {flag} {old}"
        location = f"{name}:{number}"
        require(line.startswith("python scripts/render_report.py ") and line.rstrip("\r\n").endswith(original),
                f"Expected a renderer output argument at {location}")
        lines[number - 1] = replace_once(line, original, f" {flag} TASK_OUTPUT/{new}", location)
    return "".join(lines).encode()


WORKBUDDY_README = """# 研发罗盘 0.8.0 · WorkBuddy

在 WorkBuddy 的技能页选择“添加技能 → 上传技能”，上传此 ZIP。技能名称为 rd-compass。已有同名技能时按客户端提示处理。[离线合成演示](demo/index.html)可直接打开，材料和标识均为虚构。

Upload this ZIP using Add skill → Upload skill. The skill name is rd-compass. If an existing skill has the same name, follow the client prompts. The [fictional demo](demo/index.html) opens offline.

生成报告需要 Python 3.10+。从技能根目录运行命令，将 TASK_OUTPUT 替换为任务工作区的同一个目录，保留后面的子路径。Run from the skill root and replace TASK_OUTPUT with the same directory in your task workspace, keeping the subpaths shown.

~~~sh
python scripts/render_report.py assets/report-data.v2.example.json --bundle TASK_OUTPUT/standard
python scripts/render_report.py --check-bundle TASK_OUTPUT/standard
python scripts/render_report.py assets/foresight--steam-oven.v3.example.json --bundle TASK_OUTPUT/foresight
python scripts/render_report.py --check-bundle TASK_OUTPUT/foresight
python scripts/render_report.py --foresight-template TASK_OUTPUT/templates
~~~

完整单元测试随 [GitHub 通用安装包](https://github.com/KrisMiao97/rd-compass) 提供。此包验证范围为归档结构、解压及从解压目录渲染。WorkBuddy 客户端导入仍待实测。

The full unit tests ship with the [general GitHub package](https://github.com/KrisMiao97/rd-compass). Validation covers archive structure, extraction, and rendering from the extracted package. WorkBuddy client import remains unverified.

[上传说明 / Upload guide](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Skills-Market)
""".encode()


class HtmlTargets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.anchors = set()
        self.links = []

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if value is not None:
                if key == "id" or (tag == "a" and key == "name"):
                    self.anchors.add(value)
                if key in ("href", "src"):
                    self.links.append(value)


def markdown_parts(data):
    """Keep Markdown prose targets apart from fenced command examples."""
    lines = re.sub(r"<!--.*?-->", "", data.decode("utf-8"), flags=re.S).splitlines()
    prose, commands = [], []
    fence = ""
    for line in lines:
        line = re.sub(r"^(?: {0,3}> ?)+", "", line)
        marker = FENCE.match(line)
        if marker:
            if not fence:
                fence = marker[1]
                continue
            if marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
                continue
        if fence:
            commands.append(line)
        else:
            prose.append(line)
            commands.extend(match[2] for match in INLINE_CODE.finditer(line))
    return prose, commands


def document_anchors(prose):
    headings = set()
    parser = HtmlTargets()
    previous = ""
    for line in prose:
        match = HEADING.match(line)
        title = match[1] if match else ""
        if not title and previous and re.fullmatch(r" {0,3}(?:=+|-+)[ \t]*", line):
            title = previous
        if title:
            title = unescape(re.sub(r"<[^>]+>", "", title))
            title = re.sub(r"!?\[([^]]+)\]\([^)]*\)", r"\1", title).strip().lower()
            slug = "".join("-" if char.isspace() else char for char in title
                           if char.isspace() or char in "-_" or unicodedata.category(char)[0] in "LMN")
            if slug:
                suffix, candidate = 0, slug
                while candidate in headings:
                    suffix += 1
                    candidate = f"{slug}-{suffix}"
                headings.add(candidate)
        previous = "" if title else line.strip()
    parser.feed("\n".join(prose))
    return headings | parser.anchors


def verify_workbuddy_docs(files):
    docs = {name: markdown_parts(data) for name, data in files.items() if name.endswith(".md")}
    anchors = {name: document_anchors(prose) for name, (prose, _) in docs.items()}
    directories = {posixpath.dirname(name) for name in files} | {"."}
    for name, (prose, command_lines) in docs.items():
        parser = HtmlTargets()
        for line in prose:
            line = INLINE_CODE.sub("", line)
            matches = list(LINK.finditer(line))
            reference = LINK_DEFINITION.match(line)
            if reference:
                matches.append(reference)
            parser.links.extend((match[1] or match[2]) for match in matches)
            parser.feed(line + "\n")
            command_lines.append(LINK.sub("", line))
        for raw in parser.links:
            target, fragment = target_path(name, raw)
            if target is None:
                continue
            require(target in files or target in directories, f"Broken link in {name}: {raw!r}")
            if fragment and target.endswith(".html") and target not in anchors:
                html = HtmlTargets()
                html.feed(files[target].decode("utf-8"))
                anchors[target] = html.anchors
            require(not fragment or fragment in anchors.get(target, ()), f"Broken anchor in {name}: {raw!r}")
        for line in command_lines:
            if line.lstrip().startswith("#"):
                continue
            for match in COMMAND.finditer(line):
                tokens = shlex.split(match[0])
                arguments = tokens[1:]
                while arguments and re.fullmatch(r"-[A-Za-z]+", arguments[0]) and arguments[0] != "-m":
                    arguments.pop(0)
                require(arguments and arguments[0] != "-m", f"Excluded unit test command in {name}")
                script, _ = target_path(name, arguments[0], command=True)
                require(script in files and script.startswith("scripts/"), f"Broken Python command in {name}: {arguments[0]}")
                for argument in arguments[1:]:
                    if argument.startswith(("assets/", "references/")):
                        target, _ = target_path(name, argument, command=True)
                        require(target in files, f"Missing command input in {name}: {argument}")
                require(not any(arg == "demo" or arg.startswith("demo/") for arg in arguments[1:]),
                        f"Command writes to the installed demo in {name}")


def workbuddy_files(source, report):
    require({name for name in source if name.startswith("assets/foresight/")} == FORESIGHT.keys(),
            "Expected the six known foresight assets")
    tests = {name for name in source if name.startswith("tests/")}
    require(len(tests) == 7 and "agents/openai.yaml" in source, "Expected seven tests and the Agent Skills adapter")
    excluded = sorted(tests | {"agents/openai.yaml"})
    added = {"README_WORKBUDDY.md": WORKBUDDY_README, "demo/index.html": report}
    placements = [(FORESIGHT.get(name, name), name) for name in source if name not in excluded]
    checked_paths([target for target, _ in placements] + list(added), max_depth=1)
    files, overrides = {}, []
    for target, name in placements:
        data = source[name]
        if name == "SKILL.md":
            data = adapt_skill(data)
        elif name.endswith(".md"):
            data = adapt_document(name, data)
        if data != source[name]:
            overrides.append(target)
        files[target] = data
    files.update(added)
    require(len(files) == 47 and max(name.count("/") for name in files) == 1, "Unexpected WorkBuddy layout")
    verify_workbuddy_docs(files)
    return files, excluded, sorted(overrides), list(added)


def render_demo(source, staging):
    # Render the same byte snapshot used for both packages.
    skill = staging / "source"
    for name, data in source.items():
        path = skill / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    command = [sys.executable, "-B", "-E", "-s", str(skill / "scripts/render_report.py")]
    bundle = staging / "rendered-demo"
    subprocess.run([*command, str(skill / "assets/report-data.v2.example.json"), "--bundle", str(bundle)],
                   cwd=staging, check=True)
    subprocess.run([*command, "--check-bundle", str(bundle)], cwd=staging, check=True)
    return {"index.html": (bundle / "report.html").read_bytes(),
            "research-data.json": (bundle / "research-data.json").read_bytes()}


def stage_release(source, staging, *, source_tree_sha=None):
    files = staging / "new"
    demo = render_demo(source, staging)
    workbuddy, excluded, overrides, added = workbuddy_files(source, demo["index.html"])
    zip_bytes(files / DOWNLOAD, {f"rd-compass/{name}": data for name, data in source.items()}, max_depth=3)
    zip_bytes(files / WORKBUDDY, workbuddy, max_depth=1)
    zip_bytes(files / DEMO, demo, max_depth=0)
    (files / INDEX).write_bytes(demo["index.html"])

    if source_tree_sha is None:
        source_mode = "working-tree"
        consistency = (
            "In-place builds read the working tree at four points: initial capture, after staging, before replacing "
            "the manifest, and after verifying the published artifacts. External directory builds read at capture "
            "and after staging. Each check covers each file through its last read and can miss uncoordinated "
            "writes after that read. Use --source-tree for an immutable release input."
        )
    else:
        source_mode = "git-tree"
        consistency = (
            f"All artifacts and this manifest are bound to immutable Git tree {source_tree_sha}. Concurrent writes "
            "to the working source directory cannot affect the build. Before committing a release, verify that "
            "the staged rd-compass tree ID equals source_tree_sha."
        )
    manifest = {
        "version": VERSION,
        "python_version": ".".join(map(str, sys.version_info[:3])),
        "zlib_version": zlib.ZLIB_RUNTIME_VERSION,
        "layout": "SKILL.md at archive root",
        "max_depth": 1,
        "package": Path(WORKBUDDY).name,
        "sha256": digest((files / WORKBUDDY).read_bytes()),
        "downloads_package": DOWNLOAD,
        "downloads_sha256": digest((files / DOWNLOAD).read_bytes()),
        "demo_package": DEMO,
        "demo_sha256": digest((files / DEMO).read_bytes()),
        "source_mode": source_mode,
        "source_tree_sha": source_tree_sha,
        "source_consistency_guarantee": consistency,
        "source_files_sha256": hashes(source),
        "package_files_sha256": hashes(workbuddy),
        "flattened_paths": FORESIGHT,
        "excluded_files": excluded,
        "adapter_overrides": overrides,
        "added": added,
        "validation_boundary": (
            "ZIP headers, member bytes, WorkBuddy entry and links, and the synthetic render are checked by the builder. "
            "WorkBuddy client import is unverified. A sibling .<output-name>.rd-compass-release.lock directory or "
            "retained recovery records indicate publication or recovery in progress. Wait for a consistent set "
            "before consuming the directory, even if package-manifest.json is present."
        ),
    }
    (files / MANIFEST).write_bytes((json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode())


class RecoveryRequired(OSError):
    """Old artifact copies must be retained for manual recovery."""


def artifact_digest(path):
    kind = file_kind(path)
    if kind is None:
        return None
    require(kind == stat.S_IFREG, f"Unsafe output file: {path}")
    result = hashlib.sha256()
    with path.open("rb") as artifact:
        for chunk in iter(lambda: artifact.read(128 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def verify_source(skill, snapshot):
    require(source_files(skill) == snapshot, "Public skill source changed during release build")


def restore_file(output, staging, name, expected):
    target = output / name
    if expected is None:
        target.unlink(missing_ok=True)
    else:
        # Keep a complete backup even if a subsequent restore fails.
        temporary = staging / "restore-file"
        shutil.copy2(staging / "old" / name, temporary)
        require(artifact_digest(temporary) == expected, f"Backup digest mismatch: {name}")
        os.replace(temporary, target)
    require(artifact_digest(target) == expected, f"Restored output digest mismatch: {name}")


def restore_release(output, staging, previous):
    staged = staging / "new"
    # A successful replace consumes its source. This also covers an interruption
    # delivered just after the rename, before Python can record its return.
    manifest_replaced = not (staged / MANIFEST).exists()
    if manifest_replaced:
        try:
            os.replace(output / MANIFEST, staging / "withdrawn-manifest.json")
        except FileNotFoundError:
            # The marker can already be absent when final verification failed.
            if file_kind(output / MANIFEST) is not None:
                raise
    for name in reversed(DATA_OUTPUTS):
        if not (staged / name).exists():
            restore_file(output, staging, name, previous[name])
    for name in DATA_OUTPUTS:
        require(artifact_digest(output / name) == previous[name], f"Previous output digest mismatch: {name}")
    if manifest_replaced:
        restore_file(output, staging, MANIFEST, previous[MANIFEST])
    require(artifact_digest(output / MANIFEST) == previous[MANIFEST], "Previous manifest digest mismatch")


def publish(output, staging, skill, source):
    """Publish in place with rollback for failures through the final checks.

    The prior manifest stays in place until the new manifest is committed.
    A visible manifest alone is insufficient while the sibling package-release
    lock or recovery records exist. Per-file renames give no power-loss atomicity.
    Working-tree checks cover each file through its last read. Git-tree builds
    use only the immutable source snapshot and skip working-tree checks.
    """
    staged = staging / "new"
    backup = staging / "old"
    backup.mkdir()
    created_dirs = []
    new = {name: artifact_digest(staged / name) for name in OUTPUTS}
    require(all(new.values()), "Staged release is missing an output")
    previous = {}
    parents = [output, *(output / name for name in ("downloads", "workbuddy", "docs"))]
    for parent in parents:
        require(file_kind(parent) in (None, stat.S_IFDIR), f"Unsafe output directory: {parent}")
    for name in OUTPUTS:
        target = output / name
        previous[name] = artifact_digest(target)
        if previous[name] is not None:
            saved = backup / name
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, saved)
            require(artifact_digest(saved) == previous[name], f"Output changed during backup: {name}")
    (staging / "previous-files.json").write_text(json.dumps({
        "previous_sha256": previous,
        "staged_sha256": new,
    }, indent=2) + "\n", encoding="utf-8")
    try:
        for parent in parents:
            if not parent.is_dir():
                created_dirs.append(parent)
                parent.mkdir()
        for name in DATA_OUTPUTS:
            os.replace(staged / name, output / name)
        if skill is not None:
            verify_source(skill, source)
        os.replace(staged / MANIFEST, output / MANIFEST)
        for name in OUTPUTS:
            require(artifact_digest(output / name) == new[name], f"Published output digest mismatch: {name}")
        if skill is not None:
            verify_source(skill, source)
    except BaseException:
        try:
            restore_release(output, staging, previous)
            for directory in reversed(created_dirs):
                try:
                    directory.rmdir()
                except FileNotFoundError:
                    pass
        except BaseException as error:
            raise RecoveryRequired(f"Release rollback stopped at {error}. Backups and digests are in {staging}") from error
        raise


def publish_directory(staged, output):
    kind = file_kind(output)
    require(kind in (None, stat.S_IFDIR), f"Unsafe output directory: {output}")
    if os.name == "nt" and kind is not None:
        # Windows cannot rename a directory over an existing empty directory.
        # rmdir rejects a nonempty target, and rename refuses a recreated target.
        output.rmdir()
    # On POSIX the rename itself rejects both same-name and extra files written
    # by a concurrent process, including writes after the type check above.
    os.rename(staged, output)


@contextmanager
def output_lock(output):
    # Keep temporary files outside the repository and on the destination volume.
    staging = output.parent / f".{output.name}.rd-compass-release.lock"
    try:
        staging.mkdir(mode=0o700)
    except FileExistsError as error:
        raise ValueError(f"Release output is locked: {staging}") from error
    keep = False
    try:
        yield staging
    except RecoveryRequired:
        keep = True
        raise
    finally:
        if not keep:
            shutil.rmtree(staging)


def build(output_dir=None, *, source_tree=None):
    if output_dir is None:
        output = ROOT
    else:
        requested = Path(output_dir).absolute()
        require(file_kind(requested) in (None, stat.S_IFDIR), f"Unsafe output directory: {requested}")
        output = requested.resolve()
        require(not output.is_relative_to(ROOT) and not ROOT.is_relative_to(output),
                "--output-dir must be outside the repository")
    require(file_kind(output.parent) == stat.S_IFDIR, "Create the output parent directory before building")
    with output_lock(output) as staging:
        if output_dir is not None:
            require(not output.exists() or not any(output.iterdir()), "--output-dir must be new or empty")
        if source_tree is None:
            skill = ROOT / "rd-compass"
            source = source_files(skill)
            stage_release(source, staging)
            verify_source(skill, source)
        else:
            skill = None
            tree_sha, source = git_source_files(source_tree)
            stage_release(source, staging, source_tree_sha=tree_sha)
        if output_dir is None:
            publish(output, staging, skill, source)
        else:
            publish_directory(staging / "new", output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, metavar="NEW_OR_EMPTY_DIR",
                        help="Build into an independent, new or empty directory outside the checkout")
    parser.add_argument("--source-tree", metavar="TREE_OR_REF",
                        help="Build from a local Git tree, for example HEAD:rd-compass")
    args = parser.parse_args()

    def interrupt(signum, _frame):
        for current in (signal.SIGINT, signal.SIGTERM):
            signal.signal(current, signal.SIG_IGN)
        raise KeyboardInterrupt(f"Release interrupted by signal {signum}")

    for current in (signal.SIGINT, signal.SIGTERM):
        signal.signal(current, interrupt)
    try:
        build(args.output_dir, source_tree=args.source_tree)
    except (ValueError, OSError, KeyboardInterrupt, subprocess.CalledProcessError, zipfile.BadZipFile) as error:
        parser.exit(1, f"Release not built: {error}\n")
    print(f"Built R&D Compass {VERSION}: 53 general files, 47 WorkBuddy files, 2 demo files.")


if __name__ == "__main__":
    main()
