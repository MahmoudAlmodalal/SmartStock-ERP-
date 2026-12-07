#!/bin/sh
# Run at the repository root after Compose startup.
set -eu
docker compose config --quiet
docker compose exec -T backend ruff check .
docker compose exec -T backend ruff format --check .
docker compose exec -T backend python manage.py check
docker compose exec -T backend python manage.py makemigrations --check --dry-run
docker compose exec -T backend python manage.py shell -c "
from django.db import connection
with connection.cursor() as cursor:
    cursor.execute('''SELECT current_user, rolsuper, rolcreatedb, rolcreaterole,
        has_schema_privilege(current_user, 'public', 'CREATE'),
        has_table_privilege(current_user, 'accounts_user', 'INSERT')
        FROM pg_roles WHERE rolname = current_user''')
    assert cursor.fetchone() == ('smartstock_app', False, False, False, False, True)
"
docker compose run --rm --build --no-deps test
# A one-off container keeps build artifacts away from the running dev server.
docker compose run --rm --no-deps frontend sh -ec 'npm run lint && npm run typecheck && npm run build'
port=$(docker compose port gateway 443)
origin="https://smartstock.localhost:${port##*:}"
get() {
    curl --fail --silent --show-error --retry 8 --retry-all-errors --max-time 20 \
        --resolve "smartstock.localhost:${port##*:}:127.0.0.1" \
        --cacert .local/tls/smartstock.localhost.crt "$origin$1"
}
test "$(get /api/v1/health/live/)" = '{"status":"live"}'
test "$(get /api/v1/health/ready/)" = '{"status":"ready"}'
page=$(get /)
printf '%s' "$page" | grep -q '<h1>SmartStock ERP</h1>'
echo "HTTPS page, liveness and readiness passed."
