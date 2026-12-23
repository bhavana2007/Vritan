import assert from 'node:assert/strict'
import test from 'node:test'
import {fetch as request,WebSocket as Assistant,localStorage} from './transport.js'
import {today} from './store.js'
async function call(path,data,method=data?'POST':'GET'){
  const res=await request(path,{method,body:data})
  assert.equal(res.status,200,path)
  return res.json()
}
test('search, consent and chart summary use the same fictional documents',async()=>{
  const [patient]=await call('/doctor/patient-search?query=Asha')
  const root='/doctor/patient/'+patient.uid
  assert.deepEqual((await call('/patient/records')).map(r=>r.document_type),['prescription','lab_report','xray'])
  assert.equal((await call(root+'/ai-summary',{prompt:'List medications'})).summary,'Amlodipine 5 mg')
  assert.equal((await call(root+'/records?filter=medicine&q=amlodipine')).length,1)
  assert.equal((await call(root+'/records?filter=ocr&q=chest')).length,1)
  assert.match((await call(root+'/ai-summary')).latest_lab_report,/13.8/)
  await call('/patient/access-requests/1/revoke',{})
  assert.equal((await request(root+'/ai-summary')).status,422)
  await call('/doctor/request-access/'+patient.uid,{})
  await call('/patient/access-requests/1/approve',{})
  assert.match((await call(root+'/ai-summary')).summary,/Amlodipine/)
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
  assert.equal((await call('/api/v1/government/surveillance/overview')).state_breakdown.length,1)
  assert.equal((await call('/admin/governance/registrations')).total,1)
  assert.equal((await request('/admin/profile',{method:'POST'})).status,422)
  assert.equal(localStorage.getItem('medilocker_token'),null)
})
