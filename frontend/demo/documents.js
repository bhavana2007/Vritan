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
  ['report','Laboratory report','Complete blood count\nHaemoglobin: 13.8 g/dL\nWhite blood cells: 6.8 x 10^9/L'],
  ['scan','Radiology report','Chest X-ray\nFindings: Clear lung fields\nImpression: No focal opacity'],
]
export const SAMPLE_ASSETS={
  'SAMPLE-RX-1':{url:new URL('./assets/sample-rx-1.png',import.meta.url).href,filename:'SAMPLE-RX-1.png'},
  'SAMPLE-RX-2':{url:new URL('./assets/sample-rx-2.png',import.meta.url).href,filename:'SAMPLE-RX-2.png'},
  'SAMPLE-RX-3':{url:new URL('./assets/sample-rx-3.png',import.meta.url).href,filename:'SAMPLE-RX-3.png'},
  'SAMPLE-RX-4':{url:new URL('./assets/sample-rx-4.png',import.meta.url).href,filename:'SAMPLE-RX-4.png'},
  'SAMPLE-RX-5':{url:new URL('./assets/sample-rx-5.png',import.meta.url).href,filename:'SAMPLE-RX-5.png'},
  'SAMPLE-RX-6':{url:new URL('./assets/sample-rx-6.png',import.meta.url).href,filename:'SAMPLE-RX-6.png'},
  report:{url:new URL('./assets/sample-lab-report.png',import.meta.url).href,filename:'Laboratory report.png'},
  scan:{url:new URL('./assets/sample-radiology-mixed.png',import.meta.url).href,filename:'Radiology report.png'},
}

export async function sampleFile(keyOrTitle='SAMPLE-RX-1'){
  const asset=SAMPLE_ASSETS[keyOrTitle]||SAMPLE_ASSETS['SAMPLE-RX-1']
  const response=await globalThis.fetch(asset.url)
  const blob=await response.blob()
  return new File([blob],asset.filename,{type:'image/png'})
}

export function classify(id,kind,name,text,notes='',manual=false){
  const match=pattern=>text.match(pattern)?.[1]?.trim()
  const medicines=[...text.matchAll(/^\s*(?:\d+[.)]\s*)?(?:tab(?:let)?\.?\s+|cap(?:sule)?\.?\s+)?([a-z][a-z -]{1,32}?)\s+(\d+(?:\.\d+)?\s*(?:mg|mcg|iu|ml))\b/gim)]
    .map(([,name,strength])=>({name,strength,requires_manual_review:true}))
  if(/x-ray|radiology|\bmri\b|ultrasound|ct scan/i.test(text))kind='scan'
  else if(/lab(oratory)? report|blood count|ha?emoglobin|platelets/i.test(text))kind='report'
  else if(/prescription/i.test(text)||medicines.length)kind='prescription'
  const scan=/\bmri\b/i.test(text)?'mri':/ct scan/i.test(text)?'ct_scan':/ultrasound/i.test(text)?'ultrasound_report':/x-ray/i.test(text)?'xray':'radiology_report'
  const type={prescription:'prescription',scan,report:'lab_report'}[kind]||'lab_report'
  const condition=match(/diagnosis\s*[:-]\s*([^\n]{1,90})/i)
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
    const value=Object.hasOwn(fields,key)?fields[key]:[r.ocr_text,r.condition,r.doctor_name,r.original_filename,
      r.document_type,r.notes,r.prescription_id,r.detected_medicines]
    return !q||q.split(/\s+/).every(term=>JSON.stringify(value||'').toLowerCase().includes(term))
  })
}

export function summarize(records,prompt=''){
  const unique=values=>[...new Set(values.filter(Boolean))]
  const conditions=unique(records.map(r=>r.condition))
  const medicines=unique(records.flatMap(r=>r.detected_medicines.map(m=>m.name+' '+m.strength)))
  const lab=records.find(r=>r.record_type==='report')?.ocr_text.split('\n')
    .filter(line=>/ha?emoglobin|glucose|blood count|platelets|white blood|cholesterol|hba1c/i.test(line)).join(' · ')
  const prescription=records.find(r=>r.record_type==='prescription')
  const terms=prompt.toLowerCase()
  const sections=[]
  if(/diagnos|condition|history/.test(terms))sections.push(conditions.join(', '))
  if(/medic|drug|prescrip/.test(terms))sections.push(medicines.join(', '))
  if(/lab|blood|report/.test(terms))sections.push(lab)
  if(/scan|imaging|radiolog/.test(terms))sections.push(records.find(r=>r.record_type==='scan')?.ocr_text.slice(0,360))
  const summary=(sections.length?sections:[conditions.join(', '),medicines.join(', '),lab]).filter(Boolean).join(' · ')
  return {total_records:records.length,known_conditions:conditions,known_allergies:[],current_medications:medicines,
    latest_diagnosis:conditions[0],latest_lab_report:lab,recent_prescription:prescription?.original_filename,
    summary:summary||'No extracted findings yet.',sources:records.map(r=>r.original_filename)}
}
