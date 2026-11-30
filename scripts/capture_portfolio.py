"""Capture portfolio screenshots of DevAgent with realistic, fully populated scenarios.

Runs a separate temporary workstation (its own data directory and port), imports the
synthetic demo plus the QR-attendance and stock-reservation fixtures, runs static and
AI reviews with the local Ollama model, approves diffs and validates them in Docker,
then captures the main screens with Edge.

    .venv\\Scripts\\python.exe -m scripts.capture_portfolio --python-image sha256:... --node-image sha256:...
"""

import argparse
import re
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright

from devagent.config import Settings
from tests.acceptance_workflows import (
    NODE_PATH,
    QR_GOAL,
    QR_PATH,
    STOCK_GOAL,
    patch_for,
    prepare_repository,
    serve,
)

CODE = "portfolio-capture-session"
DONE = {"completed", "partial", "failed", "cancelled"}
OUTPUT = Path(__file__).resolve().parents[1] / "docs" / "portfolio"


class Api:
    def __init__(self, client):
        self.client = client

    def __call__(self, method, route, body=None, status=None):
        response = self.client.request(method, "/v1" + route, json=body)
        if status is not None:
            assert response.status_code == status, (route, response.text[:300])
        response.raise_for_status()
        return response.json()

    def wait(self, run_id, limit=420):
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            run = self("GET", f"/agent-runs/{run_id}")
            if run["status"] in DONE:
                return run
            time.sleep(1)
        raise RuntimeError("review did not finish")

    def review(self, snapshot_id, goal=None):
        body = {"snapshot_id": snapshot_id, "mode": "chat" if goal else "static"}
        if goal:
            body.update(goal=goal, propose_fix=True)
        run_id = self("POST", "/agent-runs", body)["run_id"]
        return run_id, self.wait(run_id)

    def validate(self, run_id, edit):
        patch_id = self("POST", f"/agent-runs/{run_id}/patches", edit)["id"]
        patch = next(
            p
            for p in self("GET", f"/agent-runs/{run_id}/patches")["items"]
            if p["id"] == patch_id
        )
        body = {"sha": patch["base_sha"], "hash": patch["hash"]}
        self("POST", f"/patches/{patch_id}/approve", body)
        return self("POST", f"/patches/{patch_id}/test", body)


def populate(api, root):
    api("POST", "/session", {"code": CODE})
    scenario = {}
    demo = api("POST", "/repositories", {"kind": "demo"})
    run_id, _ = api.review(demo["id"])
    suggestion = api("GET", f"/agent-runs/{run_id}/suggestion")["item"]
    print("demo test:", api.validate(run_id, suggestion)["status"])
    scenario["demo_run"] = run_id

    stock_repo = root / "stock-reservation"
    stock = api("POST", "/repositories", {"kind": "local", "source": str(stock_repo)})
    api.review(stock["id"])
    run_id, run = api.review(stock["id"], STOCK_GOAL)
    print("stock review:", run["status"])
    source = api("GET", f"/snapshots/{stock['id']}/file?path={NODE_PATH}")["text"]
    line = "  if (item.available <= quantity) {"
    fix = patch_for(source, NODE_PATH, line, line, line.replace("<=", "<"))
    print("stock test:", api.validate(run_id, fix)["status"])
    scenario["stock_run"] = run_id

    qr_repo = root / "qr-attendance"
    qr = api("POST", "/repositories", {"kind": "local", "source": str(qr_repo)})
    try:
        api("POST", f"/snapshots/{qr['id']}/semantic-index")
    except httpx.HTTPStatusError as exc:
        print("semantic index unavailable:", exc.response.text[:200])
    api.review(qr["id"])
    run_id, run = api.review(qr["id"], QR_GOAL)
    print("qr review:", run["status"])
    source = api("GET", f"/snapshots/{qr['id']}/file?path={QR_PATH}")["text"]
    first = '            "SELECT 1 FROM attendance WHERE participant_id = ?",'
    last = "            (participant_id,),"
    known = patch_for(
        source,
        QR_PATH,
        first,
        last,
        '            "SELECT 1 FROM attendance WHERE participant_id = ? AND session_id = ?",\n'
        "            (participant_id, session_id),",
    )
    draft = api("GET", f"/agent-runs/{run_id}/suggestion")["item"]
    result = None
    if draft:
        try:
            result = api.validate(run_id, draft)
            print("qr model draft test:", result["status"])
        except httpx.HTTPStatusError as exc:
            print("qr model draft rejected:", exc.response.text[:200])
    if not result or result["status"] != "completed":
        print("qr reference test:", api.validate(run_id, known)["status"])
    scenario["qr_run"] = run_id
    report = api.client.get(f"/v1/agent-runs/{run_id}/report")
    (OUTPUT / "informe-ejemplo.md").write_text(report.text, encoding="utf-8")
    return scenario


def select_repo(page, name):
    page.get_by_role("region", name="Índice Git").get_by_role(
        "button", name=re.compile("^" + re.escape(name))
    ).click()
    page.wait_for_timeout(600)


def go(page, view):
    page.get_by_role("link", name=view, exact=True).click()
    page.wait_for_timeout(700)


def shoot(page, name, full=False, target=None):
    path = OUTPUT / name
    if target is not None:
        target.screenshot(path=path)
    else:
        page.screenshot(path=path, full_page=full)
    print("saved", path.name)


def show_run(page, run_id):
    page.locator(f'[data-run="{run_id}"]').click()
    expect(page.get_by_role("heading", name="Pasos del agente")).to_be_visible(
        timeout=15000
    )
    page.wait_for_timeout(800)


def capture(origin, scenario, channel):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel)
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            device_scale_factor=2,
            color_scheme="dark",
            locale="es-AR",
        )
        page = context.new_page()
        page.goto(origin)
        login = page.get_by_role("dialog", name="Abrí tu espacio local")
        expect(login).to_be_visible()
        page.wait_for_timeout(500)
        shoot(page, "01-acceso.png")
        login.get_by_label("Código de acceso").fill(CODE)
        login.get_by_role("button", name="Entrar a DevAgent").click()
        expect(login).to_be_hidden()
        page.wait_for_timeout(1200)
        shoot(page, "02-resumen.png")

        select_repo(page, "qr-attendance")
        go(page, "Explorador")
        page.get_by_label("Buscar en el snapshot").fill("has_attended")
        page.get_by_role("button", name="Buscar", exact=True).click()
        page.locator("#search-results").get_by_role(
            "button", name=re.compile("repository.py")
        ).first.click()
        page.wait_for_timeout(900)
        page.locator("#architecture-details summary").click()
        page.wait_for_timeout(500)
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(300)
        shoot(page, "03-explorador-codigo.png")

        strategy = page.get_by_label("Tipo de búsqueda")
        if strategy.locator("option[value='hybrid']").is_enabled():
            strategy.select_option("hybrid")
        page.get_by_label("Buscar en el snapshot").fill(
            "registrar asistencia repetida en otra sesión"
        )
        page.get_by_role("button", name="Buscar", exact=True).click()
        page.wait_for_timeout(2500)
        page.evaluate("window.scrollTo(0, 0)")
        shoot(page, "04-busqueda-semantica.png")

        go(page, "Revisiones")
        show_run(page, scenario["qr_run"])
        page.evaluate("window.scrollTo(0, 0)")
        shoot(page, "05-consulta-ia.png")
        shoot(page, "05b-consulta-ia-completa.png", full=True)
        steps = page.locator(
            "section.panel", has=page.get_by_role("heading", name="Pasos del agente")
        )
        steps.scroll_into_view_if_needed()
        shoot(page, "06-pasos-del-agente.png", target=steps)
        patches = page.locator(
            "section.panel", has=page.get_by_role("heading", name="Cambios propuestos")
        )
        patches.scroll_into_view_if_needed()
        shoot(page, "07-diff-aprobado-y-validado.png", target=patches)
        timeline = page.locator("#timeline-panel")
        shoot(page, "08-actividad-de-la-revision.png", target=timeline)

        select_repo(page, "stock-reservation")
        go(page, "Revisiones")
        show_run(page, scenario["stock_run"])
        page.evaluate("window.scrollTo(0, 0)")
        shoot(page, "09-consulta-ia-inventario.png")

        select_repo(page, "attendance-lab")
        go(page, "Revisiones")
        show_run(page, scenario["demo_run"])
        page.evaluate("window.scrollTo(0, 0)")
        shoot(page, "10-analisis-estatico.png")

        go(page, "Resumen")
        page.wait_for_timeout(800)
        shoot(page, "11-resumen-con-actividad.png")
        go(page, "Configuración")
        page.wait_for_timeout(1200)
        shoot(page, "12-configuracion.png")

        mobile = browser.new_context(
            viewport={"width": 390, "height": 844},
            device_scale_factor=3,
            color_scheme="dark",
            is_mobile=True,
            has_touch=True,
        )
        phone = mobile.new_page()
        phone.goto(origin)
        dialog = phone.get_by_role("dialog", name="Abrí tu espacio local")
        dialog.get_by_label("Código de acceso").fill(CODE)
        dialog.get_by_role("button", name="Entrar a DevAgent").click()
        expect(dialog).to_be_hidden()
        phone.wait_for_timeout(1000)
        shoot(phone, "13-movil-resumen.png")
        phone.goto(origin + "/#revisar")
        phone.wait_for_timeout(1500)
        runs = phone.locator(f'[data-run="{scenario["qr_run"]}"]')
        if runs.count():
            runs.click()
            phone.wait_for_timeout(1500)
        shoot(phone, "14-movil-revision.png")
        browser.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--python-image", required=True)
    parser.add_argument("--node-image", required=True)
    parser.add_argument("--max-context", type=int, default=8192)
    parser.add_argument("--channel", default="msedge")
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="devagent-portfolio-") as temp:
        root = Path(temp).resolve()
        prepare_repository(root, "qr-attendance", "qr-attendance")
        prepare_repository(root, "stock-reservation", "stock-reservation")
        settings = Settings(
            root / "data",
            repo_root=root,
            test_image=args.python_image,
            node_test_image=args.node_image,
            trusted_tests=(
                (str(root / "qr-attendance"), "python-unittest"),
                (str(root / "stock-reservation"), "node-test"),
            ),
            max_context=args.max_context,
        )
        with serve(settings, CODE) as origin:
            with httpx.Client(
                base_url=origin,
                headers={"Origin": origin},
                timeout=600,
                trust_env=False,
            ) as client:
                scenario = populate(Api(client), root)
            capture(origin, scenario, args.channel)


if __name__ == "__main__":
    main()
