import tempfile
from pathlib import Path
import shutil
import unittest
from zipfile import ZipFile

from library import Document, State, discover, identity, page_lines


class Books(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.books = self.root / "books"
        self.books.mkdir()

    def test_card_scan_and_position(self):
        folder = self.books / "Classics"
        folder.mkdir()
        path = folder / "A.txt"
        path.write_text("Page one\nPage two\n")
        (folder / "app.cti").write_bytes(b"skip")
        (self.books / "link").symlink_to(self.root)
        (self.books / "second.txt").symlink_to(path)
        self.assertEqual(discover([("DIAMOND", self.books)]), [("DIAMOND", path)])
        self.assertEqual(Document.open(path).chapters, [("A", "Page one\nPage two")])
        state = State(self.root / "positions")
        state.data[identity(path)] = {"at": [0, 9], "mark": [0, 0]}
        self.assertTrue(state.save())
        path = path.rename(folder / "Renamed.txt")
        self.assertEqual(State(state.folder).data[identity(path)]["at"], [0, 9])

    def test_epub_spine_and_inert_text(self):
        path = self.books / "story.epub"
        with ZipFile(path, "w") as book:
            book.writestr("META-INF/container.xml", '<container><rootfiles><rootfile full-path="OEBPS/book.opf"/></rootfiles></container>')
            book.writestr("OEBPS/book.opf", """<package xmlns="urn:opf"><metadata><title>Moon</title></metadata>
              <manifest><item id="b" href="last.xhtml"/><item id="a" href="first%20page.xhtml#start"/></manifest>
              <spine><itemref idref="a"/><itemref idref="b"/></spine></package>""")
            book.writestr("OEBPS/last.xhtml", "<p>Fin.</p>")
            book.writestr("OEBPS/first page.xhtml", "<h1>River</h1><script>bad</script><p>Day &amp; <em>night.</em></p>")
        doc = Document.open(path)
        self.assertEqual(doc.title, "Moon")
        self.assertEqual(doc.chapters, [("River", "River\n\nDay & night."), ("Section 2", "Fin.")])

    def test_fictionbook_and_wrapping(self):
        path = self.books / "sample.fb2"
        path.write_text("<FictionBook><book-title>Pan</book-title><body><section><p>Two <emphasis>words</emphasis></p></section></body></FictionBook>")
        self.assertEqual(Document.open(path).chapters, [("Pan", "Two words")])
        text, cursor, pages = "small books\n\n长长长长长长长长长长 text", 0, []
        while cursor < len(text):
            lines, next_pos = page_lines(text, cursor, 5, 2, len)
            self.assertGreater(next_pos, cursor)
            self.assertLessEqual(len(lines), 2)
            self.assertTrue(all(len(line) <= 5 for line in lines))
            pages.extend(lines)
            cursor = next_pos
        self.assertEqual("".join(pages), "".join(text.split()))

    def test_comic_pages_and_traversal(self):
        from PIL import Image
        path = self.books / "Ink.cbz"
        thumb = self.root / "title.png"
        Image.new("RGB", (120, 250), "#123456").save(thumb)
        with ZipFile(path, "w") as comic:
            comic.write(thumb, "10.png")
            comic.write(thumb, "2.png")
        doc = Document.open(path)
        self.assertEqual(doc.images, ("2.png", "10.png"))
        self.assertTrue(doc.render(0, 60, 110).startswith(b"P6"))
        with ZipFile(path, "w") as comic:
            comic.write(thumb, "../../image.png")
        with self.assertRaises(ValueError):
            Document.open(path).render(0, 60, 110)

    @unittest.skipUnless(shutil.which("pdfinfo") and shutil.which("pdftoppm"), "Poppler required")
    def test_pdf(self):
        from PIL import Image
        path = self.books / "sample.pdf"
        Image.new("RGB", (360, 540), "white").save(path, save_all=True, append_images=[
            Image.new("RGB", (360, 540), "green")])
        doc = Document.open(path)
        self.assertEqual(doc.pages, 2)
        self.assertNotEqual(doc.render(0, 160, 200), doc.render(1, 160, 200))


if __name__ == "__main__":
    unittest.main()
