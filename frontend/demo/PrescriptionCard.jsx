import {useState} from 'react'
import {QRCodeSVG} from 'qrcode.react'
import {QrCode, Pill, ArrowRight, BadgeIndianRupee} from 'lucide-react'
import Modal from '../src/components/ui/Modal'
import MedicineAlternativesPanel from '../src/components/MedicineAlternativesPanel'
import {samples, codeFor, changeCode, sampleForRecord} from './prescriptions'
import {pharmacy,rx} from './store'

export function DemoQr({prescriptionId,recordId,patientControls}){
  const id=prescriptionId||sampleForRecord(recordId)?.id
  const [code,setCode]=useState(()=>({...codeFor(id)}))
  const [message,setMessage]=useState('')
  if(!code.token)return <p>Only the fictional catalogue examples have pharmacy codes.</p>
  if(pharmacy.some(o=>o.order_uid===samples.find(s=>s.id===id)?.ref&&o.status==='Dispensed'))
    return <p>Already dispensed in this demo.</p>
  return <section className="rx-code">
    {code.active?<><QRCodeSVG title="Sample prescription QR" value={code.token} size={188} marginSize={4} level="M"/>
      <div><strong>{code.token}</strong>
      <p>Scan for the sample code or copy it below. Switch to Pharmacy in this tab, paste the code and select Verify.</p>
      <button onClick={async()=>{try{await navigator.clipboard.writeText(code.token);setMessage('Copied')}catch{setMessage('Select the code above to copy it manually.')}}}>Copy code</button>
      <span role="status">{message}</span></div></>:<p>Code revoked in this tab.</p>}
    {patientControls&&<button onClick={()=>{changeCode(id);setCode({...codeFor(id)});setMessage('')}}>
      {code.active?'Revoke code':'Issue new code'}</button>}
  </section>
}
export function PrescriptionCard({prescription:r,onDetails,children}){
  const [panel,setPanel]=useState('')
  const s=samples.find(x=>x.ref===r.prescription_id)
  const close=()=>setPanel('')
  const date=new Date(r.created_at)
  return <article className="rx-row">
    <div className="rx-line">
      <span className="rx-icon"><Pill size={22}/></span>
      <div className="rx-name">
        <h3>{r.diagnosis}</h3>
        <p>{r.medicines.map(m=>[m.name,m.dosage].join(' ')).join(' · ')}{s?' · '+s.original.product_name:''}</p>
      </div>
      <div className="rx-meta">Dr {r.doctor_name}<p>{date.toLocaleDateString('en-IN',{day:'numeric',month:'short',year:'numeric'})} · {r.prescription_id}</p></div>
    </div>
    <div className="rx-actions">
      {s&&<><button className="rx-save" onClick={()=>setPanel('compare')}><BadgeIndianRupee size={17}/>Lower-cost alternatives</button>
        <button onClick={()=>setPanel('qr')}><QrCode size={17}/>Prescription QR</button></>}
      <button onClick={onDetails||(()=>setPanel(panel==='details'?'':'details'))}>
        {panel==='details'?'Hide details':'View details'} <ArrowRight size={15}/></button>
    </div>
    {panel==='details'&&children}
    {panel==='compare'&&<MedicineAlternativesPanel isOpen onClose={close} prescriptionId={r.id}
      title={'Same formula · '+s.original.ingredient+' '+s.original.strength}/>}
    {panel==='qr'&&<Modal isOpen onClose={close} title={'Prescription QR · '+r.prescription_id}
      subtitle="Fictional verification only. The QR contains a sample reference." size="md">
      <DemoQr prescriptionId={r.id} patientControls/>
    </Modal>}
  </article>
}
export function SampleRecord({record,onView,onDelete}){
  const r=rx.find(x=>x.prescription_id===record.prescription_id)
  if(!r)return null
  return <PrescriptionCard prescription={r}><div className="rx-source">
    <strong>Classified as prescription</strong>
    <p className="whitespace-pre-wrap my-3">{record.ocr_text}</p>
    <button onClick={()=>onView(record)}>View original</button>
    {onDelete&&<button onClick={()=>onDelete(record)}>Remove from records</button>}
  </div></PrescriptionCard>
}
