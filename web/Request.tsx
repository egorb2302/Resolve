import {useEffect,useState} from 'react'
import {api,select,operator,send,viewFile} from './api'
import {Icon,label,type CaseRow,type Detail,type Fact,type Session,type Draft} from './ui'
export type Run=(job:()=>Promise<unknown>,message?:string)=>Promise<void>
type Props={row:CaseRow,d:Detail,s:Session,run:Run,page:string}
const routes=['Sales','Support','Operations']
const fieldSets:Record<string,string[]>={
Sales:['service','volume','integration','amount','currency','deadline','year'],
Support:['product','version','symptom'],
Operations:['supplier','invoice_number','invoice_date','amount','currency']}
const fields=(list:Fact[])=>Object.fromEntries(list.map(f=>[f.field,f.value]))
function source(text:string,id:string,f?:Fact){
 if(!f?.quote||f.source_id!==id)return text
 const chars=Array.from(text)
 return <>{chars.slice(0,f.start).join('')}<mark>{f.quote}</mark>{chars.slice(f.end).join('')}</>
}
function FileView({path,name,pdf,run}:{path:string,name:string,pdf:boolean,run:Run}){
 const [url,set]=useState('')
 useEffect(()=>()=>{if(url)URL.revokeObjectURL(url)},[url])
 return <div className="file"><button onClick={()=>url?set(''):run(async()=>set(await viewFile(path)))}>{url?'Close':'View'} {name}</button>
 {url&&<><a className="btn" href={url} download={name}>Download</a><iframe sandbox={pdf?undefined:''} title={name} src={url} width="100%" height="420"/></>}</div>
}
function Facts({values}:{values:Record<string,string>}){
 return <dl>{Object.entries(values).map(([k,v])=><div style={{display:'contents'}} key={k}><dt>{label(k)}</dt><dd>{v}</dd></div>)}</dl>
}
type Trace={
 trace_id:string,graph_version:string,cost_usd:string|null,graph_ms:number,model_ms:number,approval_wait_ms:number,
 steps:{sequence:number,node:string,attempt:number,outcome:string,duration_ms:number,search?:string}[],
 attempts:{provider:string,model_id:string,outcome:string,latency_ms:number}[]
}
function Execution({id,status}:{id:string,status?:string}){
 const [open,setOpen]=useState(false)
 const [retry,setRetry]=useState(0)
 const [data,setData]=useState<Trace>()
 const [failed,setFailed]=useState(false)
 useEffect(()=>{
  if(!open)return
  let active=true
  setFailed(false)
  api<Trace>('runs/'+id+'/trace').then(t=>{if(active)setData(t)}).catch(()=>{if(active)setFailed(true)})
  return ()=>{active=false}
 },[id,open,retry,status])
 return <details onToggle={e=>setOpen(e.currentTarget.open)}>
  <summary><Icon name="next"/>Execution</summary>
  {failed?<p role="alert">Trace unavailable</p>:data?<div className="card">
   <strong>Demo · {data.graph_version}</strong>
   <Facts values={{graph:data.graph_ms+' ms',model:data.model_ms+' ms',approval_wait:(data.approval_wait_ms/1000).toFixed(1)+' s',model_cost:data.cost_usd===null?'Unknown':'$'+data.cost_usd,trace_id:data.trace_id}}/>
   {data.attempts.map((a,i)=><p key={i}>{a.provider} · {a.model_id} · {a.outcome} · {a.latency_ms} ms</p>)}
   {data.steps.map(step=><p key={step.sequence}>{label(step.node)} · {label(step.outcome)} · {step.duration_ms} ms{step.attempt>1?' · Attempt '+step.attempt:''}{step.search?' · KB '+step.search:''}</p>)}
  </div>:<p>Loading trace…</p>}
  <button className="plain" onClick={()=>setRetry(x=>x+1)}>Refresh trace</button>
 </details>
}
export function Request({row:r,d,s,run,page}:Props){
 const a=d.analysis,rev=a?.revision||0,base='cases/'+r.id+'/',first=r.sender.split(' ')[0]
 const p=d.approval?.revision===rev&&d.approval.status!=='superseded'?d.approval:null
 const reviewer=s.role==='approver'
 const missing=a?.missing||[]
 const year=missing.includes('year')&&a?.route==='Sales'&&!a.issues.length
 const initial=a?.fields.find(f=>f.field===(year?'deadline':missing.includes('version')?'product':'amount'))
 const [evidence,setEvidence]=useState<Fact>()
 const [edit,setEdit]=useState<{revision:number,route:string,values:Record<string,string>,original:Record<string,string>,one:boolean}|null>(null)
 const draftKey='resolve.draft.'+s.account_id+'.'+r.id+'.'+rev
 const [draft,setDraft]=useState<{body:string,revision:number}|null>(()=>{
  const body=sessionStorage.getItem(draftKey)
  return body===null?null:{body,revision:rev}
 })
 useEffect(()=>{
  if(draft?.revision===rev&&!d.question)sessionStorage.setItem(draftKey,draft.body)
  else sessionStorage.removeItem(draftKey)
 },[draftKey,draft,d.question])
 const [proposal,setProposal]=useState<{rev:number,draft:Draft}|null>(null)
 const [note,setNote]=useState('')
 const [answer,setAnswer]=useState('')
 const [ask,setAsk]=useState(!!draft)
 const action=p?.action
 const bound={expected_revision:rev,payload_hash:p?.payload_hash}
 const orig=fields(a?.fields||[])
 const ready=proposal?.rev===rev?proposal.draft:null
 const question=year?'Which year does '+first+' mean?':missing.includes('version')?'Which app version is this?':'Clarify the request'
 const reply=draft?.body??('Hi '+first+', '+(year?'which year did you have in mind for the deadline?':missing.includes('version')?'which version of the app are you using?':'could you confirm '+(missing.map(label).join(', ')||'the request details')+'?'))
 function start(one=false){setEdit({revision:rev,route:a?.route||'Manual',values:orig,original:orig,one});setAsk(false)}
 const outdated=edit&&edit.revision!==rev
 function save(){
 if(!edit||outdated)return
 const changes=Object.fromEntries(Object.entries(edit.values).filter(([k,v])=>v.trim()&&(v!==edit.original[k]||a?.route==='Manual')&&fieldSets[edit.route]?.includes(k)))
 return run(async()=>{await api(base+'edits',{expected_revision:edit.revision,fields:changes,route:edit.route});setEdit(null);setDraft(null);setEvidence(undefined);setProposal(null)},'Changes saved as a new revision')
 }
 function prepare(){return run(async()=>{
 const result=await api<{status:string}>(base+'runs?expected_revision='+rev,{})
 if(result.status!=='finished')throw new Error('Review missing information before preparing this action')
 setProposal({rev,draft:await api<Draft>(base+'proposals',{expected_revision:rev})})
 })}
 function decide(decision:string){return run(async()=>{
 await api(base+'approvals/decision',{...bound,decision,reason:note});setNote('');await operator(s)
 },decision==='approve'?'Approved · Tracking CRM delivery':'Decision recorded')}
 function decision(){
 if(reviewer&&p?.status!=='pending')return <><h2>Reviewer view</h2><button onClick={()=>run(()=>operator(s))}>Return to operator</button></>
 if(d.question)return <><h2>Waiting for {first}’s reply</h2><p>{d.question.body}</p>
 <form onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);void run(async()=>{await send(s,f,r.sender_id,r.id);setAnswer('');setDraft(null)},'Reply received')}}>
 <label htmlFor="answer">Demo reply as {r.sender}</label><textarea id="answer" name="text" required value={answer} onChange={e=>setAnswer(e.target.value)}/>
 <div className="actions"><button className="primary">Add reply</button><a href="#waiting">Waiting for replies</a></div></form></>
 if(outdated||draft&&draft.revision!==rev)return <><h2>Another revision is available</h2><p>Your input is preserved below. Compare it with the current values before starting again</p><Facts values={orig}/>{edit?<Facts values={edit.values}/>:<p>{draft?.body}</p>}<button onClick={()=>{setEdit(null);setDraft(null);setEvidence(undefined)}}>Use current revision</button></>
 if(p){
 const status=action?.state||p.status
 const pending=p.status==='pending'
 return <><h2>{status==='completed'?'Recorded in CRM':pending?'Review for approval':label(status)}</h2>
 <p>{p.draft?label(p.draft.payload.action_type)+' · ':''}Demo CRM / {r.team} · {r.sender}</p>
 {p.draft&&<Facts values={p.draft.payload.fields}/>}
 {p.draft?.payload.reply&&<p>Draft for {r.sender} · {p.draft.payload.reply}</p>}
 {pending&&<small>Available until {new Date(p.available_until).toLocaleString()}</small>}
 {p.events.filter(x=>x.reason).map((x,i)=><p key={i}>{label(x.kind)} · {x.reason}</p>)}
 {action?.external_id&&<p><a className="btn" href="#crm">View {action.external_id} in CRM</a></p>}
 {p.verification&&<><p>{label(p.verification.status)} · {p.verification.reference}</p>
 {p.verification.status==='matched'&&<><label>CRM reference<input className="field" value={note} onChange={e=>setNote(e.target.value)}/></label>
 <button onClick={()=>run(()=>api(base+'approvals/reconcile',{...bound,operation:'confirm',external_id:note}))}>Confirm result</button></>}
 {p.verification.status==='absent'&&<button onClick={()=>run(()=>api(base+'approvals/reconcile',{...bound,operation:'reopen'}))}>Verify absence and reopen</button>}</>}
 {pending&&reviewer?<><label>Comment · Required for returns<textarea value={note} onChange={e=>setNote(e.target.value)} maxLength={500}/></label><div className="actions">
 <button className="primary" disabled={!p.draft} onClick={()=>decide('approve')}>Approve</button>
 <button disabled={!note.trim()} onClick={()=>decide('return')}>Return for changes</button><button onClick={()=>decide('reject')}>Reject</button></div></>:<div className="actions">
 {pending&&<button className="primary" onClick={()=>run(()=>select(s.accounts.find(x=>x.role==='approver')!.id))}>Review as Lydia</button>}
 {['pending','rejected','returned','expired'].includes(p.status)&&<button onClick={()=>run(()=>api(base+'approvals/revise',bound))}>Start new revision</button>}</div>}</>
 }
 if(!a)return <><h2>Analysis pending</h2><p>Updates appear automatically</p><div className="actions"><button onClick={()=>run(()=>api(base+'analysis',{}))}>Analyze now</button></div></>
 if(edit)return <form onSubmit={e=>{e.preventDefault();void save()}}><h2>{edit.one?'Enter the launch year':'Edit request'}</h2>
 {!edit.one&&<label>Department<select value={edit.route} onChange={e=>setEdit({...edit,route:e.target.value})}><option disabled value="Manual">Choose a team</option>{routes.map(t=><option key={t}>{t}</option>)}</select></label>}
 {(edit.one?['year']:fieldSets[edit.route]||[]).map(k=><label key={k}>{label(k)}<input className="field" type={k==='year'?'number':k==='invoice_date'?'date':'text'} min={k==='year'?2000:undefined} max={k==='year'?2100:undefined} required={edit.one||!!orig[k]} value={edit.values[k]||''} onFocus={()=>setEvidence(a.fields.find(f=>f.field===k))} onChange={e=>setEdit({...edit,values:{...edit.values,[k]:e.target.value}})}/></label>)}
 <div className="actions"><button className="primary" disabled={edit.route==='Manual'}>Save changes</button><button type="button" onClick={()=>setEdit(null)}>Cancel</button></div><small className="note">The original message stays unchanged</small></form>
 if(ask||a.requires_operator||missing.length)return <form onSubmit={e=>{e.preventDefault();void run(async()=>{await api(base+'clarifications',{expected_revision:rev,body:reply});setAsk(false);setDraft(null)},'Moved to Waiting for replies')}}>
 <h2>{question}</h2><p>{year?first+' mentioned a month but didn’t specify a year':missing.length?'Missing · '+missing.map(label).join(', '):a.issues.map(label).join(', ')}</p>
 <label>Draft reply to {first}<textarea required maxLength={1000} value={reply} onChange={e=>setDraft({revision:rev,body:e.target.value})}/></label>
 <div className="actions"><button className="primary" disabled={!reply.trim()}>Ask {first} to clarify <Icon name="arrow"/></button>
 <button type="button" className="plain" onClick={()=>start(year)}>{year?'I know the year':'Edit details'}</button>
 {ask&&!missing.length&&!a.requires_operator&&<button type="button" onClick={()=>{setAsk(false);setDraft(null)}}>Cancel</button>}</div><small className="note">Only the demo sender can reply</small></form>
 const kb=ready?.payload.knowledge?.status
 return <><h2>{ready?label(ready.payload.action_type):a.edited_by?'Changes saved':'Check the details'}</h2>
 <p>{a.route} · Revision {rev}</p><Facts values={orig}/>
 {ready?.payload.reply&&<p>Draft for {r.sender} · {ready.payload.reply}</p>}
 {ready?.review_reasons.map(k=><p key={k}>{label(k)}</p>)}
 {kb&&<p>Support article · {label(kb)}</p>}
 <div className="actions">{ready?<button className="primary" disabled={!!kb&&kb!=='matched'} onClick={()=>run(()=>api(base+'approvals',{expected_revision:rev,payload_hash:ready.payload_hash}),'Submitted for approval')}>Submit for approval</button>:<button className="primary" onClick={prepare}>Prepare CRM action</button>}
 <button onClick={()=>start()}>Edit details</button><button className="plain" onClick={()=>setAsk(true)}>Ask for clarification</button></div></>
 }
 const focus=evidence||initial
 return <><a href={'#'+page} className="back plain"><Icon name="back"/>Back to {page}</a><div className="casehead flex"><h1>{r.title}</h1><small>{r.number}</small></div>
 <div className="split"><article className="letter"><small>Original message</small>
 {d.messages.map((m,i)=><div key={m.id}><div className="who"><span className="avatar">{r.sender[0]}</span><b>{r.sender}</b><time className="end">{i?'Reply '+i:r.team}</time></div>
 <div className="message">{source(m.original,m.id,focus)}</div>
 {m.attachments.map(f=><div key={f.id}>
 <FileView path={base+'files/'+f.id} name={f.filename} pdf={f.media_type==='application/pdf'} run={run}/>
 <details open={focus?.source_id===f.id}><summary><Icon name="next"/>Extracted document text</summary><div className="message">{source(f.normalized||label(f.parse_status),f.id,focus)}</div></details></div>)}</div>)}
 {a&&<details><summary><Icon name="next"/>View extracted details</summary>
 <p className="dim">Select a field to highlight its source</p>
 <dl className="facts">{a.fields.map(f=><div key={f.field} style={{display:'contents'}}><dt>{label(f.field)}</dt><dd>{f.edited_by?<span>{f.value} · Operator edit</span>:<button className="plain" onClick={()=>setEvidence(f)}>{f.value}</button>}</dd></div>)}</dl>
 {!p&&!d.question&&!reviewer&&<button onClick={()=>start()}>Edit fields</button>}</details>}
 <details><summary><Icon name="next"/>Revision history ({d.revisions.length})</summary>{d.revisions.map(x=><div className="card" key={x.revision}>Revision {x.revision} · {x.result.edited_by?'Operator':'Analysis'}<Facts values={fields(x.result.fields)}/></div>)}</details>
 {d.run_id&&<Execution key={d.run_id} id={d.run_id} status={p?.status}/>}
 </article><section className="panel">{decision()}</section></div></>
}
