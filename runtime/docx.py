"""Restrictive validation of untrusted WordprocessingML packages."""

import posixpath
import re
import stat
import struct
import zipfile
import zlib
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree
from xml.parsers import expat


_MAX_ARCHIVE = 7 * 1024 * 1024
_MAX_EXPANDED = 32 * 1024 * 1024
_MAX_ENTRIES = 512
_CONTENT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_OFFICE_REL = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
)
_MAIN_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)
_WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_UNSAFE = re.compile(
    r"macro|vba|activex|oleobject|embeddings|attachedtemplate|external"
    r"|afchunk|altchunk",
    re.IGNORECASE,
)


def _reject(*_args):
    raise ValueError("Invalid DOCX")


def _xml(data):
    # Expat rejects DTDs before ElementTree sees the document.
    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = _reject
    parser.EntityDeclHandler = _reject
    parser.ExternalEntityRefHandler = _reject
    parser.Parse(data, True)
    return ElementTree.fromstring(data)


def _name(name):
    if (
        not name
        or name.startswith("/")
        or "\\" in name
        or "%" in name
        or any(ord(char) < 32 or ord(char) == 127 for char in name)
        or any(part in ("", ".", "..") for part in name.split("/"))
    ):
        _reject()
    return name


def _target(source, target):
    if not target or "\\" in target or "%" in target:
        _reject()
    parts = urlsplit(target)
    if (
        parts.scheme
        or parts.netloc
        or parts.query
        or parts.fragment
        or target.startswith("/")
    ):
        _reject()
    segments = posixpath.dirname(source).split("/") if source else []
    for segment in parts.path.split("/"):
        if segment == "..":
            if not segments:
                _reject()
            segments.pop()
        elif segment in ("", "."):
            _reject()
        else:
            segments.append(segment)
    return _name("/".join(segments))


def _source_for_relationships(name):
    if name == "_rels/.rels":
        return ""
    directory, filename = posixpath.split(name)
    if posixpath.basename(directory) != "_rels" or not filename.endswith(".rels"):
        _reject()
    return posixpath.join(posixpath.dirname(directory), filename[:-5])


def _check_directory(path):
    with path.open("rb") as stream:
        stream.seek(0, 2)
        size = stream.tell()
        if size > _MAX_ARCHIVE:
            _reject()
        stream.seek(max(0, size - 65557))
        tail = stream.read()
        offset = tail.rfind(b"PK\x05\x06")
        if offset < 0 or len(tail) - offset < 22:
            _reject()
        end = struct.unpack_from("<4s4H2LH", tail, offset)
        _, disk, directory_disk, disk_count, count, directory_size, directory_offset, comment = end
        if (
            disk
            or directory_disk
            or disk_count != count
            or not 1 <= count <= _MAX_ENTRIES
            or directory_size > _MAX_ARCHIVE
            or directory_offset + directory_size != size - len(tail) + offset
            or offset + 22 + comment != len(tail)
        ):
            _reject()
        stream.seek(directory_offset)
        directory = stream.read(directory_size)
    position = 0
    for _ in range(count):
        if (
            directory[position : position + 4] != b"PK\x01\x02"
            or position + 46 > len(directory)
        ):
            _reject()
        name_size, extra_size, comment_size = struct.unpack_from(
            "<3H", directory, position + 28
        )
        position += 46 + name_size + extra_size + comment_size
    if position != len(directory):
        _reject()


def _validate(path):
    _check_directory(path)
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if not entries or len(entries) > _MAX_ENTRIES:
            _reject()
        files = {}
        names = set()
        expanded = 0
        for info in entries:
            name = _name(info.filename)
            alias = name.casefold()
            mode = info.external_attr >> 16
            if (
                alias in names
                or info.is_dir()
                or (stat.S_IFMT(mode) not in (0, stat.S_IFREG))
                or info.flag_bits & (1 | 0x40)
                or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or _UNSAFE.search(name)
            ):
                _reject()
            names.add(alias)
            expanded += info.file_size
            if expanded > _MAX_EXPANDED:
                _reject()
            with archive.open(info) as entry:
                data = entry.read(_MAX_EXPANDED + 1)
            if len(data) != info.file_size or data.startswith(
                (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
            ):
                _reject()
            files[name] = data

    content = _xml(files["[Content_Types].xml"])
    if content.tag != f"{{{_CONTENT_NS}}}Types":
        _reject()
    overrides = {}
    defaults = {}
    for item in content:
        kind = item.tag.removeprefix(f"{{{_CONTENT_NS}}}")
        content_type = item.get("ContentType", "")
        if not content_type or _UNSAFE.search(content_type):
            _reject()
        if kind == "Override":
            part = item.get("PartName", "")
            if not part.startswith("/") or part[1:] not in files or part in overrides:
                _reject()
            overrides[part] = content_type
        elif kind == "Default":
            extension = item.get("Extension", "").lower()
            if not extension or extension in defaults:
                _reject()
            defaults[extension] = content_type
        else:
            _reject()
    if overrides.get("/word/document.xml") != _MAIN_TYPE:
        _reject()

    roots = {}
    for name, data in files.items():
        if name == "[Content_Types].xml":
            continue
        content_type = overrides.get(
            "/" + name, defaults.get(name.rsplit(".", 1)[-1].lower())
        )
        if not content_type:
            _reject()
        if name.lower().endswith(".rels") and (
            not name.endswith(".rels")
            or content_type != "application/vnd.openxmlformats-package.relationships+xml"
        ):
            _reject()
        if name.lower().endswith((".xml", ".rels")) or content_type.endswith(
            ("+xml", "/xml")
        ):
            roots[name] = _xml(data)
            for element in roots[name].iter():
                if element.tag in {
                    f"{{{_WORD_NS}}}altChunk",
                    f"{{{_WORD_NS}}}fldSimple",
                    f"{{{_WORD_NS}}}instrText",
                    f"{{{_WORD_NS}}}fldChar",
                    f"{{{_WORD_NS}}}object",
                    f"{{{_WORD_NS}}}control",
                    f"{{{_WORD_NS}}}subDoc",
                }:
                    _reject()
    if roots.get("word/document.xml") is None or roots["word/document.xml"].tag != (
        f"{{{_WORD_NS}}}document"
    ):
        _reject()

    office_count = 0
    if "_rels/.rels" not in roots:
        _reject()
    for name, root in roots.items():
        if not name.endswith(".rels"):
            continue
        source = _source_for_relationships(name)
        if source and source not in files:
            _reject()
        if root.tag != f"{{{_REL_NS}}}Relationships":
            _reject()
        ids = set()
        for relation in root:
            if relation.tag != f"{{{_REL_NS}}}Relationship":
                _reject()
            identifier = relation.get("Id", "")
            kind = relation.get("Type", "")
            if (
                not identifier
                or identifier in ids
                or not kind
                or _UNSAFE.search(kind)
                or kind.lower().endswith("/package")
                or relation.get("TargetMode", "Internal") != "Internal"
            ):
                _reject()
            ids.add(identifier)
            target = _target(source, relation.get("Target", ""))
            if target not in files:
                _reject()
            if kind == _OFFICE_REL:
                if source or target != "word/document.xml":
                    _reject()
                office_count += 1
    if office_count != 1:
        _reject()


def validate_docx(path: Path) -> None:
    """Reject packages outside the supported, self-contained DOCX subset."""
    try:
        _validate(path)
    except (
        OSError,
        ValueError,
        KeyError,
        zipfile.BadZipFile,
        expat.ExpatError,
        ElementTree.ParseError,
        RuntimeError,
        EOFError,
        NotImplementedError,
        OverflowError,
        struct.error,
        zlib.error,
    ) as error:
        raise ValueError("Invalid DOCX") from error
