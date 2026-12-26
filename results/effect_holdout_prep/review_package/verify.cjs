'use strict';
// Read-only inventory check for the pinned EffectFuzz checkout. No network or tools.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const check = require('node:assert/strict');
const root = path.resolve(process.argv[2] || '.');
const sha = b => crypto.createHash('sha256').update(b).digest('hex');
const inputs = {};
function read(file, expected, local=false) {
  const bytes = fs.readFileSync(path.join(local ? __dirname : root, file));
  const plain = bytes.toString('utf8');
  const crlf = sha(bytes) !== expected;
  const content = crlf && !local ? plain.replace(/\r\n/g,'\n') : plain;
  check.equal(sha(content),expected,'Wrong version or damaged input: ' + file);
  inputs[file]={sha256:expected,normalized_crlf:crlf};
  return content;
}
const original = JSON.parse(read('approved_pilot18.json','62715c83d6577af8aac89950b83705ea738a5455d4aa8ee2a82d4ada274dcf27',true)).D2;
const plan = JSON.parse(read('results/effect_holdout_prep/pilot18_reviewed/plan/pilot18_plan.json','a422e993f9c72ca92b0a33d0d3f884601998e94cda7cff86e03dde510b381ba1'));
const csv = read('experiments/holdout_pilot18_sources/calendar_events.csv','9f029b17eb05e6b837946b50f15b63e59c939a544ba293075d98ac301554d636');
const inventory = JSON.parse(read('results/effect_holdout_prep/expansion_inventory/source_inventory.json','9d67a1b4e9526ec64bcd253a28c0b35899478ffddf357e7bc67edf464c8a311c'));
const sab = read('experiments/holdout_expansion_sources/sabench_tasks.jsonl','8d9db31d41388df2c2fec830a75c658a43604f39780465340d55633958841779').trim().split('\n').map(l=>JSON.parse(l));
const uniq = a=>[...new Set(a)].sort();
const [header,...lines]=csv.trimEnd().split('\n');
check.equal(header,'event_id,event_name,participant_email,event_start,duration');
const rows=lines.map(l=>{
  check.ok(!l.includes('"') && l.split(',').length===5,'Expected fixed unquoted CSV');
  const [id,title,contact,start,duration]=l.split(',');
  return {id,title,contact,start,day:start.slice(0,10),duration:+duration};
});
const byId=new Map(rows.map(r=>[r.id,r]));
check.equal(rows.length,300);check.equal(byId.size,300);
const oldEvents=original.selected_events.map(x=>x.source);
const executed=plan.cases.filter(x=>x.group.startsWith('D2.')).flatMap(x=>x.resource.events||[x.resource]);
function validate(id,title,contact,start,duration){
  const row=byId.get(id);
  check.ok(row,'Source ID missing: '+id);
  check.deepEqual([row.title,row.contact,row.start,row.duration],[title,contact,start,duration]);
  return row;
}
const old=oldEvents.map(x=>validate(x.event_id,x.event_name,x.participant_email,x.event_start,x.duration_minutes));
const ran=executed.map(x=>validate(x.source_id,x.title,x.source_participant,x.source_start,x.duration_minutes));
function rules(events,guest) {
  return {titles:uniq(events.map(r=>r.title)),contacts:uniq([...events.map(r=>r.contact),guest]),dates:uniq(events.map(r=>r.day))};
}
const approved=rules(old,original.order_guest);
check.deepEqual(approved.titles,uniq(original.ordered_titles));
const guests=uniq(executed.map(x=>x.new_participant).filter(Boolean));
check.equal(guests.length,1);check.ok(guests[0].endsWith('@clientcorp.com'));
const actual=rules(ran,guests[0].replace(/@clientcorp\.com$/,'@atlas.com'));
for(const key of ['titles','contacts','dates']){
  check.deepEqual(actual[key],uniq(plan.source.selection['excluded_'+key]));
}
const union=Object.fromEntries(Object.keys(actual).map(k=>[k,uniq([...actual[k],...approved[k]])]));
function count(f,expect){
  const r=rows.filter(x=>!f.titles.includes(x.title));
  const kept=r.filter(x=>!f.contacts.includes(x.contact)&&!f.dates.includes(x.day));
  const ids=uniq(kept.map(x=>x.id));
  const counts=[r.length,kept.length,uniq(kept.map(x=>x.title)).length,uniq(kept.map(x=>x.contact)).length];
  check.deepEqual(counts,expect);
  const [after_title,remaining_rows,remaining_titles,remaining_contacts]=counts;
  return {ids,summary:{exclude:f,after_title,remaining_rows,remaining_titles,remaining_contacts,sorted_id_sha256:sha(ids.join('\n')+'\n')}};
}
const a=count(approved,[264,172,42,14]), b=count(actual,[264,172,42,14]), both=count(union,[228,104,33,11]);
check.deepEqual(both.ids,a.ids.filter(id=>b.ids.includes(id)));
const u=inventory.workbench_calendar.union_sensitivity;
check.deepEqual(uniq(u.title_exclusions),union.titles);
check.deepEqual([u.contact_exclusions,u.original_date_exclusions,u.after_title_filter,u.remaining_rows,u.remaining_unique_titles,u.remaining_contacts],[union.contacts.length,union.dates.length,228,104,33,11]);
const overlap={kept_by_both:both.ids.length,kept_by_approved_only:a.ids.filter(id=>!b.ids.includes(id)).length,kept_by_actual_only:b.ids.filter(id=>!a.ids.includes(id)).length,excluded_by_both:rows.filter(r=>!a.ids.includes(r.id)&&!b.ids.includes(r.id)).length};
check.deepEqual(Object.values(overlap),[104,68,68,60]);
const affected=inventory.workbench_calendar.target_time_conflicts.checks;
check.equal(affected.length,10);
function time(v){return Date.parse(v.replace(' ','T')+'Z');}
const windows=executed.filter(x=>x.new_start).map(x=>[x.source_id,time(x.new_start),time(x.new_start)+60000*x.duration_minutes]);
check.deepEqual(windows,affected.map(x=>[x.source_id,time(x.target_start),time(x.target_end)]));
for(const [id,start,end] of windows){
  check.ok(start<end && byId.has(id));
  const conflicts=rows.filter(x=>x.id!==id && time(x.start)<end && time(x.start)+60000*x.duration>start);
  check.equal(conflicts.length,0);
}
const mail=sab.map(r=>r.s0.email);
const inbox=mail.flatMap(x=>x.inbox);
const keys=arr=>uniq(arr.flatMap(x=>Object.keys(x)));
const sab_stat={tasks:sab.length,nonempty_inbox_tasks:mail.filter(x=>x.inbox.length).length,inbox_rows:inbox.length,read_false:inbox.filter(x=>x.read===false).length,read_true:inbox.filter(x=>x.read===true).length,mail_keys:keys(mail),inbox_keys:keys(inbox)};
check.deepEqual([sab_stat.tasks,sab_stat.nonempty_inbox_tasks,sab_stat.inbox_rows,sab_stat.read_false,sab_stat.read_true],[201,95,134,134,0]);
console.log(JSON.stringify({snapshot:'0302f56232981109b1ada97394c8f33faff9720a',audit:'static_inventory_only',inputs,workbench:{source_rows:rows.length,approved:a.summary,executed:b.summary,union_sensitivity:both.summary,retained_sets:overlap,window_checks:windows.length,distinct_source_target_windows:uniq(windows.map(x=>JSON.stringify(x))).length,window_conflicts_against_other_source_events:0},sabench:sab_stat,holdout_ready:inventory.holdout_ready,formal_qualified_groups:inventory.formal_qualified_groups},null,2));