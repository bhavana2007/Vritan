import {patient,allPatients,doctor,doctors,hospital,branch,branches,departments,lab,labs,store,today,timestamp,
  notify,records,orders,rx,visits,pharmacy,inventory,consent} from './store.js'
import {medicineRequest,samples,verify} from './prescriptions.js'

const application={kind:'doctor',role:'doctor',id:2,applicant:'Riya Dev',public_id:'DEMO-DOC-2',
  state:'UNDER_REVIEW',approval:'pending',method:'email',email_status:'verified',phone_status:'verified',
  registered_at:timestamp,submitted_at:timestamp,updated_at:timestamp,actions:{APPROVE:['documents_verified'],REJECT:['incomplete_documents']}}
const audit=[{id:1,event_type:'sample_application_received',entity_id:2,actor_id:2,actor_role:'doctor',
  created_at:timestamp,category:'registration',status:'success'}]
const accounts=[
  ...allPatients.map(person=>({id:person.id,name:person.name,role:'patient',status:'active',verification:'verified'})),
  ...doctors.map(person=>({id:person.id,name:person.name,role:'doctor',status:'active',verification:'verified'})),
  {id:application.id,name:application.applicant,role:'doctor',status:'active',verification:'unverified'},
  ...labs.map(person=>({id:person.id,name:person.name,role:'lab_tech',status:'active',verification:'verified'})),
]
const organizations=[
  ['hospital',hospital],
  ...branches.map(b=>['branch',b]),
  ...labs.map(l=>['laboratory',l]),
  ['pharmacy',{id:14,name:'Cedar Pharmacy'}],
  ['pharmacy',{id:19,name:'Apollo Care Dispensary'}],
].map(([kind,org])=>({kind,id:org.id,name:org.name,status:'APPROVED',actions:{}}))
function logAction(body,id){
  audit.unshift({id:audit.length+1,event_type:body.action,created_at:new Date().toISOString(),entity_id:id,
    actor_id:1,actor_role:'admin',reason:body.reason,category:'governance',status:'success'})
}
const receipts=[]
const drafts=new Map()
const batches=[]
const versions=[]
const panels=[{id:1,test_name:'Complete blood count',name:'Complete blood count'}]
const page=items=>({items,total:items.length,page:1,size:20})
const wrapped=data=>({success:true,data})
const counts=()=>Object.fromEntries(orders.map(o=>[o.status,orders.filter(v=>v.status===o.status).length]))

function government(last,p,body){
  const state='Telangana'
  const district='Hyderabad'
  const example=p.get('scenario')||body.scenario_key||'nipah_449'
  const disease=example.split('_')[0].toUpperCase()
  const total=example==='nipah_449'?449:120
  const summary={confirmed_cases:total,suspected_cases:15,ruled_out_cases:12,
    historical_cases:32,reporting_completeness_pct:95,unknown_geo_cases:0,pending_verification:3}
  const breakdown={...summary,disease_code:disease,disease_name:disease,state,district}
  if(last==='analytics')return {overview:{hospitals:4,appointments:62},regional_infrastructure:[{state,city:district,hospitals:4,branches:6,doctors:18}],
    disease_surveillance:[{condition:disease,cases:total}]}
  if(last==='resources')return {summary:{verified_doctors:18,active_branches:4,lab_orders_demand:16,
    medicine_batches_in_stock:6,medicine_units_on_hand:172},regional_resources:[{state,district,hospitals:4,active_branches:4,
      verified_doctors:18,verified_labs:3,lab_orders_demand:16,verified_pharmacies:3,medicine_units_on_hand:172}]}
  if(last==='load')return {scenario_key:example,message:'Fictional scenario loaded.'}
  return {synthetic_warning:'Fictional surveillance scenario for demonstration only.',summary,
    diseases:[{code:disease,name:disease,notifiable:true}],state_breakdown:[breakdown],district_breakdown:[breakdown],
    mandal_breakdown:[{...breakdown,mandal:'Cedar'}],locality_breakdown:[{...breakdown,locality:'Cedar Park'}],
    facility_contributions:[{...breakdown,facility_name:'Cedar Hospital'}],alerts:[],disease_breakdown:[breakdown],
    progression:{series:[0,1,2,3].map(i=>({...summary,period:today(i-3),confirmed_cases:Math.round(total*(i+1)/4)}))}}
}

export async function stakeholder(path,p,method,body){
  const parts=path.split('/')
  const last=parts.at(-1)
  const write=method!=='GET'
  const match=item=>!p.get('search')||JSON.stringify(item).toLowerCase().includes(p.get('search').trim().toLowerCase())
  const filtered=(key,value)=>!p.get(key)||p.get(key)==='ALL'||p.get(key).toLowerCase()===value?.toLowerCase()
  if(path.startsWith('/api/v1/government/'))return government(last,p,body)
  if(path.startsWith('/api/v1/medicines/'))return wrapped(medicineRequest(path,p,method,body,pharmacy,notify))
  if(path.startsWith('/prescriptions/verify/'))return verify(last,pharmacy)
  if(path==='/admin/governance/dashboard'){
    const doctorAccounts=accounts.filter(a=>a.role==='doctor')
    const verifiedDoctors=doctorAccounts.filter(a=>a.verification==='verified').length
    const unverifiedDoctors=doctorAccounts.filter(a=>a.verification!=='verified').length
    const verifiedStakeholders=accounts.filter(a=>a.verification==='verified').length
    const unverifiedStakeholders=accounts.filter(a=>a.verification!=='verified').length
    return {statistics:{patient_accounts:allPatients.length,patient_profiles:allPatients.length,
      doctors:doctorAccounts.length,verified_doctors:verifiedDoctors,unverified_doctors:unverifiedDoctors,
      hospitals:1,branches:branches.length,pharmacies:3,laboratories:labs.length,
      pending_verifications:application.state==='UNDER_REVIEW'?1:0,appointments:visits.length,
      verified_stakeholders:verifiedStakeholders,unverified_stakeholders:unverifiedStakeholders,
      accounts_not_suspended:accounts.filter(a=>a.status==='active').length,suspended_accounts:accounts.filter(a=>a.status==='suspended').length,
      dispense_receipts:receipts.length,diagnostic_orders:orders.length,
      diagnostic_result_versions:versions.length,medical_records:records.length,audit_events_30_days:audit.length,
      prescriptions:rx.length,active_administrators:1},workflows:{doctor:{[application.state]:1}},recent:audit}
  }
  if(path.startsWith('/admin/')){
    if(last==='accounts')return page(accounts.filter(a=>match(a)&&filtered('role',a.role)&&filtered('status',a.status)&&filtered('verification',a.verification)))
    if(last==='verification')return page(organizations.filter(a=>match(a)&&filtered('kind',a.kind)&&filtered('state',a.status)))
    if(last==='audit')return page(audit.filter(a=>match(a)&&filtered('category',a.category)&&filtered('outcome',a.status)))
    if(last==='integrity')return {report:{measured_at:timestamp,orphan_references:0,missing_hospital_documents:0,
      invalid_medical_pdf_signatures:0,other_unresolved_medical_documents:0,branch_admin_enum_missing:[],backup:'demo_only'}}
    if(last==='status'&&path.includes('/accounts/user/')&&write&&['SUSPEND','REACTIVATE'].includes(body.action)){
      const account=accounts.find(a=>a.id===Number(parts.at(-2)))
      if(!account)throw Error('Select a sample account.')
      account.governance_suspended=body.action==='SUSPEND'
      account.status=account.governance_suspended?'suspended':'active'
      logAction(body,account.id)
      return account
    }
    if(last==='registrations')return page([application].filter(a=>match(a)&&filtered('role',a.role)&&filtered('state',a.state)))
    if(last==='notices')return {notices:[]}
    if(last==='action'&&parts.at(-2)==='2'&&Object.hasOwn(application.actions,body.action)){
      application.state=body.action==='APPROVE'?'APPROVED':'REJECTED'
      application.approval=application.state
      application.actions={}
      const applicantAccount=accounts.find(a=>a.id===application.id&&a.role==='doctor')
      if(applicantAccount){
        applicantAccount.verification=application.state==='APPROVED'?'verified':'unverified'
        if(application.state==='REJECTED')applicantAccount.status='rejected'
      }
      logAction(body,application.id)
      return {message:'Demo review saved in this tab.'}
    }
    if(path.includes('/registrations/'))return {application,documents:[],details:{purpose:'Fictional review only',specialization:'General Medicine'},timeline:[],email_delivery:[]}
    if(!write)return page([])
  }
  if(path==='/doctor/metrics'){
    const trend=[2,4,6,visits.length].map((count,i)=>({period:today(i-3),count}))
    return {patientsSeen:trend,prescriptionTrends:trend,recordUploads:trend,patientGrowth:trend,
      commonDiagnoses:rx.map(r=>({diagnosis:r.diagnosis,count:1})),commonMedicines:rx.flatMap(r=>r.medicines.map(m=>({medicine:m.name,count:1}))),followUpCompletion:80}
  }
  if(path.startsWith('/doctor/patient-by-id/'))return patient
  if(path==='/prescriptions/medicines/search')return samples.map(({id,original:a})=>({id,name:a.ingredient,medicine_name:a.ingredient,strength:a.strength}))
    .filter(m=>m.name.toLowerCase().includes((p.get('q')||'').toLowerCase()))
  if(write&&(path==='/prescriptions'||path==='/prescriptions/finalize')){
    if(consent.status!=='approved'||Date.parse(consent.expires_at)<=Date.now())throw Error('Request patient access first.')
    const id=rx.length+1
    const medicines=(body.medicines||body.items||[]).map(m=>({...m,name:m.medicine_name||m.name,medicine_name:m.medicine_name||m.name}))
    const prescription={id,prescription_id:'SAMPLE-RX-'+id,patient_id:patient.id,patient_name:patient.name,doctor_name:doctor.name,
      diagnosis:body.diagnosis,created_at:new Date().toISOString(),medicines,status:'Issued'}
    rx.unshift(prescription)
    pharmacy.unshift({order_uid:'SAMPLE-RX-'+id,source:'Digital',status:'Verified',
      items:medicines.map((m,i)=>({...m,id:i+1,prescribed:Number(m.quantity)||1,dispensed:0,available:0}))})
    notify('Fictional prescription issued')
    return prescription
  }
  if(path.startsWith('/api/v1/organizations/')){
    if(last==='staff')return wrapped({staff:doctors.map(d=>({...d,department:d.department_name,status:'Active'}))})
    if(path.includes('/monitoring/'))return wrapped(last==='appointment'?{scheduled:visits.length,confirmed:visits.filter(v=>v.status==='Confirmed').length}:
      last==='pharmacy'?{orders:pharmacy.length,receipts:receipts.length}:counts())
    if(last==='laboratories')return wrapped({laboratories:[{...lab,status:'ACTIVE',branch_name:branch.name}]})
    if(last==='metrics'||last==='analytics'){
      const metrics={summary:{branches:branches.length,laboratories:labs.length,pharmacies:3,ai_documents_processed:records.length,
        completed_appointments:visits.filter(v=>v.status==='Completed').length,today_appointments:visits.filter(v=>v.date===today()).length,
        doctors:doctors.length,active_patients:allPatients.length,departments:departments.length,total_appointments:visits.length},
        charts:{appointment_trends:[-6,-5,-4,-3,-2,-1,0].map(i=>({day:today(i),appointments:visits.filter(v=>v.date===today(i)).length})),
        department_workload:departments.map(d=>({...d,department:d.name,patients:1})),
        department_distribution:[],doctor_performance:[]}}
      return wrapped({...metrics,data:metrics})
    }
    if(last==='department'){
      const d=doctors.find(d=>d.id==parts.at(-2))
      const dept=departments.find(dep=>dep.id==body.department_id)
      if(d&&dept){d.department_id=dept.id;d.department_name=dept.name;return wrapped(d)}
    }
    if(last==='departments'&&method==='POST'){
      const dept={...departments[0],...body,id:21+departments.length}
      departments.push(dept)
      return wrapped(dept)
    }
    if(last==='diagnostic-overview')return {laboratories:[lab],items:orders,counts:counts()}
    if(parts.at(-2)==='departments'&&method==='PUT'){
      const dept=departments.find(d=>d.id===Number(last))
      if(dept)return wrapped(Object.assign(dept,body))
    }
    if(last==='patients'){
      const patients=allPatients.map((p,idx)=>({...p,branch_name:branches[idx%branches.length].name,
        latest_appointment_date:visits[0]?.date||today(-idx),
        status:idx===0?(visits[0]?.status||'Confirmed'):(idx%3===0?'Completed':'Confirmed'),
        email:`patient${p.id}@example.invalid`})).filter(match)
      return wrapped({patients,total:patients.length})
    }
    if(last==='appointments'){
      const appointments=visits.filter(v=>match(v)&&filtered('status',v.status)&&(!p.get('branch_id')||v.branch_name===branch.name))
      return wrapped({appointments,total:appointments.length})
    }
    if(!write)return wrapped(({branches,departments,doctors,invitations:[],staff:doctors,
      'medical-records':{records,total:records.length},'DEMO-11':hospital})[last]||[])
  }
  if(path==='/lab/dashboard-stats'){
    const reports=records.filter(r=>r.record_type==='report').map(r=>({...r,patient_name:patient.name}))
    return {total_uploads:reports.length,patients_served:1,today_uploads:reports.length,
      success_rate:100,pending_ai:0,recent_uploads:reports}
  }
  if(path==='/lab/upload-history')return records.filter(r=>r.record_type==='report').map(r=>({...r,patient_name:patient.name}))
  if(path==='/lab/process-report'){
    const r=await store.upload(body.get('file'),'report',body.get('notes'),false,false)
    r.ai_summary=r.ocr_text.slice(0,500)
    drafts.set(r.id,r)
    return r
  }
  if(path.startsWith('/lab/finalize-report/')){
    const r=drafts.get(Number(last))
    if(r){
      r.ai_summary=body.get('ai_summary')
      r.document_type=body.get('document_type')
      records.unshift(r);drafts.delete(r.id);notify('Lab report released')
      return r
    }
  }
  if(path.startsWith('/api/v1/laboratory/')){
    if(last==='branches')return [branch]
    if(last==='laboratory')return []
    if(path.includes('/affiliations/branches/'))return {items:[],laboratories:[lab]}
    if(last==='laboratories')return {items:[lab]}
    if(last==='orders'&&write){
      const order={...orders[0],order_uid:'SAMPLE-LAB-'+(orders.length+1),status:'Ordered',items:body.items||panels,report_url:null}
      orders.unshift(order);return order
    }
    if(last==='queue'||last==='orders')return {items:orders,counts:counts()}
    const order=orders.find(o=>o.order_uid===parts.at(-2))
    if(last==='status'&&order){Object.assign(order,body);return order}
    if(last==='report'&&order){
      const r=await store.upload(body.get('file')||body.get('report'),'report','Lab queue')
      order.status='Completed';order.report_url=r.file_url;notify('Sample report available')
      return order
    }
    if(last==='result-draft'){
      const result={...body,version:versions.length+1,status:'Draft'}
      versions.unshift(result);return result
    }
    if(last==='finalize'&&versions[0]){versions[0].status='Finalized';return versions[0]}
    return {versions,panels,items:[]}
  }
  if(path.startsWith('/api/v1/pharmacy/')){
    if(last==='claim'&&write){
      const result=verify(body.verification_id,pharmacy)
      if(!result.valid)throw Error(result.status)
      return wrapped(pharmacy.find(o=>o.order_uid===result.prescription_reference))
    }
    if(last==='manual'&&write){
      const order={...body,order_uid:'SAMPLE-EXT-'+(pharmacy.length+1),source:'External',status:'Pending',
        items:body.items.map((m,i)=>({...m,id:i+1,name:m.medicine_name,prescribed:m.quantity_prescribed,dispensed:0}))}
      pharmacy.unshift(order)
      return wrapped(order)
    }
    if(last==='queue')return wrapped({items:pharmacy,fulfillment_enabled:true})
    if(last==='batches'){
      if(write)batches.push({...body,id:2+batches.length})
      return wrapped(page([...inventory,...batches]))
    }
    if(last==='receipts')return wrapped(page(receipts.filter(r=>r.order_uid===parts.at(-2))))
    const order=pharmacy.find(o=>o.order_uid===parts.at(-2))
    if(order&&last==='verify'){order.status='Verified';return wrapped(order)}
    if(order&&last==='dispense'){
      const selections=order.items.map(item=>{
        const alt=body.substitutions?.[item.id]
        if(alt&&item.approved_substitution?.request_uid!==alt)throw Error('Review required.')
        const stock=inventory.find(b=>b.medicine_name===(alt?item.approved_substitution.proposed_product_name:item.name))
        const amount=Number(body.quantities[item.id]||0)
        if(!Number.isInteger(amount)||amount<0||amount>Math.min(stock?.quantity||0,item.prescribed-item.dispensed))throw Error('Check quantities.')
        return {item,stock,amount,alt}
      })
      if(!selections.some(s=>s.amount))throw Error('Select a quantity.')
      for(const {item,stock,amount,alt} of selections){
        if(!amount)continue
        item.dispensed+=amount
        stock.quantity-=amount
        stock.available_quantity=stock.quantity
        if(!alt)item.available=stock.quantity
      }
      order.status=order.items.every(i=>i.dispensed===i.prescribed)?'Dispensed':'Partially Dispensed'
      receipts.push({id:receipts.length+1,...order,receipt_uid:'SAMPLE-'+(receipts.length+1),created_at:timestamp,
        batches:selections.filter(s=>s.amount).map(({item,stock,amount})=>({item_id:item.id,batch_id:stock.id,quantity:amount,
          batch_number:stock.batch_number,expires_on:stock.expires_on}))})
      notify('Demo pharmacy order updated')
      return wrapped(order)
    }
  }
  if(!write)return []
}
