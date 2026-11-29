"""Run the supported browser flows against a temporary local workstation."""

import argparse
import json
import os
import socket
import tempfile
import threading
import time
from pathlib import Path
from statistics import quantiles

import uvicorn
from playwright.sync_api import expect, sync_playwright

from devagent.api import create_app
from devagent.config import Settings


def browse(page, url, code, captures, check_docker, check_semantic=False):
    console_errors = []
    page.on("pageerror", lambda error: console_errors.append(str(error)))
    page.on(
        "console",
        lambda message: (
            console_errors.append(message.text) if message.type == "error" else None
        ),
    )
    page.goto(url)
    login = page.get_by_role("dialog", name="Abrí tu espacio local")
    expect(login).to_be_visible()
    expect(login.get_by_label("Código de acceso")).to_be_focused()
    login.get_by_label("Código de acceso").fill(code)
    login.get_by_role("button", name="Entrar a DevAgent").click()
    expect(login).to_be_hidden()
    expect(page.get_by_text("Todavía no hay repositorios")).to_be_visible()
    page.add_init_script("""window.devagentVitals = {lcp: null, cls: 0};
        new PerformanceObserver(list => {
            window.devagentVitals.lcp = list.getEntries().at(-1)?.startTime ?? null;
            if (window.devagentVitals.lcp !== null) document.documentElement.dataset.lcpObserved = 'true';
        }).observe({type: 'largest-contentful-paint', buffered: true});
        new PerformanceObserver(list => {
            for (const entry of list.getEntries()) {
                if (!entry.hadRecentInput) window.devagentVitals.cls += entry.value;
            }
        }).observe({type: 'layout-shift', buffered: true});""")
    page.reload()
    expect(page.get_by_text("Todavía no hay repositorios")).to_be_visible()
    expect(page.locator("html")).to_have_attribute("data-lcp-observed", "true")
    metrics = page.evaluate("""() => ({...window.devagentVitals, assets: performance.getEntriesByType('resource')
        .filter(asset => ['script', 'link'].includes(asset.initiatorType))
        .map(asset => ({name: new URL(asset.name).pathname, bytes: asset.encodedBodySize}))})""")
    samples = []
    for _ in range(30):
        before = time.perf_counter()
        assert page.request.get(url + "/v1/repositories").ok
        samples.append((time.perf_counter() - before) * 1000)
    metrics["http_repositories_p95_ms"] = round(quantiles(samples, n=20)[-1], 3)
    metrics["http_samples"] = len(samples)
    for width in (390, 768, 1024, 1440):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth"), (
            f"Overflow at {width}"
        )
        if captures:
            page.screenshot(path=captures / f"workspace-{width}.png")
    page.get_by_role("button", name="Importar repositorio", exact=True).click()
    expect(page.get_by_role("dialog", name="Importar repositorio")).to_be_visible()
    page.keyboard.press("Escape")
    expect(
        page.get_by_role("button", name="Importar repositorio", exact=True)
    ).to_be_focused()
    page.get_by_role("button", name="Importar repositorio", exact=True).click()
    dialog = page.get_by_role("dialog", name="Importar repositorio")
    dialog.get_by_label("Ruta del repositorio").fill("repo-de-ejemplo")
    with page.expect_response(
        lambda response: response.url.endswith("/v1/repositories")
    ) as rejected:
        dialog.get_by_role("button", name="Crear snapshot").click()
    assert rejected.value.status == 422
    expect(dialog.get_by_role("alert")).to_contain_text("DEVAGENT_REPO_ROOT")
    if captures:
        page.screenshot(path=captures / "import-error-1440.png")
    page.keyboard.press("Escape")

    page.get_by_role("button", name="Cargar demo").click()
    expect(page.get_by_role("heading", name="Explorador", exact=True)).to_be_visible()
    page.get_by_role("link", name="Resumen", exact=True).click()
    expect(page.get_by_role("heading", name="Resumen del espacio")).to_be_visible()
    repository = page.get_by_role("region", name="Índice Git").get_by_role(
        "button", name="attendance-lab b89d464e"
    )
    expect(repository).to_have_attribute("aria-pressed", "true")
    if captures:
        page.screenshot(path=captures / "workspace-active-1440.png")
    repository.focus()
    repository.press("Enter")
    expect(page.get_by_role("heading", name="Explorador", exact=True)).to_be_visible()
    expect(repository).to_be_focused()
    page.get_by_text("Módulos del repositorio", exact=True).click()
    expect(page.get_by_role("heading", name="Raíz del repositorio")).to_be_visible()
    if check_semantic:
        page.get_by_role("button", name="Crear índice semántico").click()
        expect(page.get_by_text("3 fragmentos indexados", exact=True)).to_be_visible(
            timeout=40000
        )
        page.get_by_label("Tipo de búsqueda").select_option("semantic")
        page.get_by_label("Buscar en el snapshot").fill(
            "How do we prevent duplicate attendance?"
        )
        page.get_by_role("button", name="Buscar", exact=True).click()
        results = page.locator("#search-results")
        expect(
            results.get_by_role("button", name="attendance.py:1", exact=False).last
        ).to_be_visible(timeout=15000)
        page.get_by_label("Tipo de búsqueda").select_option("text")
    page.get_by_label("Buscar en el snapshot").fill("normalize")
    page.get_by_role("button", name="Buscar", exact=True).click()
    page.get_by_role("button", name="attendance.py:11", exact=False).first.click()
    expect(
        page.get_by_role("heading", name="attendance.py", exact=True)
    ).to_be_visible()
    if captures:
        page.screenshot(path=captures / "explorer-1440.png")
        page.set_viewport_size({"width": 390, "height": 850})
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        page.screenshot(path=captures / "explorer-390.png")
        page.set_viewport_size({"width": 1440, "height": 900})
    page.get_by_role("link", name="Revisiones", exact=True).click()
    page.get_by_role("button", name="Iniciar revisión").click()
    expect(page.get_by_text("PY-MUTABLE-DEFAULT")).to_be_visible(timeout=15000)
    expect(page.get_by_text("Resultado guardado.")).to_be_visible()
    page.get_by_role("button", name="Usar corrección demo").click()
    page.get_by_role("dialog", name="Preparar diff").get_by_role(
        "button", name="Generar diff"
    ).click()
    expect(
        page.get_by_text("+def record(participant, registry=None):", exact=True)
    ).to_be_visible()
    page.get_by_role("button", name="Aprobar", exact=True).click()
    page.get_by_role("dialog", name="Aprobar este diff").get_by_role(
        "button", name="Aprobar", exact=True
    ).click()
    expect(page.get_by_text("Aprobada", exact=True)).to_be_visible()
    if check_docker:
        page.get_by_role("button", name="Validar demo").click()
        expect(
            page.get_by_text("Pasaron las tres pruebas de la fixture.", exact=False)
        ).to_be_visible(timeout=40000)
    if captures:
        page.evaluate("scrollTo(0, 0)")
        page.screenshot(path=captures / "review-1440.png")
        page.locator(".panel").filter(
            has=page.get_by_role("heading", name="Cambios propuestos")
        ).screenshot(path=captures / "patch-1440.png")
    with page.expect_download() as download:
        page.get_by_role("link", name="Informe").click()
    assert download.value.suggested_filename.endswith(".md")
    report = Path(download.value.path()).read_text(encoding="utf-8")
    assert "Commit:" in report and "Patches and tests" in report
    assert (
        "Pasaron las tres pruebas" if check_docker else "Tests were not run"
    ) in report
    page.get_by_role("link", name="Configuración").click()
    expect(page.get_by_role("heading", name="Servicios locales")).to_be_visible()
    if captures:
        page.screenshot(path=captures / "settings-1440.png")
    page.get_by_role("button", name="Cerrar sesión").click()
    expect(login).to_be_visible()
    assert len(console_errors) == 1 and "422" in console_errors[0], console_errors
    return metrics


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--captures", type=Path)
    parser.add_argument("--docker-image", default="")
    parser.add_argument("--semantic", action="store_true")
    args = parser.parse_args()
    if args.captures:
        args.captures.mkdir(parents=True, exist_ok=True)
    with (
        tempfile.TemporaryDirectory(prefix="devagent-browser-") as folder,
        socket.socket() as listener,
    ):
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        code = "browser-test-fixture-code"
        settings = Settings(Path(folder), port=port, test_image=args.docker_image)
        app = create_app(settings, code)
        server = uvicorn.Server(
            uvicorn.Config(
                app, access_log=False, log_level="error", proxy_headers=False
            )
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [listener]}, daemon=True
        )
        thread.start()
        try:
            until = time.monotonic() + 10
            while not server.started and thread.is_alive() and time.monotonic() < until:
                time.sleep(0.05)
            assert server.started, "The local test server did not start"
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(
                    channel=os.getenv("DEVAGENT_BROWSER_CHANNEL", "msedge")
                )
                page = browser.new_page(
                    viewport={"width": 1440, "height": 900}, reduced_motion="reduce"
                )
                try:
                    metrics = browse(
                        page,
                        f"http://127.0.0.1:{port}",
                        code,
                        args.captures,
                        bool(args.docker_image),
                        args.semantic,
                    )
                    if args.captures:
                        (args.captures / "browser-metrics.json").write_text(
                            json.dumps(
                                {
                                    **metrics,
                                    "browser": browser.version,
                                    "viewport": [1440, 900],
                                },
                                indent=2,
                            )
                            + "\n",
                            encoding="utf-8",
                        )
                    print(
                        json.dumps(
                            {
                                "browser": browser.version,
                                "viewports": [390, 768, 1024, 1440],
                                "docker_fixture": bool(args.docker_image),
                                "status": "PASS",
                            }
                        )
                    )
                finally:
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=10)


if __name__ == "__main__":
    main()
