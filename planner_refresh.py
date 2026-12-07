"""Restart-safe input reconciliation for existing weeks; no prescription authority."""
import asyncio
from datetime import date, datetime, time
import json
import logging
import sqlite3
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import availability
import fitness
import fm_snapshots
import planner
import planner_snapshot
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
    # Only receipt/decision clocks. A supplied observation time is not arrival evidence.
    for name in ('known_at','selected_at','received_at','decided_at','created_at','reviewed_at','finished_at'):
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
    import preparation_events
    preparation_events.discover(db, at)


def scope_date(record, end):
    if record.get('observed_at'):
        return wi.stamp(record['observed_at']) < end
    if record.get('local_date'):
        zone = ZoneInfo(record.get('timezone','Europe/London'))
        lower = datetime.combine(date.fromisoformat(record['local_date']),time(),zone)
        # This is an interval boundary, not a fabricated measurement instant.
        return lower < end
    return False


def context_for_week(records, actuals, week):
    """Conservative input scope; downstream explicit policies own lookbacks.

    Prior-run reports, wellness baselines and adjacent strength exposure can be
    relevant without belonging to the target week. No absence of a selected
    policy establishes that earlier evidence is irrelevant. Exact weekly report
    targets and truly later measurements remain separate.
    """
    _,_,_,end = availability.week_bounds(week)
    owners = {member: row for row in actuals for member in row['identity']['member_ids']}
    chosen = []
    for record in records:
        kind = record['kind']
        include = False
        if kind == 'preweek':
            include = record['week'] == week
        elif kind == 'post_run':
            actual = owners.get(record['activity_id'])
            include = bool(actual and wi.stamp(actual['start_utc']) < end)
        elif kind in ('strength','wellness'):
            include = scope_date(record,end)
        elif kind == 'coverage' and record.get('domain') in ('strength','wellness','post_run','preweek'):
            first, last = record.get('first'), record.get('last')
            if first and last:
                zone = ZoneInfo(record.get('timezone','Europe/London'))
                lower = datetime.combine(date.fromisoformat(first),time(),zone)
                include = lower < end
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
    def gap_value(record):
        # Inventory observation clocks vary on recapture; the unresolved source
        # identity, original receipt and failure state are the relevant facts.
        value = {k:v for k,v in record.items() if k not in ('inventory_id','known_at')}
        if 'source_availability' in value:
            value['source_availability'] = {k:v for k,v in value['source_availability'].items()
                                             if k not in ('available_by','availability_basis')}
        return value
    gaps = [gap_value(r) for r in snapshot['planner']['processing_gaps']
            if workload_processing.affects(r,(start,end,True,False),'START',wi.stamp(snapshot['header']['event_cutoff']))]
    # Additional raw exports can cite the same immutable context version. Keep
    # those citations in G6, but do not treat redelivery as a changed runner input.
    def context_value(record):
        return {k:v for k,v in record.items() if k != 'sources'}
    relevant = [context_value(r) for r in context_for_week(bundle['g5']['context_records'],snapshot['planner']['actuals'],week)]
    uncertain = [{**r,'record':context_value(r['record'])} for r in bundle['uncertain_context']
                 if context_for_week([r['record']],snapshot['planner']['actuals'],week)]
    # Prior running evidence can inform a later week's fitness; later performances
    # cannot rewrite an earlier week's inputs. Use saved evidence, not age/capture
    # coordinates or a newly calculated physiological estimate.
    fitness_rows = [r for r in snapshot['planner']['actuals'] if wi.stamp(r['end_utc']) < end]
    fitness_ids = {member for r in fitness_rows for member in r['identity']['member_ids']}
    history_coverage = [r for r in snapshot['planner']['coverage'] if wi.stamp(r['lower_utc']) < end]
    def history_applicable(record):
        begin = (record.get('timing') or {}).get('start_utc') or record.get('known_start_utc')
        return begin is None or wi.stamp(begin) < end
    history_gaps = [gap_value(r) for r in snapshot['planner']['processing_gaps'] if history_applicable(r)]
    unassigned = [r for r in snapshot['planner']['unassigned'] if history_applicable({
        'known_start_utc':r['accepted_summary'].get('start_utc') if r['timing_issue'] != 'INVALID_TIMING' else None})]
    versions = {r['canonical_version_id'] for r in fitness_rows}
    intensity = [r for r in bundle['g5']['workload']['records'] if r['kind']=='band_ledger' and r['canonical_version_id'] in versions]
    profile_ids = {r['profile_version_id'] for r in intensity}
    profiles = [r for r in bundle['g5']['workload']['referenced_profiles'] if r['version_id'] in profile_ids]
    observations = [{**{k:v for k,v in r.items() if k != 'age_coordinate_s'},
                     'candidate':{k:v for k,v in r['candidate'].items() if k not in ('context_event_as_of','context_knowledge_as_of')}}
                    for r in bundle['observations'] if r['ref']['activity_id'] in fitness_ids]
    labels = {k:{name:value for name,value in v.items() if name not in ('as_of','knowledge_as_of')}
              for k,v in bundle['g5']['capability_evidence']['labels'].items() if int(k) in fitness_ids}
    run_context = [r for r in bundle['g5']['run_context'] if r['activity_id'] in fitness_ids]
    return {'version':VERSION,'week':week,'actuals':rows,'coverage':spans,'processing_gaps':gaps,
            'context':relevant,'uncertain_context':uncertain,
            'fitness_evidence':{'actuals':fitness_rows,'observations':observations,'labels':labels,'run_context':run_context,
                                'coverage':history_coverage,'processing_gaps':history_gaps,'unassigned':unassigned,
                                'intensity':intensity,'profiles':profiles},
            'goal':facts['goal'],'preferences':facts['preferences'],'availability':facts['availability'],
            'race_accounting':facts['accounting'].get('race_accounting'),
            'configuration':{k:bundle['configuration'][k] for k in ('fitness','estimator','dated_active_fitness_config')}}


def source_link(source):
    payload = json.loads(source['payload'])
    if source['source'] in ('preparation_due','taper_policies'):
        return '/goal-forecast' if payload.get('kind') == 'GOAL_REVIEW_DUE' else '/taper'
    if source['source'] == 'planned_fueling_versions':
        return '/planned-fueling?week='+payload['week']+'&version='+source['source_key']
    if source['source']=='availability_revisions':
        return '/availability?week='+payload['week']+'&version='+source['source_key']
    if source['source']=='runner_setting_revisions':
        return '/api/runner-settings/'+payload['kind']+'/versions/'+source['source_key']
    if source['source']=='fm_snapshots':
        return '/api/snapshots/'+source['source_key']
    original = payload.get('original',{})
    if payload.get('source')=='context_versions' and original.get('record_id'):
        return '/api/context/records/'+original['record_id']+'?'+urlencode({'as_of':source['known_at']})
    if payload.get('source')=='canonical_selections':
        return '/api/activities/'+str(original['activity_id'])+'/canonical?'+urlencode({'version':original['version_id']})
    if payload.get('source')=='imports':
        return '/imports/'+str(original.get('id',payload['source_key'].split('/')[0]))
    if original.get('activity_id'):
        return '/activities/'+str(original['activity_id'])
    return '/api/planner/input-events/'+source['id']


def source_label(source):
    payload = json.loads(source['payload'])
    if source['source'] == 'preparation_due':
        return payload['kind'].replace('_',' ').capitalize()+' · '+payload['scheduled_date']
    if source['source'] == 'taper_policies':
        return 'Taper policy · revision '+str(payload['revision'])
    if source['source'] == 'planned_fueling_versions':
        return 'Optional planned fueling · revision '+str(payload['revision'])
    if source['source'] == 'availability_revisions':
        return 'Weekly availability · revision '+str(payload['revision'])
    if source['source'] == 'runner_setting_revisions':
        return payload['kind'].capitalize()+' · revision '+str(payload['revision'])
    if source['source'] == 'fm_snapshots':
        return 'Fitness snapshot · '+payload['event_cutoff']
    original = payload.get('original',{})
    if payload.get('source') == 'context_versions':
        record = original.get('record',{})
        return record.get('kind','Context').replace('_',' ').capitalize()+' · '+record.get('source_id','')+' · revision '+str(original.get('revision',''))
    if payload.get('source') == 'imports':
        return 'Import '+str(original.get('id',payload['source_key'].split('/')[0]))
    return (('Run '+str(original['activity_id'])+' · ') if original.get('activity_id') else '')+payload.get('source',source['source']).replace('_',' ')


def source_relevance(source, prior, week, opened_at):
    if source['source'] in ('preparation_due','planned_fueling_versions'):
        return 'P6_SEPARATE_INPUT_HANDLER'
    if source['known_at'] is None:
        return 'UNKNOWN_SOURCE_TIME'
    if wi.stamp(source['known_at']) <= wi.stamp(opened_at):
        return 'KNOWN_BEFORE_WEEK_CREATED'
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
        opened = db.execute('SELECT payload FROM planner_revisions WHERE week=? ORDER BY revision LIMIT 1',(week,)).fetchone()
        opened_at = json.loads(opened[0])['created_at']
        pending = [s for s in sources if not db.execute('SELECT 1 FROM planner_input_receipts WHERE source_id=? AND week=?',(s['id'],week)).fetchone()]
        if not pending:
            continue
        # Anchor delivery to the first saved week, not the latest runner edit.
        # An edit committed after an input must not make that input disappear.
        reasons = {s['id']:source_relevance(s,prior,week,opened_at) for s in pending}
        relevant = [s for s in pending if reasons[s['id']]=='COMPARE_FROZEN_INPUTS']
        before = json.loads(db.execute('SELECT inputs FROM planner_revisions WHERE id=?',(prior['version_id'],)).fetchone()[0])
        old_inputs = frozen_projection(db,before,week)
        after, changed, status = prior, False, 'NO_RELEVANT_INPUT'
        projection = old_inputs
        scheduling = None
        recovery = None
        compared_snapshot = prior['snapshot_id']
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
            compared_snapshot = facts['snapshot']['header']['id']
            if wi.stamp(facts['snapshot']['header']['event_cutoff']) < wi.stamp(before['snapshot']['header']['event_cutoff']):
                status='NEWER_EXPLICIT_SNAPSHOT_PRESERVED'
            else:
                projection = frozen_projection(db,facts,week)
                changed = projection != old_inputs
                status = 'MATERIAL_CHANGE' if changed else 'NO_OP'
                if changed:
                    after = planner.save_in_db(db,week,raw,at=at)['record']
                    import scheduling as scheduler
                    import recovery as recovery_handler
                    recovery = recovery_handler.refresh_in_db(db,week,after,[s['id'] for s in relevant],at,
                                                               bool(store.active_provider_attempts))
                    if recovery is None:
                        scheduling = scheduler.refresh_in_db(db,week,after,[s['id'] for s in relevant],at,
                                                             bool(store.active_provider_attempts))
                    after = planner.current(db,week)
        value = {'version':VERSION,'week':week,'source_ids':[s['id'] for s in pending],
                 'sources':[{'id':s['id'],'source':s['source'],'source_key':s['source_key'],'known_at':s['known_at'],
                             'url':source_link(s),'event_url':'/api/planner/input-events/'+s['id'],
                             'label':source_label(s),
                             'applicability':reasons[s['id']]} for s in pending],
                 'status':status,'material_change':changed,'before_revision':prior['version_id'],'after_revision':after['version_id'],
                 'before_input_hash':wi.digest(old_inputs),'after_input_hash':wi.digest(projection),
                 'changed_components':[key for key in old_inputs if old_inputs[key] != projection[key]],
                 'snapshot_id':after['snapshot_id'],'compared_snapshot_id':compared_snapshot,'processed_at':at,
                 'handler_inputs':{'version':'planner-input-handler-v1','plan_revision':after['version_id'],
                                   'source_ids':[s['id'] for s in relevant],'policy_status':'NO_PRESCRIPTION_HANDLER',
                                   'handlers':['P4','P5','P6'] if changed else []}}
        if scheduling is not None:
            value['handler_inputs']['P4'] = scheduling
            value['handler_inputs']['policy_status'] = scheduling['status']
        if recovery is not None:
            value['handler_inputs']['P5'] = recovery
            value['handler_inputs']['policy_status'] = recovery['status']
        identity = wi.digest(value)
        db.execute('INSERT INTO planner_input_handlings VALUES (?,?,?,?,?,?,?)',
                   (identity,week,at,prior['version_id'],after['version_id'],status,wi.encoded(value)))
        db.executemany('INSERT INTO planner_input_receipts VALUES (?,?,?)',[(s['id'],week,identity) for s in pending])
        handled.append({'id':identity,**value})
    db.executemany('UPDATE planner_input_sources SET processed_at=? WHERE id=?',[(at,s['id']) for s in sources])
    return handled


def refresh(store):
    import preparation_events
    # Idle empty installs remain entirely read-only, including after many polls.
    with store.history() as db:
        if not weeks(db) and not preparation_events.has_work(db,wi.now()):
            return {'status':'NO_PLANNING_WEEKS','handlings':[]}
    publication = validation_refresh.refresh(store)
    if publication['status'] == 'INGRESS_IN_PROGRESS':
        return {'status':publication['status'],'handlings':[]}
    if publication['status'] == 'EMPTY_HISTORY':
        # A due optional goal review is meaningful even before any runs exist.
        # Initialize through the normal store/publication path, never fake data.
        with store.connect(write=True,create=True):
            pass
        publication=validation_refresh.refresh(store)
        if publication['status']=='INGRESS_IN_PROGRESS':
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
            publication=db.execute('SELECT * FROM fm_refreshes ORDER BY through_sequence DESC LIMIT 1').fetchone()
            active = db.execute("SELECT 1 FROM imports WHERE state='running'").fetchone() or store.active_provider_attempts
            if active or publication['through_sequence'] != validation_refresh.watermark(db):
                deferred='INGRESS_IN_PROGRESS' if active else 'INPUT_PUBLICATION_PENDING'
                db.execute("UPDATE planner_refresh_attempts SET status=?,finished_at=? WHERE id=?",(deferred,wi.now(),attempt))
                return {'status':deferred,'attempt_id':attempt,'handlings':[]}
            # Both ingress and another publisher can finish after discovery. Pin
            # the complete source inventory with the chosen G6/settings state in
            # this final transaction, including concurrent calendar-only arrivals.
            discover(db,wi.now())
            sources = [dict(r) for r in db.execute('SELECT * FROM planner_input_sources WHERE processed_at IS NULL ORDER BY rowid')]
            snapshot=publication['snapshot_id']
            handlings=process_in_db(db,store,sources,snapshot,wi.now())
            preparation=preparation_events.process(db,store,sources,snapshot,wi.now())
            db.execute("UPDATE planner_refresh_attempts SET status='COMPLETE',finished_at=? WHERE id=?",(wi.now(),attempt))
            # A process may have stopped after discovery. All its pending sources
            # now have receipts, so expose recovery rather than an eternal spinner.
            db.execute("UPDATE planner_refresh_attempts SET status='RECOVERED_BY_RETRY',finished_at=? WHERE status='PENDING' AND id<?",(wi.now(),attempt))
        return {'status':'PROCESSED','attempt_id':attempt,'handlings':handlings,'preparation':preparation}
    except (sqlite3.Error,OSError,ValueError,LookupError) as error:
        with store.connect(write=True,create=True) as db:
            db.execute("UPDATE planner_refresh_attempts SET status='FAILED_RETRYABLE',finished_at=?,error=? WHERE id=?",
                       (wi.now(),type(error).__name__,attempt))
        raise


def status(store, week=None):
    import preparation_events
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
                'status':'TRACKING','preparation':preparation_events.receipts(db)}


def source(store, identity):
    with store.history() as db:
        row=db.execute('SELECT * FROM planner_input_sources WHERE id=?',(identity,)).fetchone() if wi.table(db,'planner_input_sources') else None
    if not row:
        raise KeyError('Planner source event not found.')
    return {**dict(row),'payload':json.loads(row['payload'])}


def handler_input(store, identity):
    """Stable, immutable handoff to later P4/P5/P6 policy handlers.

    Consumers use the recorded result revision as their expected revision. This
    read never calls a solver, selects a readiness policy, or grants approval.
    """
    with store.history() as db:
        row = db.execute('SELECT payload FROM planner_input_handlings WHERE id=?',(identity,)).fetchone() if wi.table(db,'planner_input_handlings') else None
        if row is None:
            raise KeyError('Planner input handling not found.')
        record = json.loads(row[0])
        saved = db.execute('SELECT payload,inputs FROM planner_revisions WHERE id=?',(record['after_revision'],)).fetchone()
        return {'version':'planner-input-handler-v1','handling_id':identity,'handling':record,
                'expected_revision':record['after_revision'],'plan':json.loads(saved['payload']),
                'inputs':json.loads(saved['inputs']),'authority':'NO_APPROVAL_OR_PRESCRIPTION',
                'idempotency_key':'handling-'+identity}


async def run(store, interval=15):
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(refresh,store)
        except (sqlite3.Error,OSError,ValueError,LookupError):
            log.exception('Planner input refresh failed; committed source events remain retryable.')
