from itertools import groupby
from pathlib import PurePosixPath
import re
from urllib.parse import unquote, urlsplit
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

from defusedxml.ElementTree import parse
from defusedxml.common import DefusedXmlException


class InvalidDocx(ValueError):
    pass


CONTENT_TYPES = "{http://schemas.openxmlformats.org/package/2006/content-types}"
RELATIONSHIPS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
OFFICE_DOCUMENT_TYPES = {
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
    "http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument",
}
MAIN_DOCUMENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"


def _main_document_path(archive):
    types = _xml(archive, "[Content_Types].xml")
    relationships = _xml(archive, "_rels/.rels")
    if types.tag != CONTENT_TYPES + "Types" or relationships.tag != RELATIONSHIPS + "Relationships":
        raise ValueError("Invalid OPC package metadata")
    links = [link for link in relationships.findall(RELATIONSHIPS + "Relationship")
             if link.get("Type") in OFFICE_DOCUMENT_TYPES]
    if len(links) != 1 or links[0].get("TargetMode", "Internal") != "Internal":
        raise ValueError("Expected one internal main document relationship")
    target = urlsplit(links[0].get("Target", ""))
    path = unquote(target.path).removeprefix("/")
    if (target.scheme or target.netloc or target.query or target.fragment or "\\" in path
            or any(segment in {"", ".", ".."} for segment in path.split("/"))):
        raise ValueError("Invalid main document target")
    overrides = [part.get("ContentType") for part in types.findall(CONTENT_TYPES + "Override")
                 if unquote(part.get("PartName", "")) == "/" + path]
    extension = PurePosixPath(path).suffix.removeprefix(".").lower()
    defaults = [part.get("ContentType") for part in types.findall(CONTENT_TYPES + "Default")
                if part.get("Extension", "").lower() == extension]
    if (overrides or defaults) != [MAIN_DOCUMENT_TYPE]:
        raise ValueError("Missing or invalid main document content type")
    return path


def read_docx(stream):
    try:
        with ZipFile(stream) as archive:
            path = _main_document_path(archive)
            document = _xml(archive, path)
            directory = PurePosixPath(path).parent
            styles_path = str(directory / "styles.xml")
            numbering_path = str(directory / "numbering.xml")
            names = archive.namelist()
            styles = _xml(archive, styles_path) if styles_path in names else None
            numbering = _xml(archive, numbering_path) if numbering_path in names else None
    except (BadZipFile, LookupError, ValueError, ParseError, DefusedXmlException,
            RuntimeError, CompressionError, EOFError) as error:
        raise InvalidDocx("The DOCX file is invalid or unreadable.") from error

    namespace, _, local_name = document.tag.rpartition("}")
    if local_name != "document" or namespace + "}" not in {
        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}",
        "{http://purl.oclc.org/ooxml/wordprocessingml/main}",
    }:
        raise InvalidDocx("The DOCX file is invalid or unreadable.")
    return _BodyMarkdown(namespace + "}", styles, numbering).convert(document)


def _xml(archive, path):
    with archive.open(path) as file:
        return parse(file, forbid_dtd=True).getroot()


class _BodyMarkdown:
    def __init__(self, namespace, styles, numbering):
        self.namespace = namespace
        self.styles = self.index(styles, "style", "styleId")
        self.numbers = self.index(numbering, "num", "numId")
        self.abstract_numbers = self.index(numbering, "abstractNum", "abstractNumId")

    def index(self, parent, name, attribute):
        return {element.get(self.namespace + attribute): element
                for element in self.children(parent, name)}

    def children(self, parent, name):
        return [] if parent is None else parent.findall(self.namespace + name)

    def child(self, parent, path):
        return None if parent is None else parent.find("/".join(self.namespace + name for name in path.split("/")))

    def value(self, parent, path, default=None):
        element = self.child(parent, path)
        return default if element is None else element.get(self.namespace + "val", default)

    def walk(self, parent, containers):
        pending = [iter(parent)]
        while pending:
            element = next(pending[-1], None)
            if element is None:
                pending.pop()
                continue
            if not element.tag.startswith(self.namespace):
                continue
            name = element.tag.removeprefix(self.namespace)
            if name in containers:
                pending.append(iter(element))
            else:
                yield name, element

    def convert(self, document):
        body = self.child(document, "body")
        if body is None:
            raise InvalidDocx("The DOCX file is invalid or unreadable.")
        if next(body.iter(self.namespace + "tbl"), None) is not None:
            raise InvalidDocx("DOCX tables are not supported.")

        blocks = []
        list_id = None
        indents = []
        for name, paragraph in self.walk(body, {"sdt", "sdtContent", "customXml", "ins"}):
            if name != "p":
                continue
            text = self.inline(paragraph)
            if not text:
                continue
            properties = self.child(paragraph, "pPr")
            style_id = self.value(properties, "pStyle", "")
            style = self.styles.get(style_id)
            style_properties = self.child(style, "pPr")
            num_id = self.value(properties, "numPr/numId", self.value(style_properties, "numPr/numId"))
            if num_id not in (None, "0"):
                if list_id != num_id:
                    blocks.append([])
                    indents = [0]
                list_id = num_id
                level = self.value(properties, "numPr/ilvl", self.value(style_properties, "numPr/ilvl", "0"))
                depth = min(int(level) if re.fullmatch(r"[0-8]", level) else 0, len(indents) - 1)
                marker = self.marker(num_id, level)
                indent = indents[depth]
                indents[depth + 1:] = [indent + len(marker) + 1]
                blocks[-1].append(" " * indent + marker + " " + text.replace(
                    "\n", "\n" + " " * indents[depth + 1]))
            else:
                list_id = None
                heading = self.heading(properties, style_properties, self.value(style, "name", style_id))
                if heading:
                    text = text.replace("  \n", " ")
                blocks.append([heading + text])
        return "\n\n".join("\n".join(block) for block in blocks)

    def heading(self, properties, style_properties, name):
        level = self.value(properties, "outlineLvl", self.value(style_properties, "outlineLvl"))
        if level in {"0", "1", "2", "3", "4", "5", "6", "7", "8"}:
            return "#" * min(int(level) + 1, 6) + " "
        match = re.fullmatch(r"heading\s*([1-9])", name, re.IGNORECASE)
        return "#" * min(int(match[1]), 6) + " " if match else ""

    def marker(self, num_id, level):
        number = self.numbers.get(num_id)
        abstract = self.abstract_numbers.get(self.value(number, "abstractNumId"))
        definition = self.index(abstract, "lvl", "ilvl").get(level)
        override = self.index(number, "lvlOverride", "ilvl").get(level)
        replacement = self.child(override, "lvl")
        if replacement is not None:
            definition = replacement
        if self.value(definition, "numFmt", "bullet") in {"bullet", "none"}:
            return "-"
        start = self.value(override, "startOverride", self.value(definition, "start", "1"))
        return start + "." if re.fullmatch(r"[0-9]{1,9}", start) else "1."

    def inline(self, paragraph):
        runs = []
        for name, run in self.walk(paragraph, {"hyperlink", "smartTag", "sdt", "sdtContent", "ins", "fldSimple"}):
            if name != "r":
                continue
            whitespace = {"tab": " ", "br": "\n", "cr": "\n"}
            text = "".join((node.text or "") if kind == "t" else whitespace.get(kind, "")
                           for kind, node in self.walk(run, set()))
            properties = self.child(run, "rPr")
            style = self.styles.get(self.value(properties, "rStyle"))
            style_properties = self.child(style, "rPr")
            emphasis = sum(weight for weight, tag in [(2, "b"), (1, "i")]
                           if self.enabled(properties, style_properties, tag))
            if text:
                runs.append((emphasis, text))
        return "".join(self.escape_run("".join(text for _, text in group), "*" * emphasis)
                       for emphasis, group in groupby(runs, key=lambda run: run[0])).strip()

    def enabled(self, properties, style_properties, tag):
        setting = self.value(properties, tag, "on") if self.child(properties, tag) is not None else (
            self.value(style_properties, tag, "on") if self.child(style_properties, tag) is not None else "off"
        )
        return setting not in {"0", "false", "off"}

    @staticmethod
    def escape_run(text, delimiter):
        lines = []
        for line in text.split("\n"):
            content = line.strip()
            if not content:
                lines.append(line)
                continue
            escaped = re.sub(r"([!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~])", r"\\\1", content)
            lines.append(line[:len(line) - len(line.lstrip())] + delimiter + escaped + delimiter
                         + line[len(line.rstrip()):])
        return "  \n".join(lines)
