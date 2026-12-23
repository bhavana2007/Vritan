// Closed catalogue. Never infer a match from OCR, a name search or an upload.
const fixtures = [
  ['Hypertension','Amlodipine','5 mg','Aster',58,24,0],
  ['Seasonal allergies','Cetirizine','10 mg','Willow',42,18,7],
  ['Type 2 diabetes','Metformin','500 mg','Oak',65,30,19],
  ['Fever','Paracetamol','500 mg','Maple',32,14,32],
  ['High cholesterol','Atorvastatin','10 mg','Elm',96,44,46],
  ['Allergic rhinitis','Loratadine','10 mg','Birch',75,35,69],
]
export const samples=fixtures.map(([diagnosis,ingredient,strength,label,price,cost,days],i)=>{
  const id=i+1
  const formula={ingredient,strength,route:'Oral',dosage_form:'Tablet',release_mechanism:'Immediate',pack_size:10}
  const original={...formula,product_name:'Demo '+label,price}
  const candidate={...formula,product_id:700+id,product_name:'Sample '+label+' Value',price:cost}
  return {id,ref:'SAMPLE-RX-'+id,recordId:i?i+3:1,diagnosis,days,original,candidate}
})
export function samePack(a,b){
  return ['ingredient','strength','route','dosage_form','release_mechanism','pack_size']
    .every(k=>a[k]&&a[k]===b[k])&&b.price>0&&b.price<a.price
}
const requests=[]
const byRef=ref=>samples.find(s=>s.ref===ref||String(s.id)===String(ref))
const byRecord=id=>samples.find(s=>s.recordId===Number(id))
export const sampleForRecord=id=>byRecord(id)
const prices=p=>({pack_price_inr:p.price,pack_size:p.pack_size,pack_unit:'tablets',unit_price_inr:p.price/p.pack_size})
function compare(s){
  if(!s||!samePack(s.original,s.candidate))return {catalogue_available:true,items:[],summary:{},
    status_state:'DETAILS_REQUIRE_REVIEW',catalogue_message:'Only the six fictional examples have catalogue matches.'}
  const {original:a,candidate:b}=s
  const saving=a.price-b.price
  const delta={potential_savings_inr:saving,potential_savings_pct:Math.round(saving*100/a.price)}
  const alt={...prices(b),...delta,product_name:b.product_name,product_id:b.product_id,
    manufacturer:'Fictional Labs',price_source:'Demo catalogue',is_synthetic_staging:true,
    price_last_updated:new Date().toISOString(),alternative_estimated_treatment_cost_inr:b.price,
    confirmation_status:requests.find(r=>r.prescription_id===s.id)?.status||'NOT_REQUESTED'}
  const status_state='VERIFIED_ALTERNATIVES_AVAILABLE'
  return {prescription_id:s.id,catalogue_available:true,status_state,summary:{...delta,total_medicines:1,
    medicines_with_verified_alternatives:1,estimated_original_cost_inr:a.price,estimated_alternative_cost_inr:b.price,
    note:'Fictional prices for 10 tablets. Review required. No treatment recommendation.'},
    items:[{...a,status_state,original_price:prices(a),original_medicine:a.product_name+' · '+a.ingredient,
      prescribed_quantity:10,relationship_type:'required',verified_active_ingredients:[{name:a.ingredient+' '+a.strength}],
      alternatives:[alt]}]}
}
export function medicineRequest(path,p,method,body,pharmacy,notify){
  const parts=path.split('/')
  const last=parts.at(-1)
  if(last==='alternatives')return compare(parts.at(-3)==='records'?byRecord(parts.at(-2)):byRef(parts.at(-2)))
  if(last==='requests'&&method==='GET'){
    const filter=p.get('status_filter')
    return {items:requests.filter(r=>!filter||filter===r.status)}
  }
  if(last==='requests'&&method==='POST'){
    const s=body.medical_record_id?byRecord(body.medical_record_id):byRef(body.prescription_id)
    const item=compare(s).items[0]
    if(!item||!body.patient_consent_given||item.original_medicine!==body.original_medicine_name||
      body.requested_product_id!==s.candidate.product_id)throw Error('Choose a sample match and confirm consent.')
    if(requests.some(r=>r.prescription_id===s.id&&r.status!=='REJECTED'))throw Error('Already requested.')
    const request={...body,prescription_id:s.id,request_uid:'DEMO-REVIEW-'+(requests.length+1),
      proposed_product_name:s.candidate.product_name,proposed_manufacturer:'Fictional Labs',status:'PENDING_REVIEW'}
    requests.unshift(request)
    notify('Review requested for '+s.ref)
    return request
  }
  if(last==='review'&&method==='POST'){
    const r=requests.find(x=>x.request_uid===parts.at(-2)&&x.status==='PENDING_REVIEW')
    if(!r||!['APPROVED','REJECTED'].includes(body.decision))throw Error('Invalid review.')
    Object.assign(r,{status:body.decision,reason:body.reason,reviewer_name:'Demo reviewer',reviewer_role:'Simulation'})
    const item=pharmacy.find(o=>o.order_uid===byRef(r.prescription_id).ref)?.items[0]
    if(item&&r.status==='APPROVED')item.approved_substitution=r
    notify('Review '+r.status.toLowerCase()+' for '+r.proposed_product_name)
    return r
  }
  if(last==='history')return {items:requests.filter(x=>x.request_uid===parts.at(-2))}
  throw Error('Select a sample prescription.')
}

// Codes are deliberately recognizable fictional references, valid in this tab only.
const codes=new Map(samples.map(s=>[s.id,{token:s.ref+'-V1',version:1,active:true}]))
export function codeFor(id){return codes.get(byRef(id)?.id)}
export function changeCode(id){
  const c=codeFor(id)
  if(!c)return
  if(c.active)c.active=false
  else {c.active=true;c.token=byRef(id).ref+'-V'+(++c.version)}
}
export function verify(token,pharmacy){
  const s=samples.find(s=>codeFor(s.id).token===token)
  if(!s||!codeFor(s.id).active)return {valid:false,status:'invalid or revoked demo code'}
  const order=pharmacy.find(o=>o.order_uid===s.ref)
  if(!order||order.status==='Dispensed')return {valid:false,status:'already dispensed'}
  return {valid:true,dispensable:true,prescription_reference:s.ref,issued_by:'Cedar Clinic (demo)',medicines:order.items}
}
