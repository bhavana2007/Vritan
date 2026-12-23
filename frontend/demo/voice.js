import { available, book, doctors, records, slots, today, visits } from './store.js'
import { summarize } from './documents.js'

// The application's existing VoiceAssistant owns speech input, TTS, stop,
// mute and keyboard controls. This finite set of intents runs in this tab.
export class DemoVoice {
  static OPEN=1
  readyState=1
  pending=null
  doctor=doctors[0]
  constructor(){
    queueMicrotask(()=>{
      this.onopen?.()
      this.reply('Welcome to the VRITAN demo. Use fictional details only. Ask for a cardiologist tomorrow, check appointments or summarize records.')
    })
  }
  close(){this.readyState=3; this.pending=null}
  reply(text){
    if(this.readyState!==1)return
    const state=this.pending?{appointment_state:'READY_FOR_CONFIRMATION'}:{}
    this.onmessage?.({data:JSON.stringify({type:'SPEAKING',text,state})})
  }
  send(message){
    const text=JSON.parse(message).text
    setTimeout(()=>{if(this.readyState===1)this.reply(this.respond(text))},220)
  }
  respond(input){
    const text=input.toLowerCase().trim()
    if(/^(no\b|stop|cancel|never mind)/.test(text)){
      this.pending=null
      return 'No new booking made. Manage existing visits in My Appointments.'
    }
    if(this.pending && /^(yes\b|confirm\b|book it\b|go ahead\b)/.test(text)){
      const next=this.pending
      this.pending=null
      if(!available(next.doctor_id,next.date,next.time))return 'That time is taken. Please pick another slot.'
      const visit=book(next)
      return 'Demo appointment confirmed with Dr '+visit.doctor_name+' on '+visit.date+' at '+visit.time+'. Your token is '+visit.token+'.'
    }
    if(/cost|price|much|fee/.test(text))return 'The sample consultation fee is 500 rupees. No payment is taken.'
    if(/record|report|summari[sz]|prescription|medication|document/.test(text)){
      this.pending=null
      return 'Fictional record summary. '+summarize(records).summary
    }
    if(/my (next |upcoming )?(visit|appointment)|upcoming|scheduled|my booking/.test(text)){
      this.pending=null
      return visits.filter(v=>v.status!=='Cancelled').map(v=>'Dr '+v.doctor_name+', '+v.date+' at '+v.time).join('. ')||'You have no demo bookings. Say book a cardiologist tomorrow.'
    }
    if(/general|arun|das|physician/.test(text))this.doctor=doctors[1]
    if(/cardio|heart|mira|sen\b/.test(text))this.doctor=doctors[0]
    if(/cardio|heart|doctor|mira|arun|general|physician|consult|appoint|book|slot|tomorrow|today|morning|afternoon|evening|available|\d{1,2}:\d\d/.test(text)){
      const d=this.doctor
      const date=today(/today/.test(text)?0:1)
      const times=slots.filter(t=>available(d.id,date,t))
      const time=times.find(t=>text.includes(t.split(' ')[0]))||
        times.find(t=>text.includes('evening')?t==='06:00 PM':text.includes('afternoon')?t.endsWith('PM'):true)
      this.pending=null
      if(!time)return 'There are no more slots that day. Try another doctor.'
      this.pending={doctor_id:d.id,date,time,appointment_type:'Telemedicine'}
      return 'Dr '+d.name+' in '+d.specialization+' is available on '+date+' at '+time+' IST for telemedicine. Confirm this demo booking?'
    }
    this.pending=null
    return 'Try “book a cardiologist tomorrow”, “show my appointments” or “summarize records”.'
  }
}
