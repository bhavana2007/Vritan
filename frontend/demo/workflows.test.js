import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import {fetch as request,WebSocket as Assistant,localStorage} from './transport.js'
import {today,notify,records,rx,store} from './store.js'
import {SAMPLE_ASSETS} from './documents.js'
import {changeCode,codeFor,samePack,samples} from './prescriptions.js'
import {STAKEHOLDER_NAV_DESCRIPTIONS} from '../src/config/stakeholderNavDescriptions.js'
async function call(path,data,method=data?'POST':'GET'){
  const res=await request(path,{method,body:data})
  assert.equal(res.status,200,path)
  return res.json()
}
test('search, consent and chart summary use the same fictional documents',async()=>{
  const [patient]=await call('/doctor/patient-search?query=Asha')
  const root='/doctor/patient/'+patient.uid
  const types=(await call('/patient/records')).map(r=>r.document_type)
  assert.equal(types.filter(type=>type==='prescription').length,6)
  assert.ok(types.includes('lab_report')&&types.includes('xray'))
  assert.match((await call(root+'/ai-summary',{prompt:'List medications'})).summary,/Amlodipine 5 mg.*Metformin 500 mg/)
  assert.equal((await call('/patient/records?search=metformin+500')).length,1)
  assert.equal((await call('/patient/records?search=arun+das')).length,3)
  assert.equal((await call(root+'/records?filter=medicine&q=amlodipine')).length,1)
  assert.equal((await call(root+'/records?filter=ocr&q=chest')).length,1)
  assert.match((await call(root+'/ai-summary')).latest_lab_report,/13.8/)
  await call('/patient/access-requests/1/revoke',{})
  assert.equal((await request(root+'/ai-summary')).status,422)
  await call('/doctor/request-access/'+patient.uid,{})
  await call('/patient/access-requests/1/approve',{})
  assert.match((await call(root+'/ai-summary')).summary,/Amlodipine/)
})
test('only sample formulations get price matches and consented review',async()=>{
  const base='/api/v1/medicines/'
  for(const {original,candidate,recordId} of samples){
    assert.ok(samePack(original,candidate))
    for(const key of ['ingredient','strength','route','dosage_form','release_mechanism','pack_size','price']){
      assert.equal(samePack(original,{...candidate,[key]:null}),false)
    }
    assert.equal(samePack(original,{...candidate,price:original.price}),false)
    const {data}=await call(base+'records/'+recordId+'/alternatives')
    assert.equal(data.summary.potential_savings_inr,original.price-candidate.price)
  }
  assert.deepEqual((await call(base+'records/999/alternatives')).data.items,[])
  const {data}=await call(base+'prescriptions/SAMPLE-RX-2/alternatives')
  const payload={prescription_id:2,original_medicine_name:data.items[0].original_medicine,requested_product_id:702}
  const requests=base+'alternatives/requests'
  assert.equal((await request(requests,{method:'POST',body:payload})).status,422)
  const review=(await call(requests,{...payload,patient_consent_given:true})).data
  const dispense='/api/v1/pharmacy/orders/SAMPLE-RX-2/dispense'
  const body={quantities:{1:10},substitutions:{1:review.request_uid}}
  assert.equal((await request(dispense,{method:'POST',body})).status,422)
  await call(requests+'/'+review.request_uid+'/review',{decision:'APPROVED'})
  assert.equal((await call(dispense,body)).data.status,'Dispensed')
  assert.equal((await call('/prescriptions/verify/'+codeFor(2).token)).valid,false)
})
test('QR codes carry sample IDs only and revocation invalidates old codes',async()=>{
  const token=codeFor(3).token
  assert.match(token,/^SAMPLE-RX-3-V1$/)
  const verify='/prescriptions/verify/'
  assert.equal((await call(verify+token)).valid,true)
  changeCode(3)
  assert.equal((await call(verify+token)).valid,false)
  changeCode(3)
  assert.equal((await call(verify+token)).valid,false)
  assert.equal((await call('/api/v1/pharmacy/orders/claim',{verification_id:codeFor(3).token})).data.order_uid,'SAMPLE-RX-3')
})
test('manual and assistant bookings reach doctor queue; collisions and cancellation',async()=>{
  const date=today(1)
  const payload={doctor_id:31,date,time:'09:30 AM'}
  const slot=await call('/api/v1/appointments/slots/lock',{...payload,start_time:payload.time})
  assert.equal(slot.slot_id,1)
  const v=await call('/api/v1/appointments/book',payload)
  assert.equal((await request('/api/v1/appointments/book',{method:'POST',body:payload})).status,422)
  const voice=new Assistant()
  assert.match(voice.respond('Book a cardiologist tomorrow'),/10:00/)
  assert.equal((await call('/patient/appointments')).length,1)
  assert.match(voice.respond('Yes, book it'),/confirmed/)
  assert.equal((await call('/api/v1/appointments/my-appointments')).length,2)
  await call('/patient/appointments/'+v.appointment_uid+'/cancel',{})
  assert.equal((await call('/patient/appointments'))[1].status,'Cancelled')
  voice.close()
})
test('hospital, laboratory, pharmacy, government and review use isolated state',async()=>{
  await call('/api/v1/organizations/11/doctors/31/department',{department_id:22},'PUT')
  assert.equal((await call('/api/v1/organizations/11/doctors')).data[0].department_name,'General Medicine')
  await call('/api/v1/laboratory/orders/SAMPLE-LAB-1/status',{status:'Accepted'},'PATCH')
  assert.equal((await call('/api/v1/laboratory/patient/orders')).items[0].status,'Accepted')
  await call('/api/v1/pharmacy/orders/SAMPLE-RX-1/dispense',{quantities:{1:2}})
  assert.equal((await call('/api/v1/pharmacy/queue')).data.items[0].items[0].dispensed,2)
  const batchRes=await call('/api/v1/pharmacy/inventory/batches',{medicine_name:'Demo Syrup',strength:'50 mg',batch_number:'B-99',expires_on:today(180),quantity:25})
  assert.ok(batchRes.data.items.some(b=>b.batch_number==='B-99'))
  const manualRes=await call('/api/v1/pharmacy/orders/manual',{external_patient_name:'Kiran Patel',external_doctor_name:'Dr. Rao',external_hospital_name:'City Clinic',items:[{medicine_name:'Paracetamol',strength:'500 mg',dosage:'1 tab',frequency:'TID',duration_days:3,quantity_prescribed:9}]})
  assert.equal(manualRes.data.status,'Pending')
  await call('/api/v1/pharmacy/orders/'+manualRes.data.order_uid+'/verify',{},'PUT')
  assert.equal((await call('/api/v1/pharmacy/queue')).data.items.find(o=>o.order_uid===manualRes.data.order_uid).status,'Verified')
  assert.equal((await call('/api/v1/government/surveillance/overview')).state_breakdown.length,1)
  assert.equal((await call('/api/v1/government/surveillance/resources')).regional_resources.length,1)
  assert.equal((await call('/api/v1/government/analytics')).overview.hospitals,4)
  assert.equal((await call('/admin/governance/registrations')).total,1)
  assert.equal((await request('/admin/profile',{method:'POST'})).status,422)
  assert.equal(localStorage.getItem('medilocker_token'),null)
})
test('all stakeholder sidebar navigation items have concise meaningful descriptions',()=>{
  const roles=['patient','doctor','hospital_admin','lab_tech','pharmacist','government_authority','admin']
  for(const role of roles){
    const items=Object.entries(STAKEHOLDER_NAV_DESCRIPTIONS[role]||{})
    assert.ok(items.length>=4,`${role} should have sidebar descriptions`)
    for(const [id,entry] of items){
      assert.ok(entry.title&&entry.title.trim().length>0,`${role}.${id} title`)
      const words=entry.description.trim().split(/\s+/).length
      assert.ok(words>=6&&words<=25,`${role}.${id} word count (${words})`)
      assert.doesNotMatch(entry.description,/click here|view dashboard|workspace|browser memory|demo state|trigger|endpoint|api|component|route/i)
    }
  }
})
test('every booked appointment includes verified hospital navigation and scaled demo users',async()=>{
  const booked=await call('/api/v1/appointments/book',{doctor_id:33,date:today(3),time:'11:30 AM',appointment_type:'Telemedicine'})
  assert.equal(booked.location?.location_verified,true)
  assert.match(booked.location?.directions_url||'',/google\.com\/maps\/dir/)
  assert.match(booked.location?.navigate_url||'',/google\.com\/maps\/dir/)
  const doctorsRes=await call('/api/v1/organizations/11/doctors')
  assert.ok(doctorsRes.data.length>=12)
  const patientsRes=await call('/api/v1/organizations/11/patients')
  assert.ok(patientsRes.data.patients.length>=15)
  const accountsRes=await call('/admin/governance/accounts')
  assert.ok(accountsRes.total>=25)
  const searchRes=await call('/doctor/patient-search?query=Vikram')
  assert.equal(searchRes[0].full_name,'Vikram Nair')
})
test('notification counts stay synchronized and duplicate notifications are prevented',async()=>{
  const before=await call('/patient/notifications')
  const unreadBefore=await call('/patient/notifications/unread-count')
  assert.equal(unreadBefore.count,before.filter(n=>!n.is_read).length)
  const first=notify('Sample reminder for Dr Sen',{eventKey:'test-reminder-1',type:'appointment'})
  assert.ok(first)
  const dup=notify('Sample reminder for Dr Sen',{eventKey:'test-reminder-1',type:'appointment'})
  assert.equal(dup,null)
  const second=notify('Sample reminder for Dr Das',{eventKey:'test-reminder-2',type:'appointment'})
  assert.ok(second)
  const afterAdd=await call('/patient/notifications')
  const unreadAfterAdd=await call('/patient/notifications/unread-count')
  assert.equal(unreadAfterAdd.count,afterAdd.filter(n=>!n.is_read).length)
  await call(`/patient/notifications/${first.id}/read`,{},'PUT')
  const unreadAfterOne=await call('/patient/notifications/unread-count')
  assert.equal(unreadAfterOne.count,unreadAfterAdd.count-1)
  await call('/patient/notifications/read-all',{},'PUT')
  const unreadAfterAll=await call('/patient/notifications/unread-count')
  assert.equal(unreadAfterAll.count,0)
})
test('consent revocation blocks doctor records and prescriptions until re-approved',async()=>{
  const [patient]=await call('/doctor/patient-search?query=Asha')
  const root='/doctor/patient/'+patient.uid
  await call('/patient/access-requests/1/revoke',{})
  const status=await call(root+'/access-status')
  assert.equal(status.status,'revoked')
  assert.equal((await request(root+'/records')).status,422)
  assert.equal((await request(root+'/prescriptions')).status,422)
  assert.equal((await request(root+'/ai-summary')).status,422)
  await call('/doctor/request-access/'+patient.uid,{})
  await call('/patient/access-requests/1/approve',{})
  assert.equal((await call(root+'/access-status')).status,'approved')
  assert.ok((await call(root+'/records')).length>0)
  assert.ok((await call(root+'/prescriptions')).length>0)
})
test('admin doctor statistics and hospital 7-day chart stay consistent',async()=>{
  const metrics=await call('/api/v1/organizations/11/metrics')
  const trends=metrics.data.charts.appointment_trends
  assert.equal(trends.length,7)
  assert.ok(trends.every(t=>t.day<=today()))
  const dashBefore=await call('/admin/governance/dashboard')
  const statsBefore=dashBefore.statistics
  assert.equal(statsBefore.doctors,statsBefore.verified_doctors+statsBefore.unverified_doctors)
  assert.equal(statsBefore.unverified_doctors,1)
  await call('/admin/governance/registrations/2/action',{action:'APPROVE',reason:'Verified in test'})
  const dashAfter=await call('/admin/governance/dashboard')
  const statsAfter=dashAfter.statistics
  assert.equal(statsAfter.doctors,statsAfter.verified_doctors+statsAfter.unverified_doctors)
  assert.equal(statsAfter.unverified_doctors,0)
  assert.equal(statsAfter.verified_doctors,statsBefore.verified_doctors+1)
})
test('all sample prescription, lab, and mixed radiology assets resolve to valid PNGs',()=>{
  const expectedKeys=['SAMPLE-RX-1','SAMPLE-RX-2','SAMPLE-RX-3','SAMPLE-RX-4','SAMPLE-RX-5','SAMPLE-RX-6','report','scan']
  for(const key of expectedKeys){
    const asset=SAMPLE_ASSETS[key]
    assert.ok(asset,`Missing SAMPLE_ASSETS entry for ${key}`)
    const bytes=readFileSync(new URL(asset.url))
    assert.ok(bytes.length>10000&&bytes.length<200000,`Unexpected PNG size for ${key}: ${bytes.length}`)
    assert.deepEqual([...bytes.subarray(0,4)],[0x89,0x50,0x4e,0x47],`${key} should be a valid PNG`)
  }
  for(const item of rx){
    assert.ok(SAMPLE_ASSETS[item.prescription_id],`Missing asset for ${item.prescription_id}`)
  }
  for(const record of records){
    assert.ok(store.hasFile(record.id),`Missing file resolver for record ${record.id} (${record.original_filename})`)
  }
})
