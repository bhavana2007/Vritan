import { classify, examples, readDocument, sampleFile } from './documents.js'
import { samples } from './prescriptions.js'
export const timestamp=new Date().toISOString()
export const today=(offset=0)=>new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kolkata',
  year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(Date.now()+offset*86400000))
export const hospital={id:11,organization_id:11,organization_vritan_id:'DEMO-11',name:'Cedar Hospital',
  organization_name:'Cedar Hospital',city:'Hyderabad',state:'Telangana',is_active:true,status:'ACTIVE'}
export const branch={id:12,name:'Main Branch',branch_name:'Main Branch',is_default:true,
  city:hospital.city,is_active:true,status:'ACTIVE',address:'Fictional Health Park'}
export const lab={id:13,name:'Cedar Diagnostics',full_name:'Nila Roy',email:'lab@example.invalid',
  employee_id:'SAMPLE-13',laboratory_license:'SAMPLE-LAB-13',laboratory_address:'Fictional Health Park',
  license_number:'SAMPLE-LAB-13',address:'Fictional Health Park',lab_name:'Cedar Diagnostics',laboratory_name:'Cedar Diagnostics',city:hospital.city}
export const patient={id:1,uid:'VRN-001042',patient_uid:'VRN-001042',full_name:'Asha Rao',patient_name:'Asha Rao',
  name:'Asha Rao',mobile:'0000000000',gender:'Female',date_of_birth:'1992-08-03',age:34,blood_group:'O+',
  created_at:timestamp,relationship:'Self',city:hospital.city,state:hospital.state,address:'Cedar Park · Demo district'}
export const departments=['Cardiology','General Medicine'].map((name,i)=>({id:21+i,branch_id:12,
  name,department_name:name,branch_name:branch.name,is_active:true,status:'ACTIVE'}))
export const doctors=['Mira Sen','Arun Das'].map((name,i)=>({id:31+i,user_id:31+i,doctor_id:31+i,
  full_name:name,name,doctor_name:name,specialization:departments[i].name,department_name:departments[i].name,
  department_id:21+i,branch_id:12,branch_name:branch.name,qualification:'MD',years_of_experience:8,
  clinic_name:'Cedar Clinic',consultation_fee:500,role:'doctor',status:'ACTIVE',is_active:true,
  email:'clinician'+i+'@example.invalid',city:hospital.city,practice_locations:[],rating:4.8}))
export const doctor=doctors[0]
export const consent={id:1,doctor_name:doctor.name,hospital:hospital.name,status:'approved',created_at:timestamp,
  expires_at:new Date(Date.now()+3600000).toISOString()}
export const slots=['09:30 AM','10:00 AM','11:30 AM','02:00 PM','04:30 PM','06:00 PM']
const files=new Map()
let seq=100
export const records=examples.map(([kind,title,body],i)=>{
  files.set(i+2,()=>sampleFile(title,body))
  return {...classify(i+2,kind,title+'.png',title+'\nPatient: Asha Rao\nDoctor: Mira Sen\n'+body),
    verification_status:'verified',ai_summary:body}
})
export const visits=[]
export const rx=samples.map(({id,ref,recordId,diagnosis,original:a,days})=>{
  const clinician=doctors[(id-1)%2].name
  const date=new Date(Date.now()-days*86400000).toISOString()
  const text=['Diagnosis: '+diagnosis,a.ingredient+' '+a.strength,a.product_name+' · 10 tablets',ref+' · '+today(-days)].join('\n')
  files.set(recordId,()=>sampleFile('Prescription',text,clinician))
  const record=classify(recordId,'prescription',ref+'.png','Prescription\nPatient: Asha Rao\nDoctor: '+clinician+'\n'+text)
  records.push({...record,uploaded_at:date,prescription_id:ref,prescription_issue_date:today(-days)})
  return {id,prescription_id:ref,patient_id:1,patient_name:patient.name,patient_uid:patient.uid,
    doctor_name:clinician,organization_name:'Cedar Clinic',diagnosis,created_at:date,status:'ACTIVE',
    medicines:[{medicine_name:a.ingredient,name:a.ingredient,dosage:a.strength,strength:a.strength,quantity:a.pack_size}]}
})
records.sort((a,b)=>b.uploaded_at.localeCompare(a.uploaded_at))
export const orders=[{order_uid:'SAMPLE-LAB-1',laboratory:lab.name,patient_name:patient.name,patient_reference:patient.uid,
  priority:'Routine',created_at:timestamp,items:[{test_name:'Complete blood count'}],status:'Ordered'}]
export const pharmacy=rx.map(r=>({order_uid:r.prescription_id,source:'Digital',status:'Verified',items:[
  {...r.medicines[0],id:1,prescribed:10,dispensed:0,available:40}]}))
export const inventory=samples.flatMap(({id,original:a,candidate:b})=>[a,b].map((product,i)=>({
  id:i?b.product_id:id,medicine_name:i?b.product_name:a.ingredient,product_name:product.product_name,
  batch_number:'DEMO-'+(i?b.product_id:id),strength:a.strength,
  quantity:40,expiry_date:today(365),expires_on:today(365),available_quantity:40})))
export const notices=[]
export function notify(message){
  notices.unshift({id:++seq,title:message,message,created_at:new Date().toISOString(),is_read:false})
}
export function available(id,date,time){
  return !visits.some(v=>v.doctor_id==id&&v.date===date&&v.time===time&&v.status!=='Cancelled')
}
export function book(input){
  const {date,time}=input
  const d=doctors.find(d=>d.id==input.doctor_id)
  if(!d||!date||!slots.includes(time)||!available(d.id,date,time))throw Error('Please choose an available slot.')
  const id=++seq
  const type=input.appointment_type||'Telemedicine'
  const visit={id,appointment_uid:'DEMO-'+id,patient_id:patient.id,patient_uid:patient.uid,patient_name:patient.name,
    patient:patient.name,doctor_id:d.id,doctor_name:d.name,doctor:d.name,department_name:d.department_name,
    hospital_name:type==='Hospital'?hospital.name:d.clinic_name,branch_name:type==='Hospital'?branch.name:null,
    appointment_type:type,date,time,start_time:time,status:'Confirmed',token:'T-'+id,token_number:id,
    can_start:true,can_cancel:true,created_at:new Date().toISOString()}
  visits.unshift(visit)
  notify('Demo visit confirmed with Dr '+d.name+' on '+date+' at '+time)
  return visit
}
export const store={
  async upload(file,kind,notes='',manual=false,publish=true){
    if(!file||!['image/png','image/jpeg','image/webp','application/pdf'].includes(file.type)||file.size>10485760)
      throw Error('Select a fictional PDF, PNG, JPEG or WebP up to 10 MB.')
    const id=++seq
    const text=manual?'':await readDocument(file).catch(()=>'')
    const r=classify(id,kind,file.name,text.slice(0,40000),notes,manual)
    files.set(id,()=>file)
    if(publish)records.unshift(r)
    return r
  },
  file(id){return files.get(Number(id))?.()},
  remove(id){
    const index=records.findIndex(r=>r.id==id)
    if(index>=0) records.splice(index,1)
    files.delete(Number(id))
  },
}
