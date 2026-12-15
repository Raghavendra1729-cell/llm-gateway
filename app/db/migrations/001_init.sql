create table api_keys (
    id uuid primary key default gen_random_uuid(),
    name text not null,
    key_hash text unique not null,
    key_prefix text not null,
    rpm_limit int not null,
    tpm_limit int not null,
    daily_tokens int not null,
    user_rpm_limit int,
    active bool not null default true,
    created_at timestamptz not null default now()
);

create table usage_records (
    id bigserial primary key,
    request_id text unique not null,
    client_request_id text,
    key_id uuid not null references api_keys (id),
    alias text not null,
    provider text,
    model text,
    prompt_tokens int not null default 0,
    completion_tokens int not null default 0,
    tokens_estimated bool not null default false,
    status text not null,
    cache_hit bool not null default false,
    failovers int not null default 0,
    ttft_ms int,
    total_ms int not null,
    gateway_ms int not null,
    created_at timestamptz not null default now()
);

create index usage_records_key_created on usage_records (key_id, created_at);
create index usage_records_client_request on usage_records (client_request_id);
create index usage_records_created on usage_records (created_at);

create table provider_events (
    id bigserial primary key,
    provider text not null,
    event text not null,
    detail text,
    created_at timestamptz not null default now()
);

create index provider_events_provider_created on provider_events (provider, created_at);
