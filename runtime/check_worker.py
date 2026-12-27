"""Image-build smoke test using only synthetic input and the real confined tools."""

from io import BytesIO
from zipfile import ZipFile

import worker


def sample():
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("[Content_Types].xml", """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>""")
        archive.writestr("_rels/.rels", """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>""")
        archive.writestr("word/document.xml", """<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body><w:p><w:r><w:t>Samsung Print</w:t></w:r></w:p></w:body></w:document>""")
    return data.getvalue()


if __name__ == "__main__":
    worker.configure(jail_only=True)
    pdf = worker.convert_docx(sample())
    prepared = worker.layout_pdf(pdf, '["1",2,"portrait",90,5]')
    _, count = worker.render_preview(prepared, 2)
    if count != 2:
        raise ValueError("Unexpected page count")
