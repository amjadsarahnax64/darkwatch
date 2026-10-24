"""Circuit breaker for text models, stored in the main DB table model_health.

Checked BEFORE a call (an unhealthy model inside its cooldown is skipped), updated AFTER it.
Fail open: health is an optimisation, never a dependency; any DB error means "available".
Thresholds are PROPOSED (spec OPEN-8, not confirmed by the owner), modelled on the ImageAgent:
  kind        strikes  cooldown
  not_found     2      30 min   (404)
  payment       3      30 min   (402)
  rate_limit    1      30, 60, 120, then 180 s MAX (429; progressive, D-066; reset by the first success)
  server        3      2 min    (5xx)
  timeout       3      2 min
  connection    3      2 min
  other         5      5 min
  empty         3      2 min    (HTTP 200 with no usable content; D-094: recorded, so a model that keeps answering nothing shows up and is skipped for 2 min after 3 in a row;
                                 a success resets it, so one refused item never sidelines a working model)
A reply that is unusable only for ONE item (invalid JSON for that item) is still not charged.
"""
import logging
import time

from core import db

log = logging.getLogger(__name__)

RATE_LIMIT_STEPS = (30, 60, 120, 180)      # D-066 (owner): progressive cooldown after a 429, CAPPED AT 3 MINUTES, reset by the first success

POLICY = {  # kind: (strikes, cooldown seconds)
    "not_found": (2, 1800), "payment": (3, 1800), "rate_limit": (1, 30),
    "server": (3, 120), "timeout": (3, 120), "connection": (3, 120), "empty": (3, 120), "other": (5, 300),
}


class ModelHealth:
    def __init__(self, db_path=None, now=time.time):
        self.db_path, self.now = db_path, now
        self._ready = False

    def _conn(self):
        conn = db.connect(self.db_path)
        if not self._ready:
            db.init_db(self.db_path)
            self._ready = True
        return conn

    def is_available(self, model):
        try:
            conn = self._conn()
            try:
                row = conn.execute("SELECT status, cooldown_until FROM model_health WHERE model = ?", (model,)).fetchone()
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            log.warning("model_health unreadable (%s); treating %s as available", type(exc).__name__, model)
            return True
        if row is None or row["status"] != "unhealthy":
            return True
        return self.now() >= float(row["cooldown_until"] or 0)  # after cooldown: one test call allowed

    def record_success(self, model):
        self._write(model, lambda row: (0, "healthy", 0.0, None))

    def record_failure(self, model, kind="other", error="", item_key=None):
        """`item_key` (kind `empty` only, D-098): identifies the ITEM (a hash of the prompt, never text). The same item answering empty again does not add a strike: a model is only
        sidelined by empties on DISTINCT items, so one poison post retried every cycle can never take the primary out. The distinct keys (max 8) live in last_error."""
        strikes, cooldown = POLICY.get(kind, POLICY["other"])

        def update(row):
            if kind == "empty" and item_key:
                prior = str(row["last_error"] or "") if row else ""
                keys = prior[len("empty_reply:"):].split(",") if prior.startswith("empty_reply:") and row["consecutive_failures"] else []
                if item_key in keys:           # the same item again: recorded, no new strike
                    return row["consecutive_failures"], row["status"], float(row["cooldown_until"] or 0.0), prior
                keys = (keys + [item_key])[-8:]
                error_text = "empty_reply:" + ",".join(keys)
                failures = (row["consecutive_failures"] if row else 0) + 1
                if failures >= strikes:
                    return failures, "unhealthy", self.now() + cooldown, error_text
                return failures, "healthy", 0.0, error_text
            failures = (row["consecutive_failures"] if row else 0) + 1
            if kind == "rate_limit":              # the n-th consecutive failure waits RATE_LIMIT_STEPS[n-1], never more than the last step (180 s)
                return failures, "unhealthy", self.now() + RATE_LIMIT_STEPS[min(failures, len(RATE_LIMIT_STEPS)) - 1], error[:200]
            if failures >= strikes:
                return failures, "unhealthy", self.now() + cooldown, error[:200]
            return failures, "healthy", 0.0, error[:200]
        self._write(model, update)

    def _write(self, model, fn):
        try:
            conn = self._conn()
            try:
                with conn:
                    row = conn.execute("SELECT * FROM model_health WHERE model = ?", (model,)).fetchone()
                    failures, status, cooldown, err = fn(row)
                    conn.execute(
                        "INSERT INTO model_health (model, consecutive_failures, status, cooldown_until, last_error) "
                        "VALUES (?,?,?,?,?) ON CONFLICT(model) DO UPDATE SET consecutive_failures=excluded.consecutive_failures, "
                        "status=excluded.status, cooldown_until=excluded.cooldown_until, last_error=excluded.last_error",
                        (model, failures, status, cooldown, err))
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            log.warning("model_health write dropped (%s)", type(exc).__name__)
