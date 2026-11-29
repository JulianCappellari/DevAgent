"""Reproducible tests for the completed local review workflow."""

import base64
import datetime
import sqlite3
import ssl
import subprocess
import tempfile
import threading
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from devagent.config import Problem, Settings
from devagent.fixture import create_fixture
from devagent.git_source import git, git_env, index_source
from devagent.ollama import preview_answer
from devagent.review import static_check, symbols
from devagent.semantic import build_index, semantic_search
from devagent.store import Store, prepare_files
from devagent.worker import ReviewWorker


class TestEmbeddings:
    def __init__(self, settings):
        self.settings = settings
        self.digest = "synthetic-model-v1"

    def embedding_digest(self):
        return self.digest

    def embed(self, texts, _timeout):
        return [[1.0, 0.0] if "attendance" in text else [0.0, 1.0] for text in texts]


def certificate(folder):
    key = ec.generate_private_key(ec.SECP256R1())
    who = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "DevAgent test fixture")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(who)
        .issuer_name(who)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = folder / "test-ca.pem", folder / "test-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


def git_fixture_handler(root, token, observed):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            self.respond()

        def do_POST(self):
            self.respond()

        def respond(self):
            url = urlsplit(self.path)
            expected = "Basic " + base64.b64encode(f"fixture:{token}".encode()).decode()
            accepted = self.headers.get("Authorization") == expected
            observed.append((url.path, accepted))
            if not accepted:
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="test"')
                self.end_headers()
                return
            env = git_env()
            length = int(self.headers.get("Content-Length", "0"))
            env.update(
                GIT_PROJECT_ROOT=str(root),
                GIT_HTTP_EXPORT_ALL="1",
                PATH_INFO=url.path,
                QUERY_STRING=url.query,
                REQUEST_METHOD=self.command,
                CONTENT_TYPE=self.headers.get("Content-Type", ""),
                CONTENT_LENGTH=str(length),
                REMOTE_USER="fixture",
            )
            if self.headers.get("Git-Protocol") == "version=2":
                env["HTTP_GIT_PROTOCOL"] = "version=2"
            result = subprocess.run(
                ["git", "http-backend"],
                cwd=root,
                env=env,
                input=self.rfile.read(length),
                capture_output=True,
                check=True,
                timeout=20,
            )
            headers, _, payload = result.stdout.partition(b"\r\n\r\n")
            lines = [line.decode().split(": ", 1) for line in headers.split(b"\r\n")]
            status = next(
                (int(value.split(" ")[0]) for name, value in lines if name == "Status"),
                200,
            )
            self.send_response(status)
            for name, value in lines:
                if name != "Status":
                    self.send_header(name, value)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    return Handler


class CompletionTests(unittest.TestCase):
    def test_existing_workspace_migrates_and_backfills_typescript(self):
        with tempfile.TemporaryDirectory(prefix="devagent-v3-test-") as folder:
            data = Path(folder)
            db = sqlite3.connect(data / "workspace.sqlite3")
            try:
                schema = Path(__file__).resolve().parents[1] / "devagent" / "schema.sql"
                db.executescript(schema.read_text(encoding="utf-8"))
                db.execute("ALTER TABLE runs ADD COLUMN suggestion TEXT")
                db.execute(
                    "ALTER TABLE runs ADD COLUMN want_fix INTEGER NOT NULL DEFAULT 0"
                )
                db.execute("PRAGMA user_version=3")
                db.execute(
                    "INSERT INTO repositories(id,owner,kind,source,name) VALUES ('r','workstation','local','old','old')"
                )
                db.execute(
                    "INSERT INTO snapshots(id,repo_id,sha) VALUES ('s','r',?)",
                    ("a" * 40,),
                )
                db.execute(
                    "INSERT INTO files(snapshot_id,path,text,hash,symbols) VALUES ('s','api.ts',?,?,'[]')",
                    ("export interface API {\n    total: number\n}\n", "content"),
                )
                db.commit()
            finally:
                db.close()
            with Store(data).connect() as db:
                row = db.execute("SELECT * FROM files WHERE snapshot_id='s'").fetchone()
                self.assertIn('"end_line": 3', row["symbols"])
                self.assertEqual(row["hash"], "content")
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 6)

    def test_typescript_ast_reports_multiline_evidence(self):
        source = """export interface Account {
  name: string
}
export const persist = async (account: Account) => {
  try { await save(account); }
  catch (error) { /* no handling */ }
}
"""
        found = symbols("accounts.ts", source)
        self.assertEqual(
            [(item["name"], item["start_line"], item["end_line"]) for item in found],
            [("Account", 1, 3), ("persist", 4, 7)],
        )
        self.assertEqual(
            static_check([{"path": "accounts.ts", "text": source}])[0]["rule"],
            "JS-EMPTY-CATCH",
        )
        self.assertEqual(
            static_check(
                [
                    {
                        "path": "accounts.ts",
                        "text": source.replace("/* no handling */", "throw error;"),
                    }
                ]
            ),
            [],
        )

    def test_stream_preview_splits_only_the_answer(self):
        self.assertEqual(preview_answer('{"answer":"Hola\\nmun'), "Hola\nmun")
        self.assertEqual(preview_answer('{"answer":"Hola \\u00'), "Hola ")
        self.assertEqual(
            preview_answer('{"answer":"Hola \\"código\\"","findings":[{}]}'),
            'Hola "código"',
        )
        self.assertEqual(preview_answer('{"findings":[{}]}'), "")

    def test_semantic_index_fences_models_and_cascades(self):
        with tempfile.TemporaryDirectory(prefix="devagent-semantic-test-") as folder:
            settings = Settings(Path(folder) / "db")
            store = Store(settings.data)
            provider = TestEmbeddings(settings)
            sha, files = index_source(settings, "demo", "", None)
            with store.connect(write=True) as db:
                snapshot = store.publish(
                    db, "demo", "", "attendance-lab", sha, prepare_files(files)
                )
            with store.embedding_slot():
                with self.assertRaisesRegex(Problem, "otra operación"):
                    build_index(store, provider, snapshot["id"])
                self.assertIsNone(ReviewWorker(store, provider).claim())
            first = build_index(store, provider, snapshot["id"])
            self.assertEqual(first["dimensions"], 2)
            self.assertEqual(first, build_index(store, provider, snapshot["id"]))
            self.assertTrue(
                semantic_search(store, provider, snapshot["id"], "attendance", 2)
            )
            provider.digest = "different"
            with self.assertRaisesRegex(Problem, "Volvé a indexar"):
                semantic_search(store, provider, snapshot["id"], "attendance", 2)
            self.assertEqual(
                build_index(store, provider, snapshot["id"])["digest"], "different"
            )
            with store.connect(write=True) as db:
                db.execute(
                    "DELETE FROM repositories WHERE id=?", (snapshot["repo_id"],)
                )
                self.assertEqual(
                    db.execute("SELECT count(*) FROM semantic_chunks").fetchone()[0], 0
                )

    def test_authenticated_https_clone_and_exact_sha(self):
        with tempfile.TemporaryDirectory(prefix="devagent-https-test-") as folder:
            root = Path(folder)
            source = create_fixture(root / "fixture")
            git(
                root,
                "clone",
                "--quiet",
                "--bare",
                "--",
                str(source),
                str(root / "fixture.git"),
            )
            cert, key = certificate(root)
            token, calls = "synthetic-read-token-for-test", []
            handler = git_fixture_handler(root, token, calls)
            with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.load_cert_chain(cert, key)
                server.socket = context.wrap_socket(server.socket, server_side=True)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                origin = f"https://127.0.0.1:{server.server_port}"
                url = origin + "/fixture.git"
                settings = Settings(
                    root / "db",
                    remotes=(url, origin + "/second.git"),
                    private_remote=url,
                    git_username="fixture",
                    git_token=token,
                    git_ca_file=cert,
                )
                self.assertNotIn(token, repr(settings))
                try:
                    sha, files = index_source(settings, "git", url, None)
                    self.assertEqual(len(files), 3)
                    self.assertEqual(index_source(settings, "git", url, sha)[0], sha)
                    with self.assertRaisesRegex(Problem, "token de lectura"):
                        index_source(replace(settings, git_token=""), "git", url, None)
                    with self.assertRaisesRegex(Problem, "Autorizá"):
                        index_source(settings, "git", origin + "/outside.git", None)
                    self.assertTrue(calls and all(accepted for _, accepted in calls))
                    self.assertTrue(
                        all(path.startswith("/fixture.git/") for path, _ in calls)
                    )
                finally:
                    server.shutdown()
                    thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
