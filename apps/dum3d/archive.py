"""Reading the uploaded zip with the built 3D walk (`npm run web` in the 3D project)."""

import gzip
import zipfile

MAX_FILES = 300
MAX_TOTAL = 80 * 1024 * 1024
CONTENT_TYPES = {
    "html": "text/html; charset=utf-8",
    "js": "text/javascript; charset=utf-8",
    "css": "text/css; charset=utf-8",
    "json": "application/json",
    "svg": "image/svg+xml",
    "webp": "image/webp",
    "jpg": "image/jpeg",
    "png": "image/png",
    "ico": "image/x-icon",
    "woff2": "font/woff2",
    "bin": "application/octet-stream",
}
COMPRESSED = {"html", "js", "css", "json", "svg"}


class ArchiveError(ValueError):
    pass


def extension(name):
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def read(file):
    """Return [(name, data, gzipped)] of the files in the zip. Raises ArchiveError with a message for the admin."""
    try:
        with zipfile.ZipFile(file) as archive:
            infos = [i for i in archive.infolist() if not i.is_dir()]
            if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_TOTAL:
                raise ArchiveError("Zip je příliš velký.")
            names = [i.filename for i in infos]
            if "index.html" not in names:
                raise ArchiveError("V zipu chybí index.html (musí být přímo v kořeni, ne ve složce).")
            unknown = sorted(n for n in names if extension(n) not in CONTENT_TYPES)
            if unknown:
                raise ArchiveError(f"Neznámý typ souboru: {', '.join(unknown[:5])}")
            if len(set(names)) != len(names) or any(len(n) > 200 for n in names):
                raise ArchiveError("Zip obsahuje neplatné názvy souborů.")
            files = []
            for info in infos:
                data, packed = archive.read(info), extension(info.filename) in COMPRESSED
                files.append((info.filename, gzip.compress(data, 9) if packed else data, packed))
            return files
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError) as e:
        raise ArchiveError(f"Soubor není platný zip: {e}")
