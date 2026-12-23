import React, { useEffect } from 'react'
import { useLocation, useNavigate, useRoutes } from 'react-router-dom'
import '../src/index.css'
import './portal.css'
import { AuthContext } from '../src/context/authContext'
import { PatientProviders } from '../src/context/PatientProviders'
import { useMedicalRecords } from '../src/context/medicalRecords'
import PatientLayout from '../src/components/PatientLayout'
import ErrorBoundary from '../src/components/ErrorBoundary'
import VoiceAssistant from '../src/components/VoiceAgent/VoiceAssistant'
import { patient, doctor, hospital, lab, store } from './store'
import { sampleFile } from './documents'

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
  '../src/pages/ManualPrescriptionEntry.jsx',
  '../src/pages/GovernmentDashboard.jsx',
  '../src/pages/Admin.jsx',
  '../src/pages/NotificationCenter.jsx'])
const page = name => {
  const Screen = React.lazy(screens['../src/pages/' + name + '.jsx'])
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
const OrgAppointments = React.lazy(() => import('../src/pages/organization/Appointments/Appointments'))
const OrgPatients = React.lazy(() => import('../src/pages/organization/Patients/Patients'))
const OrgAnalytics = React.lazy(() => import('../src/pages/organization/Analytics/Analytics'))
const OrgRecords = React.lazy(() => import('../src/pages/organization/MedicalRecords/MedicalRecords'))
const OrgLabs = React.lazy(() => import('../src/pages/organization/Laboratories/Laboratories'))
const OrgPharmacies = React.lazy(() => import('../src/pages/organization/Pharmacies/Pharmacies'))
const paths = [
  {path:'/dashboard',element:<PatientProviders><PatientLayout /></PatientProviders>,children:[
    {index:true, element:page('PatientDashboardOverview')},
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
    '/pharmacy/dashboard':'PharmacyDashboard','/pharmacy/manual-entry':'ManualPrescriptionEntry',
    '/government/dashboard':'GovernmentDashboard','/admin/verification':'Admin','/admin':'Admin',
    '/notifications':'NotificationCenter',
  }),
  {path:'/org-admin/appointments',element:<OrgAppointments/>},
  {path:'/org-admin/patients',element:<OrgPatients/>},
  {path:'/org-admin/analytics',element:<OrgAnalytics/>},
  {path:'/org-admin/medical-records',element:<OrgRecords/>},
  {path:'/org-admin/laboratories',element:<OrgLabs/>},
  {path:'/org-admin/pharmacy',element:<OrgPharmacies/>},
  {path:'*',element:<Unavailable/>},
]
function Unavailable(){
  const navigate=useNavigate()
  return <div className="p-8"><h1 className="font-bold text-xl">This action requires a live account.</h1>
    <button className="text-blue-700 underline mt-4" onClick={()=>navigate(-1)}>Back to demo</button></div>
}
const shortcuts = {
  patient:[['Medical records','/dashboard/records'],['Book appointment','/dashboard/appointments'],['Voice assistant','/voice']],
  doctor:[['Patient summary','/doctor/patient/'+patient.uid],['Search patients','/doctor/patients'],['Appointments','/doctor/appointments']],
  hospital_admin:[['Doctors','/org-admin/doctors'],['Departments','/org-admin/departments'],['Appointments','/org-admin/appointments']],
  lab_tech:[['Lab queue','/lab/queue'],['Upload report','/lab/upload']],
}
export default function Demo(){
  const [role,setRole]=React.useState(roles[0])
  const [menu,setMenu]=React.useState(false)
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
      {['pharmacist','lab_tech'].includes(id) && <button className="demo-menu" aria-expanded={menu} onClick={()=>setMenu(!menu)}>{menu?'Close':'Menu'}</button>}
      <button onClick={()=>location.reload()} title="Clear this tab and restart">Reset</button>
      <a href="/">Exit</a>
    </header>
    <div className={'portal '+id+(menu?' menu-open':'')} key={id}
      onClick={event=>{if(menu&&event.target.closest('aside button, aside a'))setMenu(false)}}>
      <AuthContext.Provider value={context}>
        <ErrorBoundary key={pathname}>
          <React.Suspense fallback={<p className="p-8">Opening portal…</p>}>
            {content}
          </React.Suspense>
        </ErrorBoundary>
      </AuthContext.Provider>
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
