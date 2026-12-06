"""OpsAI Hub: an AI use-case portfolio for Operations, plus a first proof of concept."""
from flask import Flask, redirect, url_for
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


db = SQLAlchemy(model_class=Base)


def create_app(config_object="app.config.Config", llm=None):
    """Build the Flask app.

    `llm` lets tests (or a notebook) inject their own LLM client instead of the
    one chosen by LLM_PROVIDER.
    """
    app = Flask(__name__)
    app.config.from_object(config_object)
    db.init_app(app)

    from app import scoring
    from app.poc.llm import build_llm

    if app.config.get("DEMO_PASSWORD") and app.config["SECRET_KEY"] in ("dev-only-change-me", "change-me"):
        raise RuntimeError("Set SECRET_KEY to a long random value when DEMO_PASSWORD is used")

    from app.poc.usage import CappedLLM

    app.extensions["weights"] = scoring.load_weights(app.config["WEIGHTS_FILE"])
    client = llm or build_llm(app.config)
    limit = app.config.get("LLM_DAILY_CALL_LIMIT", 0)
    if limit > 0 and client.name != "offline":
        client = CappedLLM(client, limit)
    app.extensions["llm"] = client

    from app.auth import bp as auth_bp
    from app.auth import require_login
    from app.portfolio import bp as portfolio_bp
    from app.poc.routes import bp as poc_bp

    app.before_request(require_login)
    app.register_blueprint(auth_bp)
    app.register_blueprint(portfolio_bp)
    app.register_blueprint(poc_bp)

    @app.get("/")
    def index():
        return redirect(url_for("portfolio.list_use_cases"))

    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "llm_provider": app.extensions["llm"].name}

    with app.app_context():
        from app import models  # noqa: F401  (register tables)
        from app.poc import usage  # noqa: F401  (llm_usage table)

        db.create_all()
        if app.config.get("SEED_DEMO_DATA"):
            from scripts.seed import seed_if_empty

            seed_if_empty()
        # gunicorn --preload builds the app once and then forks the workers. Connections
        # opened here would be shared by every worker, and SSL connections (Azure PostgreSQL)
        # break when two processes use the same socket. Close them so each worker opens its own.
        # (Skipped for SQLite, where disposing an in-memory database would delete it.)
        db.session.remove()
        if db.engine.dialect.name != "sqlite":
            db.engine.dispose()

    return app
