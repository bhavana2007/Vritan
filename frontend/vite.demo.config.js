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
      if (path.endsWith('/PatientMedicalRecords.jsx')) {
        source = source.replace('for external OCR.Space and Gemini AI extraction', 'for local demo extraction')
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
        source=source.replace('{/* Medicines Section with OR Grouping */}',
          '{record.ocr_text && <details className="my-3 rounded-lg bg-slate-50 p-3 text-sm"><summary className="cursor-pointer font-semibold text-blue-700">Extracted text · Review against original</summary><p className="whitespace-pre-wrap break-words mt-2">{record.ocr_text}</p></details>}')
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
    rolldownOptions: {input:'demo/index.html'},
  }
})
