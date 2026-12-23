import {patient,allPatients,doctor,doctors,hospital,branch,branches,departments,lab,labs,consent,store,
  today,notices,records,rx,visits,slots,available,book} from './store.js'
import {summarize,searchRecords,classify,readDocument,sampleFile} from './documents.js'
import {stakeholder} from './stakeholders.js'
export { DemoVoice as WebSocket } from './voice.js'

function memoryStorage(){
  const map=new Map()
  return {getItem:key=>map.get(key)??null,setItem:(k,v)=>map.set(k,String(v)),
    removeItem:key=>map.delete(key),clear:()=>map.clear()}
}
export const localStorage=memoryStorage()
export const sessionStorage=memoryStorage()
const reports=new Map()
const schedule={independent:true,branches:[branch],slot_duration_minutes:30,
  availability:[1,2,3,4,5].map(day_of_week=>({day_of_week,start_time:'09:00',end_time:'18:30'}))}
const exceptions=[]
const matches=(item,q)=>!q||JSON.stringify(item).toLowerCase().includes(q.trim().toLowerCase())
function route(path,p,method,body){
  const parts=path.split('/')
  const last=parts.at(-1)
  const query=p.get('query')||p.get('q')||p.get('search')
  const approved=consent.status==='approved'&&Date.parse(consent.expires_at)>Date.now()
  const write=method!=='GET'
  if(path.startsWith('/demo-files/'))return store.file(last)
  if(path==='/organizations/11/branches')return {data:{data:branches}}
  if(path==='/organizations/11/pharmacies')return {data:{data:{pharmacies:[
    {id:14,name:'Cedar Pharmacy',license_number:'SAMPLE-PH-14',email:'pharmacy@example.invalid',phone:'0000000000',status:'ACTIVE'},
    {id:19,name:'Apollo Care Dispensary',license_number:'SAMPLE-PH-19',email:'apollo-rx@example.invalid',phone:'9000000019',status:'ACTIVE'},
    {id:20,name:'MedPlus Health Hub',license_number:'SAMPLE-PH-20',email:'medplus-rx@example.invalid',phone:'9000000020',status:'ACTIVE'},
  ]}}}
  if(path==='/organizations/11/metrics')return stakeholder('/api/v1/organizations/11/metrics',p,method,body)
  if(path==='/patient/me'||path.startsWith('/lab/patient/'))return patient
  if(path==='/patient/dashboard-summary')return {upcoming_appointment:visits.find(v=>v.can_cancel),latest_prescription:rx[0],recent_record:records[0]}
  if(path==='/patient/access-requests')return [consent]
  if(path.startsWith('/patient/access-requests/')){
    consent.status={approve:'approved',deny:'denied',revoke:'revoked'}[last]||consent.status
    if(last==='approve')consent.expires_at=new Date(Date.now()+3600000).toISOString()
    return consent
  }
  if(path.startsWith('/doctor/request-access/')){
    consent.status='pending'
    return {message:'Request sent to the demo patient.'}
  }
  if(path.includes('notifications')){
    if(write){
      if(last==='read-all'){
        notices.forEach(item=>{item.is_read=true})
      }else if(last==='read'){
        const targetId=Number(parts.at(-2))
        const target=notices.find(item=>item.id===targetId)
        if(target)target.is_read=true
      }else{
        notices.forEach(item=>{item.is_read=true})
      }
    }
    const unread=notices.filter(n=>!n.is_read)
    if(path==='/notifications/unread'){
      return {data:{count:unread.length,latest:unread.slice(0,5)}}
    }
    if(path==='/notifications'){
      return {data:{items:notices.map(n=>({...n,notification_uid:String(n.id),read_at:n.is_read?n.created_at:null}))}}
    }
    return last==='unread-count'?{count:unread.length}:notices
  }
  if(path==='/patient/records')return searchRecords(records,p)
  if(path==='/records/upload'){
    return store.upload(body.get('file'),body.get('record_type'),body.get('notes'),
      body.get('save_without_extraction')==='true')
  }
  if(path.startsWith('/records/')){
    if(method==='DELETE'){store.remove(last);return {}}
    const record=records.find(r=>r.id==parts[2])
    if(record&&last==='retry-extraction')return readDocument(store.file(record.id)).then(text=>
      Object.assign(record,classify(record.id,record.record_type,record.original_filename,text,record.notes)))
    if(record&&last==='extraction-review'){
      if(body.medicines)record.detected_medicines=body.medicines
      record.prescription_issue_date=body.prescription_issue_date
      record.consultation_date=body.consultation_date
      record.patient_confirmed=true
      return record
    }
  }
  if(path==='/patient/prescriptions'||path==='/prescriptions/doctor/my-prescriptions')
    return rx.filter(r=>matches(r,query)&&(!p.get('status')||p.get('status').toUpperCase()===r.status))
  if(path.startsWith('/prescriptions/')&&last==='view'){
    const r=rx.find(r=>r.prescription_id===parts[2])
    if(r)return sampleFile('Prescription',[r.prescription_id,r.diagnosis,...r.medicines.map(m=>m.name+' '+m.dosage)].join('\n'),r.doctor_name)
  }
  if(path==='/lab/me')return lab
  if(write&&['/profile/lab-tech','/profile/patient','/doctor/me'].includes(path)){
    const target=path==='/profile/lab-tech'?lab:path==='/profile/patient'?patient:doctor
    for(const [key,value] of Object.entries(body)){
      if(typeof value==='string'&&/^(address|city|phone|state|district|mandal|municipality|ward|country|blood_group|emergency_contact|clinic_[a-z_]+)$/.test(key))target[key]=value
    }
    return target
  }
  if(path==='/doctor/patient-search'||path==='/lab/patient-search')return allPatients.filter(item=>matches(item,query))
  if(path==='/doctor/patients/approved')return approved?allPatients:[]
  if(path==='/doctor/patients/pending-requests')return consent.status==='pending'?[patient]:[]
  if(path.startsWith('/doctor/patient/')){
    const matchedPatient=allPatients.find(item=>[item.uid,String(item.id)].includes(parts[3]))
    if(!matchedPatient)throw Error('Select a valid sample patient.')
    if(last==='access-status')return consent.status==='approved'&&Date.parse(consent.expires_at)<=Date.now()?{...consent,status:'expired'}:consent
    if(parts.length===4)return matchedPatient
    if(!approved)throw Error('Demo patient consent required.')
    if(last==='full-record')return matchedPatient
    if(last==='ai-summary')return summarize(records,body.prompt)
    if(last==='records'||last==='medical-records')return searchRecords(records,p)
    if(last==='prescriptions')return rx
  }
  if(path==='/doctor/profile'||path==='/doctor/me')return doctor
  if(path==='/doctor/dashboard-stats')return {today_appointments:visits.filter(v=>v.date===today()).length,
    waiting_queue:visits.filter(v=>v.status==='Waiting').length,pending_access_requests:Number(consent.status==='pending'),
    total_patients:approved?allPatients.length:0,active_consultations:visits.filter(v=>v.status==='In Progress').length,
    prescriptions_today:rx.filter(r=>r.created_at.slice(0,10)===new Date().toISOString().slice(0,10)).length}
  if(path==='/doctor/recent-activity')return notices.map(n=>({...n,description:n.message,timestamp:n.created_at}))
  if(path.startsWith('/api/v1/doctor-schedule/')){
    if(path.includes('/exceptions')){
      if(method==='POST')exceptions.push({...body,id:exceptions.length+1})
      if(method==='DELETE')return exceptions.splice(exceptions.findIndex(x=>x.id==last),1)
      return exceptions
    }
    if(write)Object.assign(schedule,body)
    return schedule
  }
  if(path.startsWith('/api/v1/locations/')){
    const items=({doctors,hospitals:[{...hospital,branches}],laboratories:labs,pharmacies:[
      {id:3,name:'Cedar Pharmacy'},{id:19,name:'Apollo Care Dispensary'},{id:20,name:'MedPlus Health Hub'},
    ]}[last]||[])
      .filter(item=>matches(item,query))
    return {items,total:items.length,data:{items,total:items.length}}
  }
  if(path==='/patient/appointments'||path.endsWith('/my-appointments'))return visits
  if(path.startsWith('/patient/appointments/')){
    if(last==='organizations')return [hospital]
    if(last==='branches')return branches
    if(last==='departments')return departments
    if(last==='doctors')return doctors.filter(d=>d.department_id==parts.at(-2))
    if(last.endsWith('-doctors'))return doctors
    if(path.includes('/by-user/'))return doctors.find(d=>d.id==last)
    if(last==='discover')return {items:doctors,total:doctors.length}
    const v=visits.find(v=>[v.appointment_uid,String(v.id)].includes(parts.at(-2)))
    if(v&&last==='cancel'){v.status='Cancelled';v.can_cancel=false;v.can_start=false;return v}
    if(v&&last==='reschedule'){
      const time=body.time||body.start_time||body.new_time
      const date=body.date||body.new_date
      if(!date||!time||!available(v.doctor_id,date,time))throw Error('Choose an available time.')
      return Object.assign(v,{time,start_time:time,date,status:'Rescheduled'})
    }
  }
  if(path.startsWith('/api/v1/appointments/')){
    if(last==='slots')return slots.map((time,i)=>({id:i+1,time,available:available(p.get('doctor_id'),p.get('date'),time)}))
    if(last==='lock')return {slot_id:slots.indexOf(body.start_time)+1}
    if(last==='book')return book(body)
    const uid=parts.at(-2)
    const v=visits.find(item=>item.appointment_uid===uid||item.id==uid)
    if(v&&last==='start'){v.status='In Progress';v.can_cancel=false;return v}
    if(v&&last==='complete'){v.status='Completed';v.can_start=false;reports.set(uid,body);return v}
    if(last==='consultation-report'){
      if(write)reports.set(uid,body)
      return reports.get(uid)||{}
    }
  }
  return stakeholder(path,p,method,body)
}

// There is intentionally no network fallback. Even a new API call introduced
// in a shared component can only reach this tab's memory.
export async function fetch(url,options={}){
  options.signal?.throwIfAborted()
  // Only the bundled public map layers may use the browser transport.
  if(/^\/showcase\/geo\/india-adm[123]\.geojson$/.test(url)){
    return globalThis.fetch(url.slice('/showcase'.length),{credentials:'omit',signal:options.signal})
  }
  try{
    const {pathname,searchParams}=new URL(url,'https://demo.invalid')
    const method=options.method||'GET'
    const body=typeof options.body==='string'?JSON.parse(options.body):options.body||{}
    const result=await route(pathname,searchParams,method,body)
    if(result instanceof Blob)return new Response(result)
    if(result===undefined)throw Error('This action is unavailable in the public demo.')
    return Response.json(result)
  }catch(error){
    return Response.json({detail:error.message||'Unable to perform this demo action.'},{status:422})
  }
}
