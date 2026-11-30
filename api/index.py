import sys
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from hwpconv.web import ConverterHandler


class handler(ConverterHandler):
    def _restore_path(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query, keep_blank_values=True)
        if "__path" in params:
            original_path = params.pop("__path")[0]
            clean_query = urlencode(params, doseq=True)
            self.path = urlunparse(("", "", original_path, "", clean_query, ""))

    def do_GET(self):
        self._restore_path()
        super().do_GET()

    def do_POST(self):
        self._restore_path()
        super().do_POST()
