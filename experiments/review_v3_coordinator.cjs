'use strict';
// Offline coordinator for the existing source_only_v3 forms. No network or experiment runner.
const fs=require('node:fs'), path=require('node:path'), {createHash}=require('node:crypto');
const index=require('../results/effect_holdout_prep/review_v3_coordination/index_v3.json');
const roles=['A','B'];
const sha=b=>createHash('sha256').update(b).digest('hex');
const read=f=>fs.readFileSync(f);
const labels=['来源与拟议业务相符','尚需补证','存在业务冲突','不能独立判断'];
const good=(test,message)=>{if(!test)throw Error(message)};
function redactedError(e) {
  console.error(e instanceof SyntaxError?'JSON 格式不正确。':e.code||e.message);
  process.exitCode=2;
}
function prepare(root,folder){
  const html=roles.map(role=>{
    const raw=read(path.join(root,'docs','review_v3','review_'+role+'.html'));
    const lf=raw.toString('utf8').replace(/\r\n/g,'\n');
    good(sha(lf)===index.sha256_lf.forms[role],role+' 表版本不匹配。请对照 4d019f4d 的 docs/review_v3。');
    return raw;
  });
  const out=path.resolve(folder);
  const rel=path.relative(path.resolve(root),out);
  good(rel==='..'||rel.startsWith('..'+path.sep)||path.isAbsolute(rel),'请选择仓库外的新目录。');
  fs.mkdirSync(out,{mode:0o700});
  roles.forEach((r,i)=>fs.writeFileSync(path.join(out,'review_'+r+'.html'),html[i],{flag:'wx',mode:0o600}));
  console.log('两份原表已复制，未更改内容。请分别发送各自的一份 HTML。');
}
function validate(d){
  const r=d?.role;
  good(roles.includes(r)&&d?.phase===index.scope && d.rev===index.form_revision,'审核角色、阶段或原表版本不匹配。');
  good(d.status==='reviewed' && d.independent===true && typeof d.author==='string' && d.author.trim(),r+' 表缺少独立声明、代号或正式完成标记。');
  good(typeof d.exported_at==='string'&&Number.isFinite(Date.parse(d.exported_at)),r+' 表导出时间无效。');
  good(Array.isArray(d.rows)&&d.rows.length===index.groups.length,r+' 表卡数有误。');
  const expected=new Set(index.groups.map(g=>g['review_'+r]));
  const map=new Map();
  for(const t of d.rows){
    good(expected.delete(t?.card),r+' 表存在错卡或重复卡。');
    good(labels.includes(t.opinion)&&typeof t.evidence==='string' && t.evidence.trim(),t.card+' 缺少有效判断或依据。');
    map.set(t.card,{opinion:t.opinion,evidence:t.evidence});
  }
  good(expected.size===0,r+' 表缺卡。');
  return map;
}
function compare(left,right,destination){
  const rolesSeen=new Set(), records={}, hashes={};
  for(const f of [left,right]){
    const b=read(f),d=JSON.parse(b.toString('utf8').replace(/^\uFEFF/,''));
    const m=validate(d);
    const who=d.author.normalize('NFKC').replace(/\s/g,'').toLowerCase();
    good(who&& !rolesSeen.has(who)&& !records[d.role],'两份表角色重复或代号相同，请由主持人确认。');
    rolesSeen.add(who); records[d.role]=m;
    hashes[d.role]={sha256:sha(b),exported_at:d.exported_at};
  }
  const pairs=index.groups.map(g=>{
    const a=records.A.get(g.review_A),b=records.B.get(g.review_B);
    const same=a.opinion===b.opinion;
    const route=!same?'意见有分歧，保留原判并复核':a.opinion===labels[0]?'来源判断一致，仍需核对业务前提和具体请求':
      a.opinion===labels[2]?'双方均提示业务冲突，交主持人复核':'补证或另请独立判断';
    return {...g,A:a,B:b,agree:same,route,adjudication:null};
  });
  const common=pairs.filter(p=>p.agree).length;
  const result={phase:'source_only_v3_comparison',rev:index.form_revision,raw_exports:hashes,
    independence:'self_attested_unverified',identity_check_required:true,automatic_qualification:false,
    exact_opinion_agreements:common,disagreements:pairs.length-common,pairs};
  fs.writeFileSync(destination,JSON.stringify(result,null,2)+'\n',{flag:'wx',mode:0o600});
  console.log('已按原始卡号配对。意见一致 '+common+'/12。请核实人员独立性并逐条审阅依据。未自动纳入任何组。');
}
if(require.main===module){
  try{
    const [cmd,...args]=process.argv.slice(2);
    if(cmd==='prepare' && args.length===2)prepare(...args);
    else if(cmd==='compare' && args.length===3)compare(...args);
    else throw Error('node review_v3_coordinator.cjs prepare REPO NEW_FOLDER  |  node review_v3_coordinator.cjs compare A.json B.json NEW_RESULT.json');
  }catch(e){redactedError(e)}
}
