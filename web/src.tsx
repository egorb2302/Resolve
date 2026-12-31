import {createRoot} from 'react-dom/client'
import {useEffect,useRef,useState} from 'react'
import './style.css'
import {api,init,listen,send,operator,Failure} from './api'
import {Icon,label,show,type Desk,type Detail,type Crm} from './ui'
import {Inbox} from './Inbox'
import {Request,type Run} from './Request'

const route=()=>location.hash.slice(1)||'inbox'
const go=(path:string)=>{location.hash=path}
function App(){
 const [path,setPath]=useState(route)
 const [page,id]=path.split('/')
 const [desk,setDesk]=useState<Desk>()
 const [detail,setDetail]=useState<{id:string,d:Detail}>()
 const [crm,setCrm]=useState<Crm[]>([])
 const [error,setError]=useState('')
 const [notice,setNotice]=useState('')
 const [live,setLive]=useState('Connecting')
 const [busy,setBusy]=useState(false)
 const [generation,setGeneration]=useState(0)
 const busyRef=useRef(false),seq=useRef(0),timer=useRef(0)
 const reset=useRef<HTMLDialogElement>(null)
 async function refresh(){
  const stamp=++seq.current
  const [view,key]=route().split('/')
  const next=await api<Desk>('desk')
  const rows=next.rows.map(show)
  const detail=key&&rows.some(r=>r.id===key)?await api<Detail>('cases/'+key):null
  const records=view==='crm'?await api<Crm[]>('crm'):[]
  if(stamp!==seq.current)return false
  setDesk({...next,rows});setDetail(detail?{id:key,d:detail}:undefined);setCrm(records)
  return true
 }
 const run:Run=async(job,msg)=>{
  if(busyRef.current)return
  busyRef.current=true;setBusy(true);setError('');setNotice('')
  try{
   await job()
   await refresh()
   if(msg){setNotice(msg);clearTimeout(timer.current);timer.current=window.setTimeout(()=>setNotice(''),3500)}
  }catch(e){
   setError(e instanceof Error?e.message:'Request failed')
   if(e instanceof Failure&&e.status===401){setDesk(undefined);setDetail(undefined)}
   else await refresh().catch(()=>{})
  }finally{busyRef.current=false;setBusy(false)}
 }
 useEffect(()=>{
  function change(){setError('');setPath(route());window.scrollTo(0,0)}
  window.addEventListener('hashchange',change)
  return ()=>window.removeEventListener('hashchange',change)
 },[])
 useEffect(()=>{void run(()=>init())},[generation])
 useEffect(()=>{if(desk)void refresh().catch(e=>setError(e.message))},[path])
 const s=desk?.session
 useEffect(()=>{
  if(!desk)return
  return listen(desk.cursor,desk.scope,async()=>{
   while(busyRef.current)await new Promise(r=>setTimeout(r,100))
   try{if(!await refresh())throw new Error('Refresh superseded')}catch(e){
    if(e instanceof Failure&&[401,403,404].includes(e.status)){seq.current++;setDesk(undefined);setDetail(undefined);setCrm([]);setError('Session or access changed')}
    throw e
   }
  },setLive,()=>{
   seq.current++
   setDesk(undefined);setDetail(undefined);setCrm([]);setLive('Connecting')
   void refresh().catch(()=>setError('Session or access changed'))
  })
 },[s?.account_id,desk?.scope])
 const [menu,setMenu]=useState(false)
 const r=desk?.rows.find(x=>x.id===id)
 const user=s?.accounts.find(x=>x.id===s.account_id)
 const reviewer=s?.role==='approver'
 const links=['inbox','approvals','contacts','crm']
 const current=['waiting','done','new'].includes(page)?'inbox':page
 return <>
 <header><div className="bar"><a className="brand" href="#inbox"><Icon name="logo"/>Resolve</a>
 <nav className={menu?'open':''}>{links.map((link,i)=><a href={'#'+link} key={link} className={current===link?'on':''} onClick={()=>setMenu(false)}><Icon name={['inbox','approve','crm','copy'][i]}/>{link==='crm'?'CRM':label(link)}</a>)}</nav>
 <span className="end dim"><span className="demo">Demo workspace · </span><span className={live==='Live'?'status':'offline'}>{live}</span></span>
 <div className="flex enduser"><span title={user?.name} className="avatar">{user?.name.split(' ').map(x=>x[0]).join('')}</span><span className="profile">{user?.name}</span></div>
 <button id="menu" aria-label="Menu" aria-expanded={menu} onClick={()=>setMenu(!menu)}><Icon name="menu"/></button>
 </div></header>
 <main>
 {error&&<div role="alert" className="alert">{error}<button onClick={()=>setGeneration(x=>x+1)}>Refresh workspace</button></div>}
 {!desk&&!error&&<p role="status">Opening your inbox…</p>}
 {desk&&s&&<fieldset disabled={busy}>
 {reviewer&&<div className="alert">Demo approver · {user?.name}<button onClick={()=>run(()=>operator(s))}>Return to operator</button></div>}
 <div hidden={!!id||page==='new'||page==='crm'}><Inbox rows={desk.rows} page={page} open={key=>go(page+'/'+key)} newCase={()=>go('new')}/></div>
 {id&&(r&&detail?.id===id?<Request key={s.account_id+id} row={r} s={s} d={detail.d} page={page} run={run}/>:<p>{r?'Loading request…':'Request unavailable'} <a className="btn" href="#inbox">Back to inbox</a></p>)}
 {page==='crm'&&<><h1>CRM records</h1>{!crm.length&&<p>No records yet · <a href="#inbox">Open inbox</a></p>}{crm.map(x=><div key={x.id} className="rec"><strong>{x.reference} · {label(x.kind)}</strong><p>{x.summary}</p>{x.amount&&<b>{x.amount} {x.currency}</b>}</div>)}</>}
 {page==='new'&&<><a className="plain back" href="#inbox">← Back to inbox</a><form className="panel" onSubmit={e=>{
 e.preventDefault();const form=new FormData(e.currentTarget)
 if(!(form.get('files') as File)?.name)form.delete('files')
 void run(async()=>{const result=await send(s,form);go('inbox/'+result.case_id)},'Request received')
 }}>
 <h2>New request</h2><p>Submit as Anna Reed · Use sample data only</p>
 <label>Message<textarea name="text" maxLength={20000}/></label>
 <label>PDF or text files · Up to 3 files, 10 MB total<input className="field" type="file" name="files" accept=".txt,.pdf" multiple/></label>
 <div className="actions"><button className="primary">Submit request</button></div></form></>}
 <div className="foot"><span>Local demo · No emails are sent</span><button className="plain" onClick={()=>reset.current?.showModal()}><Icon name="reset"/>Reset demo</button></div>
 </fieldset>}
 <dialog ref={reset}><h2>Reset demo?</h2><p>This deletes this workspace and restores the sample requests</p><div className="actions"><button className="primary" onClick={()=>{reset.current?.close();void run(async()=>{await init(true);go('inbox')},'Demo restored')}}>Reset demo</button><button onClick={()=>reset.current?.close()}>Cancel</button></div></dialog>
 <div id="toast" role="status">{busy?'Updating…':notice}</div>
 </main></>
}
createRoot(document.getElementById('root')!).render(<App/>)
