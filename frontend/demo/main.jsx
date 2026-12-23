import { createRoot } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import Demo from './Portal'
import { doctors, book, today } from './store'

// Give reviewers who start from Doctor or Patient immediately usable consultations with hospital navigation.
book({doctor_id:doctors[0].id,date:today(),time:'04:30 PM',appointment_type:'Hospital'})
book({doctor_id:doctors[1].id,date:today(1),time:'10:00 AM',appointment_type:'Hospital'})
book({doctor_id:doctors[2].id,date:today(2),time:'11:30 AM',appointment_type:'Clinic'})
createRoot(document.getElementById('root')).render(<MemoryRouter initialEntries={['/dashboard']}><Demo/></MemoryRouter>)
