create table refused_requests (
    minute timestamptz not null,
    key_id uuid not null references api_keys (id),
    status text not null,
    count int not null,
    primary key (minute, key_id, status)
);
