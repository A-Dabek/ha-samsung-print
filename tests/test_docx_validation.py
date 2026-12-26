import io
from pathlib import Path
import stat
import tempfile
import unittest
import warnings
import zipfile

from runtime.docx import validate_docx


CONTENT = b"""<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Default Extension="png" ContentType="image/png"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""
REL = b"""<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""
DOCUMENT = b"""<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p/></w:body></w:document>"""


def package(entries):
    output = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in entries:
                archive.writestr(name, content)
    return output.getvalue()


class DocxValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "document.docx"
        self.entries = [
            ("[Content_Types].xml", CONTENT),
            ("_rels/.rels", REL),
            ("word/document.xml", DOCUMENT),
        ]

    def check(self, entries, valid=False):
        self.path.write_bytes(package(entries))
        if valid:
            self.assertIsNone(validate_docx(self.path))
        else:
            with self.assertRaisesRegex(ValueError, "^Invalid DOCX$"):
                validate_docx(self.path)

    def test_minimal_package_and_internal_parent_relationship(self):
        relationships = b"""<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
        <Relationship Id="image" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/image.png"/>
        </Relationships>"""
        entries = self.entries + [
            ("word/_rels/document.xml.rels", relationships),
            ("media/image.png", b"image"),
        ]
        self.check(self.entries, valid=True)
        self.check(entries, valid=True)

    def test_missing_or_invalid_main_and_root_relationship(self):
        for entries in (
            self.entries[:-1],
            [self.entries[0], self.entries[2]],
            [(self.entries[0][0], CONTENT.replace(b"document.main+xml", b"template.main+xml"))]
            + self.entries[1:],
            [self.entries[0], (self.entries[1][0], REL.replace(b"word/document.xml", b"missing.xml")), self.entries[2]],
        ):
            with self.subTest(entries=entries):
                self.check(entries)

    def test_unsafe_entries(self):
        link = zipfile.ZipInfo("word/link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for extra in (
            ("../evil.xml", b"x"),
            ("word/../evil.xml", b"x"),
            ("word\\evil.xml", b"x"),
            ("WORD/DOCUMENT.XML", DOCUMENT),
            ("word/vbaProject.bin", b"x"),
            ("word/embeddings/object.bin", b"x"),
            ("word/activeX/control.xml", b"<x/>"),
            ("word/nested.xml", b"PK\x03\x04more"),
            (link, b"target"),
        ):
            with self.subTest(extra=extra):
                self.check(self.entries + [extra])
        self.check(self.entries + [self.entries[-1]])

    def test_external_and_escaping_relationships(self):
        for target in (b"https://example.invalid/x", b"../../secret", b"/word/document.xml", b"%2e%2e/x"):
            with self.subTest(target=target):
                self.check([self.entries[0], (self.entries[1][0], REL.replace(b"word/document.xml", target)), self.entries[2]])
        self.check([self.entries[0], (self.entries[1][0], REL.replace(b'Target="', b'TargetMode="External" Target="')), self.entries[2]])

    def test_rejects_dtd_fields_and_altchunk(self):
        for document in (
            b'<!DOCTYPE x [<!ENTITY a "secret">]><x>&a;</x>',
            DOCUMENT.replace(b"<w:p/>", b"<w:altChunk/>"),
            DOCUMENT.replace(b"<w:p/>", b"<w:instrText>INCLUDETEXT</w:instrText>"),
        ):
            with self.subTest(document=document):
                self.check(self.entries[:2] + [("word/document.xml", document)])

    def test_limits_and_malformed_zip(self):
        self.check(self.entries + [(f"extra/{i}.xml", b"<x/>") for i in range(510)])
        self.check(self.entries + [("word/large.xml", b"x" * (32 * 1024 * 1024 + 1))])
        self.path.write_bytes(b"not a zip")
        with self.assertRaisesRegex(ValueError, "^Invalid DOCX$"):
            validate_docx(self.path)

    def test_encrypted_and_unsupported_compression(self):
        data = bytearray(package(self.entries))
        local = data.find(b"PK\x03\x04")
        central = data.find(b"PK\x01\x02")
        for offset in (local + 6, central + 8):
            data[offset] |= 1
        self.path.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "^Invalid DOCX$"):
            validate_docx(self.path)
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_BZIP2) as archive:
            for name, content in self.entries:
                archive.writestr(name, content)
        self.path.write_bytes(output.getvalue())
        with self.assertRaisesRegex(ValueError, "^Invalid DOCX$"):
            validate_docx(self.path)


if __name__ == "__main__":
    unittest.main()
