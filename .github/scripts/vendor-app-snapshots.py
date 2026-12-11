"""One-time import of inspected, checksum-pinned source archives."""
import hashlib
import pathlib
import shutil
import tarfile
import tempfile
import urllib.request

pins = (
    ("Jimbambuli", "android_translation_layer", "2a45291ee8731053d97c8895f9f358775b058cef", "240e74195d85186a883e47c735b3d8410166f7b6f939eb10faf4d5714bf2ebed"),
    ("Jimbambuli", "art_standalone", "6189dc16117a247cfe55ca70f310b13903144dc0", "feaf56d4670a8c1893909ec582069bd77b5a23f6f4a16f6c5660bf97bad7f965"),
    ("Jimbambuli", "bionic_translation", "68fdc917b2020919ee51cf4982cf8bc2c415a26f", "766713942bbdcd988c9452153a5c98e138759e4cab92882e9033e7fa853b912d"),
    ("Jimbambuli", "libopensles-standalone", "199c69eb0acaab023c51477ce9a84601d10e814e", "3fc59bf866778cf91336ddfc59d4bf8858be4a82a89a539fecbc5683d49e545e"),
    ("Jimbambuli", "atl-doctor", "fe27011f2201d289e4f5590ba64223ff6b7a7551", "3e90d81340b44a3bde524fd03d07160b574cee78c38218c1deb4daa538d33e38"),
    ("wolfSSL", "wolfssl", "3c5eead44904df64e6a5a1f4ebdce377d35a849a", "20fceb75ecac0fdb241f6d683e8cd1b579db0297f6d506d13eca9656262d72a5"),
)


def fetch(url, digest, target):
    with urllib.request.urlopen(url, timeout=90) as response, target.open("wb") as output:
        shutil.copyfileobj(response, output)
    with target.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != digest:
            raise ValueError(f"Archive digest mismatch: {url}")


licenses = "# Vendored APK runtime sources\n\nThese sources are stored as regular Git files, not submodules. APK builds read only these copies. Keep upstream notices in each directory.\n\n| Directory | Exact upstream archive | SHA-256 |\n| --- | --- | --- |\n"
with tempfile.TemporaryDirectory() as tmp:
    temporary = pathlib.Path(tmp)
    for org, name, revision, digest in pins:
        url = f"https://codeload.github.com/{org}/{name}/tar.gz/{revision}"
        print(f"Importing {name} {revision}", flush=True)
        archive = temporary / f"{name}.tar.gz"
        fetch(url, digest, archive)
        root = f"{name}-{revision}"
        dest = pathlib.Path("apps") / name
        with tarfile.open(archive, "r:gz") as source:
            members = source.getmembers()
            for item in members:
                path = pathlib.PurePosixPath(item.name)
                if not path.parts or path.parts[0].lower() != root.lower() or {"..", ".git"}.intersection(path.parts):
                    raise ValueError(f"Unexpected archive path: {path}")
            source.extractall(temporary, members, filter="data")
        expected, = (p for p in temporary.iterdir() if p.is_dir() and p.name.lower() == root.lower())
        # No CI configs from vendored projects are needed for building Diamond.
        for directory in (".github",):
            if (expected / directory).exists():
                shutil.rmtree(expected / directory)
        if dest.exists():
            shutil.rmtree(dest)
        shutil.move(expected, dest)
        (dest / ".pinned-revision").write_text(revision + "\n", encoding="utf-8")
        licenses += f"| `{name}` | [{revision}]({url}) | `{digest}` |\n"
        archive.unlink()
    native = pathlib.Path("apps/apk-starter/native")
    jars = native / "jars"
    jars.mkdir(exist_ok=True)
    for line in (native / "tool-jars.txt").read_text().splitlines():
        if line and not line.startswith("#"):
            name, url, digest = line.split()
            url = url.replace("https://repo1.maven.org/", "https://repo.maven.apache.org/")
            fetch(url, digest, jars / name)
pathlib.Path("apps/VENDORED-ANDROID.md").write_text(licenses, encoding="utf-8")
