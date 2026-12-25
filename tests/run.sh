#!/bin/sh
# Runs the tests in throwaway containers. The live database is never touched.
set -e
cd "$(dirname "$0")/.."
docker network create sentinel_test >/dev/null
trap 'docker rm -f sentinel_test_db >/dev/null 2>&1; docker network rm sentinel_test >/dev/null' EXIT
docker run -d --name sentinel_test_db --network sentinel_test --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_PASSWORD=test -e POSTGRES_USER=test -e POSTGRES_DB=sentinel_test postgis/postgis:15-3.3 >/dev/null
docker build -q -t sentinel-test -f tests/Dockerfile . >/dev/null
docker run --rm --network sentinel_test -v "$PWD:/app:ro" -e DB_HOST=sentinel_test_db -e POSTGRES_PASSWORD=test \
  -e POSTGRES_USER=test -e POSTGRES_DB=sentinel_test sentinel-test \
  sh -c 'until python -c "import os,psycopg2; psycopg2.connect(host=os.environ[\"DB_HOST\"], user=\"test\", password=\"test\", dbname=\"sentinel_test\")" 2>/dev/null; do sleep 1; done; sleep 3; python -W ignore -m pytest -q -p no:cacheprovider "$@"' sh "$@"
