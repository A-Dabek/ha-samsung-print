"""Vector-preserving page selection and A4 composition for the confined child."""

from math import isfinite
from pypdf import PdfReader, PdfWriter, Transformation
from prepare_protocol import parse_layout

MM = 72 / 25.4


def transform(source, destination, layout):
    reader = PdfReader(source)
    if reader.is_encrypted:
        raise ValueError
    pages, copies, orientation, scale, margin = parse_layout(layout, len(reader.pages))
    writer = PdfWriter()
    for number in pages:
        page = reader.pages[number - 1]
        if orientation == "auto" and scale == 100 and not margin:
            writer.add_page(page)
            continue
        if page.rotation:
            page.transfer_rotation_to_content()
        box = page.cropbox
        w, h = float(box.width), float(box.height)
        if not all(isfinite(x) and x > 0 for x in (w, h)):
            raise ValueError
        width, height = 210 * MM, 297 * MM
        if orientation == "landscape" or (orientation == "auto" and w > h):
            width, height = height, width
        factor = min((width - 2 * margin * MM) / w, (height - 2 * margin * MM) / h) * scale / 100
        matrix = (Transformation().translate(-float(box.left), -float(box.bottom))
                  .scale(factor).translate((width - w * factor) / 2, (height - h * factor) / 2))
        target = writer.add_blank_page(width, height)
        target.merge_transformed_page(page, matrix)
    for _ in range(copies - 1):
        for index in range(len(pages)):
            writer.add_page(writer.pages[index])
    writer.write(destination)


if __name__ == "__main__":
    from io import BytesIO

    sample = PdfWriter()
    for width in (100, 200, 300):
        sample.add_blank_page(width, 400)
    source = BytesIO()
    sample.write(source)
    output = BytesIO()
    transform(source, output, '["1,3",2,"auto",100,0]')
    assert [page.mediabox.width for page in PdfReader(output).pages] == [100, 300, 100, 300]
    output = BytesIO()
    transform(source, output, '["2",2,"landscape",80,5]')
    assert [round(page.mediabox.width / MM) for page in PdfReader(output).pages] == [297, 297]
