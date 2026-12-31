const paths:Record<string,string>={
inbox:'M3 13l3-9h12l3 9v7H3z M3 13h5l2 3h4l2-3h5',
check:'M5 12l5 5L20 6',approve:'M9 11l3 3 8-9M20 12v8H4V4h11',
crm:'M4 20v-2a6 5 0 0 1 12 0v2 M14 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0 M17 4q6 3 0 7m1 3q4 1 3 6',
arrow:'M4 12h16m-6-6 6 6-6 6',back:'M20 12H4m6-6-6 6 6 6',next:'M9 6l6 6-6 6',
search:'M18 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0M16 16l5 5',
filter:'M3 7h4m4 0h10M3 17h10m4 0h4M7 5h4v4H7zM13 15h4v4h-4z',
reset:'M4 10a8 8 0 1 1 2 8M4 4v6h6',menu:'M3 6h18M3 12h18M3 18h18',
info:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 11v5m0-9v.5',
clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
mail:'M3 5h18v14H3zM3 6l9 7 9-7',copy:'M9 9h11v12H9zM5 15H3V3h11v2',
amount:'M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h4',
calendar:'M3 5h18v16H3zM7 3v4m10-4v4M3 10h18',
logo:'M3 12l6 6L21 5M3 5l5 5 5-5'}

export function Icon({name}:{name:string}){
return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={name==='logo'?3.6:1.65} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name]||paths.info}/></svg>
}
export type Fact={field:string,value:string,source_id:string,quote:string,start:number,end:number,edited_by?:string}
export type Analysis={revision:number,route:string,fields:Fact[],issues:string[],missing:string[],requires_operator:boolean,edited_by?:string}
export type CaseRow={id:string,number:string,title:string,sender:string,sender_id:string,team:string|null,queue:string,state:string,received_at:string,owner:string|null,risk:string,task:string,due_at:string,possible_duplicate:boolean,waiting:boolean,analysis:Analysis|null}
export type Profile={role:string,name:string,id:string}
export type Session={accounts:Profile[],role:string,account_id:string}
export type Desk={rows:CaseRow[],session:Session,cursor:number,scope:string}
export type Draft={payload_hash:string,review_reasons:string[],payload:{fields:Record<string,string>,action_type:string,reply:string,knowledge?:{status:string}},status:string}
export type Approval={id:string,revision:number,status:string,payload_hash:string,draft:Draft|null,events:{kind:string,reason:string|null}[],action:{state:string,external_id:string|null}|null,verification:{reference:string,status:string}|null,available_until:string}
export type Detail={run_id:string|null,analysis:Analysis|null,state:string,approval:Approval|null,question:{body:string}|null,messages:{id:string,original:string,attachments:{id:string,filename:string,normalized:string,media_type:string,parse_status:string}[]}[],revisions:{revision:number,result:Analysis,created_at:string}[]}
export type Crm={id:string,reference:string,summary:string,kind:string,amount:string|null,currency:string|null}
export const label=(s:string)=>s.replaceAll('_',' ').replace(/^./,x=>x.toUpperCase())
export function show(r:CaseRow):CaseRow{
const a=r.analysis, missing=a?.missing[0], invoice=a?.fields.find(f=>f.field==='invoice_number')?.value
const title=({'R-101':'Online store launch','R-102':'Invoice 8041','R-103':'Excel export error','R-104':'Store proposal','R-105':'Duplicate invoice'} as Record<string,string>)[r.number] || (invoice?'Invoice '+invoice:(a?.fields.find(f=>['product','service'].includes(f.field))?.value||r.team||'Request')+' · '+r.number)
const task=r.waiting?'Waiting for '+r.sender.split(' ')[0]:r.state==='reconciliation_required'?'Verify the CRM result':r.state==='awaiting_approval'?'Review for approval':r.state==='failed'?'Review failure':r.state==='completed'?'View CRM result':r.state==='rejected'?'Review rejection':r.state==='expired'?'Start a new revision':!a?'Analyze request':r.possible_duplicate?'Check possible duplicate':missing==='year'?'Confirm the launch year':missing==='version'?'Ask for the app version':a.requires_operator?'Review missing details':a.edited_by?'Review saved changes':invoice?'Check the invoice total':'Review request'
return {...r,title,task}
}
