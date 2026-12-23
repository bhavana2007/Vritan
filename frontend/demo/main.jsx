import { createRoot } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import Demo from './Portal'
import { doctor, book, today } from './store'

// Give reviewers who start from Doctor an immediately usable consultation.
book({doctor_id:doctor.id,date:today(),time:'04:30 PM',appointment_type:'Hospital'})
createRoot(document.getElementById('root')).render(<MemoryRouter initialEntries={['/dashboard']}><Demo/></MemoryRouter>)
