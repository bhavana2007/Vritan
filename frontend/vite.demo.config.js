import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { readFileSync } from 'node:fs'
import process from 'node:process'

// Only this build can use the local transports. The normal entry and auth
// provider never import the demonstration or its fictional data.
export default defineConfig({
  base: '/showcase/',
  publicDir: false,
  envDir: false,
  envPrefix: 'VRITAN_DEMO_PUBLIC_',
  define: {
    'import.meta.env.VITE_API_URL': JSON.stringify('https://demo.invalid'),
  },
  plugins: [{
    name: 'offline-portal',
    enforce: 'pre',
    transform(source, id) {
      const path = id.replaceAll('\\', '/')
      if (!path.includes('/frontend/src/') && !path.startsWith(process.cwd().replaceAll('\\','/') + '/src/')) return
      if (!/\.[jt]sx?$/.test(path)) return
      if (/window\.(localStorage|sessionStorage|fetch|WebSocket)\b/.test(source)) {
        this.error('Explicit browser access in ' + path)
      }
      const bindings = ['localStorage','sessionStorage','fetch','WebSocket']
        .filter(name => new RegExp('\\b' + name + '\\b').test(source))
      // Keep provider disclosures accurate without changing any live portal copy.
      if(path.endsWith('/admin/GovernancePanels.jsx')){
        source=source.replace('<AdminAccountSecurity user={user} />',
          '<section className="demo-note">Admin preview · Only fictional accounts appear here. Use the role menu to switch workspaces or Reset to undo all decisions. Credentials and sessions are managed in the signed-in portal.</section>')
          .replace('<SystemHealthPanel token={token} />',
            '<section className="demo-note">Demo isolation is active. The catalogue, schedules, records and review queue run in browser memory. No live service or email access.</section>')
      }
      if(path.endsWith('/organization/MedicalRecords/MedicalRecords.jsx')){
        source='import {records,consent} from "/demo/store.js";\n'+source.replace('</main>',
          '<div className="grid sm:grid-cols-3 gap-3">{["prescription","scan","report"].map(type=><div key={type} className="border rounded-xl p-5 bg-white capitalize">{type}s <strong className="block text-2xl">{records.filter(r=>r.record_type===type).length}</strong></div>)}</div><p>Sample sharing status · {consent.status}. Switch to Doctor → Patient summary to review shared records.</p></main>')
      }
      if (path.endsWith('/PrescriptionQr.jsx')) {
        return 'export { DemoQr as default } from "/demo/PrescriptionCard.jsx"'
      }
      if (path.endsWith('/MedicineAlternativesPanel.jsx')) {
        source=source.replace(/subtitle="Deterministic[^"]+"/,
          'subtitle="Fictional products and prices for 10 tablets. Requires professional review. No medical advice."')
          .replace('Verified Pharmacy Stock:', 'Sample pharmacy stock')
      }
      if (path.endsWith('/PatientPrescriptions.jsx')) {
        const start=source.indexOf('{filteredPrescriptions.map(')
        const end=source.indexOf('))}',start)
        if(start<0||end<0)this.error('Prescription history markup changed')
        source='import { PrescriptionCard } from "/demo/PrescriptionCard.jsx";\n'+source.slice(0,start)+
          '{filteredPrescriptions.map(r=><PrescriptionCard key={r.id} prescription={r} onDetails={()=>handleViewPrescription(r)}/>)}'+source.slice(end+3)
        source=source.replace('const q = searchQuery.toLowerCase();',
          'const q = searchQuery.trim().toLowerCase(); if (JSON.stringify(p.medicines).toLowerCase().includes(q)) return true;')
          .replace(/placeholder="Search[^"]+"/,'placeholder="Search medicine, diagnosis, doctor or ID"')
      }
      if (path.endsWith('/PharmacyDashboard.jsx')) {
        source=source.replace(/function tokenFromInput[\s\S]*?\n}/,
          'function tokenFromInput(value){return /^SAMPLE-RX-[1-6]-V[0-9]+$/.test(value.trim()) ? value.trim() : ""}')
          .replace('QR token or verification link','Demo QR code from Patient → Prescriptions')
          .replace('Enter a Vritan QR token or verification link.', 'Copy a sample QR code from Patient → Prescriptions.')
          .replace('item.external_patient_name || "Digital prescription"', 'item.external_patient_name || item.order_uid+" · "+item.items[0]?.name')
          .replace('Add to pharmacy queue','Open in pharmacy queue')
      }
      if (path.endsWith('/PatientMedicalRecords.jsx')) {
        source = source.replace('for external OCR.Space and Gemini AI extraction', 'for local demo extraction')
          .replace('["prescription", "blood report", "fever"]','["Amlodipine", "Metformin", "Fever", "Arun Das"]')
          .replace('onClick={() => setRecordSearch(chip)}','onClick={() => {setActiveTab("PRESCRIPTIONS");setRecordSearch(chip)}}')
          .replace('<form id="medical-upload"', '<details className="rx-upload"><summary>Upload &amp; process a document</summary><form id="medical-upload"')
          .replace('</form>', '</form></details>')
          .replace('flex border-b border-slate-200 mb-6 gap-6','flex flex-wrap border-b border-slate-200 mb-4 gap-x-3')
          .replace('Search records, doctors, hospitals, medicines...', 'Search medicine, doctor or diagnosis')
          .replace('addRecord(data);', 'addRecord(data); setActiveTab(categorizeRecord(data));')
          .replace('setUploadMessage(describeManualReview(data));',
            'setUploadMessage(data.ocr_text ? "Processed locally · " + data.document_type.replaceAll("_"," ") : describeManualReview(data));')
      }
      if (path.endsWith('/DoctorPatientRecord.jsx')) {
        source = source.replace('AI-generated summary from available patient records','Local demo summary from shared fictional records')
          .replace('{medicalRecords.length} records','{aiSummary.total_records} records')
      }
      if (path.endsWith('/DoctorConsultation.jsx')) {
        source = source.replaceAll('Generate AI Summary','Generate demo summary')
      }
      if (path.endsWith('/MedicalRecordCard.jsx')) {
        source='import { SampleRecord } from "/demo/PrescriptionCard.jsx";\n'+
          source.replace('return props.record ?', 'if(props.record?.prescription_id && props.onDelete)return <SampleRecord {...props}/>;return props.record ?')
        source=source.replace('{/* Medicines Section with OR Grouping */}',
          '{record.ocr_text && <details className="my-3 rounded-lg bg-slate-50 p-3 text-sm"><summary className="cursor-pointer font-semibold text-blue-700">Extracted text · Review against original</summary><p className="whitespace-pre-wrap break-words mt-2">{record.ocr_text}</p></details>}')
      }
      if (path.endsWith('/DoctorDashboard.jsx')) {
        source=source.replace('Automatic QR Code Pipeline Ready','Prescription QR verification')
          .replace('Prescriptions finalized will auto-generate encrypted patient QR codes.',
            'Explore codes under Patient → Prescriptions and verify them in Pharmacy.')
          .replace('Live database synchronization enabled for all outpatient visits.',
            'Interactive demonstration using sample healthcare data.')
          .replace('Live clinical statistics and real-time patient queue metrics.',
            'Sample clinical statistics and simulated patient queue metrics.')
      }
      if (path.endsWith('/LabDashboard.jsx')) {
        source=source.replace('AI Success Rate','Demo Reports Processed')
          .replace('{stats?.success_rate == null ? "—" : `${stats.success_rate}%`}',
            '{`${stats?.total_uploads ?? 0} of ${stats?.total_uploads ?? 0}`}<span className="block text-xs font-medium text-slate-500 mt-1">sample reports (simulated)</span>')
      }
      if (path.endsWith('/PatientDashboardOverview.jsx')) {
        source = source.replace('Live EHR Sync','Demo EHR').replace('Verified via Firebase ✓','Sample profile')
      }
      if (path.endsWith('/VoiceAssistant.jsx')) {
        source = source.replace(/const QUICK_PROMPTS = \[[\s\S]*?\];/,
          'const QUICK_PROMPTS = ["Book a cardiologist tomorrow", "Check my upcoming appointments", "Summarize my records"];')
          .replace('Ask naturally for a doctor, check your appointments, or book a slot hands-free or by typing.',
            'Demo commands use fictional data. Type or use your browser’s speech service. Avoid personal details.')
      }
      return bindings.length ? 'import { ' + bindings.join(',') + ' } from "/demo/transport.js";\n' + source : source
    },
    generateBundle() {
      const assets = {
        'worker.min.js':'tesseract.js/dist/worker.min.js',
        'tesseract-core-lstm.wasm.js':'tesseract.js-core/tesseract-core-lstm.wasm.js',
        'eng.traineddata.gz':'@tesseract.js-data/eng/4.0.0_best_int/eng.traineddata.gz',
        'pdf.worker.min.mjs':'pdfjs-dist/build/pdf.worker.min.mjs',
      }
      for (const [file,path] of Object.entries(assets)) {
        this.emitFile({type:'asset',fileName:'reader/' + file,source:readFileSync('node_modules/' + path)})
      }
    }
  }, react(), tailwindcss()],
  build: {
    outDir: 'dist/showcase',
    emptyOutDir: true,
    // An open demo tab must keep every screen across subsequent deployments.
    cssCodeSplit: false,
    rolldownOptions: {input:'demo/index.html',output:{codeSplitting:false}},
  }
})
