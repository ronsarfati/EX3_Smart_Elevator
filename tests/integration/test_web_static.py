"""T15 acceptance: the web front end is served by the GUI server and works offline (design 5.8, D4, D27).

Manual checklist (run ``python -m elevator serve --config configs/example.config.json`` and open the
printed address in a browser; tick each item before the demo):
  1. The cars glide smoothly between floors (no jump every 200 ms); doors visibly open and close.
  2. Only the floors a car serves are lit in its shaft (E2: 0 and 10-20 in the example).
  3. Choosing a floor and pressing a destination on the keypad adds a chip on that floor, and the
     "Last decision" panel shows the cost of every car with the chosen car highlighted.
  4. Same floor as destination: the error is shown under the keypad and the run continues.
  5. x1 / x5 / x20 and Pause/Play change the simulated clock speed.
  6. "Door blocked (+5 s)" while the doors are open keeps them open 5 s longer (message shown).
  7. Restart with another method / requests scenario resets the clock to 0.
  8. The results chart appears when results/summary.json exists, with the CI table below it.
  9. The indicator says "PC (local)"; with the ESP (T19) the banner turns orange on fallback.
 10. Everything above works with Wi-Fi switched off.
"""

import re
import unittest
import urllib.request

from elevator.files.config_validator import load_config
from elevator.gui.scenarios import ScenarioCatalog
from elevator.gui.server import STATIC_FILES, GuiServer
from elevator.gui.session import LiveSession
from tests import EXAMPLE_CONFIG, REPO_ROOT

WEB_DIR = REPO_ROOT / "web"
WEB_FILES = ("index.html", "app.js", "style.css")
REQUIRED_IDS = ("building", "decision", "request-form", "speed", "banner", "chart", "sensors")


class WebStaticTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        catalog = ScenarioCatalog(load_config(EXAMPLE_CONFIG))
        # The results file is irrelevant here; the session is never started (no simulation needed).
        cls.session = LiveSession.from_catalog(catalog, "cost", "empty", REPO_ROOT / "results" / "summary.json")
        cls.server = GuiServer(cls.session, WEB_DIR, 0)
        cls.server.start_in_thread()
        host, port = cls.server.address
        cls.base = f"http://{host}:{port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()

    def fetch(self, path: str) -> tuple[int, str, str]:
        with urllib.request.urlopen(self.base + path, timeout=5) as response:
            return response.status, response.headers.get("Content-Type", ""), response.read().decode("utf-8")

    def test_every_static_file_is_served_with_its_type(self) -> None:
        for path, (name, content_type) in STATIC_FILES.items():
            with self.subTest(path=path):
                status, served_type, body = self.fetch(path)
                self.assertEqual(status, 200)
                self.assertEqual(served_type, content_type)
                self.assertEqual(body, (WEB_DIR / name).read_text(encoding="utf-8"))

    def test_index_has_the_required_element_ids(self) -> None:
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        ids = set(re.findall(r'\bid="([^"]+)"', html))
        for element_id in REQUIRED_IDS:
            with self.subTest(id=element_id):
                self.assertIn(element_id, ids)

    def test_index_loads_only_local_assets(self) -> None:
        html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn('src="/static/app.js"', html)
        self.assertIn('href="/static/style.css"', html)

    def test_no_external_url_in_web_files(self) -> None:
        # D4, D27: offline GUI, no CDN. Protocol-relative URLs ("//host/...") in src/href are refused too.
        for name in WEB_FILES:
            with self.subTest(file=name):
                text = (WEB_DIR / name).read_text(encoding="utf-8")
                self.assertNotIn("http://", text)
                self.assertNotIn("https://", text)
                self.assertIsNone(re.search(r'(?:src|href)\s*=\s*["\']//', text))
                self.assertIsNone(re.search(r"url\(\s*['\"]?//", text))


if __name__ == "__main__":
    unittest.main()
