"""Isolated, clearly synthetic UI fixtures; no market or notification calls."""
from pathlib import Path

from starlette.requests import Request
from starlette.templating import Jinja2Templates


ROOT = Path(__file__).resolve().parents[1]
folder = ROOT / "outputs" / "self-watch-ui"
folder.mkdir(parents=True, exist_ok=True)
templates = Jinja2Templates(directory=str(ROOT / "web" / "templates"))
for role in ("admin", "viewer"):
    request = Request(dict(type="http", method="GET", scheme="http", path="/realtime/watchlist",
        root_path="", query_string=b"", headers=[], server=("localhost", 80), client=("localhost", 1)))
    request.state.user = dict(role=role, username="ui-fixture", label="UI test")
    request.state.is_admin = role == "admin"
    html = templates.get_template("self_watch.html").render(request=request)
    (folder / f"{role}.html").write_text(html, encoding="utf-8")
