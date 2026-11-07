CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    organization_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('applicant', 'reviewer', 'admin')),
    created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS applications (
    application_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    evidence_json JSONB NOT NULL,
    owner_id TEXT,
    organization_id TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS application_events (
    event_id BIGSERIAL PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(application_id),
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    fields_json JSONB NOT NULL,
    details_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS reviews (
    review_id BIGSERIAL PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(application_id),
    result_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_application_events_application
    ON application_events(application_id, event_id);
CREATE INDEX IF NOT EXISTS idx_reviews_application
    ON reviews(application_id, review_id);
CREATE INDEX IF NOT EXISTS idx_applications_organization_status
    ON applications(organization_id, status, updated_at DESC);
