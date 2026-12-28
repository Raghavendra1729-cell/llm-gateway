create table last_demo_runs (
    key_id uuid primary key references api_keys (id),
    run_id text not null,
    started_at timestamptz not null,
    finished_at timestamptz not null,
    refused_at double precision[] not null
);
