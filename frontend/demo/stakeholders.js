import {patient,doctor,doctors,hospital,branch,departments,lab,store,today,timestamp,
  notify,records,orders,rx,visits,pharmacy,inventory,consent} from './store.js'

const application={kind:'doctor',role:'doctor',id:2,applicant:'Riya Dev',public_id:'DEMO-DOC-2',
  state:'UNDER_REVIEW',approval:'pending',method:'email',email_status:'verified',phone_status:'verified',
  registered_at:timestamp,submitted_at:timestamp,updated_at:timestamp,actions:{APPROVE:['documents_verified'],REJECT:['incomplete_documents']}}
const audit=[]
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
  if(last==='analytics')return {overview:{hospitals:4,appointments:62},regional_infrastructure:[{state,hospitals:4,doctors:18}],
    disease_surveillance:[{condition:disease,cases:total}]}
  if(last==='resources')return {summary:{verified_doctors:18,active_branches:4,lab_orders_demand:16,
    medicine_batches_in_stock:6,medicine_units_on_hand:172},regions:[]}
  if(last==='load')return {scenario_key:example,message:'Fictional scenario loaded.'}
  return {synthetic_warning:'Fictional surveillance scenario for demonstration only.',summary,
    diseases:[{code:disease,name:disease,notifiable:true}],state_breakdown:[breakdown],district_breakdown:[breakdown],
    mandal_breakdown:[],locality_breakdown:[],alerts:[],disease_breakdown:[breakdown],
    progression:{series:[0,1,2,3].map(i=>({...summary,period:today(i-3),confirmed_cases:Math.round(total*(i+1)/4)}))}}
}

export async function stakeholder(path,p,method,body){
  const parts=path.split('/')
  const last=parts.at(-1)
  const write=method!=='GET'
  if(path.startsWith('/api/v1/government/'))return government(last,p,body)
  if(path==='/admin/governance/dashboard')return {statistics:{patient_accounts:1,patient_profiles:1,
    doctors:2,verified_doctors:2,hospitals:1,branches:1,pharmacies:1,laboratories:1,
    pending_verifications:application.state==='UNDER_REVIEW'?1:0,appointments:visits.length,
    prescriptions:rx.length,active_administrators:1},workflows:{doctor:{[application.state]:1}},recent:audit}
  if(path.startsWith('/admin/')){
    if(last==='registrations')return page([application].filter(a=>!p.get('search')||a.applicant.toLowerCase().includes(p.get('search').toLowerCase())))
    if(last==='notices')return {notices:[]}
    if(path.includes('/registrations/'))return {application,documents:[],details:{purpose:'Fictional review only'},timeline:[],email_delivery:[]}
    if(last==='action'&&parts.at(-2)==='2'&&Object.hasOwn(application.actions,body.action)){
      application.state=body.action==='APPROVE'?'APPROVED':'REJECTED'
      application.approval=application.state
      application.actions={}
      return {message:'Demo review saved in this tab.'}
    }
    if(!write)return page([])
  }
  if(path==='/doctor/metrics'){
    const trend=[2,4,6,visits.length].map((count,i)=>({period:today(i-3),count}))
    return {patientsSeen:trend,prescriptionTrends:trend,recordUploads:trend,patientGrowth:trend,
      commonDiagnoses:[{diagnosis:'Hypertension',count:1}],commonMedicines:[{medicine:'Amlodipine',count:1}],followUpCompletion:80}
  }
  if(path.startsWith('/doctor/patient-by-id/'))return patient
  if(path==='/prescriptions/medicines/search')return [{id:1,name:'Amlodipine',medicine_name:'Amlodipine',strength:'5 mg'}]
  if(write&&(path==='/prescriptions'||path==='/prescriptions/finalize')){
    if(consent.status!=='approved')throw Error('Request patient access first.')
    const id=rx.length+1
    const medicines=(body.medicines||body.items||[]).map(m=>({...m,name:m.medicine_name||m.name,medicine_name:m.medicine_name||m.name}))
    const prescription={id,prescription_id:id,patient_name:patient.name,doctor_name:doctor.name,
      diagnosis:body.diagnosis,created_at:new Date().toISOString(),medicines,status:'Issued'}
    rx.unshift(prescription)
    pharmacy.unshift({order_uid:'SAMPLE-RX-'+id,source:'Digital',status:'Verified',
      items:medicines.map((m,i)=>({...m,id:i+1,prescribed:Number(m.quantity)||1,dispensed:0,available:20}))})
    notify('Fictional prescription issued')
    return prescription
  }
  if(path.startsWith('/api/v1/organizations/')){
    if(last==='metrics'||last==='analytics'){
      const metrics={summary:{branches:1,laboratories:1,pharmacies:1,ai_documents_processed:records.length,
        completed_appointments:visits.filter(v=>v.status==='Completed').length,today_appointments:visits.filter(v=>v.date===today()).length,
        doctors:doctors.length,active_patients:1,departments:departments.length,total_appointments:visits.length},
        charts:{appointment_trends:[-2,-1,0,1].map(i=>({day:today(i),appointments:visits.filter(v=>v.date===today(i)).length})),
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
    if(last==='diagnostic-overview')return wrapped({laboratories:[lab],items:orders,counts:counts()})
    if(last==='patients')return wrapped({patients:[patient],total:1})
    if(last==='appointments')return wrapped({appointments:visits,total:visits.length})
    if(!write)return wrapped(({branches:[branch],departments,doctors,invitations:[],staff:doctors,
      'medical-records':{records,total:records.length},'DEMO-11':hospital})[last]||[])
  }
  if(path==='/lab/dashboard-stats')return {total_uploads:records.length,patients_served:1,today_uploads:records.length,
    success_rate:100,pending_ai:0,recent_uploads:[]}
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
  if(path.includes('alternative')||path.includes('substitution'))return wrapped(page([]))
  if(path.startsWith('/api/v1/pharmacy/')){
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
      for(const item of order.items){
        const amount=Number(body.quantities[item.id]||0)
        if(!Number.isInteger(amount)||amount<0||amount>Math.min(item.available,item.prescribed-item.dispensed))throw Error('Check quantities.')
      }
      for(const item of order.items){
        const amount=Number(body.quantities[item.id]||0)
        item.dispensed+=amount;item.available-=amount
        if(item.name===inventory[0].medicine_name)inventory[0].quantity-=amount
      }
      order.status=order.items.every(i=>i.dispensed===i.prescribed)?'Dispensed':'Partially Dispensed'
      receipts.push({id:receipts.length+1,...order,receipt_uid:'SAMPLE-'+(receipts.length+1),created_at:timestamp,
        batches:order.items.map(item=>({item_id:item.id,batch_id:1,quantity:body.quantities[item.id]||0,
          batch_number:'DEMO-1',expires_on:today(365)}))})
      notify('Demo pharmacy order updated')
      return wrapped(order)
    }
  }
  if(!write)return []
}
