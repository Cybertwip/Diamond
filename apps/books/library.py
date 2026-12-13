"""Offline book discovery and bounded decoding for the Diamond reader."""
from dataclasses import dataclass
import hashlib
from html.parser import HTMLParser
from io import BytesIO
import json
import os
from pathlib import Path
import posixpath
import re
import subprocess
import tempfile
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from zipfile import ZipFile

FORMATS = {".epub", ".pdf", ".fb2", ".cbz", ".txt", ".md", ".htm", ".html", ".xhtml"}
MAX_TEXT = 16 << 20
MAX_CHAPTER = 4 << 20
MAX_IMAGES = 2500


def discover(roots):
    """Never follow links on removable media or list files outside books/."""
    result = []
    for label, base in roots:
        if base.is_symlink() or not base.is_dir():
            continue
        for folder, children, files in os.walk(base, followlinks=False):
            directory = Path(folder)
            children[:] = [n for n in children if not n.startswith(".") and
                           len(directory.relative_to(base).parts) < 5 and not (directory / n).is_symlink()]
            for name in files:
                path = directory / name
                if (name.startswith(".") or path.suffix.lower() not in FORMATS or
                        path.is_symlink() or not path.is_file()):
                    continue
                result.append((label, path))
    return sorted(result, key=lambda item: item[1].stem.casefold())


def identity(path):
    """Retain positions across mount changes, including duplicates on two cards."""
    with path.open("rb") as stream:
        sample = stream.read(65536)
        size = stream.seek(0, 2)
        stream.seek(max(0, size - 65536))
        sample += stream.read(65536)
    return hashlib.sha256(str(size).encode() + sample).hexdigest()[:32]


class State:
    def __init__(self, folder):
        self.folder = folder
        self.data = {}
        try:
            with (folder / "reading.json").open() as stream:
                data = json.loads(stream.read(1 << 20))
                if isinstance(data, dict):
                    self.data = data
        except (OSError, ValueError):
            pass

    def save(self):
        temp = None
        try:
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.folder, mode="w", delete=False) as stream:
                temp = Path(stream.name)
                json.dump(self.data, stream)
                stream.flush()
                os.fsync(stream.fileno())
            temp.replace(self.folder / "reading.json")
            return True
        except OSError:
            if temp:
                temp.unlink(missing_ok=True)
            return False


class Prose(HTMLParser):
    """Only visible text is rendered. Embedded code and network URLs are inert."""
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.lines = []
        self.pending = []
        self.heading = ""
        self.in_heading = False

    def flush(self):
        text = " ".join("".join(self.pending).split())
        self.pending.clear()
        if text:
            if self.in_heading and not self.heading:
                self.heading = text
            self.lines.append(text)

    def handle_starttag(self, tag, attrs):
        tag = tag.split(":")[-1]
        if tag in ("head", "script", "style", "svg", "noscript"):
            self.skip += 1
        if tag in ("p", "br", "li", "tr", "div", "section", "blockquote", "h1", "h2", "h3", "h4"):
            self.flush()
            self.in_heading = tag.startswith("h")

    def handle_endtag(self, tag):
        tag = tag.split(":")[-1]
        if tag in ("head", "script", "style", "svg", "noscript"):
            self.skip = max(0, self.skip-1)
        if tag in ("p", "li", "tr", "div", "blockquote", "h1", "h2", "h3", "h4"):
            self.flush()
            self.in_heading = False

    def handle_data(self, data):
        if not self.skip:
            self.pending.append(data)


def decode(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    return data.decode("utf-8-sig", "replace")


def prose(data):
    parser = Prose()
    parser.feed(decode(data))
    parser.close()
    parser.flush()
    return parser.heading, "\n\n".join(parser.lines)


def member(archive, name, limit=MAX_CHAPTER):
    if name.startswith("/") or ".." in name.split("/") or "\\" in name:
        raise ValueError("Invalid book path")
    info = archive.getinfo(name)
    if info.flag_bits & 1:
        raise ValueError("Encrypted books require their original reader")
    if info.file_size > limit:
        raise ValueError("Book section is too large")
    return archive.read(info)


def epub(path):
    with ZipFile(path) as archive:
        root = ET.fromstring(member(archive, "META-INF/container.xml", 256 << 10))
        opf = root.find(".//{*}rootfile").get("full-path")
        package = ET.fromstring(member(archive, opf))
        title = package.findtext(".//{*}metadata/{*}title") or path.stem
        files = {item.get("id"): item.get("href") for item in package.findall(".//{*}manifest/{*}item")}
        chapters, used = [], 0
        for item in package.findall(".//{*}spine/{*}itemref"):
            link = files.get(item.get("idref"))
            if not link or item.get("linear") == "no":
                continue
            name = posixpath.normpath(posixpath.join(posixpath.dirname(opf), unquote(link.split("#")[0])))
            body = member(archive, name)
            used += len(body)
            if used > MAX_TEXT or len(chapters) >= 2048:
                raise ValueError("Book is too large")
            heading, text = prose(body)
            if text:
                chapters.append((heading or f"Section {len(chapters)+1}", text))
        return title, chapters


def text_book(path):
    suffix = path.suffix.lower()
    if suffix == ".epub":
        return epub(path)
    with path.open("rb") as stream:
        data = stream.read(MAX_TEXT+1)
    if len(data) > MAX_TEXT:
        raise ValueError("Book is too large")
    title, text = path.stem, decode(data)
    if suffix in (".html", ".htm", ".xhtml"):
        heading, text = prose(data)
        title = heading or title
    if suffix == ".fb2":
        xml = ET.fromstring(data)
        title = xml.findtext(".//{*}book-title") or title
        text = "\n\n".join("".join(p.itertext()) for body in xml.findall("{*}body")
                           for p in body.findall(".//{*}p"))
    return title, [(title, text.strip())] if text.strip() else []


def poppler(*args):
    return subprocess.run(args, check=True, timeout=15, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env={**os.environ, "LC_ALL": "C"}).stdout


@dataclass
class Document:
    path: Path
    title: str
    chapters: list
    pages: int = 0
    images: tuple = ()

    @classmethod
    def open(cls, path):
        if path.is_symlink() or not path.is_file():
            raise ValueError("Book unavailable")
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            info = poppler("pdfinfo", str(path))
            count = re.search(rb"^Pages:\s+(\d+)", info, re.M)
            title = re.search(rb"^Title:\s+(.+)", info, re.M)
            if not count or not int(count[1]):
                raise ValueError("No PDF pages")
            return cls(path, decode(title[1]) if title else path.stem, [], int(count[1]))
        if suffix == ".cbz":
            with ZipFile(path) as archive:
                names = [n for n in archive.namelist() if Path(n).suffix.lower() in
                         (".jpg", ".jpeg", ".png", ".webp") and not Path(n).name.startswith(".")]
            if not 0 < len(names) <= MAX_IMAGES:
                raise ValueError("Invalid comic book")
            names.sort(key=lambda n: [int(s) if s.isdigit() else s.lower() for s in re.split(r"(\d+)", n)])
            return cls(path, path.stem, [], len(names), tuple(names))
        title, chapters = text_book(path)
        if not chapters:
            raise ValueError("No readable text")
        return cls(path, title, chapters)

    def render(self, page, width, height, dark=False):
        from PIL import Image, ImageOps
        if not 0 <= page < self.pages:
            raise ValueError("Invalid page")
        if self.images:
            with ZipFile(self.path) as archive:
                source = member(archive, self.images[page], 24 << 20)
        else:
            number = str(page+1)
            source = poppler("pdftoppm", "-f", number, "-l", number, "-singlefile",
                             "-scale-to", str(max(width, height)), str(self.path))
        with Image.open(BytesIO(source)) as image:
            if image.width * image.height > 24000000:
                raise ValueError("Page too large")
            image.thumbnail((width, height))
            pic = image.convert("RGB")
            if dark and not self.images:
                pic = ImageOps.invert(pic)
            output = BytesIO()
            pic.save(output, format="PPM")
            return output.getvalue()


def page_lines(text, start, width, rows, measure):
    """Return lines and a character offset that survives font and screen changes."""
    lines = []
    cursor = start
    while cursor < len(text) and len(lines) < rows:
        hard = text.find("\n", cursor, cursor+512)
        end = min(len(text), cursor+512) if hard < 0 else hard
        if measure(text[cursor:end]) > width:
            lo, hi = cursor+1, end
            while lo < hi:
                mid = (lo+hi+1)//2
                if measure(text[cursor:mid]) <= width:
                    lo = mid
                else:
                    hi = mid-1
            space = text.rfind(" ", cursor+1, lo+1)
            end = space if space > cursor else lo
        lines.append(text[cursor:end].rstrip())
        cursor = end
        if cursor < len(text) and text[cursor] in " \n":
            cursor += 1
    return lines, cursor
