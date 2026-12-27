"""Image-build smoke test using only synthetic input and the real confined tools."""

from io import BytesIO
import os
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
    from pypdf import PdfWriter

    os.environ["SAMSUNG_BUILD_CHECK"] = "1"
    worker.configure(jail_only=True)
    document = PdfWriter()
    document.add_blank_page(595, 842)
    pdf = BytesIO()
    document.write(pdf)
    prepared = worker.layout_pdf(pdf.getvalue(), '["1",2,"portrait",90,5]')
    _, count = worker.render_preview(prepared, 2)
    if count != 2:
        raise ValueError("Unexpected page count")
    print("prepare: PDF layout and preview OK", flush=True)
    if not os.access(worker.WRITER, os.X_OK):
        raise RuntimeError(f"Missing Writer executable: {worker.WRITER}")
    worker.render_preview(worker.convert_docx(sample()), 1)
    print("prepare: DOCX conversion and preview OK", flush=True)
