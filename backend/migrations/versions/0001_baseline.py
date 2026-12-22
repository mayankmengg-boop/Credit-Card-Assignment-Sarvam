"""Baseline: full approved schema (docs/database/schema.dbml).

Revision ID: 0001
Revises:
Create Date: 2026-12-21
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _execute_all(sql: str) -> None:
    """asyncpg runs one statement per execute, so split the script (no statement contains ';')."""
    for statement in sql.split(";"):
        if statement.strip():
            op.execute(statement)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    _execute_all(
        """
        CREATE TABLE users (
            id uuid PRIMARY KEY,
            email text NOT NULL UNIQUE CHECK (email = lower(email)),
            full_name text NOT NULL CHECK (char_length(full_name) BETWEEN 2 AND 100),
            password_hash text,
            role text NOT NULL DEFAULT 'customer' CHECK (role IN ('customer','admin')),
            created_at timestamptz NOT NULL DEFAULT now(),
            last_login_at timestamptz
        );

        CREATE TABLE oauth_identities (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            provider text NOT NULL CHECK (provider IN ('google')),
            subject text NOT NULL,
            email_at_link text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_oauth_provider_subject UNIQUE (provider, subject)
        );
        CREATE INDEX ix_oauth_identities_user_id ON oauth_identities(user_id);

        CREATE TABLE card_products (
            slug text PRIMARY KEY CHECK (slug ~ '^[a-z0-9-]{2,40}$'),
            name text NOT NULL,
            tier text NOT NULL CHECK (tier IN ('entry','mid','travel','premium')),
            joining_fee_inr integer NOT NULL CHECK (joining_fee_inr >= 0),
            annual_fee_inr integer NOT NULL CHECK (annual_fee_inr >= 0),
            fee_waiver_spend_inr integer CHECK (fee_waiver_spend_inr IS NULL OR fee_waiver_spend_inr > 0),
            finance_charge_monthly_pct numeric(5,2) NOT NULL,
            rewards jsonb NOT NULL,
            benefits jsonb NOT NULL,
            eligibility jsonb NOT NULL,
            best_for text[] NOT NULL,
            is_active boolean NOT NULL DEFAULT true,
            content_hash text NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE knowledge_articles (
            id text PRIMARY KEY,
            category text NOT NULL,
            card_slug text REFERENCES card_products(slug),
            question text NOT NULL,
            answer text NOT NULL,
            embedding vector(1536),
            embedding_model text,
            content_hash text NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_knowledge_articles_category ON knowledge_articles(category);

        CREATE TABLE call_sessions (
            id uuid PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            room_name text NOT NULL UNIQUE,
            status text NOT NULL DEFAULT 'created'
                CHECK (status IN ('created','active','ended','failed','expired')),
            end_reason text
                CHECK (end_reason IS NULL OR end_reason IN
                       ('user_hangup','agent_end','max_duration','disconnect','error','expired')),
            created_at timestamptz NOT NULL DEFAULT now(),
            started_at timestamptz,
            ended_at timestamptz,
            recommended_card_slug text REFERENCES card_products(slug),
            model text,
            voice text,
            prompt_version text,
            usage jsonb,
            transcript_purged_at timestamptz,
            CONSTRAINT ck_call_sessions_end_after_start
                CHECK (ended_at IS NULL OR started_at IS NULL OR ended_at >= started_at)
        );
        CREATE INDEX ix_call_sessions_user_created ON call_sessions(user_id, created_at);
        CREATE INDEX ix_call_sessions_status_created ON call_sessions(status, created_at);
        CREATE UNIQUE INDEX uq_call_sessions_one_open_per_user
            ON call_sessions(user_id) WHERE status IN ('created','active');

        CREATE TABLE needs_profiles (
            session_id uuid PRIMARY KEY REFERENCES call_sessions(id) ON DELETE CASCADE,
            employment_type text CHECK (employment_type IS NULL OR employment_type IN
                ('salaried','self_employed','student','retired','homemaker','other')),
            annual_income_inr bigint CHECK (annual_income_inr IS NULL OR annual_income_inr BETWEEN 0 AND 1000000000),
            age smallint CHECK (age IS NULL OR age BETWEEN 18 AND 100),
            city text,
            spend_categories text[],
            travel_frequency text CHECK (travel_frequency IS NULL OR travel_frequency IN
                ('rarely','few_times_year','monthly_plus')),
            existing_cards_count smallint CHECK (existing_cards_count IS NULL OR existing_cards_count >= 0),
            cibil_band text CHECK (cibil_band IS NULL OR cibil_band IN
                ('no_history','lt_650','650_699','700_749','750_plus','unknown')),
            primary_goal text CHECK (primary_goal IS NULL OR char_length(primary_goal) <= 200),
            updated_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE transcript_turns (
            id bigserial PRIMARY KEY,
            session_id uuid NOT NULL REFERENCES call_sessions(id) ON DELETE CASCADE,
            seq integer NOT NULL CHECK (seq >= 0),
            speaker text NOT NULL CHECK (speaker IN ('user','agent')),
            text text NOT NULL,
            interrupted boolean NOT NULL DEFAULT false,
            occurred_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_transcript_turns_session_seq UNIQUE (session_id, seq)
        );

        CREATE TABLE trace_events (
            id bigserial PRIMARY KEY,
            session_id uuid NOT NULL REFERENCES call_sessions(id) ON DELETE CASCADE,
            seq integer NOT NULL CHECK (seq >= 0),
            type text NOT NULL CHECK (type IN ('tool_call','tool_result','state_change','metrics','error','guardrail')),
            name text,
            payload jsonb NOT NULL DEFAULT '{}'::jsonb,
            latency_ms integer,
            occurred_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_trace_events_session_seq UNIQUE (session_id, seq)
        );

        CREATE TABLE leads (
            id uuid PRIMARY KEY,
            reference text NOT NULL UNIQUE,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            session_id uuid REFERENCES call_sessions(id) ON DELETE SET NULL,
            lead_type text NOT NULL CHECK (lead_type IN ('application','callback')),
            card_slug text REFERENCES card_products(slug),
            full_name text NOT NULL,
            phone_e164 text NOT NULL CHECK (phone_e164 ~ '^\\+91[6-9][0-9]{9}$'),
            email text NOT NULL,
            city text NOT NULL,
            employment_type text,
            annual_income_inr bigint,
            callback_start timestamptz,
            callback_end timestamptz,
            consent_contact boolean NOT NULL CHECK (consent_contact = true),
            consent_text_version text NOT NULL,
            consent_captured_at timestamptz NOT NULL,
            summary text NOT NULL CHECK (char_length(summary) BETWEEN 10 AND 500),
            status text NOT NULL DEFAULT 'new' CHECK (status IN ('new','contacted','converted','closed')),
            admin_notes text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            status_changed_at timestamptz,
            CONSTRAINT ck_leads_application_card CHECK (lead_type <> 'application' OR card_slug IS NOT NULL),
            CONSTRAINT ck_leads_callback_window CHECK (
                lead_type <> 'callback'
                OR (callback_start IS NOT NULL AND callback_end IS NOT NULL AND callback_end > callback_start)
            )
        );
        CREATE INDEX ix_leads_status_created ON leads(status, created_at);
        CREATE INDEX ix_leads_card_slug ON leads(card_slug);
        CREATE UNIQUE INDEX uq_leads_one_open
            ON leads(user_id, lead_type, COALESCE(card_slug, ''))
            WHERE status IN ('new','contacted');
        """
    )


def downgrade() -> None:
    _execute_all(
        """
        DROP TABLE IF EXISTS leads;
        DROP TABLE IF EXISTS trace_events;
        DROP TABLE IF EXISTS transcript_turns;
        DROP TABLE IF EXISTS needs_profiles;
        DROP TABLE IF EXISTS call_sessions;
        DROP TABLE IF EXISTS knowledge_articles;
        DROP TABLE IF EXISTS card_products;
        DROP TABLE IF EXISTS oauth_identities;
        DROP TABLE IF EXISTS users;
        """
    )
