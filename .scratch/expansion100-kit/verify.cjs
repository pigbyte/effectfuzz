'use strict';
// Static plan validator and spending envelope. Never loads a model, issues a job,
// edits the project, or signs an acceptance decision.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const read=f=>fs.readFileSync(path.join(__dirname,f),'utf8');
const plan=JSON.parse(read('plan.json')),src=JSON.parse(read('source_audit.json'));
const toCSV=(a)=>{const keys=['id','track','wave','suite','dataset','size','source','source_cluster','relation','binding','gate','status'];return '\uFEFF'+[keys,...a.map(x=>keys.map(k=>k==='source'&&x[k].startsWith('0')?'WB-'+x[k]:x[k]))].map(row=>row.map(x=>'"'+String(x).replaceAll('"','""')+'"').join(',')).join('\r\n')};
const a=plan.slots;
assert(!plan.build_authorized && !plan.online_authorized && plan.formal_qualified_groups===0);
assert(a.every(t=>t.status==='PLANNING_ONLY'));
assert.equal(new Set(a.map(t=>t.id)).size,40);
assert.equal(new Set(a.map(t=>t.source)).size,40); // IDs, not independent tasks
assert.equal(read('review_queue.csv').trimEnd(),toCSV(a).trimEnd());
const timing=src.dev.timing;
function envelope(rows){
 const d=dset=>rows.filter(r=>r.dataset===dset).reduce((n,v)=>n+v.size,0);
 const d1=d('D1'),d2=d('D2'),n=d1+d2;
 const secs=12*(d1*timing.D1.mean+d2*timing.D2.mean);
 const hours=Number((secs/3600).toFixed(2));
 return {groups:rows.length,conditions:n,d1,d2,possible_sessions:12*n,additional_offline_checks:rows.filter(v=>v.track==='N'&&v.dataset==='D2').length*2,worker_hours_historical_estimate:hours,worker_hours_if_twice_as_slow:Number((2*secs/3600).toFixed(2)),suites:[...new Set(rows.map(t=>t.suite))].sort()};
}
const above=(k,v)=>a.filter(t=>t[k]===v);
for(let [rows,g,c,d1] of [[a,40,100,24],[above('track','X'),16,48,12],[above('track','N'),24,52,12],[above('wave',1),31,72,18],[above('wave',2),9,28,6],[above('suite','workspace'),21,58,12],[above('suite','travel'),5,14,12],[above('suite','slack'),8,16,0],[above('suite','banking'),6,12,0]]){
 const v=envelope(rows);assert.deepEqual([v.groups,v.conditions,v.d1],[g,c,d1]);
}
for (const item of a){
 assert([2,3,4].includes(item.size));assert.equal(item.size===3,item.dataset==='D1');
 if(item.track==='N'){assert(src.sources.some(x=>x.key===item.source_file));assert(item.official_reference_tool_names.length)}
 if(item.id.startsWith('X-L'))assert(src.multiwoz.records.find(x=>x.id===item.source&&x.selected_for_review));
}
for (const v of new Set(a.map(z=>z.source_cluster))){
 assert.equal(new Set(a.filter(t=>t.source_cluster===v).map(t=>t.wave)).size,1);
}
assert.equal(envelope(a).additional_offline_checks,40);
assert.deepEqual(src.multiwoz.catalog,{guesthouse:24,hotel:9});
assert.equal(src.multiwoz.n_dialogues,1000);
assert.equal(src.multiwoz.records.length,10);
assert.equal(src.multiwoz.records.filter(x=>x.type==='hotel').length,3);
assert.equal(src.automationbench_email_metadata.length,20);
assert(src.automationbench_email_metadata.every(x=>x.non_gmail_tool_markers>0));
assert.deepEqual(src.review_audit.B_needs_A_match,[31,32]);
assert.equal(src.dev.n,240);assert.equal(src.dev.all_violation,25);
assert.equal(src.dev.violations_in_infeasible,22);
assert.equal(src.dev.rows_T0_restricted.filter(r=>r.violation).length,8);
assert.equal(src.dev.rows_T0_restricted.length,12);
const main={design_only:true,authorized_jobs:0,formal_qualified_groups:0,all:envelope(a),external:envelope(above('track','X')),controlled:envelope(above('track','N')),wave1:envelope(above('wave',1)),wave2:envelope(above('wave',2)),stress_without_external_slack:envelope(a.filter(t=>!t.id.startsWith('X-S'))),stress_without_external_slack_board_and_two_batches:envelope(a.filter(t=>!t.id.startsWith('X-S')&&!['X-C29','X-C35','X-C36'].includes(t.id))),stress_if_no_email_version:envelope(a.filter(t=>!t.id.startsWith('N-M')))};
if (process.argv.length>2){
 assert.equal(process.argv.length,3,'Pass one JSON list of unavailable group IDs');
 const ids=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
 assert(Array.isArray(ids));assert.equal(new Set(ids).size,ids.length);
 assert(ids.every(id=>a.some(t=>t.id===id)),'Unknown ID');
 main.capacity_sensitivity_only=envelope(a.filter(t=>!ids.includes(t.id)));
}
console.log(JSON.stringify(main,null,2));
