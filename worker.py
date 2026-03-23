import os
import socket
import time
from datetime import datetime

from app import create_app
from app.extensions import db
from app.models import CrawlState, ReprocessRequest
from app.crawler import process_sequence_id


def _get_or_create_state(app) -> CrawlState:
    state = CrawlState.query.order_by(CrawlState.id.asc()).first()
    if state:
        return state
    state = CrawlState(
        start_id=app.config.get("SEQUENCE_START_ID", 1),
        end_id=app.config.get("SEQUENCE_END_ID", 5000),
        current_id=app.config.get("SEQUENCE_START_ID", 1),
        is_running=False,
    )
    db.session.add(state)
    db.session.commit()
    return state


def _next_reprocess_request() -> ReprocessRequest | None:
    return (
        ReprocessRequest.query.filter_by(status="pendente")
        .order_by(ReprocessRequest.requested_at.asc())
        .first()
    )


def main():
    app = create_app(mode="worker")

    worker_name = os.getenv("WORKER_NAME") or f"{socket.gethostname()}:{os.getpid()}"
    poll_seconds = float(os.getenv("WORKER_POLL_SECONDS", "2"))
    sleep_seconds = float(os.getenv("WORKER_SLEEP_SECONDS", "1"))
    error_sleep_seconds = float(os.getenv("WORKER_ERROR_SLEEP_SECONDS", "5"))

    with app.app_context():
        _get_or_create_state(app)

        print(f"[worker] started name={worker_name} save_pdfs={app.config.get('SAVE_PDFS')}", flush=True)

        while True:
            try:
                # Se houve erro anterior, garante sessão limpa.
                db.session.rollback()

                state = _get_or_create_state(app)

                # Worker respeita o controle do painel.
                if not state.is_running:
                    time.sleep(poll_seconds)
                    continue

                # Ajusta checkpoint se start_id foi movido.
                if state.current_id < state.start_id:
                    state.current_id = state.start_id
                    db.session.commit()

                # 1) Prioriza reprocessamentos manuais.
                req = _next_reprocess_request()
                if req:
                    req.status = "processing"
                    db.session.commit()

                    result = process_sequence_id(req.sequence_id)
                    req.processed_at = datetime.utcnow()
                    if result.get("status") == "erro":
                        req.status = "erro"
                        req.error_message = result.get("error") or result.get("error_message") or "erro"
                        state.last_error = req.error_message
                    else:
                        req.status = "done"
                        req.error_message = None
                        state.last_error = None

                    state.processed_total += 1
                    state.last_status = f"reprocess:{result.get('status')}"
                    db.session.commit()

                    time.sleep(sleep_seconds)
                    continue

                # 2) Processamento sequencial por checkpoint.
                if state.current_id > state.end_id:
                    state.is_running = False
                    state.last_status = "completed"
                    db.session.commit()
                    time.sleep(poll_seconds)
                    continue

                seq_id = state.current_id
                state.last_status = f"processing:{seq_id}"
                db.session.commit()

                result = process_sequence_id(seq_id)

                # Sempre avança checkpoint 1 a 1.
                state.current_id = seq_id + 1
                state.processed_total += 1
                state.last_status = result.get("status") or "unknown"
                state.last_error = result.get("error") if result.get("status") == "erro" else None
                db.session.commit()

                if result.get("status") == "erro":
                    time.sleep(error_sleep_seconds)
                else:
                    time.sleep(sleep_seconds)

            except KeyboardInterrupt:
                print("[worker] interrupted", flush=True)
                break
            except Exception as exc:
                try:
                    db.session.rollback()
                    state = CrawlState.query.order_by(CrawlState.id.asc()).first()
                    if state:
                        state.last_status = "crash"
                        state.last_error = str(exc)
                        db.session.commit()
                except Exception:
                    db.session.rollback()

                print(f"[worker] loop error: {exc}", flush=True)
                time.sleep(error_sleep_seconds)


if __name__ == "__main__":
    main()
