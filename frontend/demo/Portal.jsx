import React, { useEffect } from 'react'
import { useLocation, useNavigate, useRoutes } from 'react-router-dom'
import '../src/index.css'
import './portal.css'
import { AuthContext } from '../src/context/authContext'
import { PatientProviders } from '../src/context/PatientProviders'
import { NotificationProvider } from '../src/context/NotificationContext'
import DoctorSidebar from '../src/components/DoctorSidebar'
import OrgAdminSidebar from '../src/components/OrgAdminSidebar'
import LabSidebar from '../src/components/LabSidebar'
import PharmacySidebar from '../src/components/PharmacySidebar'
import { useMedicalRecords } from '../src/context/medicalRecords'
import PatientLayout from '../src/components/PatientLayout'
import GovernmentLayout from '../src/components/GovernmentLayout'
import VoiceAssistant from '../src/components/VoiceAgent/VoiceAssistant'
import { patient, doctor, hospital, lab, store } from './store'
import { sampleFile } from './documents'
import DemoHoverGuide from './DemoHoverGuide'

// Import the same screens as App.jsx. No login, account management, live
// routing, session restoration or provider credentials in this entry point.
const screens = import.meta.glob(['../src/pages/PatientDashboardOverview.jsx',
  '../src/pages/PatientMedicalRecords.jsx',
  '../src/pages/PatientAppointments.jsx',
  '../src/pages/PatientDiagnostics.jsx',
  '../src/pages/PatientPrescriptions.jsx',
  '../src/pages/PatientProfile.jsx',
  '../src/pages/PatientNotifications.jsx',
  '../src/pages/PatientLocationsDirectory.jsx',
  '../src/pages/DoctorDashboard.jsx',
  '../src/pages/DoctorPatients.jsx',
  '../src/pages/DoctorPatientRecord.jsx',
  '../src/pages/DoctorAppointments.jsx',
  '../src/pages/DoctorConsultation.jsx',
  '../src/pages/DoctorSchedule.jsx',
  '../src/pages/DoctorPrescriptionsNew.jsx',
  '../src/pages/DoctorCreatePrescription.jsx',
  '../src/pages/DoctorPrescriptionBuilder.jsx',
  '../src/pages/DoctorProfile.jsx',
  '../src/pages/DoctorAnalytics.jsx',
  '../src/pages/DoctorNotifications.jsx',
  '../src/pages/HospitalDashboard.jsx',
  '../src/pages/HospitalBranches.jsx',
  '../src/pages/HospitalDepartments.jsx',
  '../src/pages/HospitalDoctors.jsx',
  '../src/pages/OrgStaffManagement.jsx',
  '../src/pages/OrgMonitoringHub.jsx',
  '../src/pages/AdminDoctorScheduleView.jsx',
  '../src/pages/LabDashboard.jsx',
  '../src/pages/LabPatientSearch.jsx',
  '../src/pages/LabUploadReport.jsx',
  '../src/pages/LabUploadHistory.jsx',
  '../src/pages/LabProfile.jsx',
  '../src/pages/LabNotifications.jsx',
  '../src/pages/LabQueue.jsx',
  '../src/pages/PharmacyDashboard.jsx',
  '../src/pages/PharmacyAlternatives.jsx',
  '../src/pages/PharmacyInventory.jsx',
  '../src/pages/ManualPrescriptionEntry.jsx',
  '../src/pages/GovernmentDashboard.jsx',
  '../src/pages/GovernmentSurveillance.jsx',
  '../src/pages/GovernmentTrends.jsx',
  '../src/pages/GovernmentOutbreaks.jsx',
  '../src/pages/GovernmentResources.jsx',
  '../src/pages/Admin.jsx',
  '../src/pages/NotificationCenter.jsx'],{eager:true,import:'default'})
const page = name => {
  const Screen = screens['../src/pages/' + name + '.jsx']
  return <Screen />
}
const roles = [
  ['patient','Patient','/dashboard',patient],
  ['doctor','Doctor','/doctor',doctor],
  ['hospital_admin','Hospital','/hospital/dashboard',hospital],
  ['lab_tech','Laboratory','/lab/dashboard',lab],
  ['pharmacist','Pharmacy','/pharmacy/dashboard',{name:'Cedar Pharmacy'}],
  ['government_authority','Government','/government/dashboard',{name:'Health Authority'}],
  ['admin','Admin preview','/admin/verification',{name:'Demo reviewer',admin_role:'super_admin'}],
]
const routes = (map) => Object.entries(map).map(([path,name]) => ({path,element:page(name)}))
const workspace=React.createContext(null)
import OrgAppointments from '../src/pages/organization/Appointments/Appointments'
import OrgPatients from '../src/pages/organization/Patients/Patients'
import OrgAnalytics from '../src/pages/organization/Analytics/Analytics'
import OrgRecords from '../src/pages/organization/MedicalRecords/MedicalRecords'
import OrgLabs from '../src/pages/organization/Laboratories/Laboratories'
import OrgPharmacies from '../src/pages/organization/Pharmacies/Pharmacies'
const paths = [
  {path:'/dashboard',element:<PatientProviders><PatientLayout /></PatientProviders>,children:[
    {index:true, element:page('PatientDashboardOverview')},
    {path:'settings',element:<Preferences/>},
    {path:'account',element:<Preferences/>},
    {path:'records',element:<><Sample/>{page('PatientMedicalRecords')}</>},
    ...routes({appointments:'PatientAppointments',
      'appointments/:doctorId':'PatientAppointments', diagnostics:'PatientDiagnostics',
      prescriptions:'PatientPrescriptions', profile:'PatientProfile', notifications:'PatientNotifications',
      locations:'PatientLocationsDirectory'}),
  ]},
  {path:'/voice',element:<VoiceAssistant />},
  ...routes({
    '/doctor':'DoctorDashboard','/doctor/dashboard':'DoctorDashboard','/doctor/patients':'DoctorPatients',
    '/doctor/patient/:patientUid':'DoctorPatientRecord','/doctor/appointments':'DoctorAppointments',
    '/doctor/consultation/:appointmentUid':'DoctorConsultation','/doctor/schedule':'DoctorSchedule',
    '/doctor/prescriptions':'DoctorPrescriptionsNew','/doctor/prescriptions/create':'DoctorCreatePrescription',
    '/doctor/prescription-builder/:appointmentId':'DoctorPrescriptionBuilder',
    '/doctor/profile':'DoctorProfile','/doctor/analytics':'DoctorAnalytics','/doctor/notifications':'DoctorNotifications',
    '/hospital/dashboard':'HospitalDashboard','/org-admin/dashboard':'HospitalDashboard',
    '/org-admin/branches':'HospitalBranches','/org-admin/departments':'HospitalDepartments',
    '/org-admin/doctors':'HospitalDoctors','/org-admin/staff':'OrgStaffManagement',
    '/org-admin/monitoring':'OrgMonitoringHub','/org-admin/doctors/:doctorId/schedule':'AdminDoctorScheduleView',
    '/lab/dashboard':'LabDashboard','/lab/patients':'LabPatientSearch','/lab/upload':'LabUploadReport',
    '/lab/history':'LabUploadHistory','/lab/profile':'LabProfile','/lab/notifications':'LabNotifications',
    '/lab/queue':'LabQueue','/lab/orders':'LabQueue','/lab/collection':'LabQueue','/lab/results':'LabQueue',
    '/pharmacy/dashboard':'PharmacyDashboard',
    '/pharmacy/alternatives':'PharmacyAlternatives',
    '/pharmacy/inventory':'PharmacyInventory',
    '/pharmacy/manual-entry':'ManualPrescriptionEntry',
    '/admin/verification':'Admin','/admin':'Admin',
    '/notifications':'NotificationCenter',
  }),
  {path:'/government',element:<GovernmentLayout />,children:[
    {path:'dashboard',element:page('GovernmentDashboard')},
    {path:'surveillance',element:page('GovernmentSurveillance')},
    {path:'trends',element:page('GovernmentTrends')},
    {path:'outbreaks',element:page('GovernmentOutbreaks')},
    {path:'resources',element:page('GovernmentResources')},
  ]},
  {path:'/org-admin/appointments',element:<OrgAppointments/>},
  {path:'/org-admin/patients',element:<OrgPatients/>},
  {path:'/org-admin/analytics',element:<OrgAnalytics/>},
  {path:'/org-admin/medical-records',element:<OrgRecords/>},
  {path:'/org-admin/laboratories',element:<OrgLabs/>},
  {path:'/org-admin/pharmacy',element:<OrgPharmacies/>},
  ...['/account','/doctor/settings','/org-admin/settings','/lab/settings'].map(path=>({path,element:<Preferences/>})),
  {path:'*',element:<Unavailable/>},
]
function Preferences(){
  const {role,switchRole,large,setLarge}=React.useContext(workspace)
  const [id,title,,identity]=role
  const Sidebar={doctor:DoctorSidebar,hospital_admin:OrgAdminSidebar,lab_tech:LabSidebar,pharmacist:PharmacySidebar}[id]
  const navigate=useNavigate()
  return <>
    {Sidebar&&<Sidebar currentPage="settings"/>}
    <main className={Sidebar?'p-5 lg:ml-64 lg:p-10':'p-4'}>
      <h1 className="text-2xl font-bold">{title} settings</h1>
      <section className="mt-5 p-5 rounded-xl border border-slate-200 bg-white space-y-4">
        <h2 className="font-bold">{identity.name} · Fictional workspace</h2>
        <p>Changes stay in this tab. Reset clears demo records and preferences. Account security is only available after signing in to VRITAN.</p>
        <label className="block"><input type="checkbox" checked={large} onChange={()=>setLarge(!large)}/> Larger text</label>
        <button onClick={()=>navigate(role[2])} className="text-blue-700 underline">Return to dashboard</button>
      </section>
      <h2 className="mt-6 font-bold">Account and workspaces</h2>
      <div className="grid sm:grid-cols-2 gap-3 mt-3">
        {roles.map(([key,name,,person])=><button key={key} onClick={()=>switchRole(key)} className="rounded-xl bg-blue-50 p-4 text-left text-blue-900 hover:bg-blue-100"><strong>{name}</strong> · {person.name}</button>)}
      </div>
    </main>
  </>
}
class ErrorBoundary extends React.Component{
  state={failed:false}
  static getDerivedStateFromError(){return {failed:true}}
  render(){return this.state.failed?<div role="alert" className="p-8">This demo page could not open. Choose another role above or <button className="underline" onClick={()=>location.reload()}>restart the demo</button>.</div>:this.props.children}
}
function Unavailable(){
  const navigate=useNavigate()
  return <div className="p-8"><h1 className="font-bold text-xl">This action requires a live account.</h1>
    <button className="text-blue-700 underline mt-4" onClick={()=>navigate(-1)}>Back to demo</button></div>
}
const shortcuts = {
  patient:[['Medical records','/dashboard/records'],['Prescriptions','/dashboard/prescriptions'],['Book appointment','/dashboard/appointments'],['Voice assistant','/voice']],
  doctor:[['Patient summary','/doctor/patient/'+patient.uid],['Search patients','/doctor/patients'],['Appointments','/doctor/appointments']],
  hospital_admin:[['Doctors','/org-admin/doctors'],['Departments','/org-admin/departments'],['Appointments','/org-admin/appointments'],['Staff','/org-admin/staff'],['Monitoring','/org-admin/monitoring']],
  lab_tech:[['Lab queue','/lab/queue'],['Upload report','/lab/upload?patientId='+patient.id]],
  pharmacist:[['Queue & dispensing','/pharmacy/dashboard'],['Substitutions','/pharmacy/alternatives'],['Inventory','/pharmacy/inventory'],['Manual Rx','/pharmacy/manual-entry']],
  government_authority:[['Overview','/government/dashboard'],['Geo surveillance','/government/surveillance'],['Trends & forecasts','/government/trends'],['Outbreaks','/government/outbreaks'],['Resources','/government/resources']],
}
export default function Demo(){
  const [role,setRole]=React.useState(roles[0])
  const [menu,setMenu]=React.useState(false)
  const [large,setLarge]=React.useState(false)
  const [guide,setGuide]=React.useState(true)
  useEffect(()=>{document.documentElement.style.fontSize=large?'18px':''},[large])
  useEffect(()=>{
    document.documentElement.dataset.demoGuide=guide?'on':'off'
    window.dispatchEvent(new CustomEvent('vritan-guide-toggle',{detail:guide}))
  },[guide])
  const [id,,,identity]=role
  const {pathname}=useLocation()
  const navigate=useNavigate()
  const content=useRoutes(paths)
  const switchRole=(key)=>{
    const next=roles.find(r=>r[0]===key)
    setRole(next)
    navigate(next[2], {replace:true})
  }
  useEffect(()=>{window.scrollTo(0,0)},[pathname])
  useEffect(()=>{if(id==='patient'&&pathname==='/account')navigate('/dashboard/account',{replace:true})},[pathname,id,navigate])
  const user={id:1,verified:true,is_verified:true,verification_status:'approved',...identity,role:id}
  const context={user,token:'fictional-view',activeProfile:patient,activeProfileId:patient.id,
    profiles:[patient],logout:()=>window.location.assign('/'),switchProfile:()=>{},updateUser:()=>{}}
  return <>
    <header className="demo-bar">
      <strong>Demo <span>· Fictional data</span></strong>
      <select aria-label="Switch demo role" value={id} onChange={event=>{setMenu(false);switchRole(event.target.value)}}>
        {roles.map(([key,name])=><option key={key} value={key}>{name}</option>)}
      </select>
      <nav>{shortcuts[id]?.map(([title,path])=><button key={path} onClick={()=>navigate(path)}>{title}</button>)}</nav>
      {['pharmacist','lab_tech','government_authority'].includes(id) && <button className="demo-menu" aria-expanded={menu} onClick={()=>setMenu(!menu)}>{menu?'Close':'Menu'}</button>}
      <button type="button" aria-pressed={guide} onClick={()=>setGuide(g=>!g)} title="Show use and role on hover">{guide?'Guide: On':'Guide: Off'}</button>
      <button onClick={()=>location.reload()} title="Clear this tab and restart">Reset</button>
      <a href="/">Exit</a>
    </header>
    <div className={'portal '+id+(menu?' menu-open':'')} key={id}
      onClick={event=>{if(menu&&event.target.closest('aside button, aside a'))setMenu(false)}}>
      <AuthContext.Provider value={context}>
        <workspace.Provider value={{role,switchRole,large,setLarge}}>
          <ErrorBoundary key={pathname}>
            {id==='patient'?content:<NotificationProvider>{content}</NotificationProvider>}
          </ErrorBoundary>
        </workspace.Provider>
      </AuthContext.Provider>
      <DemoHoverGuide roleId={id} enabled={guide} />
    </div>
  </>
}
function Sample(){
  const {addRecord}=useMedicalRecords()
  const [busy,setBusy]=React.useState(false)
  const [notice,setNotice]=React.useState('')
  const trySample=async()=>{
    setBusy(true)
    try{
      const result=await store.upload(await sampleFile(),'prescription')
      addRecord(result)
      setNotice(result.ocr_text ? 'Read from image · '+result.ocr_text.slice(0,240) : 'Needs manual review. Try the classified examples below.')
    }catch{setNotice('Reader unavailable. Explore the preclassified records below.')}
    finally{setBusy(false)}
  }
  return <div className="demo-note">Fictional files only · Browser OCR & PDF text · Cleared on refresh.
    <button disabled={busy} onClick={trySample}>{busy?'Reading sample image…':'Process a sample image'}</button>
    <span role="status">{notice}</span></div>
}
