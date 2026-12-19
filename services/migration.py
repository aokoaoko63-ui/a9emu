"""User migration orchestrator (A9 -> unified account space). We always report "already done"."""
import time
from core import app, Response, log

# enum in client: NOT_STARTED, INITIATED, IN_PROGRESS, PARTIALLY_MIGRATED, FULLY_MIGRATED, DISABLED, FAILED, UNKNOWN


def _status(body):
    now = time.strftime('%Y-%m-%d %H:%M:%SZ', time.gmtime())
    return {
        'status': 'FULLY_MIGRATED',
        'migration_status': 'FULLY_MIGRATED',
        'migration_performed': False,
        'user_credentials': body.get('credential', ''),
        'source_gamespace': body.get('source_gamespace', ''),
        'target_client_id': body.get('target_client_id', ''),
        'started_at': now,
        'finished_at': now,
        'extra_info': {},
    }


@app.route('POST', '/orchestrator/migrate')
def migrate(req):
    return _status(req.json() or {})


@app.route('*', '/orchestrator/migration_status')
def migration_status(req):
    return _status(req.json() or req.query)
