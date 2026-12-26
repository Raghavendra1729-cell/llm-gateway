"""Made-up metrics for tests/monitoring/run.sh: what the VM's exporters and Diablo would report.

Every counter grows with time, so rates and percentiles have something to show.
"""

import time
from http.server import BaseHTTPRequestHandler, HTTPServer

START = time.time()
CONTAINER = (
    'name="gateway-redis-1",container_label_com_docker_compose_project="gateway",'
    'container_label_com_docker_compose_service="redis"'
)


def metrics() -> str:
    n = int(time.time() - START) + 1
    root = 'mountpoint="/",fstype="ext4"'
    lines = [
        f'node_cpu_seconds_total{{cpu="0",mode="idle"}} {n * 0.9}',
        "node_memory_MemAvailable_bytes 9e9",
        "node_memory_MemTotal_bytes 12e9",
        f"node_filesystem_avail_bytes{{{root}}} 36e9",
        f"node_filesystem_size_bytes{{{root}}} 48e9",
        f"container_memory_working_set_bytes{{{CONTAINER}}} 9e6",
        f"container_spec_memory_limit_bytes{{{CONTAINER}}} 256e6",
        f'backup_last_success_timestamp_seconds{{app="gateway"}} {START - 3600}',
        f'diablo_chat_requests_total{{outcome="ok",kind="answer"}} {n}',
        f'diablo_tool_calls_total{{tool="github_activity",result="ok"}} {n}',
    ]
    for name in ("diablo_first_token_seconds", "diablo_answer_seconds"):
        for le, count in ((1, n), (4, 3 * n), ("+Inf", 3 * n)):
            lines.append(f'{name}_bucket{{le="{le}"}} {count}')
    return "\n".join(lines) + "\n"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = metrics().encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


HTTPServer(("", 9000), Handler).serve_forever()
