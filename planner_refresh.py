"""Restart-safe input reconciliation for existing weeks; no prescription authority."""
import asyncio
from datetime import date, datetime, time, timedelta
import json
import logging
import sqlite3
from zoneinfo import ZoneInfo

import availability
import fitness
import fm_snapshots
import planner
import planner_snapshot
import runner_settings
import validation_refresh
import validation_store
import workload_inputs as wi
import workload_processing

VERSION = 'planner-input-refresh-v1'
SCHEMA = """
CREATE TABLE IF NOT EXISTS planner_input_sources (
 id TEXT PRIMARY KEY, source TEXT NOT NULL, source_key TEXT NOT NULL, discovered_at TEXT NOT NULL,
 known_at TEXT, payload TEXT NOT NULL, processed_at TEXT, UNIQUE(source,source_key)
);
CREATE TABLE IF NOT EXISTS planner_input_handlings (
 id TEXT PRIMARY KEY, week TEXT NOT NULL, processed_at TEXT NOT NULL, before_revision TEXT NOT NULL,
 after_revision TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS planner_input_receipts (
 source_id TEXT NOT NULL REFERENCES planner_input_sources(id), week TEXT NOT NULL,
 handling_id TEXT NOT NULL REFERENCES planner_input_handlings(id), PRIMARY KEY(source_id,week)
);
CREATE TABLE IF NOT EXISTS planner_refresh_attempts (
 id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL, error TEXT
);
"""
log = logging.getLogger(__name__)


def initialize(db):
    for statement in SCHEMA.strip().split(';'):
        if statement.strip():
            db.execute(statement)


def weeks(db):
    return [r[0] for r in db.execute('SELECT DISTINCT week FROM planner_revisions ORDER BY week')] if wi.table(db,'planner_revisions') else []


def source_row(db, source, key):
    """Only identifiers from G6's fixed trigger catalog become SQL identifiers."""
    column = validation_store.INPUT_EVENTS.get(source)
    if column:
        row = db.execute(f'SELECT * FROM {source} WHERE {column}=?',(key,)).fetchone()
    elif source in ('imports','provider_attempts'):
        row = db.execute(f'SELECT * FROM {source} WHERE id=?',(key.split('/',1)[0],)).fetchone()
    else:
        return {}
    if not row:
        return {}
    result = {k:v for k,v in dict(row).items() if not isinstance(v,bytes)}
    if 'payload' in result:
        try:
            result['record'] = json.loads(result.pop('payload'))
        except (ValueError,TypeError):
            pass
    return result


def first_known(row):
    for name in ('known_at','selected_at','received_at','decided_at','created_at','reviewed_at','finished_at','observed_at'):
        if row.get(name):
            return wi.utc(row[name])
    return None


def discover(db, at):
    candidates = []
    for row in db.execute("SELECT e.* FROM fm_events e LEFT JOIN planner_input_sources p ON p.source='fm_events' AND p.source_key=CAST(e.sequence AS TEXT) WHERE p.id IS NULL ORDER BY e.sequence"):
        value = dict(row)
        value['original'] = source_row(db,row['source'],row['source_key'])
        candidates.append(('fm_events',str(row['sequence']),first_known(value['original']),value))
    for source, clock in (('availability_revisions','received_at'),('runner_setting_revisions','decided_at'),('fm_snapshots','created_at')):
        if not wi.table(db,source):
            continue
        rows = db.execute(f'SELECT s.* FROM {source} s LEFT JOIN planner_input_sources p ON p.source=? AND p.source_key=s.id WHERE p.id IS NULL ORDER BY s.rowid',(source,))
        for row in rows:
            if source == 'runner_setting_revisions' and row['revision'] == 0:
                continue
            value = fm_snapshots.header(row) if source == 'fm_snapshots' else json.loads(row['payload'])
            candidates.append((source,row['id'],wi.utc(row[clock]) if row[clock] else None,value))
    for source,key,known,value in candidates:
        identity = wi.digest({'source':source,'source_key':key})
        db.execute('INSERT OR IGNORE INTO planner_input_sources VALUES (?,?,?,?,?,?,NULL)',
                   (identity,source,key,at,known,wi.encoded(value)))


def scope_date(record, start, end):
    if record.get('local_date'):
        zone = ZoneInfo(record.get('timezone','Europe/London'))
        lower = datetime.combine(date.fromisoformat(record['local_date']),time(),zone)
        upper = lower + timedelta(days=1)
        return lower < end and upper > start
    return False


def context_for_week(records, actuals, week):
    _,_,start,end = availability.week_bounds(week)
    owners = {member: row for row in actuals for member in row['identity']['member_ids']}
    chosen = []
    for record in records:
        kind = record['kind']
        include = False
        if kind == 'preweek':
            include = record['week'] == week
        elif kind == 'post_run':
            actual = owners.get(record['activity_id'])
            include = bool(actual and start <= wi.stamp(actual['start_utc']) < end)
        elif kind in ('strength','wellness'):
            include = scope_date(record,start,end)
        elif kind == 'coverage' and record.get('domain') in ('strength','wellness','post_run','preweek'):
            first, last = record.get('first'), record.get('last')
            include = bool(first and last and first < end.date().isoformat() and last >= week)
        if include:
            chosen.append(record)
    return chosen


def frozen_projection(db, facts, week):
    """Compare dated source evidence, never volatile capture/decision timestamps."""
    row = fm_snapshots.get_row(db,facts['snapshot']['header']['id'])
    bundle = fitness.unpack(row['inputs'])
    snapshot = facts['snapshot']
    _,_,start,end = availability.week_bounds(week)
    rows = [{k:v for k,v in r.items() if k != 'source_url'} for r in facts['accounting']['actuals']]
    spans = []
    for record in snapshot['planner']['coverage']:
        if wi.stamp(record['lower_utc']) < end and wi.stamp(record['upper_utc']) >= start:
            spans.append(record)
    gaps = [r for r in snapshot['planner']['processing_gaps']
            if workload_processing.affects(r,(start,end,True,False),'START',wi.stamp(snapshot['header']['event_cutoff']))]
    relevant = context_for_week(bundle['g5']['context_records'],snapshot['planner']['actuals'],week)
    uncertain = [r for r in bundle['uncertain_context'] if context_for_week([r['record']],snapshot['planner']['actuals'],week)]
    return {'version':VERSION,'week':week,'actuals':rows,'coverage':spans,'processing_gaps':gaps,
            'context':relevant,'uncertain_context':uncertain,
            'goal':facts['goal'],'preferences':facts['preferences'],'availability':facts['availability'],
            'configuration':bundle['configuration']['fitness']}


def source_link(source):
    payload = json.loads(source['payload'])
    if source['source']=='availability_revisions':
        return '/availability?week='+payload['week']+'&version='+source['source_key']
    if source['source']=='runner_setting_revisions':
        return '/api/runner-settings/'+payload['kind']+'/versions/'+source['source_key']
    if source['source']=='fm_snapshots':
        return '/api/snapshots/'+source['source_key']
    original = payload.get('original',{})
    if payload.get('source')=='context_versions' and original.get('record_id'):
        return '/api/context/records/'+original['record_id']
    if payload.get('source')=='imports':
        return '/imports/'+str(original.get('id',payload['source_key'].split('/')[0]))
    if original.get('activity_id'):
        return '/activities/'+str(original['activity_id'])
    return '/api/planner/input-events/'+source['id']


def source_relevance(source, prior, week):
    if source['known_at'] is None:
        return 'UNKNOWN_SOURCE_TIME'
    if wi.stamp(source['known_at']) <= wi.stamp(prior['created_at']):
        return 'ALREADY_KNOWN_AT_REVISION'
    payload = json.loads(source['payload'])
    if source['source']=='availability_revisions' and payload['week'] != week:
        return 'OTHER_WEEK'
    if source['source']=='runner_setting_revisions' and availability.week_bounds(week)[3] <= wi.stamp(source['known_at']):
        return 'SETTINGS_AFTER_WEEK'
    if source['source']=='fm_snapshots' and wi.stamp(payload['event_cutoff']) < wi.stamp(prior['snapshot']['header']['event_cutoff']):
        return 'HISTORICAL_SNAPSHOT'
    return 'COMPARE_FROZEN_INPUTS'


def process_in_db(db, store, sources, snapshot_id, at):
    handled = []
    for week in weeks(db):
        prior = planner.current(db,week)
        pending = [s for s in sources if not db.execute('SELECT 1 FROM planner_input_receipts WHERE source_id=? AND week=?',(s['id'],week)).fetchone()]
        if not pending:
            continue
        reasons = {s['id']:source_relevance(s,prior,week) for s in pending}
        relevant = [s for s in pending if reasons[s['id']]=='COMPARE_FROZEN_INPUTS']
        before = json.loads(db.execute('SELECT inputs FROM planner_revisions WHERE id=?',(prior['version_id'],)).fetchone()[0])
        old_inputs = frozen_projection(db,before,week)
        after, changed, status = prior, False, 'NO_RELEVANT_INPUT'
        projection = old_inputs
        if prior['status']=='COMPLETED':
            status='CLOSED_OUTCOME_PRESERVED'
        elif relevant:
            use_fitness = any(s['source'] in ('fm_events','fm_snapshots') for s in relevant)
            settings = {json.loads(s['payload'])['kind'] for s in relevant if s['source']=='runner_setting_revisions'}
            chosen = snapshot_id if use_fitness else prior['snapshot_id']
            raw = {'action':'REFRESH','request_id':'automatic-'+wi.digest({'week':week,'sources':[s['id'] for s in pending]}),
                   'expected_revision':prior['version_id'],'actor':'Automatic input reconciliation',
                   'reason':'New recorded inputs; preserve the approved target. See the source-event handling ledger.',
                   'snapshot_id':chosen,'cause_code':'SCHEDULE_ONLY',
                   'goal_version':None if 'goal' in settings else prior['source_versions']['goal'],
                   'preferences_version':None if 'preferences' in settings else prior['source_versions']['preferences']}
            facts = planner.context(db,week,planner.Refresh.model_validate(raw),at)
            if wi.stamp(facts['snapshot']['header']['event_cutoff']) < wi.stamp(before['snapshot']['header']['event_cutoff']):
                status='NEWER_EXPLICIT_SNAPSHOT_PRESERVED'
            else:
                projection = frozen_projection(db,facts,week)
                changed = projection != old_inputs
                status = 'MATERIAL_CHANGE' if changed else 'NO_OP'
                if changed:
                    after = planner.save_in_db(db,week,raw,at=at)['record']
        value = {'version':VERSION,'week':week,'source_ids':[s['id'] for s in pending],
                 'sources':[{'id':s['id'],'source':s['source'],'source_key':s['source_key'],'known_at':s['known_at'],
                             'url':source_link(s),'applicability':reasons[s['id']]} for s in pending],
                 'status':status,'material_change':changed,'before_revision':prior['version_id'],'after_revision':after['version_id'],
                 'before_input_hash':wi.digest(old_inputs),'after_input_hash':wi.digest(projection),
                 'snapshot_id':after['snapshot_id'],'processed_at':at,
                 'handler_inputs':{'version':'planner-input-handler-v1','plan_revision':after['version_id'],
                                   'source_ids':[s['id'] for s in relevant],'policy_status':'NO_PRESCRIPTION_HANDLER',
                                   'handlers':['P4','P5','P6'] if changed else []}}
        identity = wi.digest(value)
        db.execute('INSERT INTO planner_input_handlings VALUES (?,?,?,?,?,?,?)',
                   (identity,week,at,prior['version_id'],after['version_id'],status,wi.encoded(value)))
        db.executemany('INSERT INTO planner_input_receipts VALUES (?,?,?)',[(s['id'],week,identity) for s in pending])
        handled.append({'id':identity,**value})
    db.executemany('UPDATE planner_input_sources SET processed_at=? WHERE id=?',[(at,s['id']) for s in sources])
    return handled


def refresh(store):
    # Idle empty installs remain entirely read-only, including after many polls.
    with store.history() as db:
        if not weeks(db):
            return {'status':'NO_PLANNING_WEEKS','handlings':[]}
    publication = validation_refresh.refresh(store)
    if publication['status'] in ('INGRESS_IN_PROGRESS','EMPTY_HISTORY'):
        return {'status':publication['status'],'handlings':[]}
    with store.connect(write=True,create=True) as db:
        initialize(db)
        at=wi.now()
        discover(db,at)
        sources = [dict(r) for r in db.execute('SELECT * FROM planner_input_sources WHERE processed_at IS NULL ORDER BY rowid')]
        if not sources:
            return {'status':'CURRENT','handlings':[]}
        attempt=db.execute("INSERT INTO planner_refresh_attempts(started_at,status) VALUES (?, 'PENDING')",(at,)).lastrowid
    try:
        with store.connect(write=True,create=True) as db:
            # Another worker may have committed the same inputs while this one waited.
            sources = [dict(r) for r in db.execute('SELECT * FROM planner_input_sources WHERE processed_at IS NULL ORDER BY rowid')]
            snapshot=db.execute('SELECT snapshot_id FROM fm_refreshes ORDER BY through_sequence DESC LIMIT 1').fetchone()[0]
            handlings=process_in_db(db,store,sources,snapshot,wi.now())
            db.execute("UPDATE planner_refresh_attempts SET status='COMPLETE',finished_at=? WHERE id=?",(wi.now(),attempt))
        return {'status':'PROCESSED','attempt_id':attempt,'handlings':handlings}
    except (sqlite3.Error,OSError,ValueError,LookupError) as error:
        with store.connect(write=True,create=True) as db:
            db.execute("UPDATE planner_refresh_attempts SET status='FAILED_RETRYABLE',finished_at=?,error=? WHERE id=?",
                       (wi.now(),type(error).__name__,attempt))
        raise


def status(store, week=None):
    if week is not None:
        availability.week_bounds(week)
    with store.history() as db:
        if not wi.table(db,'planner_input_sources'):
            return {'version':VERSION,'pending':0,'handlings':[],'attempts':[],'status':'NOT_INITIALIZED'}
        params=(week,) if week else ()
        rows=db.execute('SELECT id,payload FROM planner_input_handlings'+(' WHERE week=?' if week else '')+' ORDER BY rowid DESC LIMIT 100',params)
        return {'version':VERSION,'pending':db.execute('SELECT count(*) FROM planner_input_sources WHERE processed_at IS NULL').fetchone()[0],
                'handlings':[{'id':r['id'],**json.loads(r['payload'])} for r in rows],
                'attempts':[dict(r) for r in db.execute('SELECT * FROM planner_refresh_attempts ORDER BY id DESC LIMIT 20')],
                'status':'TRACKING'}


def source(store, identity):
    with store.history() as db:
        row=db.execute('SELECT * FROM planner_input_sources WHERE id=?',(identity,)).fetchone() if wi.table(db,'planner_input_sources') else None
    if not row:
        raise KeyError('Planner source event not found.')
    return {**dict(row),'payload':json.loads(row['payload'])}


async def run(store, interval=15):
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(refresh,store)
        except (sqlite3.Error,OSError,ValueError,LookupError):
            log.exception('Planner input refresh failed; committed source events remain retryable.')
