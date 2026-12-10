from copy import deepcopy
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from crt_radar.issuer_fact_history import guard_company_source_versions
from crt_radar.observation_store import ObservationStore
from crt_radar.treasury_company_ct import ISSUERS


def row(asset, at, btc=100, shares=200, cash=300, **changes):
    return dict(issuer_id=ISSUERS[asset],asset_id=asset,source_ref='synthetic:archive',verification_state='VALIDATED',
        effective_time=at,disclosure_time=at,first_seen_time=at,retrieval_time=at,
        source_semantic=dict(identity='SYNTHETIC',version='1',effective_from=1,effective_to=None),
        source_evidence=dict(raw_sha256=hashlib.sha256(f'{asset}:{at}:{btc}:{shares}:{cash}'.encode()).hexdigest(),accession='synthetic'),
        btc_holdings=btc,diluted_shares=shares,usd_cash_usd=cash,basis_ref='basis',dilution_scope='complete',coverage_state='COMPLETE',**changes)

def archive(at, btc=100, mstr_at=None):
    out={}
    for asset in ISSUERS:
        r=row(asset,mstr_at or at if asset=='MSTR' else at,btc=btc if asset=='ASST' else 900)
        out[asset]=dict(issuer_id=ISSUERS[asset],as_of_ms=at,asset_history=[deepcopy(r)],burden_current=deepcopy(r),
            source_binding=dict(observations=[deepcopy(r)],blockers=[]))
    return out

class GuardTests(unittest.TestCase):
    def setUp(self):
        self.d=tempfile.TemporaryDirectory();self.addCleanup(self.d.cleanup);self.db=Path(self.d.name)/'db.sqlite'
        def parsed(archive, *, as_of_ms):
            if archive == 'bad':
                raise ValueError('synthetic malformed archive')
            return deepcopy(archive)
        parser = patch('crt_radar.issuer_ratio_market_health_source.build_archived_issuer_ct_inputs',side_effect=parsed)
        parser.start(); self.addCleanup(parser.stop)
    def run_guard(self,a=None,ct=None,val=None):
        with ObservationStore(self.db) as store:
            return guard_company_source_versions(store,ct_inputs=ct,valuation_inputs=val,archive=a,as_of_ms=10000,require_archive=True)
    def history(self,asset='ASST'):
        with ObservationStore(self.db) as store:return store.latest_research_event('issuer_source_versions:'+ISSUERS[asset])
    def test_new_missing_old_and_reopen(self):
        _,_,s=self.run_guard(archive(300,btc=130));self.assertEqual(s['ASST']['state'],'SOURCE_BOUND');prior=self.history()
        ct,_,s=self.run_guard();self.assertIsNone(ct);self.assertEqual(s['ASST']['state'],'NOT_RUN');self.assertEqual(s['ASST']['blocked_fields'],{});self.assertEqual(self.history(),prior)
        ct,_,s=self.run_guard(archive(200,btc=110,mstr_at=400));self.assertEqual(s['ASST']['blocked_fields']['btc_holdings'],'ISSUER_SOURCE_REGRESSION_BLOCKED');self.assertIsNone(ct['ASST']['asset_history'][0]['btc_holdings']);self.assertEqual(self.history(),prior);self.assertEqual(s['MSTR']['state'],'SOURCE_BOUND');self.assertEqual(ct['MSTR']['asset_history'][0]['btc_holdings'],900)
    def test_missing_field_in_new_archive(self):
        self.run_guard(archive(300));a=archive(400)
        for r in a['ASST']['asset_history']+[a['ASST']['burden_current']]+a['ASST']['source_binding']['observations']:r.pop('usd_cash_usd')
        ct,_,s=self.run_guard(a);self.assertEqual(s['ASST']['blocked_fields']['usd_cash_usd'],'ISSUER_SOURCE_NOT_ARCHIVE_VERIFIED');self.assertEqual(self.history()['fields']['usd_cash_usd']['effective_time'],300);self.assertEqual(self.history()['fields']['btc_holdings']['effective_time'],400)
    def test_conflict_and_later_recovery(self):
        self.run_guard(archive(300,btc=130));a=archive(400,btc=140);a['ASST']['source_binding']['observations'].append(row('ASST',400,btc=141))
        _,_,s=self.run_guard(a);self.assertEqual(s['ASST']['blocked_fields']['btc_holdings'],'ISSUER_SAME_DATE_CONFLICT_CORRECTION_UNPROVEN');self.assertEqual(self.history()['fields']['btc_holdings']['effective_time'],400)
        _,_,s=self.run_guard(archive(350,btc=135));self.assertEqual(s['ASST']['blocked_fields']['btc_holdings'],'ISSUER_SOURCE_REGRESSION_BLOCKED')
        _,_,s=self.run_guard(archive(400,btc=140));self.assertEqual(s['ASST']['blocked_fields']['btc_holdings'],'ISSUER_SAME_DATE_CONFLICT_CORRECTION_UNPROVEN')
        _,_,s=self.run_guard(archive(500,btc=150));self.assertEqual(s['ASST']['state'],'SOURCE_BOUND');self.assertEqual(self.history()['fields']['btc_holdings']['value'],150)
    def test_same_date_conflict_preserves_old(self):
        self.run_guard(archive(300,btc=130));_,_,s=self.run_guard(archive(300,btc=131));self.assertEqual(s['ASST']['blocked_fields']['btc_holdings'],'ISSUER_SAME_DATE_CONFLICT_CORRECTION_UNPROVEN');self.assertEqual(self.history()['fields']['btc_holdings']['value'],130)
    def test_no_archive_caller_labels_do_not_advance(self):
        ct,_,s=self.run_guard(ct=archive(300));self.assertEqual(s['ASST']['state'],'BLOCKED');self.assertIsNone(self.history());self.assertIsNone(ct['ASST']['asset_history'][0]['btc_holdings'])
    def test_malformed_archive_preserves_history(self):
        self.run_guard(archive(300));old=self.history();_,_,s=self.run_guard('bad');self.assertEqual(s['ASST']['state'],'BLOCKED');self.assertEqual(self.history(),old)
    def test_repeat_dedup(self):
        self.run_guard(archive(300));old=self.history();self.run_guard(archive(300));self.assertEqual(self.history(),old)
    def test_wrong_issuer_and_future_rejected(self):
        for change in ({'issuer_id':ISSUERS['MSTR']},{'retrieval_time':10001},{'quality_state':'STALE'},{'quality_state':'INVALID'},{'valid_until_ms':9999},{'valid_until_ms':10000},{'valid_until_ms':True}):
            a=archive(300)
            for r in a['ASST']['asset_history']+[a['ASST']['burden_current']]+a['ASST']['source_binding']['observations']:r.update(change)
            # A known rejected archive record may persist a quarantine, never
            # a qualified value. Wrong issuer/future records cannot advance it.
            with self.subTest(change=change):
                ct,_,s=self.run_guard(a)
                self.assertEqual(s['ASST']['state'],'BLOCKED')
                self.assertFalse((self.history() or {}).get('fields'))
                self.assertIsNone(ct['ASST']['asset_history'][0]['btc_holdings'])
    def test_newer_rejected_fact_blocks_old_without_prior_and_persists(self):
        for change, reason in (({'quality_state':'STALE'},'ISSUER_NEWER_SOURCE_NOT_QUALIFIED'),
                               ({'field_conflicts':['btc_holdings']},'ISSUER_NEWER_SOURCE_CONFLICT_UNRESOLVED')):
            with self.subTest(change=change):
                # Distinct DBs; verify an observed newer rejected fact cannot
                # disappear on subsequent captures or process reopen.
                self.db=Path(self.d.name)/('case-'+reason+'.sqlite')
                a=archive(300)
                a['ASST']['source_binding']['observations'].append(row('ASST',400,btc=150,**change))
                ct,_,s=self.run_guard(a)
                self.assertEqual(s['ASST']['state'],'BLOCKED')
                self.assertEqual(s['ASST']['blocked_fields']['btc_holdings'],reason)
                self.assertIsNone(ct['ASST']['asset_history'][0]['btc_holdings'])
                self.assertEqual(self.history()['quarantines']['btc_holdings']['effective_time'],400)
                self.assertNotIn('value',self.history()['quarantines']['btc_holdings'])
                ct,_,s=self.run_guard(archive(300))
                self.assertEqual(s['ASST']['blocked_fields']['btc_holdings'],reason)
                self.assertIsNone(ct['ASST']['asset_history'][0]['btc_holdings'])
                ct,_,s=self.run_guard(archive(400,btc=150))
                self.assertEqual(s['ASST']['blocked_fields']['btc_holdings'],reason)
                ct,_,s=self.run_guard(archive(500,btc=160))
                self.assertEqual(s['ASST']['state'],'SOURCE_BOUND')
                self.assertEqual(ct['ASST']['asset_history'][0]['btc_holdings'],160)
                self.assertEqual(self.history()['quarantines'],{})

    def test_older_rejected_fact_does_not_poison_new_qualified_fact(self):
        a=archive(500,btc=160)
        a['ASST']['source_binding']['observations'].append(row('ASST',400,btc=150,quality_state='STALE'))
        ct,_,s=self.run_guard(a)
        self.assertEqual(s['ASST']['state'],'SOURCE_BOUND')
        self.assertEqual(ct['ASST']['asset_history'][0]['btc_holdings'],160)
        self.assertEqual(s['ASST']['quarantine_watermarks'],{})

    def test_future_or_wrong_issuer_cannot_create_negative_watermark(self):
        a=archive(300)
        a['ASST']['source_binding']['observations'].append(row('MSTR',400,btc=150,quality_state='STALE'))
        future=row('ASST',400,btc=150,quality_state='STALE')
        future['retrieval_time']=10001
        a['ASST']['source_binding']['observations'].append(future)
        ct,_,s=self.run_guard(a)
        self.assertEqual(s['ASST']['state'],'SOURCE_BOUND')
        self.assertEqual(s['ASST']['quarantine_watermarks'],{})

    def test_archive_component_clocks_and_source_ref_cannot_be_rewritten(self):
        a=archive(300)
        for r in a['ASST']['asset_history']+[a['ASST']['burden_current']]+a['ASST']['source_binding']['observations']:
            r.update(disclosure_time=400,first_seen_time=500,retrieval_time=600)
        r=a['ASST']['asset_history'][0]
        v=dict(asset_id='ASST',effective_time=300,btc_holdings=r['btc_holdings'],diluted_shares=r['diluted_shares'],
               input_evidence={f:{**r,'value':r[f]} for f in ('btc_holdings','diluted_shares')})
        _,val,_=self.run_guard(a,val={'ASST':{'mnav_history':[v],'asset_history':[r]}})
        self.assertEqual(len(val['ASST']['mnav_history']),1)
        self.assertEqual(len(val['ASST']['asset_history']),1)
        for key,value in (('disclosure_time',300),('first_seen_time',400),('retrieval_time',500),('source_ref','synthetic:rewritten')):
            with self.subTest(key=key):
                bad=deepcopy(v)
                bad['input_evidence']['btc_holdings'][key]=value
                bad_history=deepcopy(r)
                bad_history[key]=value
                _,val,_=self.run_guard(a,val={'ASST':{'mnav_history':[bad],'asset_history':[bad_history]}})
                self.assertEqual(val['ASST']['mnav_history'],[])
                self.assertEqual(val['ASST']['asset_history'],[])

    def test_mnav_scope_same_record(self):
        a=archive(300);r=a['ASST']['asset_history'][0];v=dict(asset_id='ASST',effective_time=300,btc_holdings=r['btc_holdings'],diluted_shares=r['diluted_shares'],input_evidence={f:{**r,'value':r[f]} for f in ('btc_holdings','diluted_shares')})
        _,val,_=self.run_guard(a,val={'ASST':{'mnav_history':[v],'asset_history':[r]}});self.assertEqual(len(val['ASST']['mnav_history']),1);self.assertEqual(len(val['ASST']['asset_history']),1)
        for change in ({'dilution_scope':'fake'},{'asset_id':'MSTR'},{'value':123},{'effective_time':299}):
            bad=deepcopy(v);bad['input_evidence']['diluted_shares'].update(change)
            _,val,s=self.run_guard(a,val={'ASST':{'mnav_history':[bad]}});self.assertEqual(val['ASST']['mnav_history'],[]);self.assertEqual(s['ASST']['historical_valuation_observations'],[bad])
    def test_older_mnav_not_reused_when_new_archive_available(self):
        a=archive(300);r=a['ASST']['asset_history'][0];v=dict(asset_id='ASST',effective_time=300,btc_holdings=r['btc_holdings'],diluted_shares=r['diluted_shares'],input_evidence={f:{**r,'value':r[f]} for f in ('btc_holdings','diluted_shares')})
        self.run_guard(a);b=archive(400);b['ASST']['asset_history'].insert(0,r)
        _,val,_=self.run_guard(b,val={'ASST':{'mnav_history':[v],'asset_history':[r]}});self.assertEqual(val['ASST']['mnav_history'],[]);self.assertEqual(val['ASST']['asset_history'],[])
    def test_valid_older_history_preserved_with_new_current(self):
        a=archive(300);r=a['ASST']['asset_history'][0];b=archive(400);new=b['ASST']['asset_history'][0];b['ASST']['asset_history'].insert(0,r)
        _,val,_=self.run_guard(b,val={'ASST':{'asset_history':[r,new]}});self.assertEqual(len(val['ASST']['asset_history']),2)
    def test_missing_archive_no_prior_is_not_run(self):
        ct,_,s=self.run_guard();self.assertIsNone(ct);self.assertEqual(s['MSTR']['state'],'NOT_RUN');self.assertEqual(s['ASST']['state'],'NOT_RUN')
    def test_pack_wiring_three_runs(self):
        from crt_radar.evidence_pack import build_evidence_pack
        from test_first_evidence_slice import gate
        def build(a):
            return build_evidence_pack(gate(0),observation_db=self.db,generated_at_ms=1790000000000,
                issuer_ct_archive=a,issuer_source_verification_required=True)
        def status(p,asset):
            return next(r['evidence'] for r in p['asset_facts']['items']
                if r.get('fact_type')=='ISSUER_SOURCE_FRESHNESS' and r['asset_id']==asset)
        first=build(archive(300,btc=130));second=build(None);third=build(archive(200,btc=110,mstr_at=400))
        self.assertEqual(status(first,'ASST')['state'],'SOURCE_BOUND')
        self.assertEqual(status(second,'ASST')['state'],'NOT_RUN')
        self.assertFalse(any(r.get('fact_type')=='TREASURY_COMPANY_CT' for r in second['asset_facts']['items']))
        self.assertEqual(status(third,'ASST')['blocked_fields']['btc_holdings'],'ISSUER_SOURCE_REGRESSION_BLOCKED')
        self.assertEqual(status(third,'ASST')['watermarks'],status(first,'ASST')['watermarks'])
        self.assertEqual(status(third,'MSTR')['state'],'SOURCE_BOUND')
        self.assertTrue(any(r.get('reason')=='ISSUER_SOURCE_REGRESSION_BLOCKED' for r in third['blockers']['items']))

if __name__=='__main__':unittest.main()
