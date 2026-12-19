#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
export ECON_TEST_RUN="$$" ECON_LOOP_PORT=4281 ECON_INTEGRATION_TEST=disposable
docker_check(){ site/ops/compose.sh "$@"; }
psql_check(){ site/ops/psql.sh -tAq "$@"; }
if [[ -n $(docker volume ls -q --filter "label=com.docker.compose.project=econmingle-check-$ECON_TEST_RUN") ]]; then
 echo "Test ID already in use";exit 2
fi
cleanup(){
 [[ $ECON_TEST_RUN == "$$" && $ECON_LOOP_PORT == 4281 ]] || exit 2
 if [[ "$1" != 0 ]];then docker_check logs --tail=10 site gateway;fi
 docker_check down -v >/dev/null
 rmdir ".local/dev/test-vault/$ECON_TEST_RUN" 2>/dev/null || :
}
trap 'cleanup "$?"' EXIT
site/ops/restart.sh
psql_check <site/tests/schema.sql
python3 tests/dev/http_check.py
[[ $(psql_check -c "SELECT count(*) FROM articles WHERE planned IS NOT NULL") == 1 ]]
# A physical failure is exercised only in this process's empty test project.
[[ $ECON_TEST_RUN == "$$" && $ECON_LOOP_PORT == 4281 ]]
key=$(psql_check -c "SELECT digest||'-full' FROM media ORDER BY id LIMIT 1")
[[ $key =~ ^[a-z0-9]{64}-full$ ]]
psql_check -c "INSERT INTO media_variants SELECT '/wp-content/uploads/2026/12/서울.png',id,digest,mime,width,height FROM media ORDER BY id LIMIT 1"
PYTHONPATH=tests/dev python3 - <<'PY'
from http_check import check
from media_http import legacy_korean
legacy_korean(check('GET',check('GET','/api/media')['items'][-1]['url']))
PY
docker_check exec -T site mv "/media/$key" "/media/$key.recover"
PYTHONPATH=tests/dev python3 - <<'PY'
from http_check import check,req
from media_http import get
m=check('GET','/api/media')['items'][-1]
p=check('GET','/api/articles')['items'][0]
post=check('GET','/api/articles/'+str(p['id']))
assert get(m['url'],503)[1]['retry-after']=='30'
assert get(m['url'],304,**{'If-None-Match':'*'})[0]==b''
assert get('/wp-content/uploads/no-such-file.png',404)
check('POST','/api/articles',req(post['doc'],'publish',post),503)
assert check('GET','/api/articles/'+str(p['id']))==post
PY
docker_check stop site
psql_check -c "UPDATE articles SET due=now()-interval '1 minute' WHERE planned IS NOT NULL"
docker_check start site
for n in {1..22}; do
 if [[ $(psql_check -c "SELECT count(*) FROM articles WHERE planned=11 AND live IS NULL AND retry_at IS NOT NULL") == 1 ]];then break;fi
 sleep 1
done
[[ $(psql_check -c "SELECT count(*) FROM articles WHERE planned=11 AND live IS NULL AND retry_at IS NOT NULL") == 1 ]]
[[ $(psql_check -c "SELECT count(*) FROM events WHERE action='published' AND rev IN (10,11,12)") == 0 ]]
PYTHONPATH=tests/dev python3 - <<'PY'
from http_check import check
assert check('GET','/api/articles')['items'][0]['mediaHold']
PY
docker_check exec -T site mv "/media/$key.recover" "/media/$key"
[[ $(psql_check -c "SELECT count(*) FROM delivery_changes WHERE cause='published' AND revision IN (10,11,12)") == 0 ]]
psql_check -c "UPDATE articles SET retry_at=now()-interval '1 second' WHERE planned=11"
echo 'Media outage 503, metadata 304 and scheduled hold OK'
for n in {1..40}; do
 if [[ $(psql_check -c "SELECT count(*) FROM published") == 1 ]];then break;fi
 sleep 1
done
[[ $(psql_check -c "SELECT count(*) FROM published") == 1 ]]
[[ $(psql_check -c "SELECT count(*) FROM events WHERE action='published' AND rev=(SELECT live FROM published)") == 1 ]]
curl -fsS --noproxy '*' http://127.0.0.1:4281/economy/updated/ | grep '바뀐 원고' >/dev/null
[[ $(psql_check -c "SELECT count(*) FROM articles WHERE head=12 AND live=11 AND planned IS NULL AND retry_at IS NULL") == 1 ]]
[[ $(psql_check -c "SELECT count(*) FROM events WHERE action='published' AND rev=2") == 1 ]]
[[ $(psql_check -c "SELECT count(*) FROM delivery_changes WHERE cause='published' AND revision=11") == 1 ]]
echo 'Restart recovery, pinned scheduled version and single event OK'
python3 tests/dev/legacy_check.py
python3 tests/dev/vault_check.py
python3 tests/dev/reader_check.py
python3 tests/dev/channel_check.py
python3 tests/dev/publisher_check.py
python3 tests/dev/sitemap_check.py
python3 tests/dev/gallery_check.py
python3 tests/dev/news_check.py
python3 tests/dev/info_check.py
python3 tests/dev/reader_http_check.py
python3 tests/dev/inquiries_check.py
if [[ ${ECON_TEST_BROWSER-} == 1 ]];then node tests/browser/inquiries.mjs;fi
python3 tests/dev/video_check.py
python3 tests/dev/import_check.py --interruptions
python3 tests/dev/discussion_check.py
if [[ ${ECON_TEST_BROWSER-} == 1 ]];then node tests/browser/discussion.mjs;fi
python3 tests/dev/review_check.py
if [[ ${ECON_TEST_BROWSER-} == 1 ]];then node tests/browser/inspection.mjs;fi
python3 tests/dev/figures_check.py
python3 tests/dev/automation_check.py
if [[ ${ECON_TEST_BROWSER-} == 1 ]];then node tests/browser/automation.mjs;fi
python3 tests/dev/distribution_check.py
if [[ ${ECON_TEST_BROWSER-} == 1 ]];then node tests/browser/distribution.mjs;fi
python3 tests/dev/delivery_check.py
if [[ ${ECON_TEST_BROWSER-} == 1 ]];then node tests/browser/delivery.mjs;fi
python3 tests/dev/operations_check.py
if [[ ${ECON_TEST_BROWSER-} == 1 ]];then node tests/browser/operations.mjs;fi
python3 tests/dev/redirects_check.py
if [[ ${ECON_TEST_BROWSER-} == 1 ]];then node tests/browser/redirects.mjs;fi
python3 tests/dev/pictures_check.py
python3 tests/dev/reference_check.py
python3 tests/dev/freshness_check.py
tests/dev/visitor.sh
python3 tests/dev/settle_check.py
python3 tests/dev/staff_check.py
python3 tests/dev/abilities_check.py
if [[ ${ECON_TEST_BROWSER-} == 1 ]];then node tests/browser/staff.mjs;fi
