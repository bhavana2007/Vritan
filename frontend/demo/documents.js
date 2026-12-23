// All sources are synthetic or explicitly selected in this tab. Never send a
// document to an API or persist an upload, transcript or extraction.
const reader = '/showcase/reader/'
async function recognize(image) {
  const {createWorker} = await import('tesseract.js')
  const worker = await createWorker('eng',1,{
    workerPath:reader+'worker.min.js', workerBlobURL:false,
    corePath:reader+'tesseract-core-lstm.wasm.js',
    langPath:location.origin+reader.slice(0,-1), cacheMethod:'none',
  })
  try { return (await worker.recognize(image)).data.text.trim() }
  finally { await worker.terminate() }
}

export async function readDocument(file) {
  if(file.type !== 'application/pdf') return recognize(file)
  const pdf = await import('pdfjs-dist')
  pdf.GlobalWorkerOptions.workerSrc=reader+'pdf.worker.min.mjs'
  const task = pdf.getDocument({data:await file.arrayBuffer(),isEvalSupported:false,
    useWorkerFetch:false,enableXfa:false, maxImageSize:16000000})
  try {
    const doc=await task.promise
    const pages=[]
    for(let i=1;i<=Math.min(doc.numPages,3);i++){
      const page=await doc.getPage(i)
      const content=await page.getTextContent()
      let text=content.items.map(item=>item.str+(item.hasEOL?'\n':' ')).join('').trim()
      if(!text){
        const size=page.getViewport({scale:1})
        const viewport=page.getViewport({scale:Math.min(2,1800/Math.max(size.width,size.height))})
        const canvas=document.createElement('canvas')
        canvas.width=viewport.width
        canvas.height=viewport.height
        await page.render({canvasContext:canvas.getContext('2d'),viewport}).promise
        text=await recognize(canvas)
      }
      pages.push(text)
    }
    return pages.join('\n').trim()
  } finally { await task.destroy() }
}

export const examples=[
  ['prescription','Prescription','Diagnosis: Hypertension\nAmlodipine 5 mg\nReview: sample follow-up'],
  ['report','Laboratory report','Complete blood count\nHaemoglobin: 13.8 g/dL\nWhite blood cells: 6.8 x 10^9/L'],
  ['scan','Radiology report','Chest X-ray\nFindings: Clear lung fields\nImpression: No focal opacity'],
]
export function sampleFile(title='Prescription',text='Diagnosis: Demo follow-up\nVitamin D 400 IU'){
  const canvas=document.createElement('canvas')
  canvas.width=1280
  canvas.height=850
  const ctx=canvas.getContext('2d')
  ctx.fillStyle='#fff'
  ctx.fillRect(0,0,1280,850)
  ctx.fillStyle='#173e7e'
  ctx.font='bold 48px Arial'
  ctx.fillText('Cedar Clinic    /    '+title,70,104)
  ctx.fillRect(70,145,1140,4)
  ctx.fillStyle='#172337'
  ctx.font='36px Arial'
  ;['Patient: Asha Rao','Doctor: Mira Sen',...text.split('\n')].forEach((line,i)=>ctx.fillText(line,70,240+80*i))
  ctx.font='bold 28px Arial'
  ctx.fillText('FICTIONAL SAMPLE    /    NOT FOR CLINICAL USE',70,770)
  return new Promise(resolve=>canvas.toBlob(blob=>resolve(new File([blob],title+'.png',{type:'image/png'}))))
}

export function classify(id,kind,name,text,notes='',manual=false){
  const match=pattern=>text.match(pattern)?.[1]?.trim()
  const medicines=[...text.matchAll(/^\s*(?:\d+[.)]\s*)?(?:tab(?:let)?\.?\s+|cap(?:sule)?\.?\s+)?([a-z][a-z -]{1,32}?)\s+(\d+(?:\.\d+)?\s*(?:mg|mcg|iu|ml))\b/gim)]
    .map(([,name,strength])=>({name,strength,requires_manual_review:true}))
  if(/x-ray|radiology|\bmri\b|ultrasound|ct scan/i.test(text))kind='scan'
  else if(/lab(oratory)? report|blood count|ha?emoglobin|platelets/i.test(text))kind='report'
  else if(/prescription/i.test(text)||medicines.length)kind='prescription'
  const type={prescription:'prescription',scan:'radiology_report',report:'lab_report'}[kind]||'lab_report'
  const condition=match(/(?:diagnosis|impression|findings)\s*[:-]\s*([^\n]{1,90})/i)
  const doctor=match(/doctor\s*:\s*([^\n]{1,48})/i)
  const date=new Date().toISOString()
  return {id,record_type:kind,document_type:type,original_filename:name,uploaded_at:date,
    file_url:'/demo-files/'+id,doctor_name:doctor,notes,condition,ocr_text:text,
    detected_medicines:medicines, probable_conditions:condition?[condition]:[],
    ai_status:text?'COMPLETED':'MANUAL_REVIEW_REQUIRED',
    validation_errors:text?null:(manual?'manual_save':'ocr_unreadable'),
    ai_structured_data:{document_type:type,condition,doctor_name:doctor,medicines},
    dispensable:false}
}

export function searchRecords(records,params){
  const q=(params.get('q')||params.get('search')||'').trim().toLowerCase()
  return records.filter(r=>{
    if(params.get('type') && params.get('type')!==r.document_type)return false
    const fields={medicine:r.detected_medicines,condition:r.condition,ocr:r.ocr_text,type:r.document_type}
    const key=params.get('filter')
    const value=Object.hasOwn(fields,key)?fields[key]:r
    return !q||JSON.stringify(value||'').toLowerCase().includes(q)
  })
}

export function summarize(records){
  const unique=values=>[...new Set(values.filter(Boolean))]
  const conditions=unique(records.map(r=>r.condition))
  const medicines=unique(records.flatMap(r=>r.detected_medicines.map(m=>m.name+' '+m.strength)))
  const lab=records.find(r=>r.record_type==='report')?.ocr_text.split('\n')
    .filter(line=>/ha?emoglobin|glucose|blood count|platelets|white blood|cholesterol|hba1c/i.test(line)).join(' · ')
  const prescription=records.find(r=>r.record_type==='prescription')
  const summary=[conditions.join(', '),medicines.join(', '),lab].filter(Boolean).join(' · ')
  return {known_conditions:conditions,known_allergies:[],current_medications:medicines,
    latest_diagnosis:conditions[0],latest_lab_report:lab,recent_prescription:prescription?.original_filename,
    summary:summary||'No extracted findings yet.',sources:records.map(r=>r.original_filename)}
}
