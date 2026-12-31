import type {Session} from './ui'
const key='resolve.r09.en.v2.session'
const root='/api/v1/'
export class Failure extends Error {constructor(public status:number,message:string){super(message)}}
function authorization(){
 const token=localStorage.getItem(key)
 return token?{Authorization:'Bearer '+token}:{} as Record<string,string>
}
export async function api<T=unknown>(path:string,body?:unknown,method=body===undefined?'GET':'POST',extra:Record<string,string>={}):Promise<T>{
 const form=body instanceof FormData
 const resp=await fetch(root+path,{method,headers:{...authorization(),...extra,...(body===undefined||form?{}:{'Content-Type':'application/json'})},body:form?body:JSON.stringify(body)})
 if(!resp.ok)throw new Failure(resp.status,(await resp.json().catch(()=>({}))).message||'Request unavailable')
 return resp.json()
}
export async function init(reset=false){
 if(!reset&&localStorage.getItem(key)){
  try{
   const s=await api<Session>('demo/session')
   if(s.role==='sender')await operator(s)
   return
  }catch(e){if(!(e instanceof Failure&&e.status===401))throw e}
 }
 const session=await api<{access_token:string}>(reset?'desk/reset':'desk/start',{})
 localStorage.setItem(key,session.access_token)
}
export const select=(account_id:string)=>api('demo/account',{account_id},'PUT')
export const operator=(s:Session)=>select(s.accounts.find(a=>a.name==='Iris Chen')!.id)
export async function send(s:Session,form:FormData,sender?:string,id?:string){
 await select(sender||s.accounts.find(a=>a.role==='sender')!.id)
 try{
 const attempt=await api<{key:string}>('intake/attempts'+(id?'?case_id='+id:''),{})
 return await api<{case_id:string}>((id?'cases/'+id:'intake')+'/messages',form,'POST',{'Idempotency-Key':attempt.key})
 }finally{await operator(s)}
}
export async function viewFile(path:string){
 const response=await fetch(root+path,{headers:authorization()})
 if(!response.ok)throw new Error('Document unavailable')
 return URL.createObjectURL(await response.blob())
}
export function listen(start:number,scope:string,refresh:()=>Promise<void>,status:(value:string)=>void,invalidate:()=>void){
 let cursor=start
 const controller=new AbortController()
 const signal=controller.signal
 async function run(){
 while(!signal.aborted){
 try{
 const resp=await fetch(root+'desk/events',{signal,headers:{...authorization(),'Last-Event-ID':String(cursor),'Desk-Scope':scope}})
 if(resp.status===401||resp.status===403){if(!signal.aborted)invalidate();return}
 if(!resp.ok||!resp.body)throw new Error()
 status('Live')
 const reader=resp.body.pipeThrough(new TextDecoderStream()).getReader()
 try{
 let pending=''
 while(!signal.aborted){
 const {done,value}=await reader.read()
 if(done)break
 pending+=value
 const frames=pending.split('\n\n')
 pending=frames.pop()!
 for(const frame of frames){
 if(frame.includes('event: session')){if(!signal.aborted)invalidate();return}
 const id=Number(/^id: (\d+)/m.exec(frame)?.[1])
 if(id>cursor){await refresh();cursor=id}
 }
 }
 }finally{await reader.cancel()}
 }catch{if(signal.aborted)return}
 if(!signal.aborted){status('Reconnecting');await new Promise(r=>setTimeout(r,1500))}
 }
 }
 void run()
 return ()=>controller.abort()
}
