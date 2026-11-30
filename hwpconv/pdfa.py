import datetime
from pathlib import Path

PDFA_PART = "2"
PDFA_CONFORMANCE = "B"


def srgb_profile():
    from PIL import ImageCms

    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def fonts_embedded(pdf):
    import pikepdf

    def descriptor_embedded(font):
        descriptor = font.get("/FontDescriptor")
        if descriptor is None:
            return font.get("/Subtype") == "/Type3"
        return any(key in descriptor for key in ("/FontFile", "/FontFile2", "/FontFile3"))

    for page in pdf.pages:
        resources = page.obj.get("/Resources", pikepdf.Dictionary())
        for font in resources.get("/Font", pikepdf.Dictionary()).values():
            if font.get("/Subtype") == "/Type0":
                descendants = font.get("/DescendantFonts", [])
                if not descendants or not descriptor_embedded(descendants[0]):
                    return False
            elif not descriptor_embedded(font):
                return False
    return True


def make_pdfa(source_pdf, output_path, title=""):
    import pikepdf

    with pikepdf.open(str(source_pdf)) as pdf:
        if not fonts_embedded(pdf):
            return False
        root = pdf.Root
        for key in ("/AA", "/OpenAction", "/AcroForm"):
            if key in root:
                del root[key]
        if "/Names" in root:
            for key in ("/JavaScript", "/EmbeddedFiles"):
                if key in root.Names:
                    del root.Names[key]
        for page in pdf.pages:
            if "/AA" in page.obj:
                del page.obj["/AA"]
            for annotation in page.obj.get("/Annots", []):
                annotation["/F"] = 4
        icc = pdf.make_stream(srgb_profile())
        icc["/N"] = 3
        root.OutputIntents = pikepdf.Array([pikepdf.Dictionary(
            Type=pikepdf.Name.OutputIntent,
            S=pikepdf.Name.GTS_PDFA1,
            OutputConditionIdentifier=pikepdf.String("sRGB IEC61966-2.1"),
            Info=pikepdf.String("sRGB IEC61966-2.1"),
            DestOutputProfile=icc,
        )])
        now = datetime.datetime.now(datetime.timezone.utc).astimezone()
        document_title = title or str(pdf.docinfo.get("/Title", "")) or Path(output_path).stem
        with pdf.open_metadata(set_pikepdf_as_editor=False, update_docinfo=True) as metadata:
            metadata["pdfaid:part"] = PDFA_PART
            metadata["pdfaid:conformance"] = PDFA_CONFORMANCE
            metadata["dc:title"] = document_title
            metadata["xmp:CreatorTool"] = "hwpconv"
            metadata["xmp:CreateDate"] = now.isoformat(timespec="seconds")
            metadata["xmp:ModifyDate"] = now.isoformat(timespec="seconds")
            metadata["xmp:MetadataDate"] = now.isoformat(timespec="seconds")
            metadata["pdf:Producer"] = "hwpconv"
        pdf.docinfo["/Producer"] = "hwpconv"
        pdf.docinfo["/Creator"] = "hwpconv"
        pdf.docinfo["/Title"] = document_title
        for key in list(pdf.docinfo.keys()):
            if key not in ("/Title", "/Author", "/Subject", "/Keywords", "/Creator", "/Producer", "/CreationDate", "/ModDate"):
                del pdf.docinfo[key]
        pdf.save(str(output_path), fix_metadata_version=True, force_version="1.7",
                 object_stream_mode=pikepdf.ObjectStreamMode.preserve)
    return True
