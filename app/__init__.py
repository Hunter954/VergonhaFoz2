import os
from flask import Flask

from .extensions import db

# Arquitetura (refatoração):
# - WEB APP: apenas interface/admin + leitura/escrita leve no banco.
# - WORKER: serviço separado que roda Playwright + varredura contínua.
#
# Esta factory permite criar o app em "modo web" ou "modo worker".


def _get_database_uri(data_dir: str) -> str:
    default_sqlite = f"sqlite:///{os.path.join(data_dir, 'app.db')}"
    database_url = (os.getenv("DATABASE_URL") or os.getenv("SQLALCHEMY_DATABASE_URI") or "").strip()

    if not database_url:
        return default_sqlite

    if database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
    elif database_url.startswith("postgresql://") and not database_url.startswith("postgresql+"):
        database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)

    return database_url


def create_app(mode: str | None = None):
    """Cria o Flask app.

    mode:
      - "web"    -> registra rotas/templates (admin/ui) e NÃO inicia varredura.
      - "worker" -> não registra rotas públicas; usado só para contexto/app config.

    Se mode=None, assume "web" por compatibilidade.
    """

    mode = (mode or os.getenv("APP_MODE") or "web").lower().strip()
    if mode not in {"web", "worker"}:
        mode = "web"

    app = Flask(__name__)

    data_dir = os.getenv("DATA_DIR", "/data")
    os.makedirs(data_dir, exist_ok=True)
    # PDFs são opcionais. Só criamos diretório se o salvamento estiver habilitado.
    save_pdfs = os.getenv("SAVE_PDFS", "false").lower() == "true"
    if save_pdfs:
        os.makedirs(os.path.join(data_dir, "pdfs"), exist_ok=True)

    database_uri = _get_database_uri(data_dir)

    app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-secret-change-me")
    app.config["SQLALCHEMY_DATABASE_URI"] = database_uri
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    if database_uri.startswith("postgresql+psycopg://") or database_uri.startswith("postgresql://"):
        app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
            "pool_pre_ping": True,
            "pool_recycle": 1800,
        }

    app.config["DATA_DIR"] = data_dir
    app.config["SAVE_PDFS"] = save_pdfs
    app.config["PDF_STORAGE_DIR"] = os.path.join(data_dir, "pdfs")
    app.config["SCAN_URL"] = os.getenv(
        "SCAN_URL",
        "https://governodigital.foz.pr.gov.br/governo-digital/contribuinte/imoveis/1/13?aba=debitos",
    )
    app.config["SEQUENTIAL_SCAN_ENABLED"] = os.getenv("SEQUENTIAL_SCAN_ENABLED", "true").lower() == "true"
    app.config["SEQUENTIAL_URL_TEMPLATE"] = os.getenv(
        "SEQUENTIAL_URL_TEMPLATE",
        "https://governodigital.foz.pr.gov.br/governo-digital/contribuinte/imoveis/1/{id}?aba=debitos",
    )
    app.config["SEQUENCE_START_ID"] = int(os.getenv("SEQUENCE_START_ID", "1"))
    app.config["SEQUENCE_END_ID"] = int(os.getenv("SEQUENCE_END_ID", "5000"))
    # O modo WORKER processa 1 ID por vez; o batch ficou apenas por compatibilidade.
    app.config["SCAN_BATCH_SIZE"] = int(os.getenv("SCAN_BATCH_SIZE", "50"))
    app.config["SCAN_INTERVAL_MINUTES"] = int(os.getenv("SCAN_INTERVAL_MINUTES", "30"))
    app.config["CRAWL_MAX_DEPTH"] = int(os.getenv("CRAWL_MAX_DEPTH", "2"))
    app.config["CRAWL_TIMEOUT_SECONDS"] = int(os.getenv("CRAWL_TIMEOUT_SECONDS", "25"))
    app.config["PLAYWRIGHT_ENABLED"] = os.getenv("PLAYWRIGHT_ENABLED", "true").lower() == "true"
    app.config["PLAYWRIGHT_HEADLESS"] = os.getenv("PLAYWRIGHT_HEADLESS", "true").lower() == "true"
    app.config["PLAYWRIGHT_TIMEOUT_MS"] = int(os.getenv("PLAYWRIGHT_TIMEOUT_MS", "30000"))
    app.config["PLAYWRIGHT_WAIT_AFTER_PRINT_MS"] = int(os.getenv("PLAYWRIGHT_WAIT_AFTER_PRINT_MS", "2500"))
    app.config["AUTO_INSTALL_PLAYWRIGHT_BROWSERS"] = (
        os.getenv("AUTO_INSTALL_PLAYWRIGHT_BROWSERS", "true").lower() == "true"
    )
    os.environ.setdefault(
        "PLAYWRIGHT_BROWSERS_PATH",
        os.getenv("PLAYWRIGHT_BROWSERS_PATH", os.path.join(data_dir, "ms-playwright")),
    )
    app.config["USER_AGENT"] = os.getenv(
        "USER_AGENT",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123 Safari/537.36",
    )

    db.init_app(app)

    # Registra rotas apenas no modo WEB.
    if mode == "web":
        from .routes import bp

        app.register_blueprint(bp)

    with app.app_context():
        # Sem Alembic: create_all cria tabelas novas, mas não altera colunas antigas.
        # Para esta refatoração, evitamos mudanças destrutivas no schema existente.
        db.create_all()

    return app
