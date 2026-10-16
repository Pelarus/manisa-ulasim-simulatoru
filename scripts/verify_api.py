"""Integration and performance check, without writing user scenarios/observations."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import app, get_lines, get_stops


def run(daily, label):
    client = app.test_client()
    before = time.perf_counter()
    response = client.post('/api/simulate', json={'lines': get_lines(), 'params': {'daily_trips': daily}})
    result = response.get_json()
    assert response.status_code == 200, result
    k = result['kpi']
    assert k['trips_total'] == daily
    assert sum(k[name] for name in ('trips_served','trips_abandoned','trips_unserved','trips_waiting','trips_onboard','trips_transferring')) == daily
    assert k['boardings'] - k['alightings'] == k['trips_onboard']
    assert len(result['lines']) == 299
    assert all(len(s['queue']) == len(result['times']) for s in result['stops'].values())
    assert all(s['arrivals'] == s['boardings']+s['abandoned']+s['waiting_end'] for s in result['stops'].values())
    capacity = {line['id']: line['capacity'] for line in get_lines()}
    assert all(0 <= b['load'] <= capacity[b['line']] for snapshot in result['buses'] for b in snapshot)
    assert all(len({b['vehicle_id'] for b in snapshot}) == len(snapshot) for snapshot in result['buses'])
    stable = {key: result[key] for key in ('kpi','lines','stops','hourly','stop_events','buses')}
    digest = hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()
    compact = {key: result[key] for key in ('kpi','consistency','params','lines','elapsed_s')}
    compact.update(api_seconds=round(time.perf_counter()-before,3), result_sha256=digest,
                   response_bytes=len(response.data), source_lines=309, active_lines=299, source_stops=len(get_stops()))
    (ROOT/'data'/f'verification_{label}.json').write_text(json.dumps(compact,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'label':label,'api_seconds':compact['api_seconds'],'sha256':digest,'kpi':k}),flush=True)


if __name__ == '__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--small-only',action='store_true');parser.add_argument('--label',default='small')
    args=parser.parse_args()
    run(100,args.label)
    if not args.small_only:
        run(40000,'default')
