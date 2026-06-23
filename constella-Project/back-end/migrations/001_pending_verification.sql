CREATE TABLE IF NOT EXISTS pending_verification (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'signup',
    email TEXT NOT NULL,
    otp_hash TEXT NOT NULL,
    otp_salt TEXT NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}',
    attempts INT NOT NULL DEFAULT 0,
    max_attempts INT NOT NULL DEFAULT 5,
    expires_at TIMESTAMPTZ NOT NULL,
    last_sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_pv_email ON pending_verification(email);
CREATE INDEX IF NOT EXISTS idx_pv_expires ON pending_verification(expires_at);
CREATE INDEX IF NOT EXISTS idx_pv_kind ON pending_verification(kind);
