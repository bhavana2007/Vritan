import { classify, examples, readDocument, sampleFile } from './documents.js'
import { samples } from './prescriptions.js'
export const timestamp=new Date().toISOString()
export const today=(offset=0)=>new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kolkata',
  year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(Date.now()+offset*86400000))
export const hospital={id:11,organization_id:11,organization_vritan_id:'DEMO-11',name:'Cedar Hospital',
  organization_name:'Cedar Hospital',city:'Hyderabad',state:'Telangana',is_active:true,status:'ACTIVE'}
export const branch={id:12,name:'Main Branch',branch_name:'Main Branch',is_default:true,
  city:hospital.city,is_active:true,status:'ACTIVE',address:'Fictional Health Park, Jubilee Hills'}
export const branches=[
  branch,
  {id:15,name:'North Wing',branch_name:'North Wing',is_default:false,city:hospital.city,is_active:true,status:'ACTIVE',address:'Secunderabad Medical Corridor'},
  {id:16,name:'City Outpatient Center',branch_name:'City Outpatient Center',is_default:false,city:hospital.city,is_active:true,status:'ACTIVE',address:'Madhapur Health Hub'},
]
export const lab={id:13,name:'Cedar Diagnostics',full_name:'Nila Roy',email:'lab@example.invalid',
  employee_id:'SAMPLE-13',laboratory_license:'SAMPLE-LAB-13',laboratory_address:'Fictional Health Park',
  license_number:'SAMPLE-LAB-13',address:'Fictional Health Park',lab_name:'Cedar Diagnostics',laboratory_name:'Cedar Diagnostics',city:hospital.city}
export const labs=[
  lab,
  {id:17,name:'Deccan Molecular Labs',full_name:'Raghavendra Rao',email:'deccan-lab@example.invalid',employee_id:'SAMPLE-17',laboratory_license:'SAMPLE-LAB-17',laboratory_address:'Secunderabad Medical Corridor',license_number:'SAMPLE-LAB-17',address:'Secunderabad Medical Corridor',lab_name:'Deccan Molecular Labs',laboratory_name:'Deccan Molecular Labs',city:hospital.city},
  {id:18,name:'Metro Pathology Center',full_name:'Anjali Menon',email:'metro-lab@example.invalid',employee_id:'SAMPLE-18',laboratory_license:'SAMPLE-LAB-18',laboratory_address:'Madhapur Health Hub',license_number:'SAMPLE-LAB-18',address:'Madhapur Health Hub',lab_name:'Metro Pathology Center',laboratory_name:'Metro Pathology Center',city:hospital.city},
]
export const patient={id:1,uid:'VRN-001042',patient_uid:'VRN-001042',full_name:'Asha Rao',patient_name:'Asha Rao',
  name:'Asha Rao',mobile:'0000000000',gender:'Female',date_of_birth:'1992-08-03',age:34,blood_group:'O+',
  created_at:timestamp,relationship:'Self',city:hospital.city,state:hospital.state,address:'Cedar Park · Demo district'}
export const extraPatients=[
  ['VRN-001043','Vikram Nair','Male',41,'B+'],
  ['VRN-001044','Meera Krishnan','Female',29,'A+'],
  ['VRN-001045','Rohan Kulkarni','Male',52,'AB+'],
  ['VRN-001046','Ananya Sharma','Female',26,'O-'],
  ['VRN-001047','Karthik Reddy','Male',38,'A-'],
  ['VRN-001048','Sneha Iyer','Female',45,'B-'],
  ['VRN-001049','Siddharth Verma','Male',31,'O+'],
  ['VRN-001050','Priya Menon','Female',60,'A+'],
  ['VRN-001051','Arjun Deshmukh','Male',47,'B+'],
  ['VRN-001052','Divya Joshi','Female',33,'AB-'],
  ['VRN-001053','Nikhil Gupta','Male',24,'O+'],
  ['VRN-001054','Kavya Bhat','Female',39,'A+'],
  ['VRN-001055','Rahul Chatterjee','Male',56,'B+'],
  ['VRN-001056','Pooja Hegde','Female',28,'O+'],
].map(([uid,full_name,gender,age,blood_group],i)=>({
  id:200+i,uid,patient_uid:uid,full_name,patient_name:full_name,name:full_name,
  mobile:'90000000'+String(i+10),gender,date_of_birth:`${2026-age}-05-14`,age,blood_group,
  created_at:timestamp,relationship:'Self',city:hospital.city,state:hospital.state,
  address:`Sector ${i+2} · Demo district`,
}))
export const allPatients=[patient,...extraPatients]
export const departments=['Cardiology','General Medicine','Pediatrics','Orthopedics','Neurology','Dermatology','Pulmonology'].map((name,i)=>({id:21+i,branch_id:12,
  name,department_name:name,branch_name:branches[i%branches.length].name,is_active:true,status:'ACTIVE'}))
export const doctors=[
  'Mira Sen','Arun Das','Kavita Iyer','Suresh Menon','Deepak Verma','Neha Kapoor',
  'Rajesh Nair','Pooja Kulkarni','Harish Reddy','Sunita Joshi','Amitabh Roy','Lakshmi Rao',
].map((name,i)=>{
  const dept=departments[i%departments.length]
  const br=branches[i%branches.length]
  return {id:31+i,user_id:31+i,doctor_id:31+i,
    full_name:name,name,doctor_name:name,specialization:dept.name,department_name:dept.name,
    department_id:dept.id,branch_id:br.id,branch_name:br.name,qualification:i%2===0?'MD':'MBBS, MS',
    years_of_experience:6+(i%12),clinic_name:i<2?'Cedar Clinic':`${br.name} Clinic`,
    consultation_fee:450+(i%4)*150,role:'doctor',status:'ACTIVE',is_active:true,
    email:'clinician'+i+'@example.invalid',city:hospital.city,practice_locations:[],
    rating:Number((4.6+(i%4)*0.1).toFixed(1))}
})
export const doctor=doctors[0]
export const consent={id:1,doctor_name:doctor.name,hospital:hospital.name,status:'approved',created_at:timestamp,
  expires_at:new Date(Date.now()+3600000).toISOString()}
export const slots=['09:30 AM','10:00 AM','11:30 AM','02:00 PM','04:30 PM','06:00 PM']
const files=new Map()
let seq=100
export const records=examples.map(([kind,title,body],i)=>{
  files.set(i+2,()=>sampleFile(kind))
  return {...classify(i+2,kind,title+'.png',title+'\nPatient: Asha Rao\nDoctor: Mira Sen\n'+body),
    verification_status:'verified',ai_summary:body}
})
export const visits=[]
export const rx=samples.map(({id,ref,recordId,diagnosis,original:a,days})=>{
  const clinician=doctors[(id-1)%2].name
  const date=new Date(Date.now()-days*86400000).toISOString()
  const text=['Diagnosis: '+diagnosis,a.ingredient+' '+a.strength,a.product_name+' · 10 tablets',ref+' · '+today(-days)].join('\n')
  files.set(recordId,()=>sampleFile(ref))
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
export function notify(message,{eventKey,type='info'}={}){
  const key=eventKey||message
  if(notices.some(n=>n.event_key===key||(eventKey==null&&!n.is_read&&n.message===message)))return null
  const item={id:++seq,event_key:key,type,title:message,message,created_at:new Date().toISOString(),is_read:false}
  notices.unshift(item)
  return item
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
  const facilityName=type==='Hospital'?hospital.name:(d.clinic_name||hospital.name)
  const facilityBranch=type==='Hospital'?(d.branch_name||branch.name):'Outpatient Wing'
  const fullAddress=`${branch.address}, ${hospital.city}, ${hospital.state}`
  const mapQuery=encodeURIComponent(`${facilityName} ${hospital.city}`)
  const visit={id,appointment_uid:'DEMO-'+id,patient_id:patient.id,patient_uid:patient.uid,patient_name:patient.name,
    patient:patient.name,doctor_id:d.id,doctor_name:d.name,doctor:d.name,department_name:d.department_name,
    hospital_name:facilityName,branch_name:type==='Hospital'?facilityBranch:null,
    appointment_type:type,date,time,start_time:time,status:'Confirmed',token:'T-'+id,token_number:id,
    can_start:true,can_cancel:true,created_at:new Date().toISOString(),
    location:{
      location_name:facilityName,
      branch_name:facilityBranch,
      department_name:d.department_name,
      full_address:fullAddress,
      landmark:'Opposite Central Health Park',
      location_verified:true,
      location_verification_status:'VERIFIED',
      view_url:`https://www.google.com/maps/search/?api=1&query=${mapQuery}`,
      directions_url:`https://www.google.com/maps/dir/?api=1&destination=${mapQuery}`,
      navigate_url:`https://www.google.com/maps/dir/?api=1&destination=${mapQuery}`,
    }}
  visits.unshift(visit)
  notify('Demo visit confirmed with Dr '+d.name+' on '+date+' at '+time,{
    eventKey:`appointment-confirmed:${d.id}:${date}:${time}`,
    type:'appointment',
  })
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
  hasFile(id){return files.has(Number(id))},
  remove(id){
    const index=records.findIndex(r=>r.id==id)
    if(index>=0) records.splice(index,1)
    files.delete(Number(id))
  },
}
